"""Synthetic paid-cycle protection. No Appmax API, user funds, or production data."""
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Account, Base, CommercialEntitlement, CommercialPayment, CommercialSubscription,
    CommercialSubscriptionOperation, CommercialSubscriptionPolicy, PaidCycleCredit,
    PaidCycleCreditEvent, ProfessionalProfile,
)
from app.services.paid_balance import (
    utc,
    PaidBalanceReviewRequired, balance_snapshot, capture_paid_cycle_credit,
    reconcile_paid_credits, validate_paid_cycle_source,
)
from app.services.subscription_sync import queue_benefit_subscription_sync
from tools import process_subscription_sync as worker

NOW = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)


@pytest.fixture
def paid_cycle():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    account_id, professional_id, subscription_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with factory() as db:
        db.add(Account(id=account_id, email_normalized="synthetic-credit@example.test", status="active"))
        db.add(ProfessionalProfile(id=professional_id, account_id=account_id, profession_code="fono", professional_status="pending", suspended=False))
        db.flush()
        db.add(CommercialSubscriptionPolicy(
            version=1, monthly_price_cents=990, grace_days=60, active=True,
            pause_during_student_benefit=True, changed_by="synthetic-test",
        ))
        db.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, professional_id=professional_id,
            provider="appmax", provider_subscription_id="130001", status="active",
            monthly_price_cents=990, policy_version=1,
            current_period_starts_at=NOW - timedelta(days=10),
            current_period_ends_at=NOW + timedelta(days=20),
            next_billing_at=NOW + timedelta(days=20),
        ))
        db.flush()
        db.add(CommercialPayment(
            subscription_id=subscription_id, provider="appmax", provider_order_id="140001",
            amount_cents=990, refunded_amount_cents=0, currency="BRL", status="paid",
            paid_at=NOW - timedelta(days=10), settled_at=NOW - timedelta(days=10),
            period_starts_at=NOW - timedelta(days=10), period_ends_at=NOW + timedelta(days=20),
        ))
        db.add(CommercialEntitlement(
            professional_id=professional_id, status="subscription_active", source="subscription",
            source_reference="130001", starts_at=NOW - timedelta(days=10),
            expires_at=NOW + timedelta(days=20), rule_version=1,
        ))
        db.commit()
    yield factory, subscription_id
    engine.dispose()


def capture(factory, subscription_id, *, free_until=NOW + timedelta(days=30), at=NOW):
    with factory() as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        credit = capture_paid_cycle_credit(db, subscription, free_until, now=at)
        subscription.status = "paused"
        subscription.benefit_pause_active = True
        subscription.benefit_pause_until = free_until
        db.commit()
        return credit.id


def test_credit_captured_only_after_verified_paid_cycle_and_idempotent_per_payment(paid_cycle):
    factory, sub_id = paid_cycle
    with factory() as db:
        subscription = db.get(CommercialSubscription, sub_id)
        assert validate_paid_cycle_source(db, subscription, now=NOW) is not None
    credit_id = capture(factory, sub_id)
    with factory() as db:
        sub = db.get(CommercialSubscription, sub_id)
        again = capture_paid_cycle_credit(db, sub, NOW + timedelta(days=40), now=NOW + timedelta(days=1))
        assert again.id == credit_id
        credit = db.get(PaidCycleCredit, credit_id)
        assert credit.original_seconds == 20 * 86400
        assert credit.remaining_seconds == 20 * 86400
        assert utc(credit.release_at) == NOW + timedelta(days=30)
        assert db.query(PaidCycleCredit).count() == 1
        assert db.query(PaidCycleCreditEvent).count() == 1


def test_extended_benefit_defers_unconsumed_credit_without_duplication(paid_cycle):
    factory, sub_id = paid_cycle
    credit_id = capture(factory, sub_id)
    with factory() as db:
        sub = db.get(CommercialSubscription, sub_id)
        till = reconcile_paid_credits(db, sub, NOW + timedelta(days=90), now=NOW + timedelta(days=5))
        assert till == NOW + timedelta(days=110)
        credit = db.get(PaidCycleCredit, credit_id)
        assert credit.remaining_seconds == credit.original_seconds
        assert utc(credit.release_at) == NOW + timedelta(days=90)
        assert db.query(PaidCycleCreditEvent).count() == 2
        assert reconcile_paid_credits(db, sub, NOW + timedelta(days=90), now=NOW + timedelta(days=5)) == till
        assert db.query(PaidCycleCreditEvent).count() == 2
        db.commit()


