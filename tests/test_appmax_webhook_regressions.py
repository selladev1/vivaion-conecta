"""Appmax callback invariants using a simulated authenticated API response.

These tests do not call Appmax and do not establish sandbox homologation.
"""
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import Account, Base, CommercialEntitlement, CommercialPayment, CommercialSubscription, ProfessionalProfile
from app.product_app import create_product_app
from app.services import appmax_api

ORIGIN = "http://testserver"


@pytest.fixture
def billing_api(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    now = datetime.now(timezone.utc)
    account_id, professional_id, subscription_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with Session(engine) as db:
        db.add(Account(id=account_id, email_normalized="synthetic-appmax@example.test", status="active"))
        db.add(ProfessionalProfile(id=professional_id, account_id=account_id, profession_code="fono", professional_status="pending", suspended=False))
        db.flush()
        db.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, professional_id=professional_id,
            provider="appmax", provider_subscription_id="123456", status="active",
            monthly_price_cents=990, policy_version=1,
            current_period_starts_at=now - timedelta(days=10),
            current_period_ends_at=now + timedelta(days=20),
            next_billing_at=now + timedelta(days=20),
        ))
        db.add(CommercialEntitlement(
            professional_id=professional_id, status="subscription_active", source="subscription",
            source_reference="123456", starts_at=now - timedelta(days=10),
            expires_at=now + timedelta(days=20), rule_version=1,
        ))
        db.commit()
    verified = {
        "subscription_status": "active", "order_status": "aprovado",
        "order_amount_cents": 990, "next_charge_at": (now + timedelta(days=20)).isoformat(),
    }

    async def simulated_verification(event, subscription_id, order_id):
        return dict(verified)

    monkeypatch.setattr(appmax_api, "verify_appmax_event", simulated_verification)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    with TestClient(app, base_url=ORIGIN) as client:
        yield engine, client, subscription_id, now, verified
    engine.dispose()


def callback(client, *, event="subscription_charge_success", delivery=1):
    return client.post("/api/v1/integrations/appmax/webhook", json={
        "event_type": "subscription", "event": event,
        "site_id": "synthetic-site", "app_id": "synthetic-app",
        "data": {"subscription_id": 123456, "order_id": 987654},
        "delivery": delivery,
    })


def seed_payment(engine, subscription_id, now, *, status="paid", refund=0):
    with Session(engine) as db:
        db.add(CommercialPayment(
            subscription_id=subscription_id, provider="appmax", provider_order_id="987654",
            amount_cents=990, refunded_amount_cents=refund, currency="BRL", status=status,
            paid_at=now - timedelta(days=10), settled_at=now - timedelta(days=10),
            period_starts_at=now - timedelta(days=10), period_ends_at=now + timedelta(days=20),
        ))
        db.commit()


def payment_snapshot(db):
    payment = db.scalar(select(CommercialPayment))
    return (payment.status, payment.amount_cents, payment.refunded_amount_cents,
            payment.paid_at, payment.settled_at, payment.period_starts_at, payment.period_ends_at)


def test_repeated_paid_order_with_changed_delivery_keeps_original_period(billing_api):
    engine, client, subscription_id, now, verified = billing_api
    assert callback(client, delivery=1).status_code == 202
    with Session(engine) as db:
        before = payment_snapshot(db)
        period_before = db.get(CommercialSubscription, subscription_id).current_period_ends_at
    verified["next_charge_at"] = (now + timedelta(days=50)).isoformat()
    response = callback(client, delivery=2)
    assert response.status_code == 202
    with Session(engine) as db:
        assert payment_snapshot(db) == before
        assert db.get(CommercialSubscription, subscription_id).current_period_ends_at == period_before
        assert db.query(CommercialPayment).count() == 1


def test_delayed_failure_cannot_erase_an_already_paid_order(billing_api):
    engine, client, subscription_id, now, verified = billing_api
    seed_payment(engine, subscription_id, now)
    with Session(engine) as db:
        before = payment_snapshot(db)
    verified.update({"order_status": "cancelado", "order_amount_cents": None})
    response = callback(client, event="subscription_charge_failed")
    assert response.status_code in {202, 409}
    with Session(engine) as db:
        assert payment_snapshot(db) == before
        assert db.get(CommercialSubscription, subscription_id).status == "active"
        assert db.scalar(select(CommercialEntitlement)).status == "subscription_active"


@pytest.mark.parametrize("status,refund", [("refunded", 990), ("partially_refunded", 495), ("chargeback_pending", 0)])
def test_paid_replay_never_clears_a_refund_or_chargeback(billing_api, status, refund):
    engine, client, subscription_id, now, _verified = billing_api
    seed_payment(engine, subscription_id, now, status=status, refund=refund)
    with Session(engine) as db:
        before = payment_snapshot(db)
    response = callback(client)
    assert response.status_code in {202, 409}
    with Session(engine) as db:
        assert payment_snapshot(db) == before


@pytest.mark.parametrize("invalid_period", [None, "not-a-date", "2000-01-01T00:00:00+00:00", "2027-04-01 00:00:00"])
def test_unverified_period_never_invents_a_paid_access_window(billing_api, invalid_period):
    engine, client, subscription_id, _now, verified = billing_api
    verified["next_charge_at"] = invalid_period
    with Session(engine) as db:
        period_before = db.get(CommercialSubscription, subscription_id).current_period_ends_at
        entitlement_before = db.scalar(select(CommercialEntitlement)).expires_at
    response = callback(client)
    assert response.status_code in {202, 409, 503}
    with Session(engine) as db:
        assert db.get(CommercialSubscription, subscription_id).current_period_ends_at == period_before
        assert db.scalar(select(CommercialEntitlement)).expires_at == entitlement_before


