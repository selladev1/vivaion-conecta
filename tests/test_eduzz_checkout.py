"""Eduzz checkout creates only a correlated attempt; it never grants access."""
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Account, CommercialCheckoutAttempt, CommercialPayment,
    CommercialSubscription, CommercialSubscriptionPolicy, ProfessionalProfile,
)
from app.services.auth import create_session
from test_product_auth_api import WRITE_HEADERS, setup_api


@pytest.fixture
def eduzz_user(setup_api):
    engine, _mailer, client = setup_api
    account_id = uuid.uuid4()
    with Session(engine) as db, db.begin():
        account = Account(id=account_id, email_normalized="eduzz-buyer@example.test", status="active")
        db.add(account)
        db.add(ProfessionalProfile(
            id=uuid.uuid4(), account_id=account_id, profession_code="psi",
            professional_status="pending", suspended=False,
        ))
        db.add(CommercialSubscriptionPolicy(
            id=uuid.uuid4(), version=1, monthly_price_cents=990, grace_days=60,
            pause_during_student_benefit=True, active=True, changed_by="test",
        ))
        raw_session, csrf, _row = create_session(db, account_id)
    client.cookies.set("conecta_session", raw_session)
    client.cookies.set("conecta_csrf", csrf)
    return engine, client, csrf


def configure_eduzz(monkeypatch, *, homologated="1"):
    monkeypatch.setenv("CONECTA_SUBSCRIPTION_PROVIDER", "eduzz")
    monkeypatch.setenv("CONECTA_EDUZZ_CHECKOUT_URL", "https://chk.eduzz.com/6W4GK7Z30Z")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-hml-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", "synthetic-secret-that-is-longer-than-32")
    monkeypatch.setenv("CONECTA_EDUZZ_CHECKOUT_HOMOLOGATED", homologated)


def test_eduzz_checkout_stays_disabled_until_offer_is_homologated(monkeypatch, eduzz_user):
    _engine, client, _csrf = eduzz_user
    configure_eduzz(monkeypatch, homologated="0")
    response = client.get("/api/v1/account/subscription/checkout-config")
    assert response.status_code == 200
    assert response.json()["enabled"] is False
    assert response.json()["provider"] == "eduzz"
    assert response.json()["reason"] == "eduzz_offer_homologation_required"


def test_eduzz_checkout_readiness_accepts_dedicated_oauth_credentials(monkeypatch, eduzz_user):
    _engine, client, _csrf = eduzz_user
    configure_eduzz(monkeypatch)
    monkeypatch.delenv("CONECTA_EDUZZ_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-hml-client-secret")
    response = client.get("/api/v1/account/subscription/checkout-config")
    assert response.status_code == 200
    assert response.json()["enabled"] is True
    assert response.json()["reason"] is None


def test_eduzz_checkout_attempt_is_idempotent_and_does_not_grant_access(monkeypatch, eduzz_user):
    engine, client, csrf = eduzz_user
    configure_eduzz(monkeypatch)
    idempotency_key = str(uuid.uuid4())
    headers = {**WRITE_HEADERS, "X-CSRF-Token": csrf}
    payload = {"idempotency_key": idempotency_key}

    first = client.post("/api/v1/account/subscription/eduzz-checkout", json=payload, headers=headers)
    second = client.post("/api/v1/account/subscription/eduzz-checkout", json=payload, headers=headers)
    retry_after_lost_response = client.post(
        "/api/v1/account/subscription/eduzz-checkout",
        json={"idempotency_key": str(uuid.uuid4())}, headers=headers,
    )

    assert first.status_code == second.status_code == retry_after_lost_response.status_code == 201
    assert first.json()["attempt_id"] == second.json()["attempt_id"] == retry_after_lost_response.json()["attempt_id"]
    assert first.json()["checkout_url"] == second.json()["checkout_url"] == retry_after_lost_response.json()["checkout_url"]
    parsed = urlsplit(first.json()["checkout_url"])
    assert parsed.scheme == "https" and parsed.hostname == "chk.eduzz.com"
    attempt_ref = parse_qs(parsed.query)["utm_content"][0]
    assert attempt_ref == "vc_" + uuid.UUID(first.json()["attempt_id"]).hex

    attempt_id = first.json()["attempt_id"]
    resumed = client.post(
        f"/api/v1/account/subscription/eduzz-checkout/{attempt_id}/continue",
        json={}, headers={**WRITE_HEADERS, "X-CSRF-Token": csrf},
    )
    assert resumed.status_code == 200
    assert resumed.json()["checkout_url"] == first.json()["checkout_url"]
    attempt_status = client.get(f"/api/v1/account/subscription/checkout/{attempt_id}")
    assert attempt_status.status_code == 200
    assert attempt_status.json()["provider"] == "eduzz"
    assert client.post(
        f"/api/v1/account/subscription/eduzz-checkout/{attempt_id}/continue",
        json={}, headers={**WRITE_HEADERS, "X-CSRF-Token": "invalid-token"},
    ).status_code == 403

    with Session(engine) as db:
        attempt = db.get(CommercialCheckoutAttempt, uuid.UUID(attempt_id))
        assert attempt is not None and attempt.provider == "eduzz"
        assert attempt.status == "payment_pending" and attempt.amount_cents == 990
        assert db.scalars(select(CommercialSubscription)).all() == []
        assert db.scalars(select(CommercialPayment)).all() == []


def test_eduzz_checkout_does_not_allow_non_eduzz_hosts(monkeypatch, eduzz_user):
    engine, client, csrf = eduzz_user
    configure_eduzz(monkeypatch)
    monkeypatch.setenv("CONECTA_EDUZZ_CHECKOUT_URL", "https://example.test/checkout")
    response = client.post(
        "/api/v1/account/subscription/eduzz-checkout",
        json={"idempotency_key": str(uuid.uuid4())},
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf},
    )
    assert response.status_code == 503
    with Session(engine) as db:
        assert db.scalars(select(CommercialCheckoutAttempt)).all() == []


def test_checkout_config_and_legacy_routes_are_eduzz_only(monkeypatch, eduzz_user):
    engine, client, csrf = eduzz_user
    monkeypatch.setenv("CONECTA_SUBSCRIPTION_PROVIDER", "appmax")
    monkeypatch.setenv("APPMAX_SANDBOX_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("APPMAX_SANDBOX_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("APPMAX_SANDBOX_SITE_ID", "synthetic-site")
    monkeypatch.setenv("APPMAX_SANDBOX_APP_ID", "synthetic-app")

    config = client.get("/api/v1/account/subscription/checkout-config")
    assert config.status_code == 200
    assert config.json()["provider"] == "eduzz"
    assert config.json()["selected_provider"] == "eduzz"

    headers = {**WRITE_HEADERS, "X-CSRF-Token": csrf}
    start = client.post("/api/v1/account/subscription/checkout", json={}, headers=headers)
    pay = client.post(
        f"/api/v1/account/subscription/checkout/{uuid.uuid4()}/pay",
        json={}, headers=headers,
    )
    assert start.status_code == 410
    assert pay.status_code == 410
    with Session(engine) as db:
        assert db.scalars(select(CommercialCheckoutAttempt)).all() == []
