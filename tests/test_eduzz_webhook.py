"""Signed Eduzz receiver stores only a minimal, idempotent inbox event."""
import hashlib
import hmac
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, ProviderEvent
from app.services.eduzz_webhook import EduzzRawBodyCapture, router


SECRET = "test-eduzz-webhook-secret-at-least-32-chars"


def make_client():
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