def test_refund_shortens_free_benefit_and_releases_paid_credit_without_rebilling(paid_cycle):
    factory, sub_id = paid_cycle
    credit_id = capture(factory, sub_id)
    with factory() as db:
        sub = db.get(CommercialSubscription, sub_id)
        until = reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=3))
        assert until == NOW + timedelta(days=23)
        assert db.get(PaidCycleCredit, credit_id).state == "consuming"
        entitlement = db.scalar(select(CommercialEntitlement).where(CommercialEntitlement.source == "subscription"))
        assert utc(entitlement.expires_at) == until and entitlement.status == "subscription_active"
        db.commit()


def test_new_student_grant_interrupts_credit_and_preserves_only_remaining_days(paid_cycle):
    factory, sub_id = paid_cycle
    credit_id = capture(factory, sub_id)
    with factory() as db:
        sub = db.get(CommercialSubscription, sub_id)
        reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=30))
        until = reconcile_paid_credits(db, sub, NOW + timedelta(days=80), now=NOW + timedelta(days=35))
        credit = db.get(PaidCycleCredit, credit_id)
        assert credit.consumed_seconds == 5 * 86400
        assert credit.remaining_seconds == 15 * 86400
        deferred = db.scalar(select(PaidCycleCreditEvent).where(PaidCycleCreditEvent.action == "deferred"))
        assert deferred.previous_seconds == 20 * 86400
        assert deferred.remaining_seconds == 15 * 86400
        assert utc(credit.release_at) == NOW + timedelta(days=80)
        assert until == NOW + timedelta(days=95)
        db.commit()


def test_partial_refund_reduces_only_remaining_credit_and_never_creates_debt(paid_cycle):
    factory, sub_id = paid_cycle
    credit_id = capture(factory, sub_id)
    with factory() as db:
        sub = db.get(CommercialSubscription, sub_id)
        reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=30))
        payment = db.scalar(select(CommercialPayment))
        payment.status = "partially_refunded"
        payment.refunded_amount_cents = 495
        assert reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=36)) is not None
        credit = db.get(PaidCycleCredit, credit_id)
        assert credit.consumed_seconds == 6 * 86400
        assert credit.remaining_seconds == 4 * 86400
        payment.status = "refunded"
        payment.refunded_amount_cents = 990
        assert reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=37)) is None
        assert credit.state == "void" and credit.remaining_seconds == 0
        assert db.scalar(select(CommercialEntitlement)).status == "expired"
        db.commit()


def test_consumed_credit_is_not_credited_twice_after_reconciliation(paid_cycle):
    factory, sub_id = paid_cycle
    credit_id = capture(factory, sub_id)
    with factory() as db:
        sub = db.get(CommercialSubscription, sub_id)
        assert reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=52)) is None
        credit = db.get(PaidCycleCredit, credit_id)
        assert credit.state == "consumed"
        assert credit.remaining_seconds == 0
        before = db.query(PaidCycleCreditEvent).count()
        assert reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=53)) is None
        assert db.query(PaidCycleCreditEvent).count() == before
        db.commit()


def test_no_automatic_reactivation_with_paid_balance_without_verified_provider_semantics(paid_cycle, monkeypatch):
    monkeypatch.delenv("CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED", raising=False)
    factory, sub_id = paid_cycle
    capture(factory, sub_id)
    with factory() as db:
        sub = db.get(CommercialSubscription, sub_id)
        assert queue_benefit_subscription_sync(db, sub.account_id, None, now=NOW + timedelta(days=55)) == 0
        assert db.query(CommercialSubscriptionOperation).count() == 0
        assert sub.status == "paused"
        assert sub.benefit_pause_active
        db.commit()
    monkeypatch.setenv("CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED", "true")
    with factory() as db:
        sub = db.get(CommercialSubscription, sub_id)
        assert queue_benefit_subscription_sync(db, sub.account_id, None, now=NOW + timedelta(days=55)) == 1
        action = db.scalar(select(CommercialSubscriptionOperation))
        assert action.action == "activate"


def test_rejects_ambiguous_paid_cycle_before_provider_call(paid_cycle, monkeypatch):
    factory, sub_id = paid_cycle
    with factory() as db:
        subscription = db.get(CommercialSubscription, sub_id)
        payment = db.scalar(select(CommercialPayment))
        payment.status = "partially_refunded"
        payment.refunded_amount_cents = 100
        operation = CommercialSubscriptionOperation(
            subscription_id=sub_id, operation_key="synthetic-refund-preflight",
            action="pause", status="queued", attempts=0,
            next_attempt_at=NOW - timedelta(minutes=1), desired_until=NOW + timedelta(days=30),
        )
        db.add(operation)
        db.commit()
        operation_id = operation.id
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(worker, "datetime", Clock)
    async def must_not_call(*args, **kwargs):
        pytest.fail("Provider must not be touched without verified settled paid cycle")
    monkeypatch.setattr(worker, "set_subscription_benefit_pause", must_not_call)
    assert worker.process_one(factory, operation_id) == "review"
    with factory() as db:
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        assert operation.last_error_code == "paid_period_evidence_missing"
        assert db.query(PaidCycleCredit).count() == 0


