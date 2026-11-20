"""Administrative Appmax reconciliation using synthetic, in-process provider responses."""
from datetime import timedelta
import json
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AuditEvent, CommercialEntitlement, CommercialPayment, CommercialSubscription, ProviderEvent,
)
from app.services import appmax_api
from test_appmax_webhook_regressions import billing_api, callback, seed_payment, payment_snapshot
from test_api_integrity_regressions import ADMIN_TEST_KEY, admin_headers

PATH = "/api/v1/admin/subscriptions/appmax-subscription-events/resolve"


@pytest.fixture(autouse=True)
def configure_admin_key(monkeypatch):
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", ADMIN_TEST_KEY)


def signed_resolution(client, event_id, decision="record_verified_payment_without_access"):
    body = json.dumps({
        "event_id": event_id, "decision": decision,
        "reason": "Conciliação sintética para teste local sem cobrança real.",
    }, separators=(",", ":")).encode()
    return client.post(PATH, content=body, headers=admin_headers(
        "POST", PATH, body, "conecta:subscriptions:write",
    ))


def blocked_paid_event(billing_api):
    engine, client, subscription_id, now, verified = billing_api
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.status = "paused"
        subscription.benefit_pause_active = True
        subscription.paused_at = now - timedelta(days=1)
        subscription.paused_until = now + timedelta(days=90)
        subscription.benefit_pause_until = now + timedelta(days=90)
        db.commit()
    verified["subscription_status"] = "paused"
    response = callback(client)
    assert response.status_code == 202
    with Session(engine) as db:
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.processing_status == "received"))
        assert event is not None
        return event.provider_event_id


def access_snapshot(db, subscription_id):
    subscription = db.get(CommercialSubscription, subscription_id)
    entitlement = db.scalar(select(CommercialEntitlement))
    return (
        subscription.status, subscription.current_period_starts_at, subscription.current_period_ends_at,
        subscription.next_billing_at, subscription.paused_at, subscription.paused_until,
        subscription.benefit_pause_active, subscription.benefit_pause_until,
        entitlement.status, entitlement.starts_at, entitlement.expires_at,
    )


def test_unsigned_reconciliation_never_calls_provider(billing_api, monkeypatch):
    engine, client, _, _, _ = billing_api
    event_id = blocked_paid_event(billing_api)
    calls = []

    async def forbidden_provider(*args, **kwargs):
        calls.append(True)
        pytest.fail("Unsigned requests must be rejected before any provider lookup")

    monkeypatch.setattr(appmax_api, "verify_appmax_event", forbidden_provider)
    monkeypatch.setattr(appmax_api, "verify_appmax_order_event", forbidden_provider)
    response = client.post(PATH, json={
        "event_id": event_id, "decision": "record_verified_payment_without_access",
        "reason": "Tentativa sintética não autorizada.",
    })
    assert response.status_code in {401, 403}
    assert calls == []
    with Session(engine) as db:
        assert db.scalar(select(CommercialPayment)) is None


def test_record_verified_paused_payment_keeps_access_and_pause_unchanged(billing_api):
    engine, client, subscription_id, _, _ = billing_api
    event_id = blocked_paid_event(billing_api)
    with Session(engine) as db:
        before = access_snapshot(db, subscription_id)
    response = signed_resolution(client, event_id)
    assert response.status_code == 200, response.text
    with Session(engine) as db:
        payment = db.scalar(select(CommercialPayment))
        assert payment is not None and payment.status == "paid" and payment.amount_cents == 990
        assert payment.provider_order_id == "987654" and payment.subscription_id == subscription_id
        assert payment.period_starts_at is None and payment.period_ends_at is None
        assert access_snapshot(db, subscription_id) == before
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert event.processing_status == "processed"
        assert db.scalar(select(AuditEvent).where(AuditEvent.target_id == event_id)) is not None


def test_repeated_resolution_returns_conflict_without_duplicating_payment(billing_api):
    engine, client, subscription_id, _, _ = billing_api
    event_id = blocked_paid_event(billing_api)
    assert signed_resolution(client, event_id).status_code == 200
    with Session(engine) as db:
        before = payment_snapshot(db)
        access_before = access_snapshot(db, subscription_id)
    assert signed_resolution(client, event_id).status_code == 409
    with Session(engine) as db:
        assert db.query(CommercialPayment).count() == 1
        assert payment_snapshot(db) == before
        assert access_snapshot(db, subscription_id) == access_before


def test_mismatched_verified_amount_never_records_payment(billing_api):
    engine, client, subscription_id, _, verified = billing_api
    event_id = blocked_paid_event(billing_api)
    verified["order_amount_cents"] = 1090
    with Session(engine) as db:
        before = access_snapshot(db, subscription_id)
    response = signed_resolution(client, event_id)
    assert response.status_code in {409, 503}
    with Session(engine) as db:
        assert db.scalar(select(CommercialPayment)) is None
        assert access_snapshot(db, subscription_id) == before
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert event.processing_status == "received"


def test_acknowledgement_reverifies_order_and_preserves_coherent_paid_ledger(billing_api, monkeypatch):
    engine, client, subscription_id, now, verified = billing_api
    seed_payment(engine, subscription_id, now)
    verified.update({"order_status": "cancelado", "order_amount_cents": None})
    assert callback(client, event="subscription_charge_failed").status_code == 202
    with Session(engine) as db:
        event_id = db.scalar(select(ProviderEvent).where(ProviderEvent.processing_status == "received")).provider_event_id
        before = payment_snapshot(db)
        access_before = access_snapshot(db, subscription_id)
    calls = []

    async def simulated_order_verification(event, order_id):
        calls.append(order_id)
        return {"order_status": "aprovado", "order_amount_cents": 990}

    monkeypatch.setattr(appmax_api, "verify_appmax_order_event", simulated_order_verification)
    response = signed_resolution(client, event_id, "acknowledge_no_financial_change")
    assert response.status_code == 200, response.text
    assert calls == ["987654"]
    with Session(engine) as db:
        assert payment_snapshot(db) == before
        assert access_snapshot(db, subscription_id) == access_before
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert event.processing_status == "processed"


def test_order_owned_by_another_subscription_is_rejected(billing_api):
    engine, client, subscription_id, now, _ = billing_api
    event_id = blocked_paid_event(billing_api)
    with Session(engine) as db:
        account_id = db.get(CommercialSubscription, subscription_id).account_id
        other_id = uuid.uuid4()
        db.add(CommercialSubscription(
            id=other_id, account_id=account_id, provider="appmax", provider_subscription_id="222222",
            status="active", monthly_price_cents=990, policy_version=1,
        ))
        db.flush()
        db.add(CommercialPayment(
            subscription_id=other_id, provider="appmax", provider_order_id="987654",
            amount_cents=990, refunded_amount_cents=0, currency="BRL", status="paid",
            paid_at=now, settled_at=now,
        ))
        db.commit()
        before = payment_snapshot(db)
    response = signed_resolution(client, event_id)
    assert response.status_code == 409
    with Session(engine) as db:
        assert db.query(CommercialPayment).count() == 1
        assert payment_snapshot(db) == before
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert event.processing_status == "received"
