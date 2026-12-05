from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
import hashlib
import uuid

from fastapi.testclient import TestClient
from joserfc import jwk, jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, AccountSession, ExternalIdentity, VivaionLogoutEvent
from app.product_app import create_product_app
from app.services import vivaion_backchannel_logout as logout_service
from app.services.vivaion_backchannel_logout import VivaionLogoutJwksUnavailable
from app.services.auth import create_session
from tests.test_vivaion_oidc_flow import ORIGIN, setup_link_client

ISSUER = "https://identity.example.test"
CLIENT_ID = "conecta-test"
EVENT = "http://schemas.openid.net/event/backchannel-logout"


def make_logout_token(private_key, **overrides):
    now = int(datetime.now(timezone.utc).timestamp())
    claims = {
        "iss": ISSUER, "aud": CLIENT_ID, "iat": now, "exp": now + 120,
        "jti": str(uuid.uuid4()), "sub": "opaque-vivaion-subject-test",
        "events": {EVENT: {}},
    }
    claims.update(overrides)
    return jwt.encode(
        {"alg": "RS256", "kid": "idp-test-key", "typ": "logout+jwt"},
        claims, private_key, algorithms=["RS256"],
    )


def test_logout_token_verifier_checks_signature_issuer_audience_and_event(monkeypatch):
    private_key = jwk.generate_key("RSA", 2048, private=True)
    public_jwk = private_key.as_dict(private=False, kid="idp-test-key", use="sig", alg="RS256")
    logout_service._JWKS_CACHE.clear()

    class Response:
        status_code = 200
        def json(self):
            return {"keys": [public_jwk]}

    monkeypatch.setattr(logout_service.httpx, "get", lambda *args, **kwargs: Response())
    verified = logout_service.verify_vivaion_logout_token(
        make_logout_token(private_key), issuer=ISSUER, client_id=CLIENT_ID, allow_loopback_http=True,
    )
    assert verified["sub"] == "opaque-vivaion-subject-test"
    assert verified["aud"] == CLIENT_ID
    for token in (
        make_logout_token(private_key, iss="https://attacker.example"),
        make_logout_token(private_key, aud=[CLIENT_ID, "other-client"]),
        make_logout_token(private_key, events={}),
        make_logout_token(private_key, events={EVENT: {"extra": True}}),
        make_logout_token(private_key, exp=int(datetime.now(timezone.utc).timestamp()) - 30),
        make_logout_token(private_key, nbf=int(datetime.now(timezone.utc).timestamp()) + 60),
        make_logout_token(private_key, nonce="forbidden"),
        make_logout_token(private_key, sid="unsupported"),
    ):
        try:
            logout_service.verify_vivaion_logout_token(token, issuer=ISSUER, client_id=CLIENT_ID, allow_loopback_http=True)
        except Exception:
            pass
        else:
            raise AssertionError("invalid logout token was accepted")

    forged_key = jwk.generate_key("RSA", 2048, private=True)
    forged = make_logout_token(forged_key)
    try:
        logout_service.verify_vivaion_logout_token(forged, issuer=ISSUER, client_id=CLIENT_ID)
    except Exception:
        pass
    else:
        raise AssertionError("token signed by an unknown key was accepted")



def test_path_mounted_issuer_is_allowed_and_jwks_stays_under_prefix(monkeypatch):
    private_key = jwk.generate_key("RSA", 2048, private=True)
    public_jwk = private_key.as_dict(private=False, kid="idp-test-key", use="sig", alg="RS256")
    issuer = ISSUER + "/identity"
    token = make_logout_token(private_key, iss=issuer)
    requests = []

    class Response:
        status_code = 200
        def json(self):
            return {"keys": [public_jwk]}

    def fake_get(url, **kwargs):
        requests.append((url, kwargs))
        return Response()

    logout_service._JWKS_CACHE.clear()
    monkeypatch.setattr(logout_service.httpx, "get", fake_get)
    claims = logout_service.verify_vivaion_logout_token(token, issuer=issuer, client_id=CLIENT_ID)

    assert claims["iss"] == issuer
    assert requests[0][0] == issuer + "/jwks.json"
    assert requests[0][1]["follow_redirects"] is False
    assert not logout_service._is_allowed_issuer("https://identity.example.test/identity/../admin", allow_loopback_http=False)
    assert not logout_service._is_allowed_issuer("https://identity.example.test/identity/%2fadmin", allow_loopback_http=False)