def test_worker_captures_once_after_simulated_confirmed_remote_pause(paid_cycle, monkeypatch):
    factory, sub_id = paid_cycle
    with factory() as db:
        operation = CommercialSubscriptionOperation(
            subscription_id=sub_id, operation_key="synthetic-verified-pause",
            action="pause", status="queued", attempts=0,
            next_attempt_at=NOW - timedelta(minutes=1), desired_until=NOW + timedelta(days=40),
        )
        db.add(operation)
        db.commit()
        operation_id = operation.id
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(worker, "datetime", Clock)
    provider_calls = []
    async def simulated_remote(*args, **kwargs):
        provider_calls.append((args, kwargs))
        return "paused"
    monkeypatch.setattr(worker, "set_subscription_benefit_pause", simulated_remote)
    assert worker.process_one(factory, operation_id) == "completed"
    with factory() as db:
        assert db.query(PaidCycleCredit).count() == 1
        assert db.query(PaidCycleCreditEvent).filter(PaidCycleCreditEvent.action == "captured").count() == 1
        assert db.get(CommercialSubscription, sub_id).status == "paused"
        assert db.get(CommercialSubscriptionOperation, operation_id).status == "completed"
    assert len(provider_calls) == 1
    assert provider_calls[0][1] == {"pause_until": None, "action": "pause", "known_owned": False}


def test_account_summary_never_includes_gateway_token_or_original_document(paid_cycle):
    factory, sub_id = paid_cycle
    credit_id = capture(factory, sub_id)
    with factory() as db:
        snapshot = balance_snapshot(db.get(PaidCycleCredit, credit_id), now=NOW)
        assert snapshot["remaining_seconds"] == 20 * 86400
        assert snapshot["state"] == "held"
        assert not {"cpf", "card", "token", "raw_payment_data"}.intersection(snapshot)


def test_lost_provider_response_requires_human_reconciliation_not_repeated_pause(paid_cycle, monkeypatch):
    from app.services.appmax_api import AppmaxAmbiguousSubscriptionState
    factory, sub_id = paid_cycle
    with factory() as db:
        operation = CommercialSubscriptionOperation(
            subscription_id=sub_id, operation_key="synthetic-ambiguous-remote",
            action="pause", status="queued", attempts=0,
            next_attempt_at=NOW - timedelta(minutes=1), desired_until=NOW + timedelta(days=40),
        )
        db.add(operation)
        db.commit()
        operation_id = operation.id
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(worker, "datetime", Clock)
    async def simulated_lost_reply(*args, **kwargs):
        raise AppmaxAmbiguousSubscriptionState("synthetic remote already paused")
    monkeypatch.setattr(worker, "set_subscription_benefit_pause", simulated_lost_reply)
    assert worker.process_one(factory, operation_id) == "review"
    with factory() as db:
        assert db.get(CommercialSubscriptionOperation, operation_id).last_error_code == "provider_pause_ownership_ambiguous"
        assert db.query(PaidCycleCredit).count() == 0


def seed_second_credit(db, sub_id, *, overlap=False, state="held", released_at=NOW + timedelta(days=30)):
    """Two verified synthetic payment records; no remote gateway is consulted."""
    start = NOW - timedelta(days=10) if overlap else NOW + timedelta(days=20)
    end = start + timedelta(days=30)
    payment = CommercialPayment(
        id=uuid.uuid4(), subscription_id=sub_id, provider="appmax",
        provider_order_id="synthetic-future-cycle-2", amount_cents=990,
        refunded_amount_cents=0, currency="BRL", status="paid",
        paid_at=NOW, settled_at=NOW, period_starts_at=start, period_ends_at=end,
    )
    db.add(payment)
    db.flush()
    credit = PaidCycleCredit(
        id=uuid.uuid4(), subscription_id=sub_id, payment_id=payment.id,
        source_period_starts_at=start, source_period_ends_at=end,
        captured_at=NOW + timedelta(seconds=1), original_seconds=30 * 86400,
        remaining_seconds=30 * 86400, consumed_seconds=0,
        release_at=released_at, state=state,
    )
    db.add(credit)
    db.flush()
    db.add(PaidCycleCreditEvent(
        id=uuid.uuid4(), credit_id=credit.id,
        event_key=f"synthetic-second-credit:{credit.id}", action="captured",
        occurred_at=NOW, previous_seconds=0, remaining_seconds=30 * 86400,
        old_release_at=None, new_release_at=released_at, reason="provider_pause_verified",
    ))
    return credit.id, payment.id


