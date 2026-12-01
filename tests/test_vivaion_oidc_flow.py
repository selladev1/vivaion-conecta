from urllib.parse import urlparse
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.responses import RedirectResponse

from app.db.models import Account, Base, ExternalIdentity
from app.product_app import create_product_app
from app.services.auth import create_session

ORIGIN = "http://127.0.0.1:8000"


class FakeOidcClient:
    async def authorize_redirect(self, request, redirect_uri):
        request.session["state"] = "signed-test-state"
        return RedirectResponse(
            "https://identity.example.test/authorize?state=signed-test-state",
            status_code=302,
        )

    async def authorize_access_token(self, request):
        assert request.session.get("state") == "signed-test-state"
        return {"userinfo": {
            "iss": "https://identity.example.test",
            "sub": "opaque-vivaion-subject-test",
            "email": "verified@example.test",
            "email_verified": True,
            "vivaion_cpf_verified": True,
        }}


def setup_link_client(monkeypatch):
    monkeypatch.setenv("VIVAION_OIDC_ENABLED", "1")
    monkeypatch.setenv("VIVAION_IDENTITY_ISSUER", "https://identity.example.test")
    monkeypatch.setenv("VIVAION_OIDC_CLIENT_ID", "conecta-test")
    monkeypatch.setenv("VIVAION_OIDC_CLIENT_SECRET", "c" * 40)
    monkeypatch.setenv("VIVAION_OIDC_REDIRECT_URI", ORIGIN + "/auth/vivaion/callback")
    monkeypatch.setenv("VIVAION_OIDC_FLOW_SECRET", "f" * 40)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    app.state.vivaion_oidc_client = FakeOidcClient()
    with Session(engine) as db, db.begin():
        account = Account(id=uuid.uuid4(), email_normalized="legacy@example.test", status="active")
        db.add(account)
        db.flush()
        raw_session, raw_csrf, _row = create_session(db, account.id)
    return engine, app, raw_session, raw_csrf


def test_link_start_requires_authentication_and_valid_csrf(monkeypatch):
    engine, app, raw_session, raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            headers = {
                "Origin": ORIGIN, "X-Conecta-Request": "product",
                "Content-Type": "application/json",
            }
            response = client.post("/api/v1/auth/vivaion/link", json={}, headers=headers)
            assert response.status_code == 401

            client.cookies.set("conecta_session", raw_session)
            client.cookies.set("conecta_csrf", raw_csrf)
            response = client.post(
                "/api/v1/auth/vivaion/link", json={}, headers={**headers, "X-CSRF-Token": "wrong"},
            )
            assert response.status_code == 403

            response = client.post(
                "/api/v1/auth/vivaion/link", json={},
                headers={**headers, "X-CSRF-Token": raw_csrf},
            )
            assert response.status_code == 200
            authorization_url = response.json()["authorization_url"]
            parsed = urlparse(authorization_url)
            assert parsed.scheme == "https"
            assert parsed.hostname == "identity.example.test"
            assert client.cookies.get("vivaion_oidc_flow")
    finally:
        engine.dispose()


def test_oidc_callback_links_to_the_same_still_authenticated_account(monkeypatch):
    engine, app, raw_session, raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set("conecta_session", raw_session)
            client.cookies.set("conecta_csrf", raw_csrf)
            response = client.post(
                "/api/v1/auth/vivaion/link", json={},
                headers={
                    "Origin": ORIGIN, "X-Conecta-Request": "product",
                    "Content-Type": "application/json", "X-CSRF-Token": raw_csrf,
                },
            )
            assert response.status_code == 200
            callback = client.get("/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False)
            assert callback.status_code == 303
            assert callback.headers["location"] == "/?auth=linked"

        with Session(engine) as db:
            identity = db.query(ExternalIdentity).one()
            account = db.query(Account).one()
            assert identity.account_id == account.id
            assert identity.subject == "opaque-vivaion-subject-test"
    finally:
        engine.dispose()
