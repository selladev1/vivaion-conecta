from urllib.parse import parse_qs, urlparse
import re
import uuid

import pytest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.responses import RedirectResponse

from app.db.models import (
    Account, AccountCredential, AccountSession, Base, CommercialSubscription,
    ExternalIdentity, ProfessionalProfile, StudentBenefitLedgerEntry,
)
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
        assert request.query_params.get("state") == request.session.get("state")
        return {"userinfo": {
            "iss": "https://identity.example.test",
            "aud": ["conecta-test"],
            "sub": "opaque-vivaion-subject-test",
            "email": "verified@example.test",
            "email_verified": True,
            "vivaion_cpf_verified": True,
            "cpf_verification_method": "checksum",
            "vivaion_cpf_match": "a" * 64,
        }}


def setup_link_client(
    monkeypatch, *, seed_existing_account=True,
    cpf_match_enabled=True, auto_provision_enabled=True, cpf_match_index_ready=True,
    verified_cpf_provisioning_enabled=False,
):
    monkeypatch.setenv("VIVAION_OIDC_ENABLED", "1")
    monkeypatch.setenv("VIVAION_IDENTITY_ISSUER", "https://identity.example.test")
    monkeypatch.setenv("VIVAION_OIDC_CLIENT_ID", "conecta-test")
    monkeypatch.setenv("VIVAION_OIDC_CLIENT_SECRET", "c" * 40)
    monkeypatch.setenv("VIVAION_OIDC_REDIRECT_URI", ORIGIN + "/api/v1/auth/vivaion/callback")
    monkeypatch.setenv("VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI", ORIGIN + "/api/v1/auth/vivaion/logout-callback")
    monkeypatch.setenv("VIVAION_OIDC_FLOW_SECRET", "f" * 40)
    monkeypatch.setenv("VIVAION_OIDC_CPF_MATCH_ENABLED", "1" if cpf_match_enabled else "0")
    monkeypatch.setenv("VIVAION_IDENTITY_CPF_MATCH_INDEX_READY", "1" if cpf_match_index_ready else "0")
    monkeypatch.setenv(
        "VIVAION_OIDC_VERIFIED_CPF_PROVISIONING_ENABLED",
        "1" if verified_cpf_provisioning_enabled else "0",
    )
    monkeypatch.setenv("VIVAION_OIDC_AUTO_PROVISION_ENABLED", "1" if auto_provision_enabled else "0")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    app.state.vivaion_oidc_client = FakeOidcClient()
    raw_session = raw_csrf = None
    if seed_existing_account:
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
            response = client.post("/api/v1/auth/vivaion/link", json={"consent": True}, headers=headers)
            assert response.status_code == 401

            client.cookies.set("conecta_session", raw_session)
            client.cookies.set("conecta_csrf", raw_csrf)
            response = client.post(
                "/api/v1/auth/vivaion/link", json={"consent": True}, headers={**headers, "X-CSRF-Token": "wrong"},
            )
            assert response.status_code == 403

            response = client.post(
                "/api/v1/auth/vivaion/link", json={"consent": True},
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




def test_legacy_manual_student_cpf_link_is_retired_without_processing_the_submitted_value(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            response = client.post(
                "/api/v1/account/student-link",
                json={"cpf": "12345678909"},
                headers={"Origin": ORIGIN, "X-Conecta-Request": "product"},
            )
        assert response.status_code == 410
        assert "identidade Vivaion" in response.json()["detail"]
        assert "12345678909" not in response.text
    finally:
        engine.dispose()



def test_linked_identity_logout_uses_identity_end_session_and_validates_callback_state(monkeypatch):
    engine, app, raw_session, raw_csrf = setup_link_client(monkeypatch)
    with Session(engine) as db, db.begin():
        account = db.query(Account).one()
        db.add(ExternalIdentity(
            account_id=account.id, issuer="https://identity.example.test",
            subject="opaque-vivaion-subject-test", provider="vivaion_oidc",
        ))
    headers = {
        "Origin": ORIGIN, "X-Conecta-Request": "product",
        "Content-Type": "application/json", "X-CSRF-Token": raw_csrf,
    }
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set("conecta_session", raw_session, domain="127.0.0.1", path="/")
            client.cookies.set("conecta_csrf", raw_csrf, domain="127.0.0.1", path="/")
            response = client.post("/api/v1/auth/logout", json={}, headers=headers)
            assert response.status_code == 200
            logout_url = response.json()["logout_url"]
            parsed = urlparse(logout_url)
            query = parse_qs(parsed.query)
            assert parsed.scheme == "https" and parsed.netloc == "identity.example.test"
            assert parsed.path == "/logout"
            assert query["client_id"] == ["conecta-test"]
            assert query["post_logout_redirect_uri"] == [ORIGIN + "/api/v1/auth/vivaion/logout-callback"]
            state = query["state"][0]
            assert len(state) >= 32
            assert client.cookies.get("vivaion_oidc_flow")
            assert not client.cookies.get("conecta_session")

            rejected = client.get("/api/v1/auth/vivaion/logout-callback?state=wrong", follow_redirects=False)
            assert rejected.status_code == 400
            returned = client.get(
                "/api/v1/auth/vivaion/logout-callback?state=" + state,
                follow_redirects=False,
            )
            assert returned.status_code == 303
            assert returned.headers["location"] == "/"
            assert returned.headers["cache-control"] == "no-store"
            assert "conecta_session" not in returned.cookies
            assert "vivaion_oidc_flow" not in returned.cookies

        with Session(engine) as db:
            session_row = db.query(AccountSession).filter_by(
                token_hash=__import__("hashlib").sha256(raw_session.encode()).hexdigest(),
            ).one()
            assert session_row.revoked_at is not None
    finally:
        engine.dispose()

def test_signup_requires_explicit_consent_before_oidc_and_provisions_only_after_acceptance(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            consent_page = client.get("/api/v1/auth/vivaion/start")
            assert consent_page.status_code == 200
            assert "não cria perfil profissional" in consent_page.text
            assert "Sua senha não será copiada" in consent_page.text
            nonce = consent_page.headers["content-security-policy"].split("script-src 'nonce-", 1)[1].split("'", 1)[0]
            assert nonce
            assert f"style-src 'nonce-{nonce}'" in consent_page.headers["content-security-policy"]
            assert f'<style nonce="{nonce}">' in consent_page.text
            token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", consent_page.text).group(1)
            headers = {
                "Origin": ORIGIN, "X-Conecta-Request": "product",
                "Content-Type": "application/json",
            }
            rejected = client.post(
                "/api/v1/auth/vivaion/consent", json={"consent_token": "wrong"}, headers=headers,
            )
            assert rejected.status_code == 403
            accepted = client.post(
                "/api/v1/auth/vivaion/consent", json={"consent_token": token}, headers=headers,
            )
            assert accepted.status_code == 200
            callback = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state",
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/"
            assert client.cookies.get("conecta_session")

        with Session(engine) as db:
            identity = db.query(ExternalIdentity).filter_by(subject="opaque-vivaion-subject-test").one()
            assert db.get(Account, identity.account_id).email_normalized == "verified@example.test"
            assert db.query(Account).count() == 2
    finally:
        engine.dispose()


def test_first_signup_callback_creates_one_empty_account_and_repeat_does_not_duplicate(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch, seed_existing_account=False)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            page = client.get("/api/v1/auth/vivaion/start")
            assert page.status_code == 200
            assert "será criada uma conta básica e vazia" in page.text
            consent_token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            headers = {"Origin": ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"}
            accepted = client.post(
                "/api/v1/auth/vivaion/consent", json={"consent_token": consent_token}, headers=headers,
            )
            assert accepted.status_code == 200
            callback = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False,
            )
            assert callback.status_code == 303 and callback.headers["location"] == "/"
            assert client.cookies.get("conecta_session")

            with Session(engine) as db:
                account = db.query(Account).one()
                identity = db.query(ExternalIdentity).one()
                assert identity.account_id == account.id
                assert identity.issuer == "https://identity.example.test"
                assert identity.subject == "opaque-vivaion-subject-test"
                assert account.email_normalized == "verified@example.test"
                assert account.status == "active"
                assert account.cpf_fingerprint is None
                assert account.cpf_match_fingerprint == "a" * 64
                assert db.query(AccountCredential).count() == 0
                assert db.query(ProfessionalProfile).count() == 0
                assert db.query(CommercialSubscription).count() == 0
                assert db.query(StudentBenefitLedgerEntry).count() == 0

            # Repeating the canonical identity callback through the authenticated
            # link route must retain the same account and unique issuer+subject row.
            csrf = client.cookies.get("conecta_csrf")
            assert csrf
            linked = client.post(
                "/api/v1/auth/vivaion/link", json={"consent": True},
                headers={**headers, "X-CSRF-Token": csrf},
            )
            assert linked.status_code == 200
            repeated = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False,
            )
            assert repeated.status_code == 303
            assert repeated.headers["location"] == "/conta/painel?auth=linked"

        with Session(engine) as db:
            assert db.query(Account).count() == 1
            assert db.query(ExternalIdentity).count() == 1
            assert db.query(AccountCredential).count() == 0
            assert db.query(ProfessionalProfile).count() == 0
            assert db.query(CommercialSubscription).count() == 0
            assert db.query(StudentBenefitLedgerEntry).count() == 0
    finally:
        engine.dispose()


def test_new_account_callback_without_verified_cpf_is_blocked_without_writes(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(
        monkeypatch, seed_existing_account=False,
        cpf_match_enabled=False, auto_provision_enabled=False, cpf_match_index_ready=False,
    )
    original = app.state.vivaion_oidc_client.authorize_access_token

    async def no_cpf_claims(request):
        token = await original(request)
        token["userinfo"].update(vivaion_cpf_verified=False)
        token["userinfo"].pop("vivaion_cpf_match", None)
        return token

    app.state.vivaion_oidc_client.authorize_access_token = no_cpf_claims
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            page = client.get("/api/v1/auth/vivaion/start")
            consent_token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            headers = {"Origin": ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"}
            accepted = client.post(
                "/api/v1/auth/vivaion/consent", json={"consent_token": consent_token}, headers=headers,
            )
            assert accepted.status_code == 200
            callback = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/conta?auth=account_link_required"
            assert "conecta_session" not in callback.cookies
        with Session(engine) as db:
            assert db.query(Account).count() == 0
            assert db.query(ExternalIdentity).count() == 0
    finally:
        engine.dispose()


def test_signup_status_and_callback_provision_checksum_identity_without_matcher(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(
        monkeypatch, seed_existing_account=False,
        cpf_match_enabled=False, auto_provision_enabled=True,
        cpf_match_index_ready=False, verified_cpf_provisioning_enabled=True,
    )
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            status = client.get("/api/v1/auth/vivaion/status")
            assert status.status_code == 200
            assert status.json() == {"enabled": True, "signup_available": True}
            page = client.get("/api/v1/auth/vivaion/start")
            consent_token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            headers = {"Origin": ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"}
            accepted = client.post(
                "/api/v1/auth/vivaion/consent", json={"consent_token": consent_token}, headers=headers,
            )
            assert accepted.status_code == 200
            callback = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/"
            assert callback.cookies.get("conecta_session")
        with Session(engine) as db:
            assert db.query(Account).count() == 1
            account = db.query(Account).one()
            assert account.status == "active"
            assert account.cpf_match_fingerprint is None
            assert db.query(ExternalIdentity).count() == 1
            assert db.query(AccountCredential).count() == 0
            assert db.query(ProfessionalProfile).count() == 0
            assert db.query(CommercialSubscription).count() == 0
    finally:
        engine.dispose()


def test_signup_callback_with_changed_email_and_uncovered_legacy_account_requires_safe_link(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    with Session(engine) as db, db.begin():
        legacy = db.query(Account).one()
        legacy.cpf_fingerprint = "b" * 64
    original = app.state.vivaion_oidc_client.authorize_access_token

    async def changed_email_claims(request):
        token = await original(request)
        token["userinfo"]["email"] = "changed-at-identity@example.test"
        return token

    app.state.vivaion_oidc_client.authorize_access_token = changed_email_claims
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            page = client.get("/api/v1/auth/vivaion/start")
            consent_token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            headers = {"Origin": ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"}
            accepted = client.post(
                "/api/v1/auth/vivaion/consent", json={"consent_token": consent_token}, headers=headers,
            )
            assert accepted.status_code == 200
            response = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False,
            )
            assert response.status_code == 303
            assert response.headers["location"] == "/conta?auth=account_link_required"
            assert "conecta_session" not in response.cookies

        with Session(engine) as db:
            account = db.query(Account).one()
            assert account.email_normalized == "legacy@example.test"
            assert account.cpf_fingerprint == "b" * 64
            assert account.cpf_match_fingerprint is None
            assert db.query(ExternalIdentity).count() == 0
    finally:
        engine.dispose()


def test_legacy_password_registration_is_refused_when_vivaion_oidc_is_enabled(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            before = client.get("/api/v1/auth/vivaion/status").json()
            assert before == {"enabled": True, "signup_available": True}
            response = client.post(
                "/api/v1/auth/register",
                json={"email": "new-account@example.test", "password": "test-only-password-32-chars-long"},
                headers={"Origin": ORIGIN, "X-Conecta-Request": "product"},
            )
            assert response.status_code == 409
            assert "identidade Vivaion" in response.json()["detail"]
        with Session(engine) as db:
            assert db.query(Account).count() == 1
    finally:
        engine.dispose()


def test_signup_cancel_invalidates_pending_consent_without_oidc_or_provisioning(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            consent_page = client.get("/api/v1/auth/vivaion/start")
            assert consent_page.status_code == 200
            assert 'href="/api/v1/auth/vivaion/cancel">Cancelar</a>' in consent_page.text
            token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", consent_page.text).group(1)

            canceled = client.get("/api/v1/auth/vivaion/cancel", follow_redirects=False)
            assert canceled.status_code == 303
            assert canceled.headers["location"] == "/conta"

            stale_consent = client.post(
                "/api/v1/auth/vivaion/consent",
                json={"consent_token": token},
                headers={
                    "Origin": ORIGIN, "X-Conecta-Request": "product",
                    "Content-Type": "application/json",
                },
            )
            assert stale_consent.status_code == 403
            assert not client.cookies.get("vivaion_oidc_flow")

        with Session(engine) as db:
            assert db.query(Account).count() == 1
            assert db.query(ExternalIdentity).count() == 0
    finally:
        engine.dispose()


def test_oidc_callback_fails_closed_when_token_exchange_fails(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)

    async def reject_token_exchange(_request):
        raise ValueError("synthetic token exchange failure")

    app.state.vivaion_oidc_client.authorize_access_token = reject_token_exchange
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            response = client.get("/api/v1/auth/vivaion/callback?code=synthetic&state=invalid", follow_redirects=False)
            assert response.status_code == 303
            assert response.headers["location"] == "/conta?auth=unavailable"
            assert "conecta_session" not in response.cookies
            assert "conecta_csrf" not in response.cookies
        with Session(engine) as db:
            assert db.query(Account).count() == 1
            assert db.query(ExternalIdentity).count() == 0
    finally:
        engine.dispose()


def test_oidc_callback_links_to_the_same_still_authenticated_account(monkeypatch):
    engine, app, raw_session, raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set("conecta_session", raw_session)
            client.cookies.set("conecta_csrf", raw_csrf)
            identity_status = client.get("/api/v1/auth/vivaion/status")
            assert identity_status.status_code == 200
            assert identity_status.json() == {"enabled": True, "signup_available": True}
            before_link = client.get("/api/v1/auth/me")
            assert before_link.status_code == 200
            assert before_link.json()["vivaion_identity"] == {"enabled": True, "linked": False}
            handoff = client.get("/api/v1/auth/vivaion/start")
            assert handoff.status_code == 200
            assert "Conecte sua conta existente" in handoff.text
            assert "Autorizo associar minha identidade Vivaion a esta conta Conecta." in handoff.text
            assert "será criada uma conta básica e vazia" not in handoff.text
            assert client.get("/api/v1/auth/me").status_code == 200
            response = client.post(
                "/api/v1/auth/vivaion/link", json={"consent": True},
                headers={
                    "Origin": ORIGIN, "X-Conecta-Request": "product",
                    "Content-Type": "application/json", "X-CSRF-Token": raw_csrf,
                },
            )
            assert response.status_code == 200
            callback = client.get("/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False)
            assert callback.status_code == 303
            assert callback.headers["location"] == "/conta/painel?auth=linked"
            after_link = client.get("/api/v1/auth/me")
            assert after_link.status_code == 200
            assert after_link.json()["vivaion_identity"] == {"enabled": True, "linked": True}

        with Session(engine) as db:
            identity = db.query(ExternalIdentity).one()
            account = db.query(Account).one()
            assert identity.account_id == account.id
            assert identity.subject == "opaque-vivaion-subject-test"
    finally:
        engine.dispose()


def test_authenticated_existing_account_link_callback_persists_identity_without_replacing_session(monkeypatch):
    engine, app, raw_session, raw_csrf = setup_link_client(monkeypatch)
    try:
        with Session(engine) as db, db.begin():
            legacy_account = db.query(Account).one()
            legacy_account.cpf_fingerprint = "b" * 64
            legacy_account.cpf_match_fingerprint = None
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set("conecta_session", raw_session)
            client.cookies.set("conecta_csrf", raw_csrf)
            headers = {
                "Origin": ORIGIN, "X-Conecta-Request": "product",
                "Content-Type": "application/json", "X-CSRF-Token": raw_csrf,
            }
            started = client.post("/api/v1/auth/vivaion/link", json={"consent": True}, headers=headers)
            assert started.status_code == 200
            assert client.cookies.get("vivaion_oidc_flow")
            callback = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state",
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/conta/painel?auth=linked"
            assert client.cookies.get("conecta_session") == raw_session

        with Session(engine) as db:
            identity = db.query(ExternalIdentity).filter_by(subject="opaque-vivaion-subject-test").one()
            account = db.get(Account, identity.account_id)
            assert account.email_normalized == "legacy@example.test"
            assert account.cpf_fingerprint == "b" * 64
            # The signed, verified Identity claim backfills the legacy account
            # only after the account owner authenticated and consented to linking.
            assert account.cpf_match_fingerprint == "a" * 64
            assert db.query(Account).count() == 1
    finally:
        engine.dispose()


def test_signup_callback_redirect_uses_configured_web_base_path(monkeypatch):
    monkeypatch.setenv("APP_WEB_BASE_PATH", "/conecta")
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            page = client.get("/api/v1/auth/vivaion/start")
            consent_token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            accepted = client.post(
                "/api/v1/auth/vivaion/consent", json={"consent_token": consent_token},
                headers={"Origin": ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"},
            )
            assert accepted.status_code == 200
            callback = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state",
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/conecta/"

            cancelled = client.get("/api/v1/auth/vivaion/cancel", follow_redirects=False)
            assert cancelled.status_code == 303
            assert cancelled.headers["location"] == "/conecta/conta"
    finally:
        engine.dispose()


def test_existing_account_link_callback_redirect_uses_configured_web_base_path(monkeypatch):
    monkeypatch.setenv("APP_WEB_BASE_PATH", "/conecta")
    engine, app, raw_session, raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set("conecta_session", raw_session)
            client.cookies.set("conecta_csrf", raw_csrf)
            started = client.post(
                "/api/v1/auth/vivaion/link", json={"consent": True},
                headers={
                    "Origin": ORIGIN, "X-Conecta-Request": "product",
                    "Content-Type": "application/json", "X-CSRF-Token": raw_csrf,
                },
            )
            assert started.status_code == 200
            callback = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state",
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/conecta/conta/painel?auth=linked"
    finally:
        engine.dispose()


def test_web_base_path_rejects_unsafe_values(monkeypatch):
    monkeypatch.setenv("APP_WEB_BASE_PATH", "https://evil.example")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    try:
        with pytest.raises(RuntimeError, match="APP_WEB_BASE_PATH"):
            create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    finally:
        engine.dispose()


def test_link_callback_never_reassigns_identity_owned_by_another_account(monkeypatch):
    engine, app, raw_session, raw_csrf = setup_link_client(monkeypatch)
    owner_id = uuid.uuid4()
    try:
        with Session(engine) as db, db.begin():
            db.add(Account(id=owner_id, email_normalized="identity-owner@example.test", status="active"))
            db.add(ExternalIdentity(
                id=uuid.uuid4(), account_id=owner_id,
                issuer="https://identity.example.test",
                subject="opaque-vivaion-subject-test", provider="vivaion_oidc",
            ))
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set("conecta_session", raw_session)
            client.cookies.set("conecta_csrf", raw_csrf)
            headers = {
                "Origin": ORIGIN, "X-Conecta-Request": "product",
                "Content-Type": "application/json", "X-CSRF-Token": raw_csrf,
            }
            started = client.post("/api/v1/auth/vivaion/link", json={"consent": True}, headers=headers)
            assert started.status_code == 200
            callback = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state",
                follow_redirects=False,
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/conta?auth=unavailable"

        with Session(engine) as db:
            identity = db.query(ExternalIdentity).filter_by(subject="opaque-vivaion-subject-test").one()
            assert identity.account_id == owner_id
            assert db.query(Account).count() == 2
    finally:
        engine.dispose()



def test_oidc_callback_state_mismatch_does_not_provision_or_link(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            page = client.get("/api/v1/auth/vivaion/start")
            consent_token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            headers = {"Origin": ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"}
            accepted = client.post("/api/v1/auth/vivaion/consent", json={"consent_token": consent_token}, headers=headers)
            assert accepted.status_code == 200
            response = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=attacker-state", follow_redirects=False,
            )
            assert response.status_code == 303
            assert response.headers["location"] == "/conta?auth=unavailable"
            assert "conecta_session" not in response.cookies
        with Session(engine) as db:
            assert db.query(Account).count() == 1
            assert db.query(ExternalIdentity).count() == 0
    finally:
        engine.dispose()


def test_oidc_callback_replay_cannot_create_a_second_account_or_identity(monkeypatch):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            page = client.get("/api/v1/auth/vivaion/start")
            consent_token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            headers = {"Origin": ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"}
            accepted = client.post("/api/v1/auth/vivaion/consent", json={"consent_token": consent_token}, headers=headers)
            assert accepted.status_code == 200
            first = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False,
            )
            assert first.status_code == 303
            assert first.headers["location"] == "/"
            assert client.cookies.get("conecta_session")
            replay = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False,
            )
            assert replay.status_code == 303
            assert replay.headers["location"] == "/conta?auth=unavailable"
        with Session(engine) as db:
            assert db.query(Account).count() == 2
            assert db.query(ExternalIdentity).filter_by(subject="opaque-vivaion-subject-test").count() == 1
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("claim", "value"),
    [("email_verified", False), ("vivaion_cpf_verified", False)],
)
def test_oidc_unverified_identity_claims_never_provision(monkeypatch, claim, value):
    engine, app, _raw_session, _raw_csrf = setup_link_client(monkeypatch)
    original = app.state.vivaion_oidc_client.authorize_access_token

    async def unverified_claims(request):
        token = await original(request)
        token["userinfo"][claim] = value
        return token

    app.state.vivaion_oidc_client.authorize_access_token = unverified_claims
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            page = client.get("/api/v1/auth/vivaion/start")
            consent_token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            headers = {"Origin": ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"}
            accepted = client.post("/api/v1/auth/vivaion/consent", json={"consent_token": consent_token}, headers=headers)
            assert accepted.status_code == 200
            response = client.get(
                "/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state", follow_redirects=False,
            )
            assert response.status_code == 303
            assert response.headers["location"] == "/conta?auth=unavailable"
            assert "conecta_session" not in response.cookies
        with Session(engine) as db:
            assert db.query(Account).count() == 1
            assert db.query(ExternalIdentity).count() == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize('code', ['IDENTITY_AUTO_PROVISION_DISABLED', 'IDENTITY_CPF_MATCH_DISABLED'])
def test_disabled_identity_resolution_requests_account_link(monkeypatch, code):
    from app.services.vivaion_identity import IdentityResolutionError

    engine, app, _, _ = setup_link_client(monkeypatch, seed_existing_account=False)
    def reject_resolution(*args, **kwargs):
        raise IdentityResolutionError(code)
    monkeypatch.setattr('app.product_app.resolve_vivaion_identity', reject_resolution)
    try:
        with TestClient(app, base_url=ORIGIN) as client:
            page = client.get('/api/v1/auth/vivaion/start')
            token = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text).group(1)
            client.post('/api/v1/auth/vivaion/consent', json={'consent_token': token}, headers={
                'Origin': ORIGIN, 'X-Conecta-Request': 'product', 'Content-Type': 'application/json',
            })
            response = client.get('/api/v1/auth/vivaion/callback?code=synthetic&state=signed-test-state', follow_redirects=False)
            assert response.headers['location'] == '/conta?auth=account_link_required'
            assert 'conecta_session' not in response.cookies
        with Session(engine) as db:
            assert db.query(Account).count() == 0
            assert db.query(ExternalIdentity).count() == 0
    finally:
        engine.dispose()