def test_two_distinct_paid_cycles_are_consumed_serially_without_lost_days(paid_cycle):
    factory, sub_id = paid_cycle
    first_id = capture(factory, sub_id)
    with factory() as db:
        second_id, _ = seed_second_credit(db, sub_id)
        sub = db.get(CommercialSubscription, sub_id)
        protected_end = reconcile_paid_credits(db, sub, NOW + timedelta(days=30), now=NOW)
        assert protected_end == NOW + timedelta(days=80)
        assert utc(db.get(PaidCycleCredit, first_id).release_at) == NOW + timedelta(days=30)
        assert utc(db.get(PaidCycleCredit, second_id).release_at) == NOW + timedelta(days=50)
        assert reconcile_paid_credits(db, sub, NOW + timedelta(days=30), now=NOW) == protected_end
        db.commit()


def test_successive_paid_cycles_pause_resume_and_new_free_period_preserve_remaining_only(paid_cycle):
    factory, sub_id = paid_cycle
    capture(factory, sub_id)
    with factory() as db:
        second_id, _ = seed_second_credit(db, sub_id)
        sub = db.get(CommercialSubscription, sub_id)
        assert reconcile_paid_credits(db, sub, NOW + timedelta(days=30), now=NOW) == NOW + timedelta(days=80)
        # After 25 days of paid service, the first 20 are spent and the second
        # has only consumed 5 of its 30: freeze the remaining 25 for a new grant.
        assert reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=30)) == NOW + timedelta(days=80)
        assert reconcile_paid_credits(db, sub, NOW + timedelta(days=100), now=NOW + timedelta(days=55)) == NOW + timedelta(days=125)
        second = db.get(PaidCycleCredit, second_id)
        assert second.consumed_seconds == 5 * 86400
        assert second.remaining_seconds == 25 * 86400
        assert utc(second.release_at) == NOW + timedelta(days=100)
        assert reconcile_paid_credits(db, sub, None, now=NOW + timedelta(days=60)) == NOW + timedelta(days=85)
        db.commit()


def test_partial_refund_second_cycle_does_not_reduce_first_cycle(paid_cycle):
    factory, sub_id = paid_cycle
    first_id = capture(factory, sub_id)
    with factory() as db:
        second_id, payment_id = seed_second_credit(db, sub_id)
        sub = db.get(CommercialSubscription, sub_id)
        assert reconcile_paid_credits(db, sub, NOW + timedelta(days=30), now=NOW) == NOW + timedelta(days=80)
        payment = db.get(CommercialPayment, payment_id)
        payment.status = "partially_refunded"
        payment.refunded_amount_cents = 495
        assert reconcile_paid_credits(db, sub, NOW + timedelta(days=30), now=NOW + timedelta(days=5)) == NOW + timedelta(days=65)
        assert db.get(PaidCycleCredit, first_id).remaining_seconds == 20 * 86400
        assert db.get(PaidCycleCredit, second_id).remaining_seconds == 15 * 86400
        db.commit()


def test_overlapping_paid_order_periods_are_not_counted_twice(paid_cycle):
    factory, sub_id = paid_cycle
    first_id = capture(factory, sub_id)
    with factory() as db:
        second_id, _ = seed_second_credit(db, sub_id, overlap=True)
        sub = db.get(CommercialSubscription, sub_id)
        events_before = db.query(PaidCycleCreditEvent).count()
        with pytest.raises(PaidBalanceReviewRequired, match="(?i)overlap|sobrepos|conflit|same period"):
            reconcile_paid_credits(db, sub, NOW + timedelta(days=30), now=NOW)
        assert db.get(PaidCycleCredit, first_id).remaining_seconds == 20 * 86400
        assert db.get(PaidCycleCredit, second_id).remaining_seconds == 30 * 86400
        assert db.query(PaidCycleCreditEvent).count() == events_before


def test_ambiguous_paid_credit_sources_quarantine_sync_without_losing_student_event(paid_cycle):
    factory, sub_id = paid_cycle
    capture(factory, sub_id)
    with factory() as db:
        seed_second_credit(db, sub_id, overlap=True)
        account_id = db.get(CommercialSubscription, sub_id).account_id
        assert queue_benefit_subscription_sync(db, account_id, NOW + timedelta(days=30), now=NOW) == 0
        operations = db.scalars(select(CommercialSubscriptionOperation)).all()
        assert len(operations) == 1
        assert operations[0].status == "review"
        assert operations[0].last_error_code == "paid_credit_sources_require_review"
        assert queue_benefit_subscription_sync(db, account_id, NOW + timedelta(days=30), now=NOW) == 0
        assert db.query(CommercialSubscriptionOperation).count() == 1
