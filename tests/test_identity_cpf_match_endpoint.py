import hashlib
import hmac
import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import Account, Base, ExternalIdentity
from app.product_app import create_product_app

ISSUER = "https://identity.example.test"
ORIGIN = "http://127.0.0.1:8000"
SECRET = "a" * 64


@pytest.fixture
def matcher_client(monkeypatch):
    monkeypatch.setenv("VIVAION_IDENTITY_ISSUER", ISSUER)
    monkeypatch.setenv("VIVAION_IDENTITY_CPF_MATCH_SECRET", SECRET)
    monkeypatch.setenv("VIVAION_IDENTITY_CPF_MATCH_INDEX_READY", "1")
    monkeypatch.delenv("VIVAION_CPF_MATCH_HMAC_KEY", raising=False)
    monkeypatch.delenv("VIVAION_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("VIVAION_OIDC_CLIENT_SECRET", raising=False)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, engine
    engine.dispose()


def signed_request(payload, *, secret=SECRET, timestamp=None):
    body = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = timestamp or str(int(time.time() * 1000))
    signature = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return body, {"Content-Type": "application/json", "X-Vivaion-Identity-Timestamp": timestamp, "X-Vivaion-Identity-Signature": signature}


def payload(fingerprint="a" * 64):
    return {
        "cpf_fingerprint": fingerprint,
        "issuer": ISSUER,
        "phase": "check",
        "request_id": str(uuid.uuid4()),
        "subject": "opaque-synthetic-subject",
    }


def test_signed_match_returns_requires_auth_without_creating_link(matcher_client):
    client, engine = matcher_client
    with Session(engine) as db, db.begin():
        account_id = uuid.uuid4()
        db.add(Account(id=account_id, email_normalized="synthetic@example.test", status="active",
                       cpf_match_fingerprint="a" * 64))
    body, headers = signed_request(payload())

    response = client.post("/api/v1/internal/identity/cpf-match", content=body, headers=headers)

    assert response.status_code == 200
    assert response.json() == {"result": "requires_auth"}
    assert response.headers["cache-control"] == "no-store"
    with Session(engine) as db:
        assert db.scalar(select(ExternalIdentity)) is None
        assert db.scalar(select(Account)).id == account_id


def test_matcher_is_fail_closed_until_legacy_index_coverage_is_ready(matcher_client):
    client, engine = matcher_client
    with Session(engine) as db, db.begin():
        db.add(Account(id=uuid.uuid4(), email_normalized="legacy@example.test", status="active",
                       cpf_fingerprint="b" * 64, cpf_match_fingerprint=None))
    body, headers = signed_request(payload())

    response = client.post("/api/v1/internal/identity/cpf-match", content=body, headers=headers)

    assert response.status_code == 503
    assert "não cobre" in response.json()["detail"]


def test_matcher_rejects_invalid_signature_and_stale_timestamp(matcher_client):
    client, _engine = matcher_client
    body, headers = signed_request(payload(), secret="b" * 64)
    response = client.post("/api/v1/internal/identity/cpf-match", content=body, headers=headers)
    assert response.status_code == 401

    stale = str(int((time.time() - 120) * 1000))
    body, headers = signed_request(payload(), timestamp=stale)
    response = client.post("/api/v1/internal/identity/cpf-match", content=body, headers=headers)
    assert response.status_code == 401



def test_matcher_signing_secret_must_be_distinct_from_data_keys(matcher_client, monkeypatch):
    client, _engine = matcher_client
    monkeypatch.setenv("VIVAION_CPF_MATCH_HMAC_KEY", SECRET)
    body, headers = signed_request(payload())

    response = client.post("/api/v1/internal/identity/cpf-match", content=body, headers=headers)

    assert response.status_code == 503

def test_matcher_gate_defaults_closed(monkeypatch):
    monkeypatch.setenv("VIVAION_IDENTITY_ISSUER", ISSUER)
    monkeypatch.setenv("VIVAION_IDENTITY_CPF_MATCH_SECRET", SECRET)
    monkeypatch.setenv("VIVAION_IDENTITY_CPF_MATCH_INDEX_READY", "0")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            response = client.post("/api/v1/internal/identity/cpf-match", content=b"{}", headers={"Content-Type": "application/json"})
        assert response.status_code == 503
    finally:
        engine.dispose()
