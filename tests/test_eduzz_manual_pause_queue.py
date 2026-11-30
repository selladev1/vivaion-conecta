"""Eduzz manual-pause queue must not freeze paid time before provider confirmation."""
from datetime import datetime, timedelta, timezone
import uuid

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Account,
    Base,
    CommercialSubscription,
    CommercialSubscriptionOperation,
    CommercialSubscriptionPolicy,
)
from app.services import subscription_sync
from app.services.paid_balance import PaidBalanceReviewRequired


def test_eduzz_manual_pause_does_not_reconcile_paid_ledger_before_confirmation(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
    account_id = uuid.uuid4()
    subscription_id = uuid.uuid4()

    with factory() as session:
        session.add(Account(
            id=account_id,
            email_normalized="eduzz-queue@example.test",
            status="active",
        ))
        session.add(CommercialSubscriptionPolicy(
            version=1,
            monthly_price_cents=990,
            grace_days=60,
            active=True,
            pause_during_student_benefit=True,
            changed_by="test",
        ))
        session.add(CommercialSubscription(
            id=subscription_id,
            account_id=account_id,
            provider="eduzz",
            provider_subscription_id="synthetic-eduzz-123",
            status="active",
            monthly_price_cents=990,
            policy_version=1,
            benefit_pause_active=False,
        ))
        session.flush()

        def fail_if_reconciled(*args, **kwargs):
            raise AssertionError("paid credits must wait for confirmed Eduzz suspension")

        monkeypatch.setattr(subscription_sync, "reconcile_paid_credits", fail_if_reconciled)
        queued = subscription_sync.queue_benefit_subscription_sync(
            session,
            account_id,
            now + timedelta(days=90),
            starts_at=now - timedelta(days=1),
            now=now,
        )

        operation = session.scalar(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription_id,
        ))
        assert queued == 1
        assert operation is not None
        assert operation.action == "pause"
        assert operation.status == "review"
        assert operation.last_error_code == "eduzz_manual_pause_required"
        assert operation.desired_until.replace(tzinfo=timezone.utc) == now + timedelta(days=90)

    engine.dispose()


def test_eduzz_balance_review_rolls_back_partial_reconciliation(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
    account_id = uuid.uuid4()
    subscription_id = uuid.uuid4()

    with factory() as session:
        session.add(Account(
            id=account_id,
            email_normalized="eduzz-review@example.test",
            status="active",
        ))
        session.add(CommercialSubscriptionPolicy(
            version=1,
            monthly_price_cents=990,
            grace_days=60,
            active=True,
            pause_during_student_benefit=True,
            changed_by="test",
        ))
        subscription = CommercialSubscription(
            id=subscription_id,
            account_id=account_id,
            provider="eduzz",
            provider_subscription_id="synthetic-eduzz-paused-456",
            status="paused",
            monthly_price_cents=990,
            policy_version=1,
            benefit_pause_active=True,
        )
        session.add(subscription)
        session.flush()

        def mutate_then_fail(db, current, *args, **kwargs):
            current.provider_status = "unverified-partial-change"
            db.flush()
            raise PaidBalanceReviewRequired("synthetic ambiguous paid source")

        monkeypatch.setattr(subscription_sync, "reconcile_paid_credits", mutate_then_fail)
        queued = subscription_sync.queue_benefit_subscription_sync(
            session, account_id, None, now=now,
        )

        session.refresh(subscription)
        operation = session.scalar(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription_id,
        ))
        assert queued == 1
        assert subscription.provider_status is None
        assert operation is not None
        assert operation.status == "review"
        assert operation.action == "activate"
        assert operation.last_error_code == "eduzz_paid_credit_sources_require_review"

    engine.dispose()


