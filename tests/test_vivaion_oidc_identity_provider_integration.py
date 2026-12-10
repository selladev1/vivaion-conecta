"""Contract integration between the exact Identity and Product candidates.

Requires IDENTITY_PROVIDER_SOURCE to point at the extracted, hash-pinned Identity
candidate. All accounts, keys, sessions, consent, and databases are synthetic.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from urllib.parse import urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from werkzeug.security import generate_password_hash
from werkzeug.test import Client as WsgiClient
from werkzeug.wrappers import Response as WsgiResponse

IDENTITY_ISSUER = "https://conecta-hml.vivaion.com.br/identity"
PRODUCT_ORIGIN = "https://conecta-hml.vivaion.com.br"
PRODUCT_CLIENT = "conecta-hml-synthetic-test"
PRODUCT_SECRET = "disposable-only-oidc-secret-2026"
PRODUCT_REDIRECT = PRODUCT_ORIGIN + "/api/v1/auth/vivaion/callback"
PRODUCT_LOGOUT_REDIRECT = PRODUCT_ORIGIN + "/api/v1/auth/vivaion/logout-callback"
SYNTHETIC_SUBJECT = "11111111-1111-4111-8111-111111111111"
SYNTHETIC_EMAIL = "pilot@example.test"
SYNTHETIC_PASSWORD = "disposable-only-password-2026"
SYNTHETIC_PROVENANCE = "HML-SYNTHETIC-PRODUCT-E2E-01"
IDENTITY_COMMIT = "b2ba58b3d23cba463dc468efb8bdc3f32e3f86d9"
IDENTITY_ARCHIVE_SHA256 = "2d9038841817b173968fb6818c8b29f21e7616403e3b14c6b0b3e9dcc8ce4b21"
STUDENT_COMMIT = "d5a65d55cc5449a30833091bc2e836d35b3e0dc1"
STUDENT_ARCHIVE_SHA256 = "c90654cfbea9935d601ad932d03764dd62cd19c19421b40a41b57912f1aeeccd"
STUDENT_LINK_MODULE_SHA256 = "897902d0b902bbce222e4037c857de73d47e22c6724c9e0a794f59899c6bb89d"
STUDENT_TENANT_ID = "22222222-2222-4222-8222-222222222222"
STUDENT_USER_ID = "33333333-3333-4333-8333-333333333333"


def _verify_identity_candidate(source: str, archive: str) -> None:
    from pathlib import Path

    source_path = Path(source).resolve()
    archive_path = Path(archive).resolve()
    manifest_path = archive_path.parent / "MANIFEST.json"
    assert hashlib.sha256(archive_path.read_bytes()).hexdigest() == IDENTITY_ARCHIVE_SHA256
    manifest = json.loads(manifest_path.read_text())
    assert manifest["source_commit"] == IDENTITY_COMMIT
    assert manifest["archive_sha256"] == IDENTITY_ARCHIVE_SHA256
    assert manifest["tracked_file_count"] == len(manifest["files"])
    for entry in manifest["files"]:
        prefix, relative = entry["path"].split("/", 1)
        assert prefix == "vivaion-identity"
        candidate_file = source_path / relative
        assert hashlib.sha256(candidate_file.read_bytes()).hexdigest() == entry["sha256"]


def _exercise_student_identity_contract(*, product_account_id: str, issuer: str, subject: str) -> dict[str, object]:
    from pathlib import Path

    archive_path = Path(os.environ["STUDENT_API_ARCHIVE"]).resolve()
    module_path = Path(os.environ["STUDENT_IDENTITY_LINK_MODULE"]).resolve()
    dependency_root = Path(os.environ["STUDENT_BACKEND_NODE_MODULES"]).resolve()
    artifact_root = archive_path.parent / archive_path.name.removesuffix(".tar.gz")
    release = json.loads((artifact_root / "RELEASE.json").read_text())
    sums = (artifact_root / "SHA256SUMS").read_text().splitlines()
    module_sum = next(
        line.split()[0] for line in sums
        if line.split(maxsplit=1)[1].strip() == "./dist/services/vivaion-student-identity-link.js"
    )
    assert hashlib.sha256(archive_path.read_bytes()).hexdigest() == STUDENT_ARCHIVE_SHA256
    assert release["source_commit"] == STUDENT_COMMIT
    assert module_sum == STUDENT_LINK_MODULE_SHA256
    assert hashlib.sha256(module_path.read_bytes()).hexdigest() == STUDENT_LINK_MODULE_SHA256
    assert dependency_root.is_dir()

    runner = Path(__file__).parent / "fixtures" / "student_identity_contract_bridge.cjs"
    runner_input = json.dumps({
        "tenantId": STUDENT_TENANT_ID,
        "studentUserId": STUDENT_USER_ID,
        "productAccountId": product_account_id,
        "issuer": issuer,
        "subject": subject,
    })
    version_guard = "0" * 40
    child_env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "NODE_PATH": str(dependency_root),
        "UNYOM_MANAGED_RELEASE_SHA": version_guard,
        "APP_VERSION": version_guard,
        "RELEASE_VERSION": version_guard,
        "UNYOM_LOCAL_VALIDATION": "1",
        "NODE_ENV": "test",
        # Deliberately unusable; the injected in-memory DB fake is the only DB.
        "DATABASE_URL": "postgresql://127.0.0.1:1/never_connect",
    }
    result = subprocess.run(
        ["node", str(runner), str(module_path)],
        input=runner_input, text=True, capture_output=True, check=False,
        env=child_env, timeout=10,
    )
    assert result.returncode == 0, "Student contract adapter failed: " + result.stderr[-1000:]
    outcome = json.loads(result.stdout)
    assert outcome == {
        "firstPersisted": True,
        "sameLinkReplay": True,
        "differentSubjectForSameStudentRejected": True,
        "sameSubjectForDifferentStudentRejected": True,
        "linkRows": 1,
        "productAccountPresent": True,
    }
    return outcome


def _import_identity_candidate(source: str):
    """Load Identity's `app` package without replacing Product's `app` modules."""
    from importlib import import_module
    from pathlib import Path

    source_path = str(Path(source).resolve())
    assert (Path(source_path) / "app" / "provider.py").is_file()
    product_modules = {k: v for k, v in sys.modules.items() if k == "app" or k.startswith("app.")}
    for key in product_modules:
        sys.modules.pop(key, None)
    sys.path.insert(0, source_path)
    try:
        provider = import_module("app.provider")
        path_mount = import_module("app.path_mount")
    finally:
        for key in [k for k in sys.modules if k == "app" or k.startswith("app.")]:
            sys.modules.pop(key, None)
        sys.modules.update(product_modules)
        if sys.path[0] == source_path:
            sys.path.pop(0)
    return provider, path_mount


def _csrf(body: bytes) -> str:
    match = re.search(rb'name="csrf" value="([^\"]+)"', body)
    assert match
    return match.group(1).decode()


def _identity_fixture(source: str):
    from werkzeug.test import Client as WsgiClient
    from werkzeug.wrappers import Response as WsgiResponse

    provider, path_mount = _import_identity_candidate(source)
    client_registration = {
        "name": "Conecta local integration fixture",
        "secret_sha256": hashlib.sha256(PRODUCT_SECRET.encode()).hexdigest(),
        "redirect_uris": [PRODUCT_REDIRECT],
        "post_logout_redirect_uris": [PRODUCT_LOGOUT_REDIRECT],
        "backchannel_logout_uri": PRODUCT_ORIGIN + "/api/v1/auth/vivaion/backchannel-logout",
        "post_auth_redirect_origins": [],
        "cpf_match_enabled": False,
    }
    config = {
        "TESTING": True,
        "SECRET_KEY": "disposable-identity-session-signing-key",
        "IDENTITY_ISSUER": IDENTITY_ISSUER,
        "IDENTITY_RUNTIME_ENV": "hml",
        "IDENTITY_HML_SYNTHETIC_MODE": True,
        "IDENTITY_HML_SYNTHETIC_CLIENT_ID": PRODUCT_CLIENT,
        "IDENTITY_HML_SYNTHETIC_EMAIL": SYNTHETIC_EMAIL,
        "IDENTITY_HML_SYNTHETIC_SUBJECTS": (SYNTHETIC_SUBJECT,),
        "IDENTITY_HML_SYNTHETIC_PROVENANCE": SYNTHETIC_PROVENANCE,
        "IDENTITY_HML_SYNTHETIC_ORIGINS": (PRODUCT_ORIGIN,),
        "IDENTITY_HML_SYNTHETIC_CLIENT_REDIRECTS": {PRODUCT_CLIENT: [PRODUCT_REDIRECT]},
        "OAUTH_CLIENTS": {PRODUCT_CLIENT: client_registration},
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SESSION_COOKIE_SECURE": True,
        "MFA_REQUIRED": True,
        "MFA_ENCRYPTION_KEYS": {"fixture-v1": Fernet.generate_key().decode("ascii")},
        "MFA_ACTIVE_ENCRYPTION_KEY_ID": "fixture-v1",
        "CPF_HMAC_KEY": "disposable-only-cpf-hmac-key",
        "RATE_LIMIT_HMAC_KEY": "disposable-only-rate-limit-key",
        "SECURITY_AUDIT_HMAC_KEY": "disposable-only-audit-key",
        "CPF_MATCHERS_REQUIRED": False,
        "EMAIL_VERIFICATION_SENDER": lambda *_: None,
        "ACCOUNT_RECOVERY_SENDER": lambda *_: None,
    }
    identity_app = provider.create_app(config)
    with identity_app.app_context():
        provider.db.create_all()
        account = provider.Account(
            subject=SYNTHETIC_SUBJECT,
            email=SYNTHETIC_EMAIL,
            email_verified=True,
            password_hash=generate_password_hash(SYNTHETIC_PASSWORD),
            cpf_verified=False,
            cpf_fingerprint=None,
            is_cpf_reviewer=False,
            status="active",
            mfa_enabled=False,
        )
        provider.db.session.add(account)
        provider.db.session.flush()
        provider.db.session.add(provider.HmlSyntheticTestAccount(
            account_id=account.id,
            subject=SYNTHETIC_SUBJECT,
            client_id=PRODUCT_CLIENT,
            issuer=IDENTITY_ISSUER,
            provenance_reference=SYNTHETIC_PROVENANCE,
        ))
        provider.db.session.commit()
    mounted = path_mount.mount_identity(identity_app, "/identity")
    browser = WsgiClient(mounted, WsgiResponse)
    server = WsgiClient(mounted, WsgiResponse)
    return provider, identity_app, browser, server


def _identity_authorize_and_consent(browser, authorization_url: str, identity_provider) -> str:
    """Drive only the synthetic Identity UI using its real WSGI test client."""
    parsed = urlsplit(authorization_url)
    assert parsed.scheme == "https" and parsed.netloc == "conecta-hml.vivaion.com.br"
    base_url = PRODUCT_ORIGIN
    response = browser.get(parsed.path + "?" + parsed.query, base_url=base_url, follow_redirects=False)
    assert response.status_code == 302
    next_path = urlsplit(response.headers["Location"]).path
    if next_path.endswith("/login"):
        login_page = browser.get(next_path, base_url=base_url)
        assert login_page.status_code == 200
        logged_in = browser.post(next_path, base_url=base_url, data={
            "csrf": _csrf(login_page.data), "email": SYNTHETIC_EMAIL,
            "password": SYNTHETIC_PASSWORD,
        }, follow_redirects=False)
        assert logged_in.status_code == 302
        mfa_path = urlsplit(logged_in.headers["Location"]).path
        assert mfa_path.endswith("/account/security/mfa")
        mfa_page = browser.get(mfa_path, base_url=base_url)
        started = browser.post(mfa_path, base_url=base_url, data={
            "csrf": _csrf(mfa_page.data), "action": "begin", "password": SYNTHETIC_PASSWORD,
        })
        assert started.status_code == 200
        secret_match = re.search(rb"<code>([A-Z2-7]{16,})</code>", started.data)
        assert secret_match
        secret = secret_match.group(1).decode("ascii")
        confirmed = browser.post(mfa_path, base_url=base_url, data={
            "csrf": _csrf(started.data), "action": "confirm",
            "code": identity_provider._totp_value(secret, int(__import__("time").time() // 30)),
        })
        assert confirmed.status_code == 200
        continued = browser.get(
            PRODUCT_ORIGIN + "/identity/account/security/mfa/continue", base_url=base_url,
            follow_redirects=False,
        )
        assert continued.status_code == 302
        consent_path = urlsplit(continued.headers["Location"]).path
    else:
        assert next_path.endswith("/consent")
        consent_path = next_path
    consent_page = browser.get(consent_path, base_url=base_url)
    assert consent_page.status_code == 200
    assert b"CPF n\xc3\xa3o est\xc3\xa1 verificado" in consent_page.data
    result = browser.post("/identity/authorize", base_url=base_url, data={
        "csrf": _csrf(consent_page.data), "decision": "allow",
    }, follow_redirects=False)
    assert result.status_code == 302
    callback = urlsplit(result.headers["Location"])
    assert callback.scheme == "https" and callback.netloc == urlsplit(PRODUCT_REDIRECT).netloc
    assert callback.path == urlsplit(PRODUCT_REDIRECT).path
    return result.headers["Location"]


def _install_identity_test_transport(monkeypatch, identity_server):
    """Route Product Authlib's metadata/token/JWKS HTTP through the Identity WSGI test client."""
    original_send = httpx.AsyncClient.send

    async def send(self, request, *args, **kwargs):
        if request.url.host != "conecta-hml.vivaion.com.br":
            raise AssertionError("OIDC test attempted a non-local network request")
        auth = kwargs.get("auth", httpx.USE_CLIENT_DEFAULT)
        if auth is httpx.USE_CLIENT_DEFAULT:
            auth = self.auth
        if auth is not None:
            request = await auth.async_auth_flow(request).__anext__()
        response = identity_server.open(
            request.url.path + (("?" + request.url.query.decode()) if request.url.query else ""),
            method=request.method,
            headers=dict(request.headers),
            data=request.content,
            base_url="https://conecta-hml.vivaion.com.br",
        )
        return httpx.Response(
            response.status_code,
            headers=response.headers.to_wsgi_list(),
            content=response.get_data(),
            request=request,
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return original_send


def _configure_product(monkeypatch, *, auto_provision: bool):
    monkeypatch.setenv("VIVAION_OIDC_ENABLED", "1")
    monkeypatch.setenv("VIVAION_IDENTITY_ISSUER", IDENTITY_ISSUER)
    monkeypatch.setenv("VIVAION_OIDC_CLIENT_ID", PRODUCT_CLIENT)
    monkeypatch.setenv("VIVAION_OIDC_CLIENT_SECRET", PRODUCT_SECRET)
    monkeypatch.setenv("VIVAION_OIDC_REDIRECT_URI", PRODUCT_REDIRECT)
    monkeypatch.setenv("VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI", PRODUCT_LOGOUT_REDIRECT)
    monkeypatch.setenv("VIVAION_OIDC_FLOW_SECRET", "disposable-product-flow-signing-secret")
    monkeypatch.setenv("VIVAION_OIDC_CPF_MATCH_ENABLED", "0")
    monkeypatch.setenv("VIVAION_IDENTITY_CPF_MATCH_INDEX_READY", "0")
    monkeypatch.setenv("VIVAION_OIDC_AUTO_PROVISION_ENABLED", "1" if auto_provision else "0")


def _start_product_authorization(client):
    page = client.get("/api/v1/auth/vivaion/start")
    assert page.status_code == 200
    consent = re.search(r"consent_token:'([A-Za-z0-9_-]+)'", page.text)
    assert consent
    response = client.post(
        "/api/v1/auth/vivaion/consent", json={"consent_token": consent.group(1)},
        headers={"Origin": PRODUCT_ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json"},
    )
    assert response.status_code == 200
    return response.json()["authorization_url"]


def _product_callback(client, callback_url: str):
    parsed = urlsplit(callback_url)
    return client.get(parsed.path + "?" + parsed.query, follow_redirects=False)


@pytest.mark.skipif(
    not os.getenv("IDENTITY_PROVIDER_SOURCE") or not os.getenv("IDENTITY_PROVIDER_ARCHIVE")
    or not os.getenv("STUDENT_API_ARCHIVE") or not os.getenv("STUDENT_IDENTITY_LINK_MODULE")
    or not os.getenv("STUDENT_BACKEND_NODE_MODULES"),
    reason="set source/archive paths for the pinned Identity and Student candidates",
)
def test_real_identity_oidc_callback_preserves_exact_product_account_without_cpf(monkeypatch):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool
    from fastapi.testclient import TestClient

    _verify_identity_candidate(os.environ["IDENTITY_PROVIDER_SOURCE"], os.environ["IDENTITY_PROVIDER_ARCHIVE"])
    provider, identity_app, browser, identity_server = _identity_fixture(os.environ["IDENTITY_PROVIDER_SOURCE"])
    _install_identity_test_transport(monkeypatch, identity_server)

    # Product imports are intentionally after Identity's isolated module load.
    from app.db.models import (
        Account, AccountCredential, AccountSession, Base, CommercialSubscription,
        ExternalIdentity, ProfessionalProfile, StudentBenefitLedgerEntry,
    )
    from app.product_app import create_product_app
    from app.services.auth import create_session

    _configure_product(monkeypatch, auto_provision=False)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db, db.begin():
        legacy_id = uuid.uuid4()
        legacy = Account(id=legacy_id, email_normalized="legacy-contact@example.test", status="active")
        db.add(legacy)
        db.flush()
        credential_hash = "disposable-existing-credential-hash"
        db.add(AccountCredential(account_id=legacy_id, password_hash=credential_hash))
        profile = ProfessionalProfile(account_id=legacy_id, profession_code="psychologist", professional_status="pending")
        db.add(profile)
        raw_session, raw_csrf, initial_session = create_session(db, legacy_id)
        legacy_session_id = initial_session.id

    app = create_product_app(engine=engine, allowed_origins={PRODUCT_ORIGIN}, environment="test")
    oidc_client = app.state.vivaion_oidc_client
    with TestClient(app, base_url=PRODUCT_ORIGIN) as client:
        client.cookies.set("conecta_session", raw_session, domain="conecta-hml.vivaion.com.br", path="/")
        client.cookies.set("conecta_csrf", raw_csrf, domain="conecta-hml.vivaion.com.br", path="/")
        headers = {"Origin": PRODUCT_ORIGIN, "X-Conecta-Request": "product", "Content-Type": "application/json", "X-CSRF-Token": raw_csrf}

        # Explicitly authenticated legacy account links to exact issuer+subject;
        # the IdP's changed email is not used to select or rewrite the Product account.
        link = client.post("/api/v1/auth/vivaion/link", json={"consent": True}, headers=headers)
        assert link.status_code == 200
        callback_url = _identity_authorize_and_consent(browser, link.json()["authorization_url"], provider)
        linked = _product_callback(client, callback_url)

        with Session(engine) as db:
            account = db.get(Account, legacy_id)
            identities = db.scalars(select(ExternalIdentity)).all()
            assert linked.status_code == 303 and linked.headers["location"] == "/conta/painel?auth=linked"
            assert len(db.scalars(select(Account)).all()) == 1
            assert len(identities) == 1
            assert identities[0].issuer == IDENTITY_ISSUER
            assert identities[0].subject == SYNTHETIC_SUBJECT
            assert identities[0].account_id == legacy_id
            assert account.email_normalized == "legacy-contact@example.test"
            assert account.professional.profession_code == "psychologist"
            assert db.get(AccountCredential, legacy_id).password_hash == credential_hash
            assert db.query(AccountCredential).count() == 1
            assert db.query(ProfessionalProfile).count() == 1
            assert db.query(ExternalIdentity).count() == 1
            assert db.query(CommercialSubscription).count() == 0
            assert db.query(StudentBenefitLedgerEntry).count() == 0
            assert db.get(AccountSession, legacy_session_id) is not None

        # Feed the exact issuer+subject emitted by Identity and accepted by the
        # real Product callback into the pinned Student persistence contract.
        # The Student adapter uses only an in-memory DB fake; this proves the
        # canonical tuple contract, not a Student HTTP/JWT/network handoff.
        student_contract = _exercise_student_identity_contract(
            product_account_id=str(legacy_id), issuer=IDENTITY_ISSUER,
            subject=SYNTHETIC_SUBJECT,
        )
        assert student_contract["linkRows"] == 1

        # The same one-use callback code is rejected on replay without writes.
        replay = _product_callback(client, callback_url)
        assert replay.status_code == 303 and replay.headers["location"] == "/conta?auth=unavailable"
        with Session(engine) as db:
            assert db.query(Account).count() == 1
            assert db.query(ExternalIdentity).count() == 1
            assert db.query(CommercialSubscription).count() == 0
            assert db.query(StudentBenefitLedgerEntry).count() == 0

        # A second actual authorization for the same issuer+subject is idempotent.
        second_link = client.post(
            "/api/v1/auth/vivaion/link", json={"consent": True}, headers=headers,
        )
        assert second_link.status_code == 200
        second_url = second_link.json()["authorization_url"]
        second_callback_url = _identity_authorize_and_consent(browser, second_url, provider)
        second = _product_callback(client, second_callback_url)
        assert second.status_code == 303 and second.headers["location"] == "/conta/painel?auth=linked"
        with Session(engine) as db:
            assert db.query(Account).count() == 1
            assert db.query(ExternalIdentity).count() == 1
            assert db.query(CommercialSubscription).count() == 0
            assert db.query(StudentBenefitLedgerEntry).count() == 0
            assert db.query(ExternalIdentity).one().account_id == legacy_id
            assert db.get(Account, legacy_id).email_normalized == "legacy-contact@example.test"

        # Signup with a prelinked exact subject succeeds while auto-provision is
        # off; the same unlinked subject cannot create an orphan account.
    # An unauthenticated session can enter only through the exact prelinked
    # issuer+subject, despite auto-provision being off.
    with TestClient(app, base_url=PRODUCT_ORIGIN) as signup_client:
        signup_url = _start_product_authorization(signup_client)
        signup_callback_url = _identity_authorize_and_consent(browser, signup_url, provider)
        signup = _product_callback(signup_client, signup_callback_url)
        assert signup.status_code == 303 and signup.headers["location"] == "/"
        with Session(engine) as db:
            assert db.query(Account).count() == 1
            assert db.query(ExternalIdentity).count() == 1

    # Independent empty Product DB: email mismatch is irrelevant, and with no
    # exact issuer+subject row and auto-provision off, callback creates nothing.
    engine_empty = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine_empty)
    empty_app = create_product_app(engine=engine_empty, allowed_origins={PRODUCT_ORIGIN}, environment="test")
    with TestClient(empty_app, base_url=PRODUCT_ORIGIN) as client:
        no_link_url = _start_product_authorization(client)
        no_link_callback = _identity_authorize_and_consent(browser, no_link_url, provider)
        rejected = _product_callback(client, no_link_callback)
        assert rejected.status_code == 303 and rejected.headers["location"] == "/conta?auth=unavailable"
        with Session(engine_empty) as db:
            assert db.query(Account).count() == 0
            assert db.query(ExternalIdentity).count() == 0

    engine.dispose()
    engine_empty.dispose()
    with identity_app.app_context():
        provider.db.session.remove()
        provider.db.drop_all()