def test_paid_callback_does_not_reactivate_a_provider_paused_subscription(billing_api):
    engine, client, subscription_id, _now, verified = billing_api
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.status = "paused"
        subscription.benefit_pause_active = True
        db.commit()
    verified["subscription_status"] = "paused"
    response = callback(client)
    assert response.status_code == 202
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        assert subscription.status == "paused"
        assert subscription.benefit_pause_active is True


@pytest.mark.parametrize("amount", [890, 1090, True])
def test_unexpected_paid_amount_cannot_grant_a_new_cycle(billing_api, amount):
    engine, client, subscription_id, _now, verified = billing_api
    verified["order_amount_cents"] = amount
    with Session(engine) as db:
        before = db.get(CommercialSubscription, subscription_id).current_period_ends_at
    response = callback(client)
    assert response.status_code in {202, 409, 503}
    with Session(engine) as db:
        assert db.get(CommercialSubscription, subscription_id).current_period_ends_at == before
        assert not db.scalars(select(CommercialPayment).where(CommercialPayment.status == "paid")).all()


def test_unexpected_recurring_charge_during_protected_paid_time_is_queued_without_access(billing_api):
    from app.db.models import ProviderEvent, PaidCycleCredit
    from app.services.paid_balance import capture_paid_cycle_credit
    engine, client, subscription_id, now, verified = billing_api
    # The fixture contains a valid paid period but no payment source by default.
    seed_payment(engine, subscription_id, now)
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.benefit_pause_active = True
        subscription.status = "paused"
        capture_paid_cycle_credit(db, subscription, now + timedelta(days=40), now=now)
        db.commit()
    verified.update({"subscription_status": "active", "next_charge_at": (now + timedelta(days=50)).isoformat()})
    response = callback(client)
    assert response.status_code == 202
    assert response.json()["outcome"] == "protected_balance_requires_reconciliation"
    with Session(engine) as db:
        stored = db.scalar(select(ProviderEvent).where(ProviderEvent.provider == "appmax"))
        assert stored.processing_status == "received" and stored.processed_at is None
        assert stored.normalized_data["reason"] == "unexpected_charge_during_protected_balance"
        subscription = db.get(CommercialSubscription, subscription_id)
        assert subscription.status == "paused" and subscription.benefit_pause_active
        assert db.query(CommercialPayment).count() == 1
        assert db.query(PaidCycleCredit).count() == 1


def test_unexpected_provider_resume_while_credit_protected_queues_repause_without_rebilling(billing_api):
    from app.db.models import ProviderEvent, PaidCycleCredit, CommercialSubscriptionOperation
    from app.services.paid_balance import capture_paid_cycle_credit
    engine, client, subscription_id, now, verified = billing_api
    seed_payment(engine, subscription_id, now)
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.benefit_pause_active = True
        subscription.status = "paused"
        subscription.provider_status = "paused"
        capture_paid_cycle_credit(db, subscription, now + timedelta(days=40), now=now)
        db.commit()
    verified["subscription_status"] = "active"
    response = callback(client, event="subscription_resumed")
    assert response.status_code == 202
    assert response.json()["outcome"] == "protected_balance_requires_reconciliation"
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        assert subscription.status == "paused" and subscription.benefit_pause_active
        assert subscription.provider_status == "active"
        operations = db.scalars(select(CommercialSubscriptionOperation)).all()
        assert len(operations) == 1 and operations[0].action == "pause"
        assert db.query(PaidCycleCredit).count() == 1
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider == "appmax"))
        assert event.processing_status == "received"
        assert event.normalized_data["reason"] == "unexpected_provider_resume_during_protection"


def test_ambiguous_overlapping_paid_orders_are_saved_for_review_not_applied(billing_api):
    from app.db.models import ProviderEvent, PaidCycleCredit
    from app.services.paid_balance import capture_paid_cycle_credit
    engine, client, sub_id, now, verified = billing_api
    seed_payment(engine, sub_id, now)
    with Session(engine) as db, db.begin():
        sub = db.get(CommercialSubscription, sub_id)
        sub.status = "paused"
        sub.benefit_pause_active = True
        original = capture_paid_cycle_credit(db, sub, now+timedelta(days=40), now=now)
        assert original is not None
        duplicate_payment = CommercialPayment(
            subscription_id=sub_id, provider="appmax", provider_order_id="987655",
            amount_cents=990, refunded_amount_cents=0, status="paid", currency="BRL",
            paid_at=now, settled_at=now,
            period_starts_at=now-timedelta(days=10), period_ends_at=now+timedelta(days=20),
        )
        db.add(duplicate_payment)
        db.flush()
        db.add(PaidCycleCredit(
            subscription_id=sub_id, payment_id=duplicate_payment.id,
            source_period_starts_at=duplicate_payment.period_starts_at,
            source_period_ends_at=duplicate_payment.period_ends_at,
            captured_at=now, original_seconds=20*86400, remaining_seconds=20*86400,
            consumed_seconds=0, release_at=now+timedelta(days=40), state="held",
        ))
    verified.update({"subscription_status":"active","next_charge_at":(now+timedelta(days=60)).isoformat()})
    response = callback(client)
    assert response.status_code == 202, response.text
    assert response.json()["outcome"] == "paid_balance_requires_financial_review"
    with Session(engine) as db:
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider=="appmax"))
        assert event.processing_status == "received"
        assert event.normalized_data["reason"] == "paid_credit_sources_require_review"
        assert db.get(CommercialSubscription, sub_id).status == "paused"
        assert db.query(CommercialPayment).count() == 2