def test_loopback_http_issuer_is_allowed_only_when_explicit(monkeypatch):
    private_key = jwk.generate_key("RSA", 2048, private=True)
    public_jwk = private_key.as_dict(private=False, kid="idp-test-key", use="sig", alg="RS256")
    logout_service._JWKS_CACHE.clear()

    class Response:
        status_code = 200
        def json(self):
            return {"keys": [public_jwk]}

    monkeypatch.setattr(logout_service.httpx, "get", lambda *args, **kwargs: Response())
    issuer = "http://127.0.0.1:19121"
    token = make_logout_token(private_key, iss=issuer)
    claims = logout_service.verify_vivaion_logout_token(
        token, issuer=issuer, client_id=CLIENT_ID, allow_loopback_http=True,
    )
    assert claims["iss"] == issuer
    try:
        logout_service.verify_vivaion_logout_token(token, issuer=issuer, client_id=CLIENT_ID)
    except ValueError:
        pass
    else:
        raise AssertionError("loopback HTTP issuer was accepted without the test-only opt-in")


def test_backchannel_logout_revokes_all_conecta_sessions_and_replay_is_idempotent(monkeypatch):
    engine, app, raw_session, _raw_csrf = setup_link_client(monkeypatch)
    try:
        with Session(engine) as db, db.begin():
            account = db.scalar(select(Account).where(Account.email_normalized == "legacy@example.test"))
            db.add(ExternalIdentity(
                id=uuid.uuid4(), account_id=account.id, issuer=ISSUER,
                subject="opaque-vivaion-subject-test", provider="vivaion_oidc",
            ))
            second_token, _second_csrf, second_row = create_session(db, account.id)
            second_session_id = second_row.id

        monkeypatch.setattr(
            "app.product_app.verify_vivaion_logout_token",
            lambda token, **kwargs: {
                "iss": ISSUER, "aud": CLIENT_ID, "sub": "opaque-vivaion-subject-test",
                "iat": int(datetime.now(timezone.utc).timestamp()),
                "exp": int(datetime.now(timezone.utc).timestamp()) + 120,
                "jti": "synthetic-logout-event-1",
            } if token == "signed-test-token" else (_ for _ in ()).throw(ValueError("invalid")),
        )
        with TestClient(app, base_url=ORIGIN) as client:
            payload = urlencode({"logout_token": "signed-test-token"})
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            first = client.post("/api/v1/auth/backchannel-logout", content=payload, headers=headers)
            assert first.status_code == 204
            with Session(engine) as db:
                sessions = db.scalars(select(AccountSession).order_by(AccountSession.created_at)).all()
                assert len(sessions) == 2
                assert all(row.revoked_at is not None for row in sessions)
                assert db.get(VivaionLogoutEvent, hashlib.sha256(b"synthetic-logout-event-1").hexdigest())

            # A later login after the logout is not killed by delivery replay.
            with Session(engine) as db, db.begin():
                account = db.scalar(select(Account).where(Account.email_normalized == "legacy@example.test"))
                new_token, _new_csrf, new_row = create_session(db, account.id)
                new_session_id = new_row.id
            replay = client.post("/api/v1/auth/backchannel-logout", content=payload, headers=headers)
            assert replay.status_code == 204
            with Session(engine) as db:
                assert db.get(AccountSession, new_session_id).revoked_at is None

            invalid = client.post(
                "/api/v1/auth/backchannel-logout", content=urlencode({"logout_token": "bad"}), headers=headers,
            )
            assert invalid.status_code == 400

            monkeypatch.setattr(
                "app.product_app.verify_vivaion_logout_token",
                lambda *args, **kwargs: (_ for _ in ()).throw(VivaionLogoutJwksUnavailable()),
            )
            unavailable = client.post(
                "/api/v1/auth/backchannel-logout", content=payload, headers=headers,
            )
            assert unavailable.status_code == 503
    finally:
        engine.dispose()
