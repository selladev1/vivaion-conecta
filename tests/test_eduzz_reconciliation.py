"""Admin reconciliation verifies Eduzz API facts before creating paid access."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Account, AuditEvent, Base, CommercialCheckoutAttempt, CommercialEntitlement,
    CommercialPayment, CommercialSubscription, CommercialSubscriptionPolicy,
    ProfessionalProfile, ProviderEvent, StudentProductBenefit,
)
from app.product_app import create_product_app
from app.services.eduzz_api import VerifiedInvoice, VerifiedSubscription
from test_api_integrity_regressions import ADMIN_TEST_KEY, ORIGIN, admin_headers

PATH = "/api/v1/admin/subscriptions/eduzz-events/reconcile"


@pytest.fixture
def reconciliation_api(monkeypatch):
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", ADMIN_TEST_KEY)
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-hml-client-secret")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    with TestClient(app, base_url=ORIGIN) as client:
        yield engine, client
    engine.dispose()


def seed_paid_invoice(engine):
    account_id, professional_id, attempt_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    invoice_id, contract_id, event_id = "invoice-verified-001", "contract-verified-001", "event-verified-001"
    paid_at = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="reconcile@example.test", status="active"))
        db.add(ProfessionalProfile(
            id=professional_id, account_id=account_id, profession_code="psi",
            professional_status="pending", suspended=False,
        ))
        db.add(CommercialSubscriptionPolicy(
            id=uuid.uuid4(), version=1, monthly_price_cents=990, grace_days=60,
            pause_during_student_benefit=True, active=True, changed_by="test",
        ))
        db.add(CommercialCheckoutAttempt(
            id=attempt_id, account_id=account_id, professional_id=professional_id,
            provider="eduzz", provider_subscription_id=contract_id,
            idempotency_key=str(uuid.uuid4()), status="review", amount_cents=990, policy_version=1,
        ))
        db.add(ProviderEvent(
            id=uuid.uuid4(), provider="eduzz", provider_event_id=event_id,
            payload_sha256="a" * 64, processing_status="received",
            normalized_data={
                "event": "myeduzz.invoice_paid", "invoice_id": invoice_id,
                "contract_id": contract_id, "checkout_reference": f"vc_{attempt_id.hex}",
                "checkout_reference_status": "matched_api_verification_required", "paid_at": paid_at,
                "product_id": "3161694", "entitlement_applied": False,
            },
        ))
    return account_id, professional_id, attempt_id, invoice_id, contract_id, event_id, paid_at


def sign_request(client, event_id):
    body = json.dumps({
        "event_id": event_id,
        "reason": "Verificação sintética do contrato e da fatura pela API da Eduzz.",
    }, separators=(",", ":")).encode()
    return client.post(PATH, content=body, headers=admin_headers(
        "POST", PATH, body, "conecta:subscriptions:write",
    ))


def verified_api(contract_id, invoice_id, paid_at, *, product_verified=True, invoice_status="paid", amount=Decimal("9.90")):
    next_due = (datetime.now(timezone.utc) + timedelta(days=25)).isoformat()

    async def verify_subscription(subscription_id):
        assert subscription_id == contract_id
        return VerifiedSubscription(
            subscription_id=contract_id, product_verified=product_verified, product_ids=("3161694",),
            status="upToDate", interruption_type=None, interruption_at=None, remove_access_at=None,
            next_due_at=next_due, current_due_at=paid_at, frequency_type="monthly", frequency_value=1,
            paid_charges=1, pending_charges=0, price_currency="BRL", price_value=Decimal("9.90"),
        )

    async def verify_invoice(subscription_id, received_invoice_id):
        assert subscription_id == contract_id and received_invoice_id == invoice_id
        return VerifiedInvoice(
            invoice_id=invoice_id, subscription_id=contract_id,
            product_verified=product_verified, product_ids=("3161694",), status=invoice_status,
            due_at=paid_at, currency="BRL", amount=amount,
        )

    return verify_subscription, verify_invoice


def test_reconciliation_creates_paid_ledger_only_after_exact_api_match(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    account_id, professional_id, attempt_id, invoice_id, contract_id, event_id, paid_at = seed_paid_invoice(engine)
    verify_sub, verify_invoice = verified_api(contract_id, invoice_id, paid_at)
    monkeypatch.setattr(eduzz_api, "verify_subscription", verify_sub)
    monkeypatch.setattr(eduzz_api, "verify_invoice", verify_invoice)

    response = sign_request(client, event_id)
    assert response.status_code == 200, response.text
    assert response.json()["access_changed"] is True
    with Session(engine) as db:
        sub = db.scalar(select(CommercialSubscription).where(CommercialSubscription.provider == "eduzz"))
        payment = db.scalar(select(CommercialPayment).where(CommercialPayment.provider == "eduzz"))
        entitlement = db.scalar(select(CommercialEntitlement).where(CommercialEntitlement.professional_id == professional_id))
        attempt = db.get(CommercialCheckoutAttempt, attempt_id)
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert sub is not None and sub.account_id == account_id and sub.status == "active"
        assert payment is not None and payment.status == "paid" and payment.amount_cents == 990
        assert entitlement is not None and entitlement.status == "subscription_active"
        assert attempt.status == "active"
        assert event.processing_status == "processed"
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "eduzz.invoice_reconciled")) is not None
    assert sign_request(client, event_id).status_code == 409


def test_add_calendar_month_clamps_end_of_month():
    from app.product_app import add_calendar_month
    assert add_calendar_month(datetime(2026, 1, 31, 12, tzinfo=timezone.utc)) == datetime(2026, 2, 28, 12, tzinfo=timezone.utc)
    assert add_calendar_month(datetime(2028, 1, 31, 12, tzinfo=timezone.utc)) == datetime(2028, 2, 29, 12, tzinfo=timezone.utc)


def test_reconciliation_projects_monthly_period_when_provider_omits_next_due(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    _account_id, _professional_id, attempt_id, invoice_id, contract_id, event_id, paid_at = seed_paid_invoice(engine)
    verify_sub, verify_invoice = verified_api(contract_id, invoice_id, paid_at)

    async def no_next_due(subscription_id):
        verified = await verify_sub(subscription_id)
        return replace(verified, next_due_at=None)

    monkeypatch.setattr(eduzz_api, "verify_subscription", no_next_due)
    monkeypatch.setattr(eduzz_api, "verify_invoice", verify_invoice)
    response = sign_request(client, event_id)
    assert response.status_code == 200, response.text
    with Session(engine) as db:
        sub = db.scalar(select(CommercialSubscription).where(CommercialSubscription.provider == "eduzz"))
        payment = db.scalar(select(CommercialPayment).where(CommercialPayment.provider == "eduzz"))
        attempt = db.get(CommercialCheckoutAttempt, attempt_id)
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert sub is not None and sub.status == "active"
        assert payment is not None and payment.status == "paid"
        assert payment.period_ends_at == sub.current_period_ends_at
        assert attempt.status == "active"
        assert event.processing_status == "processed"
        assert event.normalized_data["billing_period_end_source"] == "calculated_from_paid_at"


def test_api_product_mismatch_keeps_event_and_account_unmodified(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    _account_id, _professional_id, attempt_id, invoice_id, contract_id, event_id, paid_at = seed_paid_invoice(engine)
    verify_sub, verify_invoice = verified_api(contract_id, invoice_id, paid_at, product_verified=False)
    monkeypatch.setattr(eduzz_api, "verify_subscription", verify_sub)
    monkeypatch.setattr(eduzz_api, "verify_invoice", verify_invoice)

    response = sign_request(client, event_id)
    assert response.status_code == 409
    with Session(engine) as db:
        assert db.scalars(select(CommercialSubscription)).all() == []
        assert db.scalars(select(CommercialPayment)).all() == []
        assert db.get(CommercialCheckoutAttempt, attempt_id).status == "review"
        assert db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id)).processing_status == "received"


def test_reconciliation_rejects_without_dashboard_signature_before_provider_call(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    _account_id, _professional_id, _attempt_id, _invoice_id, _contract_id, event_id, _paid_at = seed_paid_invoice(engine)

    async def forbidden(*_args):
        pytest.fail("Provider API must not be called without Dashboard signature")

    monkeypatch.setattr(eduzz_api, "verify_subscription", forbidden)
    body = json.dumps({"event_id": event_id, "reason": "Assinatura ausente no teste."}).encode()
    response = client.post(PATH, content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 403
    with Session(engine) as db:
        assert db.scalars(select(CommercialSubscription)).all() == []


def seed_paid_renewal(engine, *, event_id="event-renewal-001", invoice_id="invoice-renewal-001"):
    account_id, professional_id, subscription_id, attempt_id = [uuid.uuid4() for _ in range(4)]
    contract_id = "contract-renewal-001"
    now = datetime.now(timezone.utc)
    previous_start = now - timedelta(days=31)
    previous_end = now - timedelta(days=1)
    paid_at = now - timedelta(minutes=5)
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="renewal@example.test", status="active"))
        db.add(ProfessionalProfile(
            id=professional_id, account_id=account_id, profession_code="psi",
            professional_status="pending", suspended=False,
        ))
        db.add(CommercialSubscriptionPolicy(
            id=uuid.uuid4(), version=1, monthly_price_cents=990, grace_days=60,
            pause_during_student_benefit=True, active=True, changed_by="test",
        ))
        db.add(CommercialCheckoutAttempt(
            id=attempt_id, account_id=account_id, professional_id=professional_id,
            provider="eduzz", provider_subscription_id=contract_id,
            idempotency_key=str(uuid.uuid4()), status="active", amount_cents=990, policy_version=1,
        ))
        db.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, professional_id=professional_id,
            provider="eduzz", provider_subscription_id=contract_id, status="active",
            provider_status="upToDate", monthly_price_cents=990, policy_version=1,
            current_period_starts_at=previous_start, current_period_ends_at=previous_end,
            next_billing_at=previous_end, benefit_pause_active=False,
        ))
        db.add(CommercialPayment(
            id=uuid.uuid4(), subscription_id=subscription_id, provider="eduzz",
            provider_order_id="invoice-original-001", amount_cents=990, refunded_amount_cents=0,
            currency="BRL", status="paid", paid_at=previous_start, settled_at=previous_start,
            period_starts_at=previous_start, period_ends_at=previous_end,
        ))
        db.add(CommercialEntitlement(
            id=uuid.uuid4(), professional_id=professional_id, status="subscription_active",
            source="subscription", source_reference=contract_id, starts_at=previous_start,
            expires_at=previous_end, rule_version=1,
        ))
        db.add(ProviderEvent(
            id=uuid.uuid4(), provider="eduzz", provider_event_id=event_id,
            payload_sha256="b" * 64, processing_status="received",
            normalized_data={
                "event": "myeduzz.invoice_paid", "invoice_id": invoice_id,
                "contract_id": contract_id, "checkout_reference": f"vc_{attempt_id.hex}",
                "checkout_reference_status": "attempt_not_open", "paid_at": paid_at.isoformat(),
                "product_id": "3161694", "entitlement_applied": False,
            },
        ))
    return account_id, professional_id, subscription_id, attempt_id, invoice_id, contract_id, event_id, paid_at


def test_reconciliation_links_verified_paid_renewal_to_existing_subscription(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    account_id, professional_id, subscription_id, _attempt_id, invoice_id, contract_id, event_id, paid_at = seed_paid_renewal(engine)
    verify_sub, verify_invoice = verified_api(contract_id, invoice_id, paid_at)
    monkeypatch.setattr(eduzz_api, "verify_subscription", verify_sub)
    monkeypatch.setattr(eduzz_api, "verify_invoice", verify_invoice)

    response = sign_request(client, event_id)
    assert response.status_code == 200, response.text
    assert response.json()["renewal"] is True
    assert response.json()["access_changed"] is False
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        payment = db.scalar(select(CommercialPayment).where(
            CommercialPayment.provider == "eduzz", CommercialPayment.provider_order_id == invoice_id,
        ))
        entitlement = db.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.professional_id == professional_id,
            CommercialEntitlement.source == "subscription",
        ))
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert subscription.account_id == account_id and subscription.status == "active"
        assert payment is not None and payment.status == "paid" and payment.amount_cents == 990
        assert payment.period_starts_at == subscription.current_period_starts_at
        assert payment.period_ends_at == subscription.next_billing_at
        assert entitlement.expires_at == subscription.next_billing_at
        assert event.processing_status == "processed"
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "eduzz.invoice_renewal_reconciled")) is not None


def test_full_refund_revokes_only_matching_current_conecta_period(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    account_id, professional_id, subscription_id, _attempt_id, invoice_id, contract_id, event_id, _paid_at = seed_paid_renewal(engine)
    now = datetime.now(timezone.utc)
    period_start, period_end = now - timedelta(days=5), now + timedelta(days=25)
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.current_period_starts_at, subscription.current_period_ends_at = period_start, period_end
        payment = db.scalar(select(CommercialPayment).where(CommercialPayment.subscription_id == subscription_id))
        payment.provider_order_id = invoice_id
        payment.paid_at = period_start
        payment.period_starts_at, payment.period_ends_at = period_start, period_end
        entitlement = db.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.source == "subscription",
            CommercialEntitlement.source_reference == contract_id,
        ))
        entitlement.starts_at, entitlement.expires_at = period_start, period_end
        db.add(StudentProductBenefit(
            id=uuid.uuid4(), account_id=account_id, provider="vivaion_student",
            source_reference="c" * 64, product_type="curso_livre", status="active",
            purchased_at=period_start, access_released_at=period_start, benefit_fraction=1,
            source_changed_at=period_start, last_event_id="student-course-event-001",
            benefit_months=3, rule_version=1,
        ))
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        event.normalized_data = {
            **event.normalized_data, "event": "myeduzz.invoice_refunded",
            "invoice_id": invoice_id, "contract_id": contract_id, "status": "refunded",
        }
        db.commit()
    verify_sub, verify_invoice = verified_api(contract_id, invoice_id, period_start.isoformat(), invoice_status="refunded")
    monkeypatch.setattr(eduzz_api, "verify_subscription", verify_sub)
    monkeypatch.setattr(eduzz_api, "verify_invoice", verify_invoice)

    response = sign_request(client, event_id)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "full_refund_confirmed"
    assert response.json()["access_changed"] is True
    assert response.json()["student_course_benefits_changed"] is False
    with Session(engine) as db:
        payment = db.scalar(select(CommercialPayment).where(
            CommercialPayment.provider == "eduzz", CommercialPayment.provider_order_id == invoice_id,
        ))
        subscription = db.get(CommercialSubscription, subscription_id)
        entitlement = db.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.professional_id == professional_id,
            CommercialEntitlement.source == "subscription",
        ))
        course_benefit = db.scalar(select(StudentProductBenefit).where(StudentProductBenefit.account_id == account_id))
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert payment.status == "refunded" and payment.refunded_amount_cents == payment.amount_cents == 990
        assert subscription.status == "review"
        assert entitlement.status == "revoked"
        assert course_benefit.status == "active"
        assert event.processing_status == "processed"
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "eduzz.invoice_refund_reconciled")) is not None


def test_partial_refund_stays_in_review_without_ledger_or_access_change(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    _account_id, professional_id, subscription_id, _attempt_id, invoice_id, contract_id, event_id, _paid_at = seed_paid_renewal(engine)
    now = datetime.now(timezone.utc)
    period_start, period_end = now - timedelta(days=5), now + timedelta(days=25)
    with Session(engine) as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.current_period_starts_at, subscription.current_period_ends_at = period_start, period_end
        payment = db.scalar(select(CommercialPayment).where(CommercialPayment.subscription_id == subscription_id))
        payment.provider_order_id = invoice_id
        payment.paid_at = period_start
        payment.period_starts_at, payment.period_ends_at = period_start, period_end
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        event.normalized_data = {
            **event.normalized_data, "event": "myeduzz.invoice_refunded",
            "invoice_id": invoice_id, "contract_id": contract_id,
        }
        db.commit()
    verify_sub, verify_invoice = verified_api(contract_id, invoice_id, period_start.isoformat(), invoice_status="partialRefund")
    monkeypatch.setattr(eduzz_api, "verify_subscription", verify_sub)
    monkeypatch.setattr(eduzz_api, "verify_invoice", verify_invoice)

    response = sign_request(client, event_id)
    assert response.status_code == 409
    with Session(engine) as db:
        payment = db.scalar(select(CommercialPayment).where(
            CommercialPayment.provider == "eduzz", CommercialPayment.provider_order_id == invoice_id,
        ))
        subscription = db.get(CommercialSubscription, subscription_id)
        entitlement = db.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.professional_id == professional_id,
            CommercialEntitlement.source == "subscription",
        ))
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert payment.status == "paid" and payment.refunded_amount_cents == 0
        assert subscription.status == "active"
        assert entitlement.status == "subscription_active"
        assert event.processing_status == "received"


@pytest.mark.parametrize("unsupported_event", [
    "myeduzz.invoice_waiting_refund", "myeduzz.invoice_chargeback",
])
def test_pending_refund_and_chargeback_events_remain_unresolved(reconciliation_api, unsupported_event):
    engine, client = reconciliation_api
    _account_id, professional_id, subscription_id, _attempt_id, _invoice_id, _contract_id, event_id, _paid_at = seed_paid_renewal(engine)
    with Session(engine) as db:
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        event.normalized_data = {**event.normalized_data, "event": unsupported_event}
        db.commit()
    response = sign_request(client, event_id)
    assert response.status_code == 409
    with Session(engine) as db:
        payment = db.scalar(select(CommercialPayment).where(CommercialPayment.provider == "eduzz"))
        subscription = db.get(CommercialSubscription, subscription_id)
        entitlement = db.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.professional_id == professional_id,
            CommercialEntitlement.source == "subscription",
        ))
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert payment.status == "paid" and payment.refunded_amount_cents == 0
        assert subscription.status == "active"
        assert entitlement.status == "subscription_active"
        assert event.processing_status == "received"


def test_paid_renewal_during_student_benefit_stays_in_review(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    _account_id, professional_id, subscription_id, _attempt_id, invoice_id, contract_id, event_id, paid_at = seed_paid_renewal(engine)
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        db.add(CommercialEntitlement(
            id=uuid.uuid4(), professional_id=professional_id, status="exemption_active",
            source="student_link", source_reference="student-benefit-test",
            starts_at=now - timedelta(days=1), expires_at=now + timedelta(days=30), rule_version=1,
        ))
    verify_sub, verify_invoice = verified_api(contract_id, invoice_id, paid_at)
    monkeypatch.setattr(eduzz_api, "verify_subscription", verify_sub)
    monkeypatch.setattr(eduzz_api, "verify_invoice", verify_invoice)

    response = sign_request(client, event_id)
    assert response.status_code == 409
    with Session(engine) as db:
        assert db.get(CommercialSubscription, subscription_id).status == "active"
        assert db.scalar(select(CommercialPayment).where(
            CommercialPayment.provider_order_id == invoice_id,
        )) is None
        assert db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id)).processing_status == "received"


def test_duplicate_paid_renewal_is_audited_without_duplicate_payment(reconciliation_api, monkeypatch):
    from app.services import eduzz_api
    engine, client = reconciliation_api
    _account_id, _professional_id, subscription_id, _attempt_id, invoice_id, contract_id, event_id, paid_at = seed_paid_renewal(engine)
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        db.add(CommercialPayment(
            id=uuid.uuid4(), subscription_id=subscription_id, provider="eduzz",
            provider_order_id=invoice_id, amount_cents=990, refunded_amount_cents=0,
            currency="BRL", status="paid", paid_at=paid_at, settled_at=paid_at,
            period_starts_at=now - timedelta(days=1), period_ends_at=now + timedelta(days=25),
        ))
    verify_sub, verify_invoice = verified_api(contract_id, invoice_id, paid_at)
    monkeypatch.setattr(eduzz_api, "verify_subscription", verify_sub)
    monkeypatch.setattr(eduzz_api, "verify_invoice", verify_invoice)

    response = sign_request(client, event_id)
    assert response.status_code == 200, response.text
    assert response.json()["duplicate"] is True
    with Session(engine) as db:
        assert len(db.scalars(select(CommercialPayment).where(
            CommercialPayment.provider == "eduzz", CommercialPayment.provider_order_id == invoice_id,
        )).all()) == 1
        assert db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id)).processing_status == "processed"
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "eduzz.invoice_duplicate_reconciled")) is not None
