"""Signed Eduzz receiver stores only a minimal, idempotent inbox event."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
from threading import Barrier
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Account, Base, CommercialCheckoutAttempt, CommercialEntitlement, CommercialPayment,
    CommercialSubscription, ProviderEvent,
)
from app.services.eduzz_webhook import EduzzRawBodyCapture, router


SECRET = "test-eduzz-webhook-secret-at-least-32-chars"


def make_client(engine=None):
    if engine is None:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app = FastAPI()
    app.state.session_factory = factory
    app.include_router(router)
    app.add_middleware(EduzzRawBodyCapture)
    return TestClient(app), factory, engine


def signed_headers(body: bytes, secret: str = SECRET):
    return {
        "content-type": "application/json",
        "x-signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
    }


def test_signed_product_event_is_stored_minimally_and_idempotently(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    payload = {
        "id": "synthetic-event-001",
        "event": "myeduzz.invoice_paid",
        "sentDate": "2026-11-27T12:00:00Z",
        "data": {
            "id": "synthetic-invoice-001",
            "items": [{"productId": 3161694}],
            "contract": {"id": "synthetic-contract-001", "status": "upToDate"},
            "buyer": {"email": "private@example.test", "cpf": "00000000000"},
        },
    }
    body = json.dumps(payload, separators=(",", ":")).encode()

    first = client.post("/api/v1/integrations/eduzz/webhook", content=body, headers=signed_headers(body))
    duplicate = client.post("/api/v1/integrations/eduzz/webhook", content=body, headers=signed_headers(body))

    assert first.status_code == 202
    assert first.json()["entitlement_applied"] is False
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    with factory() as session:
        events = session.scalars(select(ProviderEvent)).all()
        assert len(events) == 1
        assert events[0].provider == "eduzz"
        assert events[0].provider_event_id == "synthetic-event-001"
        assert events[0].processing_status == "received"
        assert events[0].normalized_data["product_id"] == "3161694"
        assert events[0].normalized_data["invoice_id"] == "synthetic-invoice-001"
        assert "private@example.test" not in json.dumps(events[0].normalized_data)
        assert "00000000000" not in json.dumps(events[0].normalized_data)
    engine.dispose()


def test_oversized_event_id_cannot_claim_a_valid_id_prefix(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    valid_id = "e" * 160
    path = "/api/v1/integrations/eduzz/webhook"
    for event_id, invoice_id, expected_status in (
        (valid_id + "-suffix", "synthetic-oversized-invoice", 422),
        (valid_id, "synthetic-valid-invoice", 202),
    ):
        body = json.dumps({
            "id": event_id,
            "event": "myeduzz.invoice_paid",
            "data": {"id": invoice_id, "items": [{"productId": 3161694}]},
        }).encode()
        response = client.post(path, content=body, headers=signed_headers(body))
        assert response.status_code == expected_status, response.text

    with factory() as session:
        event = session.scalars(select(ProviderEvent)).one()
        assert event.provider_event_id == valid_id
        assert event.normalized_data["invoice_id"] == "synthetic-valid-invoice"
    engine.dispose()


def test_signed_invoice_correlates_opaque_checkout_without_granting_access(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    account_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    with factory() as session, session.begin():
        session.add(Account(id=account_id, email_normalized="buyer@example.test", status="active"))
        session.add(CommercialCheckoutAttempt(
            id=attempt_id, account_id=account_id, provider="eduzz",
            idempotency_key="synthetic-idempotency-key", status="payment_pending",
            amount_cents=990, policy_version=1,
        ))
    payload = {
        "id": "synthetic-event-correlation-001",
        "event": "myeduzz.invoice_paid",
        "data": {
            "id": "synthetic-invoice-correlation-001",
            "items": [{"productId": 3161694}],
            "contract": {"id": "synthetic-contract-correlation-001", "status": "upToDate"},
            "utm": {"content": f"vc_{attempt_id.hex}"},
            "buyer": {"email": "private@example.test", "document": "00000000000"},
        },
    }
    body = json.dumps(payload, separators=(",", ":")).encode()
    path = "/api/v1/integrations/eduzz/webhook"
    headers = signed_headers(body)
    assert client.post(path, content=body, headers=headers).status_code == 202
    with factory() as session, session.begin():
        attempt = session.get(CommercialCheckoutAttempt, attempt_id)
        assert attempt.status == "review"
        attempt.status = "authorized"

    duplicate = client.post(path, content=body, headers=headers)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True

    payload["data"]["contract"]["id"] = "synthetic-different-contract"
    changed_body = json.dumps(payload, separators=(",", ":")).encode()
    assert client.post(path, content=changed_body, headers=headers).status_code == 401
    conflict = client.post(path, content=changed_body, headers=signed_headers(changed_body))
    assert conflict.status_code == 409
    with factory() as session:
        event = session.scalars(select(ProviderEvent)).one()
        attempt = session.get(CommercialCheckoutAttempt, attempt_id)
        assert event is not None and attempt is not None
        assert event.normalized_data["checkout_reference_status"] == "matched_api_verification_required"
        assert event.normalized_data["contract_id"] == "synthetic-contract-correlation-001"
        assert event.payload_sha256 == hashlib.sha256(body).hexdigest()
        assert event.normalized_data["checkout_reference"] == f"vc_{attempt_id.hex}"
        assert attempt.provider_subscription_id == "synthetic-contract-correlation-001"
        assert attempt.status == "authorized"
        assert session.scalars(select(CommercialEntitlement)).all() == []
        assert session.scalars(select(CommercialSubscription)).all() == []
        assert session.scalars(select(CommercialPayment)).all() == []
        stored = json.dumps(event.normalized_data)
        assert "private@example.test" not in stored
        assert "00000000000" not in stored
    engine.dispose()


def test_checkout_reference_conflict_does_not_overwrite_attempt(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    account_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    with factory() as session, session.begin():
        session.add(Account(id=account_id, email_normalized="buyer@example.test", status="active"))
        session.add(CommercialCheckoutAttempt(
            id=attempt_id, account_id=account_id, provider="eduzz",
            idempotency_key="synthetic-idempotency-key", provider_subscription_id="existing-contract",
            status="review", amount_cents=990, policy_version=1,
        ))
    payload = {
        "id": "synthetic-event-correlation-conflict",
        "event": "myeduzz.invoice_paid",
        "data": {
            "id": "synthetic-invoice-correlation-conflict", "items": [{"productId": "3161694"}],
            "contract": {"id": "different-contract"}, "utm": {"content": f"vc_{attempt_id.hex}"},
        },
    }
    body = json.dumps(payload, separators=(",", ":")).encode()
    response = client.post("/api/v1/integrations/eduzz/webhook", content=body, headers=signed_headers(body))
    assert response.status_code == 202
    with factory() as session:
        event = session.scalar(select(ProviderEvent))
        attempt = session.get(CommercialCheckoutAttempt, attempt_id)
        assert event is not None and attempt is not None
        assert event.normalized_data["checkout_reference_status"] == "contract_conflict"
        assert attempt.provider_subscription_id == "existing-contract"
    engine.dispose()


def test_concurrent_contract_claim_can_retry_a_distinct_event(monkeypatch, tmp_path):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client(create_engine(f"sqlite:///{tmp_path / 'eduzz.sqlite'}"))
    account_id = uuid.uuid4()
    attempt_ids = [uuid.uuid4(), uuid.uuid4()]
    with factory() as session, session.begin():
        session.add(Account(id=account_id, email_normalized="buyer@example.test", status="active"))
        for attempt_id in attempt_ids:
            session.add(CommercialCheckoutAttempt(
                id=attempt_id, account_id=account_id, provider="eduzz",
                idempotency_key=attempt_id.hex, status="payment_pending",
                amount_cents=990, policy_version=1,
            ))

    def deliver(attempt_id):
        body = json.dumps({
            "id": attempt_id.hex,
            "event": "myeduzz.invoice_paid",
            "data": {
                "id": f"invoice-{attempt_id.hex}", "items": [{"productId": 3161694}],
                "contract": {"id": "synthetic-shared-contract"},
                "utm": {"content": f"vc_{attempt_id.hex}"},
            },
        }).encode()
        return client.post("/api/v1/integrations/eduzz/webhook", content=body, headers=signed_headers(body))

    before_commit = Barrier(2)

    def synchronize_claims(_session):
        # Both requests have checked for a conflicting binding before either flushes.
        before_commit.wait(timeout=5)

    event.listen(factory, "before_commit", synchronize_claims)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(deliver, attempt_ids))
    finally:
        event.remove(factory, "before_commit", synchronize_claims)

    statuses = [response.status_code for response in responses]
    assert sorted(statuses) == [202, 503]
    winner_id = attempt_ids[statuses.index(202)]
    retry_id = attempt_ids[statuses.index(503)]
    assert deliver(retry_id).status_code == 202
    duplicate = deliver(retry_id)
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    with factory() as session:
        events = {row.provider_event_id: row.normalized_data for row in session.scalars(select(ProviderEvent))}
        assert set(events) == {winner_id.hex, retry_id.hex}
        assert events[winner_id.hex]["checkout_reference_status"] == "matched_api_verification_required"
        assert events[retry_id.hex]["checkout_reference_status"] == "contract_conflict"
        assert session.get(CommercialCheckoutAttempt, winner_id).provider_subscription_id == "synthetic-shared-contract"
        other_attempt = session.get(CommercialCheckoutAttempt, retry_id)
        assert other_attempt.provider_subscription_id is None
        assert other_attempt.status == "payment_pending"
    engine.dispose()


def test_invalid_signature_and_other_product_never_create_event(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    payload = {
        "id": "synthetic-event-002",
        "event": "myeduzz.invoice_paid",
        "data": {"id": "synthetic-invoice-002", "items": [{"productId": 7777777}]},
    }
    body = json.dumps(payload, separators=(",", ":")).encode()

    invalid = client.post(
        "/api/v1/integrations/eduzz/webhook",
        content=body,
        headers=signed_headers(body, "wrong-secret"),
    )
    ignored = client.post(
        "/api/v1/integrations/eduzz/webhook",
        content=body,
        headers=signed_headers(body),
    )

    assert invalid.status_code == 401
    assert ignored.status_code == 200
    assert ignored.json()["ignored"] is True
    with factory() as session:
        assert session.scalars(select(ProviderEvent)).all() == []
    engine.dispose()



def test_mixed_product_and_unsupported_events_are_ignored(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    mixed = {
        "id": "synthetic-event-003",
        "event": "myeduzz.invoice_paid",
        "data": {"id": "synthetic-invoice-003", "items": [
            {"productId": 3161694}, {"productId": 7777777},
        ]},
    }
    unsupported = {
        "id": "synthetic-event-004",
        "event": "myeduzz.invoice_created",
        "data": {"id": "synthetic-invoice-004", "items": [{"productId": 3161694}]},
    }
    for payload in (mixed, unsupported):
        body = json.dumps(payload, separators=(",", ":")).encode()
        response = client.post(
            "/api/v1/integrations/eduzz/webhook", content=body,
            headers=signed_headers(body),
        )
        assert response.status_code == 200
        assert response.json()["ignored"] is True
    with factory() as session:
        assert session.scalars(select(ProviderEvent)).all() == []
    engine.dispose()


def test_official_webhook_sample_event_is_signed_and_ignored_without_database(monkeypatch):
    """Eduzz's test.event_one ping must validate its HMAC but never touch commerce state."""
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(router)
    app.add_middleware(EduzzRawBodyCapture)
    payload = {"id": "synthetic-eduzz-sample-001", "event": "test.event_one", "data": {}}
    body = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/integrations/eduzz/webhook",
            content=body,
            headers={"content-type": "application/json", "x-signature": signature},
        )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "ignored": True}