def test_eduzz_reactivation_stays_review_when_write_gate_is_off(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
    account_id, subscription_id = uuid.uuid4(), uuid.uuid4()
    monkeypatch.delenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", raising=False)
    monkeypatch.delenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", raising=False)
    with factory() as session:
        session.add(Account(id=account_id, email_normalized="eduzz-off@example.test", status="active"))
        session.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, provider="eduzz",
            provider_subscription_id="synthetic-eduzz-off", status="paused",
            monthly_price_cents=990, policy_version=1, benefit_pause_active=True,
        ))
        session.flush()
        queued = subscription_sync.queue_benefit_subscription_sync(session, account_id, None, now=now)
        operation = session.scalar(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription_id,
        ))
        assert queued == 1
        assert operation is not None and operation.status == "review"
        assert operation.last_error_code == "eduzz_activation_api_requires_homologation"
    engine.dispose()


def test_eduzz_reactivation_queues_only_with_write_gate_and_advances_existing_review(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
    account_id, subscription_id = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", "true")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    with factory() as session:
        session.add(Account(id=account_id, email_normalized="eduzz-on@example.test", status="active"))
        session.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, provider="eduzz",
            provider_subscription_id="synthetic-eduzz-on", status="paused",
            monthly_price_cents=990, policy_version=1, benefit_pause_active=True,
        ))
        session.flush()
        first = subscription_sync.queue_benefit_subscription_sync(session, account_id, None, now=now)
        operation = session.scalar(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription_id,
        ))
        assert first == 1 and operation is not None
        assert operation.status == "queued" and operation.action == "activate"
        session.commit()
        operation.status = "review"
        operation.last_error_code = "eduzz_activation_api_requires_homologation"
        session.commit()
        promoted = subscription_sync.queue_benefit_subscription_sync(session, account_id, None, now=now + timedelta(minutes=1))
        session.refresh(operation)
        assert promoted == 0
        assert operation.status == "queued" and operation.last_error_code is None
    engine.dispose()


def test_eduzz_benefit_queues_terminal_cancellation_only_with_write_gate(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
    account_id, subscription_id = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setenv("CONECTA_EDUZZ_CANCELLATION_ENABLED", "true")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    with factory() as session:
        session.add(Account(id=account_id, email_normalized="eduzz-cancel@example.test", status="active"))
        session.add(CommercialSubscriptionPolicy(
            version=1, monthly_price_cents=990, grace_days=60, active=True,
            pause_during_student_benefit=True, changed_by="test",
        ))
        session.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, provider="eduzz",
            provider_subscription_id="synthetic-eduzz-cancel", status="active",
            monthly_price_cents=990, policy_version=1, benefit_pause_active=False,
        ))
        session.flush()
        queued = subscription_sync.queue_benefit_subscription_sync(
            session, account_id, now + timedelta(days=90), starts_at=now + timedelta(days=4), now=now,
        )
        operation = session.scalar(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription_id,
        ))
        assert queued == 1
        assert operation is not None and operation.action == "cancel" and operation.status == "queued"
        assert operation.desired_until.replace(tzinfo=timezone.utc) == now + timedelta(days=90)
    engine.dispose()


def test_canceled_eduzz_contract_requires_new_checkout_after_benefit_ends(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 11, 27, 12, tzinfo=timezone.utc)
    account_id, subscription_id = uuid.uuid4(), uuid.uuid4()
    with factory() as session:
        session.add(Account(id=account_id, email_normalized="eduzz-recontract@example.test", status="active"))
        session.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, provider="eduzz",
            provider_subscription_id="synthetic-eduzz-canceled", status="paused",
            provider_status="canceled", monthly_price_cents=990, policy_version=1,
            benefit_pause_active=True,
        ))
        session.flush()
        queued = subscription_sync.queue_benefit_subscription_sync(session, account_id, None, now=now)
        operation = session.scalar(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription_id,
        ))
        assert queued == 1
        assert operation is not None and operation.action == "activate" and operation.status == "review"
        assert operation.last_error_code == "eduzz_new_contract_required"
        subscription = session.get(CommercialSubscription, subscription_id)
        assert subscription is not None and subscription.status == "canceled"
        assert subscription.benefit_pause_active is False
    engine.dispose()
