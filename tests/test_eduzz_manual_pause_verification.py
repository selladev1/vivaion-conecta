"""Eduzz manual pause is recorded only after read-only provider verification."""
from datetime import datetime, timedelta, timezone
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Account, AuditEvent, Base, CommercialPayment, CommercialSubscription,
    CommercialSubscriptionOperation, PaidCycleCredit, ProfessionalProfile,
)
from app.product_app import create_product_app
from app.services.eduzz_api import VerifiedSubscription
from test_api_integrity_regressions import ADMIN_TEST_KEY, ORIGIN, admin_headers

PATH = "/api/v1/admin/subscriptions/eduzz-operations/verify-pause"


@pytest.fixture
def pause_api(monkeypatch):
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", ADMIN_TEST_KEY)
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-hml-client-secret")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    with TestClient(app, base_url=ORIGIN) as client:
        yield engine, client
    engine.dispose()


def seed_pause(engine):
    now = datetime.now(timezone.utc)
    account_id, professional_id, subscription_id, operation_id, payment_id = [uuid.uuid4() for _ in range(5)]
    starts = now - timedelta(days=8)
    due = now + timedelta(days=22)
    desired_until = now + timedelta(days=180)
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="pause@example.test", status="active"))
        db.add(ProfessionalProfile(
            id=professional_id, account_id=account_id, profession_code="psi",
            professional_status="pending", suspended=False,
        ))
        db.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, professional_id=professional_id,
            provider="eduzz", provider_subscription_id="contract-paused-001", status="active",
            provider_status="upToDate", monthly_price_cents=990, policy_version=1,
            current_period_starts_at=starts, current_period_ends_at=due, next_billing_at=due,
        ))
        db.add(CommercialPayment(
            id=payment_id, subscription_id=subscription_id, provider="eduzz",
            provider_order_id="invoice-paused-001", amount_cents=990, refunded_amount_cents=0,
            currency="BRL", status="paid", paid_at=starts, settled_at=starts,
            period_starts_at=starts, period_ends_at=due,
        ))
        db.add(CommercialSubscriptionOperation(
            id=operation_id, subscription_id=subscription_id,
            operation_key=f"eduzz:{subscription_id}:pause:{desired_until.isoformat()}",
            action="pause", status="review", desired_until=desired_until, attempts=0,
            last_error_code="eduzz_manual_pause_required",
        ))
    return subscription_id, operation_id, due, desired_until


async def no_pending_invoice_list(_subscription_id):
    return True


def signed_post(client, operation_id):
    body = json.dumps({
        "operation_id": str(operation_id),
        "reason": "Suspensão manual confirmada no MyEduzz pela equipe de homologação.",
    }, separators=(",", ":")).encode()
    return client.post(PATH, content=body, headers=admin_headers(
        "POST", PATH, body, "conecta:subscriptions:write",
    ))


def mock_verified(contract_id, due, status="suspended", interruption_type="suspend"):
    paused_at = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    async def verify_subscription(received_id):
        assert received_id == contract_id
        return VerifiedSubscription(
            subscription_id=contract_id, product_verified=True, product_ids=("3161694",),
            status=status, interruption_type=interruption_type, interruption_at=paused_at,
            remove_access_at=None, next_due_at=due.isoformat(), current_due_at=due.isoformat(),
            frequency_type="monthly", frequency_value=1, paid_charges=1, pending_charges=0,
            price_currency="BRL", price_value=__import__("decimal").Decimal("9.90"),
        )
    return verify_subscription


def test_confirmed_manual_pause_freezes_verified_paid_remainder(pause_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = pause_api
    subscription_id, operation_id, due, desired_until = seed_pause(engine)
    monkeypatch.setattr(eduzz_api, "verify_subscription", mock_verified("contract-paused-001", due))
    monkeypatch.setattr(eduzz_api, "verify_no_pending_invoices", no_pending_invoice_list)

    response = signed_post(client, operation_id)
    assert response.status_code == 200, response.text
    assert response.json()["access_changed"] is False
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        credit = db.scalar(select(PaidCycleCredit).where(PaidCycleCredit.subscription_id == subscription_id))
        assert subscription.status == "paused"
        assert subscription.provider_status == "suspended"
        persisted_due = subscription.next_billing_at
        if persisted_due.tzinfo is None:
            persisted_due = persisted_due.replace(tzinfo=timezone.utc)
        assert persisted_due == due
        assert subscription.benefit_pause_active is True
        assert operation.status == "completed"
        assert credit is not None and credit.state == "held"
        release_at = credit.release_at
        if release_at.tzinfo is None:
            release_at = release_at.replace(tzinfo=timezone.utc)
        assert release_at == desired_until
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "eduzz.manual_pause_verified")) is not None
    assert signed_post(client, operation_id).status_code == 409


def test_unconfirmed_or_canceled_contract_stays_in_review(pause_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = pause_api
    subscription_id, operation_id, due, _desired_until = seed_pause(engine)
    monkeypatch.setattr(eduzz_api, "verify_subscription", mock_verified(
        "contract-paused-001", due, status="canceled", interruption_type="cancel",
    ))
    monkeypatch.setattr(eduzz_api, "verify_no_pending_invoices", no_pending_invoice_list)

    response = signed_post(client, operation_id)
    assert response.status_code == 409
    with Session(engine) as db:
        assert db.get(CommercialSubscription, subscription_id).status == "active"
        assert db.get(CommercialSubscriptionOperation, operation_id).status == "review"
        assert db.scalars(select(PaidCycleCredit)).all() == []


@pytest.mark.parametrize("pending_charges", [1, None])
def test_pending_or_unreported_invoice_blocks_pause_credit(pause_api, monkeypatch, pending_charges):
    from app.services import eduzz_api
    engine, client = pause_api
    subscription_id, operation_id, due, _desired_until = seed_pause(engine)
    base = mock_verified("contract-paused-001", due)

    async def verify_with_pending(received_id):
        result = await base(received_id)
        return VerifiedSubscription(**{**result.__dict__, "pending_charges": pending_charges})

    monkeypatch.setattr(eduzz_api, "verify_subscription", verify_with_pending)
    monkeypatch.setattr(eduzz_api, "verify_no_pending_invoices", no_pending_invoice_list)

    response = signed_post(client, operation_id)
    assert response.status_code == 409
    assert "cobrança pendente" in response.json()["detail"]
    with Session(engine) as db:
        assert db.get(CommercialSubscription, subscription_id).status == "active"
        assert db.get(CommercialSubscriptionOperation, operation_id).status == "review"
        assert db.scalars(select(PaidCycleCredit)).all() == []


def test_open_or_uncertain_invoice_blocks_pause_credit(pause_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = pause_api
    subscription_id, operation_id, due, _desired_until = seed_pause(engine)
    monkeypatch.setattr(eduzz_api, "verify_subscription", mock_verified("contract-paused-001", due))
    # The subscription counter reports zero, but the invoice list detects an
    # already-issued open bill.
    async def has_open(_subscription_id):
        return False
    monkeypatch.setattr(eduzz_api, "verify_no_pending_invoices", has_open)
    response = signed_post(client, operation_id)
    assert response.status_code == 409
    with Session(engine) as db:
        assert db.get(CommercialSubscription, subscription_id).status == "active"
        assert db.get(CommercialSubscriptionOperation, operation_id).status == "review"
        assert db.scalars(select(PaidCycleCredit)).all() == []