def test_contract_update_stores_only_conecta_contract_identity(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    payload = {
        "id": "synthetic-event-005",
        "event": "myeduzz.contract_updated",
        "data": {
            "id": "synthetic-contract-005",
            "status": "suspended",
            "products": [{"id": 3161694}],
            "buyer": {"email": "private@example.test", "document": "00000000000"},
        },
    }
    body = json.dumps(payload, separators=(",", ":")).encode()
    response = client.post(
        "/api/v1/integrations/eduzz/webhook", content=body,
        headers=signed_headers(body),
    )
    assert response.status_code == 202
    with factory() as session:
        event = session.scalar(select(ProviderEvent))
        assert event is not None
        assert event.normalized_data["contract_id"] == "synthetic-contract-005"
        assert event.normalized_data["status"] == "suspended"
        assert "private@example.test" not in json.dumps(event.normalized_data)
        assert "00000000000" not in json.dumps(event.normalized_data)
    engine.dispose()


def test_paid_invoice_without_contract_is_held_for_api_reconciliation(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    account_id, attempt_id = uuid.uuid4(), uuid.uuid4()
    with factory() as session, session.begin():
        session.add(Account(id=account_id, email_normalized="buyer@example.test", status="active"))
        session.add(CommercialCheckoutAttempt(
            id=attempt_id, account_id=account_id, provider="eduzz",
            idempotency_key="synthetic-no-contract", status="payment_pending",
            amount_cents=990, policy_version=1,
        ))
    payload = {
        "id": "synthetic-event-no-contract",
        "event": "myeduzz.invoice_paid",
        "data": {
            "id": "synthetic-invoice-no-contract",
            "createdAt": "2026-11-29T13:00:19.000Z",
            "paidAt": "2026-11-29T13:01:06.000Z",
            "items": [{"productId": "3161694"}],
            "contract": None,
            "utm": {"content": f"vc_{attempt_id.hex}"},
            "buyer": {"email": "private@example.test", "document": "00000000000"},
        },
    }
    body = json.dumps(payload, separators=(",", ":")).encode()
    response = client.post("/api/v1/integrations/eduzz/webhook", content=body, headers=signed_headers(body))
    assert response.status_code == 202
    assert response.json()["entitlement_applied"] is False
    with factory() as session:
        event = session.scalar(select(ProviderEvent))
        attempt = session.get(CommercialCheckoutAttempt, attempt_id)
        assert event is not None and attempt is not None
        assert event.normalized_data["invoice_id"] == "synthetic-invoice-no-contract"
        assert event.normalized_data["contract_id"] is None
        assert event.normalized_data["created_at"] == "2026-11-29T13:00:19.000Z"
        assert event.normalized_data["checkout_reference_status"] == "matched_api_verification_required"
        assert event.processing_status == "received"
        assert attempt.status == "review"
        assert attempt.provider_subscription_id is None
        assert session.scalars(select(CommercialSubscription)).all() == []
        assert session.scalars(select(CommercialPayment)).all() == []
        stored = json.dumps(event.normalized_data)
        assert "private@example.test" not in stored
        assert "00000000000" not in stored
    engine.dispose()


def test_contract_created_links_prior_invoice_by_opaque_checkout_reference(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", SECRET)
    client, factory, engine = make_client()
    account_id, attempt_id = uuid.uuid4(), uuid.uuid4()
    with factory() as session, session.begin():
        session.add(Account(id=account_id, email_normalized="buyer@example.test", status="active"))
        session.add(CommercialCheckoutAttempt(
            id=attempt_id, account_id=account_id, provider="eduzz",
            idempotency_key="synthetic-contract-late", status="payment_pending",
            amount_cents=990, policy_version=1,
        ))
    reference = f"vc_{attempt_id.hex}"
    payloads = [
        {"id": "synthetic-event-invoice-first", "event": "myeduzz.invoice_paid", "data": {
            "id": "synthetic-invoice-first", "items": [{"productId": "3161694"}],
            "contract": None, "utm": {"content": reference},
            "paidAt": "2026-11-29T13:01:06.000Z",
        }},
        {"id": "synthetic-event-contract-created", "event": "myeduzz.contract_created", "data": {
            "id": "synthetic-contract-created", "products": [{"id": "3161694"}],
            "contract": {"id": "synthetic-contract-created", "status": "upToDate"},
            "utm": {"content": reference},
        }},
    ]
    for payload in payloads:
        body = json.dumps(payload, separators=(",", ":")).encode()
        response = client.post("/api/v1/integrations/eduzz/webhook", content=body, headers=signed_headers(body))
        assert response.status_code == 202
    with factory() as session:
        invoice_event = session.scalar(select(ProviderEvent).where(
            ProviderEvent.provider_event_id == "synthetic-event-invoice-first"))
        contract_event = session.scalar(select(ProviderEvent).where(
            ProviderEvent.provider_event_id == "synthetic-event-contract-created"))
        attempt = session.get(CommercialCheckoutAttempt, attempt_id)
        assert invoice_event.normalized_data["contract_id"] == "synthetic-contract-created"
        assert invoice_event.normalized_data["contract_link_source"] == "checkout_reference"
        assert contract_event.normalized_data["contract_id"] == "synthetic-contract-created"
        assert attempt.provider_subscription_id == "synthetic-contract-created"
        assert attempt.status == "review"
        assert session.scalars(select(CommercialSubscription)).all() == []
        assert session.scalars(select(CommercialPayment)).all() == []
    engine.dispose()
