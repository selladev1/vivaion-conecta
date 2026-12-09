from datetime import datetime, timedelta, timezone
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

from app.db.models import (
    Account, AccountContact, AccountCredential, AccountSession, Base, BenefitRule, CommercialEntitlement, EmailOutbox, EmailVerificationToken,
    ExternalIdentity, PasswordSetupToken, ProfessionalProfile, ProfileVersion, ServiceReview, ServiceReviewInvitation,
    ProviderEvent, StudentAffiliation, StudentCourseCompletion, StudentProductBenefit, StudentBenefitLedgerEntry, ProfessionalDocument,
    StaffMembership, AuditEvent, GamificationConfig, GamificationPointEntry, ProfessionalRequirement,
)
from app.product_app import MailerUnavailable, create_product_app
from app.services.auth import _DUMMY_PASSWORD_HASH, authenticate, create_session, get_session, verify_email, verify_password
from app.services.email_outbox import derive_password_setup_token, password_setup_secret, process_email_outbox

ORIGIN = "http://testserver"
WRITE_HEADERS = {"Origin": ORIGIN, "X-Conecta-Request": "product"}


class FakeMailer:
    def __init__(self, fail=False):
        self.sent = []
        self.password_setup = []
        self.fail = fail

    def send_verification(self, email, token):
        if self.fail:
            raise MailerUnavailable
        self.sent.append((email, token))

    def send_password_setup(self, email, token):
        if self.fail:
            raise MailerUnavailable
        self.password_setup.append((email, token))


def signed_student_event(client, payload, *, secret, timestamp=None, signature_override=None):
    timestamp_text = str(timestamp if timestamp is not None else int(time.time()))
    body = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), timestamp_text.encode() + b"." + body, hashlib.sha256).hexdigest()
    return client.post(
        "/api/v1/integrations/vivaion/events", content=body,
        headers={
            "Content-Type": "application/json",
            "X-Vivaion-Timestamp": timestamp_text,
            "X-Vivaion-Signature": "v1=" + (signature_override or signature),
        },
    )


def add_fono_requirement(db):
    db.add(ProfessionalRequirement(
        id=uuid.uuid4(), profession_code="fono", version=1,
        label="Fonoaudióloga", classification="regulated_profession",
        requirements={"requires_registration": False, "required_document_types": []},
        source_urls=[], active=True, created_by="test",
    ))


@pytest.fixture
def setup_api():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    mailer = FakeMailer()
    app = create_product_app(
        engine=engine, mailer=mailer, allowed_origins={ORIGIN}, environment="test",
    )
    with TestClient(app, base_url=ORIGIN) as client:
        yield engine, mailer, client
    engine.dispose()


def test_customer_service_review_creates_quick_account_after_double_confirmation(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", "unit-test-student-webhook-secret-32-bytes")
    monkeypatch.setenv("VIVAION_CPF_MATCH_HMAC_KEY", "test-only-cpf-match-key-" + "x" * 40)
    owner_id, profile_id, version_id, invitation_id = [uuid.uuid4() for _ in range(4)]
    now = datetime.now(timezone.utc)
    raw_token = "synthetic-service-review-token-32-bytes"
    with Session(engine) as db, db.begin():
        db.add(Account(id=owner_id, email_normalized="synthetic-professional@example.test", status="active"))
        profile = ProfessionalProfile(
            id=profile_id, account_id=owner_id, profession_code="fono",
            professional_status="approved", suspended=False,
        )
        db.add(profile)
        db.flush()
        db.add(ProfileVersion(
            id=version_id, professional_id=profile_id, version_number=1,
            content={"display_name": "Profissional Teste"}, status="approved",
        ))
        profile.approved_version_id = version_id
        db.add(ServiceReviewInvitation(
            id=invitation_id, professional_id=profile_id, issuer_account_id=owner_id,
            token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
            service_completed_at=now, status="active", expires_at=now + timedelta(days=1),
        ))

    payload = {
        "token": raw_token, "stars": 5, "full_name": "Cliente Teste",
        "email": "cliente-review@example.test", "phone": "41999998888",
        "cpf": "52998224725", "password": "senha-de-teste-123",
        "privacy_consent": True,
    }
    missing_confirmation = client.post("/api/v1/public/service-reviews", json=payload, headers=WRITE_HEADERS)
    assert missing_confirmation.status_code == 422
    with Session(engine) as db:
        assert db.scalar(select(Account).where(Account.email_normalized == payload["email"])) is None

    submitted = client.post("/api/v1/public/service-reviews", json={
        **payload, "confirm_service_received": True,
    }, headers=WRITE_HEADERS)
    assert submitted.status_code == 202, submitted.text
    assert submitted.json()["status"] == "email_verification_required"
    assert mailer.sent and mailer.sent[0][0] == payload["email"]
    with Session(engine) as db:
        account = db.scalar(select(Account).where(Account.email_normalized == payload["email"]))
        contact = db.get(AccountContact, account.id)
        review = db.scalar(select(ServiceReview).where(ServiceReview.reviewer_account_id == account.id))
        invitation = db.get(ServiceReviewInvitation, invitation_id)
        assert account.status == "pending_verification" and account.cpf_fingerprint != payload["cpf"]
        # A CPF entered for a service review is not an issuer-verified identity.
        assert account.cpf_match_fingerprint is None
        assert (contact.full_name, contact.phone_e164) == ("Cliente Teste", "+5541999998888")
        assert review.status == "pending_email" and review.service_recipient_confirmed is True
        assert invitation.status == "claimed" and invitation.claimed_account_id == account.id

    verified = client.post("/api/v1/auth/verify-email", json={"token": mailer.sent[0][1]}, headers=WRITE_HEADERS)
    assert verified.status_code == 200
    with Session(engine) as db:
        review = db.scalar(select(ServiceReview).where(ServiceReview.reviewer_account_id == account.id))
        invitation = db.get(ServiceReviewInvitation, invitation_id)
        assert review.status == "pending_review" and review.email_verified_at is not None
        assert review.service_recipient_confirmed is True
        assert invitation.status == "used" and invitation.used_at is not None


def test_billing_cpf_is_not_treated_as_verified_vivaion_identity(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", "test-only-legacy-cpf-key-" + "x" * 40)
    monkeypatch.setenv("VIVAION_CPF_MATCH_HMAC_KEY", "test-only-pairwise-cpf-key-" + "y" * 40)
    from app.product_app import cpf_fingerprint

    account_id = uuid.uuid4()
    legacy_fingerprint = cpf_fingerprint("52998224725")
    with Session(engine) as db, db.begin():
        db.add(Account(
            id=account_id, email_normalized="billing@example.test", status="active",
            cpf_fingerprint=legacy_fingerprint,
        ))
        session_token, csrf, _row = create_session(db, account_id)
    client.cookies.set("conecta_session", session_token)
    client.cookies.set("conecta_csrf", csrf)

    response = client.put("/api/v1/account/billing-identity", json={
        "full_name": "Pessoa de Teste", "phone": "+5541999998888",
        "cpf": "52998224725", "consent": True,
    }, headers={**WRITE_HEADERS, "X-CSRF-Token": csrf})

    assert response.status_code == 200, response.text
    with Session(engine) as db:
        account = db.get(Account, account_id)
        assert account.cpf_fingerprint == legacy_fingerprint
        # A billing form is not proof of CPF ownership. Only the verified OIDC
        # callback may populate the cross-service identity matcher fingerprint.
        assert account.cpf_match_fingerprint is None


def test_registration_requires_email_confirmation_then_uses_secure_opaque_session(setup_api):
    engine, mailer, client = setup_api
    payload = {"email": " Person@Example.Test ", "password": "a-long-password-for-testing"}
    response = client.post("/api/v1/auth/register", json=payload, headers=WRITE_HEADERS)
    assert response.status_code == 202
    assert "email" not in response.json()
    assert client.post("/api/v1/auth/login", json=payload, headers=WRITE_HEADERS).status_code == 401

    with Session(engine) as db:
        account = db.scalar(select(Account).where(Account.email_normalized == "person@example.test"))
        credential = db.get(AccountCredential, account.id)
        verification = db.scalar(select(EmailVerificationToken).where(EmailVerificationToken.account_id == account.id))
        assert account.status == "pending_verification"
        assert mailer.sent[0][1] not in credential.password_hash
        assert mailer.sent[0][1] != verification.token_hash
        assert len(verification.token_hash) == 64

    confirmed = client.post(
        "/api/v1/auth/verify-email", json={"token": mailer.sent[0][1]}, headers=WRITE_HEADERS,
    )
    assert confirmed.status_code == 200
    assert client.post(
        "/api/v1/auth/verify-email", json={"token": mailer.sent[0][1]}, headers=WRITE_HEADERS,
    ).status_code == 400

    login = client.post("/api/v1/auth/login", json=payload, headers=WRITE_HEADERS)
    assert login.status_code == 200
    cookies = login.headers.get_list("set-cookie")
    assert any("conecta_session=" in c and "HttpOnly" in c and "SameSite=lax" in c for c in cookies)
    assert any("conecta_csrf=" in c and "HttpOnly" not in c for c in cookies)
    assert client.get("/api/v1/auth/me").json()["email"] == "person@example.test"

    with Session(engine) as db:
        session_row = db.scalar(select(AccountSession))
        assert session_row.token_hash != client.cookies["conecta_session"]
        assert session_row.csrf_hash != client.cookies["conecta_csrf"]

    assert client.post("/api/v1/auth/logout", json={}, headers=WRITE_HEADERS).status_code == 403
    csrf = client.cookies["conecta_csrf"]
    logout = client.post(
        "/api/v1/auth/logout", json={},
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf},
    )
    assert logout.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_registration_is_generic_for_duplicate_email_and_rolls_back_if_mail_fails(setup_api):
    _engine, mailer, client = setup_api
    payload = {"email": "same@example.test", "password": "a-long-password-for-testing"}
    first = client.post("/api/v1/auth/register", json=payload, headers=WRITE_HEADERS)
    second = client.post("/api/v1/auth/register", json=payload, headers=WRITE_HEADERS)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert len(mailer.sent) == 1

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    failed_app = create_product_app(
        engine=engine, mailer=FakeMailer(fail=True), allowed_origins={ORIGIN}, environment="test",
    )
    with TestClient(failed_app, base_url=ORIGIN, headers=WRITE_HEADERS) as failed_client:
        failed = failed_client.post("/api/v1/auth/register", json={
            "email": "rollback@example.test", "password": "a-long-password-for-testing",
        })
    assert failed.status_code == 503
    with Session(engine) as db:
        assert db.scalar(select(Account).where(Account.email_normalized == "rollback@example.test")) is None
    engine.dispose()


def test_registration_requires_canonical_vivaion_identity_when_oidc_is_enabled(setup_api):
    engine, mailer, client = setup_api
    client.app.state.vivaion_oidc_settings = object()
    response = client.post("/api/v1/auth/register", json={
        "email": "canonical-only@example.test", "password": "a-long-password-for-testing",
    }, headers=WRITE_HEADERS)
    assert response.status_code == 409
    assert "identidade Vivaion" in response.json()["detail"]
    assert mailer.sent == []
    with Session(engine) as db:
        assert db.scalar(select(Account).where(Account.email_normalized == "canonical-only@example.test")) is None


def test_unverified_or_wrong_password_login_is_generic(setup_api):
    _engine, _mailer, client = setup_api
    payload = {"email": "not-yet@example.test", "password": "a-long-password-for-testing"}
    client.post("/api/v1/auth/register", json=payload, headers=WRITE_HEADERS)
    wrong = client.post("/api/v1/auth/login", json={**payload, "password": "another-long-password"}, headers=WRITE_HEADERS)
    unverified = client.post("/api/v1/auth/login", json=payload, headers=WRITE_HEADERS)
    assert wrong.status_code == unverified.status_code == 401
    assert wrong.json() == unverified.json()


def test_invalid_input_origin_and_missing_mailer_fail_closed(setup_api):
    _engine, _mailer, client = setup_api
    bad = client.post("/api/v1/auth/register", json={
        "email": "not an email", "password": "tiny",
    }, headers=WRITE_HEADERS)
    assert bad.status_code == 422
    assert "not an email" not in bad.text and "tiny" not in bad.text
    assert client.post("/api/v1/auth/login", json={}, headers={**WRITE_HEADERS, "Origin": "https://attacker.test"}).status_code == 403

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    closed_app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    with TestClient(closed_app, base_url=ORIGIN, headers=WRITE_HEADERS) as closed_client:
        response = closed_client.post("/api/v1/auth/register", json={
            "email": "closed@example.test", "password": "a-long-password-for-testing",
        })
    assert response.status_code == 503
    with Session(engine) as db:
        assert db.scalar(select(Account)) is None
    engine.dispose()


def test_expired_email_token_cannot_activate_account(setup_api):
    engine, _mailer, _client = setup_api
    with Session(engine) as db, db.begin():
        account = Account(id=uuid.uuid4(), email_normalized="expired@example.test", status="pending_verification")
        db.add(account)
        db.flush()
        from app.services.auth import create_pending_account
        # Create another pending account through service to get a correctly hashed token row.
        other, token = create_pending_account(db, "expired-token@example.test", "a-long-password-for-testing")
        assert not verify_email(db, token, now=datetime.now(timezone.utc) + timedelta(days=2))
        assert other.status == "pending_verification"


def test_dummy_password_hash_is_well_formed_for_nonexistent_accounts():
    digest = _DUMMY_PASSWORD_HASH.rsplit("$", 1)[1]
    assert len(digest) == 128
    assert verify_password("not-a-password", _DUMMY_PASSWORD_HASH) is False


def test_staging_api_fails_closed_without_https_and_mailer(setup_api):
    engine, mailer, _client = setup_api
    with pytest.raises(RuntimeError, match="HTTPS"):
        create_product_app(
            engine=engine, mailer=mailer, allowed_origins={ORIGIN},
            environment="staging", secure_cookies=True,
        )
    with pytest.raises(RuntimeError, match="email delivery"):
        create_product_app(
            engine=engine, allowed_origins={"https://conecta-hml.example.test"},
            environment="staging", secure_cookies=True,
        )
    with pytest.raises(RuntimeError, match="Production origins must use HTTPS"):
        create_product_app(
            engine=engine, mailer=mailer, allowed_origins={ORIGIN}, environment="production",
        )


def test_login_session_rotation_keeps_new_session_and_caps_old_sessions(setup_api):
    engine, _mailer, _client = setup_api
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        account = Account(id=uuid.uuid4(), email_normalized="sessions@example.test", status="active")
        db.add(account)
        db.flush()
        created = []
        for i in range(7):
            raw_session, _csrf, row = create_session(
                db, account.id, now=now + timedelta(seconds=i),
            )
            created.append((raw_session, row.id))
        db.flush()
        assert get_session(db, created[-1][0], now=now + timedelta(seconds=8)) is not None
        active = db.query(AccountSession).filter(AccountSession.revoked_at.is_(None)).all()
        assert len(active) == 5


def test_professional_draft_is_private_owner_scoped_and_never_submitted(setup_api):
    engine, _mailer, client = setup_api
    with Session(engine) as db, db.begin():
        add_fono_requirement(db)
        account = Account(id=uuid.uuid4(), email_normalized="professional@example.test", status="active")
        db.add(account)
        db.flush()
        account_id = account.id
        _session, csrf, _row = create_session(db, account.id)
    client.cookies.set("conecta_session", _session)
    client.cookies.set("conecta_csrf", csrf)

    assert client.get("/api/v1/professionals/draft").status_code == 404
    payload = {
        "profession_code": "fono",
        "display_name": "Dra. Exemplo",
        "headline": "Cuidado em fala e linguagem",
        "city": "São Paulo",
        "state": "sp",
        "about": "Atendimento acolhedor para comunicação e linguagem.",
    }
    assert client.put(
        "/api/v1/professionals/draft", json=payload, headers=WRITE_HEADERS,
    ).status_code == 403
    saved = client.put(
        "/api/v1/professionals/draft", json=payload,
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf},
    )
    assert saved.status_code == 200
    assert saved.json()["status"] == "draft"
    assert saved.json()["content"]["state"] == "SP"
    assert client.get("/api/v1/professionals/draft").json() == saved.json()

    with Session(engine) as db:
        profile = db.scalar(select(ProfessionalProfile))
        version = db.scalar(select(ProfileVersion))
        assert profile.account_id == account_id
        assert profile.professional_status == "pending"
        assert version.status == "draft"
        assert version.submitted_at is None

    with Session(engine) as db, db.begin():
        other = Account(id=uuid.uuid4(), email_normalized="other@example.test", status="active")
        db.add(other)
        db.flush()
        other_session, _other_csrf, _row = create_session(db, other.id)
    client.cookies.set("conecta_session", other_session)
    client.cookies.delete("conecta_csrf")
    assert client.get("/api/v1/professionals/draft").status_code == 404
    client.cookies.clear()
    assert client.get("/api/v1/professionals/draft").status_code == 401


def test_signed_student_opt_in_creates_local_account_and_password_setup(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "test-vivaion-webhook-secret-at-least-32-chars"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASSWORD_SETUP_TOKEN_SECRET", "test-password-setup-secret-with-32-bytes")
    event_id, subject = str(uuid.uuid4()), str(uuid.uuid4())
    payload = {
        "event_id": event_id,
        "event_type": "student.conecta.opted_in",
        "issuer": "https://student.vivaion.com.br",
        "subject": subject,
        "email": "student@example.test",
        "email_verified": False,
        "consent_version": "consent-v1",
        "consented_at": datetime.now(timezone.utc).isoformat(),
    }

    response = signed_student_event(client, payload, secret=secret)
    assert response.status_code == 202
    assert response.json() == {"accepted": True, "outcome": "accepted"}
    assert mailer.password_setup[0][0] == "student@example.test"
    raw_token = mailer.password_setup[0][1]

    with Session(engine) as db:
        account = db.scalar(select(Account).where(Account.email_normalized == "student@example.test"))
        assert account is not None and account.status == "pending_verification"
        assert db.get(AccountCredential, account.id) is None
        assert db.scalar(select(ExternalIdentity).where(ExternalIdentity.subject == subject)) is not None
        affiliation = db.get(StudentAffiliation, account.id)
        assert affiliation is not None and affiliation.status == "active"
        token = db.get(PasswordSetupToken, account.id)
        assert token is not None and token.token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
        assert raw_token != token.token_hash
        assert db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id)) is not None

    password = "student-created-a-strong-password"
    configured = client.post(
        "/api/v1/auth/set-password", json={"token": raw_token, "password": password}, headers=WRITE_HEADERS,
    )
    assert configured.status_code == 200
    login = client.post(
        "/api/v1/auth/login", json={"email": "student@example.test", "password": password}, headers=WRITE_HEADERS,
    )
    assert login.status_code == 200
    assert signed_student_event(client, payload, secret=secret).status_code == 202
    assert len(mailer.password_setup) == 1
    with Session(engine) as db:
        account = db.scalar(select(Account).where(Account.email_normalized == "student@example.test"))
        assert account.status == "active"
        assert db.get(PasswordSetupToken, account.id).consumed_at is not None


def test_student_invitation_stays_durable_when_smtp_fails(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "test-vivaion-webhook-secret-at-least-32-chars"
    token_secret_text = "test-password-setup-secret-with-32-bytes"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASSWORD_SETUP_TOKEN_SECRET", token_secret_text)
    mailer.fail = True
    event_id, subject = str(uuid.uuid4()), str(uuid.uuid4())
    payload = {
        "event_id": event_id, "event_type": "student.conecta.opted_in",
        "issuer": "https://student.vivaion.com.br", "subject": subject,
        "email": "retry@example.test", "email_verified": False,
        "consent_version": "consent-v1", "consented_at": datetime.now(timezone.utc).isoformat(),
    }
    response = signed_student_event(client, payload, secret=secret)
    assert response.status_code == 202
    with Session(engine) as db:
        account = db.scalar(select(Account).where(Account.email_normalized == "retry@example.test"))
        outbox = db.scalar(select(EmailOutbox).where(EmailOutbox.provider_event_id == event_id))
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == event_id))
        assert account.status == "pending_verification"
        assert outbox.status == "pending" and outbox.attempt_count == 1
        assert event.processing_status == "processed"
        token_hash = db.get(PasswordSetupToken, account.id).token_hash
    raw_token = derive_password_setup_token(event_id, password_setup_secret(token_secret_text))
    assert token_hash == hashlib.sha256(raw_token.encode()).hexdigest()

    mailer.fail = False
    retried = process_email_outbox(
        lambda: Session(engine), mailer, secret=password_setup_secret(token_secret_text),
        event_id=event_id, now=datetime.now(timezone.utc) + timedelta(minutes=5), limit=1,
    )
    assert retried == {"sent": 1, "retrying": 0, "dead": 0}
    assert mailer.password_setup == [("retry@example.test", raw_token)]
    assert signed_student_event(client, payload, secret=secret).json() == {
        "accepted": True, "outcome": "duplicate",
    }
    with Session(engine) as db:
        assert db.scalar(select(EmailOutbox).where(EmailOutbox.provider_event_id == event_id)).status == "sent"


def test_signed_student_event_rejects_bad_or_expired_signature(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    secret = "test-vivaion-webhook-secret-at-least-32-chars"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    payload = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
        "issuer": "https://student.vivaion.com.br", "subject": str(uuid.uuid4()),
        "email": "student@example.test", "email_verified": False,
        "consent_version": "consent-v1", "consented_at": datetime.now(timezone.utc).isoformat(),
    }
    assert signed_student_event(client, payload, secret=secret, signature_override="0" * 64).status_code == 401
    assert signed_student_event(client, payload, secret=secret, timestamp=int(time.time()) - 301).status_code == 401
    invalid_verification_claim = {**payload, "event_id": str(uuid.uuid4()), "email_verified": "false"}
    assert signed_student_event(client, invalid_verification_claim, secret=secret).status_code == 422
    with Session(engine) as db:
        assert db.scalar(select(ProviderEvent)) is None
        assert db.scalar(select(Account)) is None


def test_signed_student_event_does_not_link_an_existing_account_by_email(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "test-vivaion-webhook-secret-at-least-32-chars"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    with Session(engine) as db, db.begin():
        existing = Account(id=uuid.uuid4(), email_normalized="already@example.test", status="active")
        db.add(existing)
    payload = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
        "issuer": "https://student.vivaion.com.br", "subject": str(uuid.uuid4()),
        "email": "already@example.test", "email_verified": False,
        "consent_version": "consent-v1", "consented_at": datetime.now(timezone.utc).isoformat(),
    }
    response = signed_student_event(client, payload, secret=secret)
    assert response.status_code == 202
    assert response.json()["outcome"] == "manual_link_required"
    assert mailer.password_setup == []
    with Session(engine) as db:
        assert db.scalar(select(ExternalIdentity).where(ExternalIdentity.subject == payload["subject"])) is None
        assert db.scalar(select(StudentAffiliation)) is None


def test_revocation_wins_over_stale_student_opt_in(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "test-vivaion-webhook-secret-at-least-32-chars"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASSWORD_SETUP_TOKEN_SECRET", "test-password-setup-secret-with-32-bytes")
    changed_at = datetime.now(timezone.utc)
    subject = str(uuid.uuid4())
    opted_in = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
        "issuer": "https://student.vivaion.com.br", "subject": subject,
        "email": "revoked@example.test", "email_verified": False,
        "consent_version": "consent-v1", "consented_at": changed_at.isoformat(),
    }
    assert signed_student_event(client, opted_in, secret=secret).status_code == 202
    revoked_at = changed_at + timedelta(minutes=2)
    revoked = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.revoked",
        "issuer": "https://student.vivaion.com.br", "subject": subject,
        "revoked_at": revoked_at.isoformat(),
    }
    assert signed_student_event(client, revoked, secret=secret).status_code == 202
    stale_opt_in = {**opted_in, "event_id": str(uuid.uuid4())}
    assert signed_student_event(client, stale_opt_in, secret=secret).status_code == 202
    assert len(mailer.password_setup) == 1
    with Session(engine) as db:
        affiliation = db.scalar(select(StudentAffiliation))
        assert affiliation.status == "revoked"
        account = db.get(Account, affiliation.account_id)
        assert db.get(PasswordSetupToken, account.id) is not None


def test_public_search_exposes_only_approved_and_financially_active_profiles(setup_api):
    engine, _mailer, client = setup_api
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        account = Account(id=uuid.uuid4(), email_normalized="approved@example.test", status="active")
        profile = ProfessionalProfile(
            id=uuid.uuid4(), account_id=account.id, profession_code="fono",
            professional_status="approved", suspended=False,
        )
        version = ProfileVersion(
            id=uuid.uuid4(), professional_id=profile.id, version_number=1,
            status="approved", content={
                "display_name": "Ana Fono", "headline": "Fonoaudiologia infantil",
                "about": "Atendimento para desenvolvimento da fala.",
                "city": "Campinas", "state": "SP", "topics": ["linguagem"],
            },
        )
        db.add_all([account, profile, version])
        db.flush()
        profile.approved_version_id = version.id
        db.add(CommercialEntitlement(
            id=uuid.uuid4(), professional_id=profile.id,
            status="subscription_active", source="subscription",
            starts_at=now - timedelta(minutes=1), expires_at=now + timedelta(days=1),
        ))

        hidden_account = Account(id=uuid.uuid4(), email_normalized="pending@example.test", status="active")
        hidden_profile = ProfessionalProfile(
            id=uuid.uuid4(), account_id=hidden_account.id, profession_code="fono",
            professional_status="pending", suspended=False,
        )
        db.add_all([hidden_account, hidden_profile])

    catalog = client.get("/api/v1/public/catalog")
    assert catalog.status_code == 200
    assert catalog.json()["cities"] == ["Campinas / SP"]
    result = client.post(
        "/api/v1/public/search", json={"query": "meu filho precisa aprender a falar"},
        headers=WRITE_HEADERS,
    )
    assert result.status_code == 200
    assert result.json()["total"] == 1
    public = result.json()["items"][0]
    assert public["name"] == "Ana Fono"
    assert public["is_vivaion_student"] is False
    assert "email" not in public and "about" not in public
    assert public["bio"] == "Atendimento para desenvolvimento da fala."


def test_public_professional_profile_is_gated_and_only_shares_contact_with_consent(setup_api, tmp_path, monkeypatch):
    engine, _mailer, client = setup_api
    now = datetime.now(timezone.utc)
    account_id = uuid.uuid4()
    profile_id = uuid.uuid4()
    with Session(engine) as db, db.begin():
        account = Account(id=account_id, email_normalized="public-profile@example.test", status="active")
        profile = ProfessionalProfile(
            id=profile_id, account_id=account_id, profession_code="fono",
            professional_status="approved", suspended=False,
        )
        version = ProfileVersion(
            id=uuid.uuid4(), professional_id=profile_id, version_number=1,
            status="approved", requirements_snapshot={"label": "Fonoaudióloga", "requirements": {"requires_registration": True}},
            content={
                "display_name": "Ana Fono", "headline": "Cuidado em linguagem e comunicação",
                "about": "Atendimento para desenvolvimento da fala.",
                "education": "Fonoaudiologia, Universidade Exemplo",
                "experience": "Atuação clínica com crianças e famílias.",
                "city": "Campinas", "state": "SP", "topics": ["linguagem"],
                "audiences": ["crianca"], "modes": ["online", "presencial"],
                "accepting": True, "public_contact_whatsapp": "+5511999999999",
                "public_contact_consent": False, "public_photo_consent": False,
                "registry_number": "NAO_PUBLICAR-CRFa-123", "email": "internal@example.test",
            },
        )
        db.add_all([account, profile, version])
        db.flush()
        profile.approved_version_id = version.id
        db.add(CommercialEntitlement(
            id=uuid.uuid4(), professional_id=profile_id,
            status="subscription_active", source="subscription",
            starts_at=now - timedelta(minutes=1), expires_at=now + timedelta(days=1),
        ))

    search = client.post("/api/v1/public/search", json={}, headers=WRITE_HEADERS)
    assert search.status_code == 200 and search.json()["total"] == 1
    assert search.json()["items"][0]["id"] == str(profile_id)
    assert "public_contact_whatsapp" not in search.json()["items"][0]

    response = client.get(f"/api/v1/public/professionals/{profile_id}")
    assert response.status_code == 200
    public = response.json()
    assert public["name"] == "Ana Fono"
    assert public["profession_label"] == "Fonoaudióloga"
    assert public["registration_verified"] is True
    assert public["education"] == "Fonoaudiologia, Universidade Exemplo"
    assert public["experience"] == "Atuação clínica com crianças e famílias."
    assert public["public_contact_whatsapp"] is None
    assert public["photo_url"] is None
    assert client.get(f"/api/v1/public/professionals/{profile_id}/photo").status_code == 404
    assert "registry_number" not in public and "email" not in public
    assert client.get("/api/v1/public/professionals/not-a-uuid").status_code == 404
    assert client.get(f"/api/v1/public/professionals/{uuid.uuid4()}").status_code == 404

    with Session(engine) as db, db.begin():
        version = db.get(ProfileVersion, db.scalar(select(ProfessionalProfile).where(ProfessionalProfile.id == profile_id)).approved_version_id)
        version.content = {**version.content, "public_contact_consent": True, "public_photo_consent": True}
        storage = tmp_path / "private-documents"
        storage.mkdir(mode=0o700)
        monkeypatch.setenv("CONECTA_DOCUMENT_STORAGE", str(storage))
        image = b"\x89PNG\r\n\x1a\nprofile-photo"
        object_key = uuid.uuid4().hex
        (storage / object_key).write_bytes(image)
        db.add(ProfessionalDocument(
            id=uuid.uuid4(), profile_version_id=version.id, object_key=object_key,
            sha256=hashlib.sha256(image).hexdigest(), media_type="image/png",
            size_bytes=len(image), document_type="profile_photo", scan_status="clean",
        ))
    consented = client.get(f"/api/v1/public/professionals/{profile_id}")
    assert consented.status_code == 200
    assert consented.json()["public_contact_whatsapp"] == "+5511999999999"
    assert consented.json()["photo_url"] == f"/api/v1/public/professionals/{profile_id}/photo"
    photo = client.get(consented.json()["photo_url"])
    assert photo.status_code == 200 and photo.content == image
    assert photo.headers["x-content-type-options"] == "nosniff"


def test_public_student_badge_requires_active_link_and_product_entitlement(setup_api):
    engine, _mailer, client = setup_api
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        account = Account(id=uuid.uuid4(), email_normalized="student@example.test", status="active")
        profile = ProfessionalProfile(
            id=uuid.uuid4(), account_id=account.id, profession_code="fono",
            professional_status="approved", suspended=False,
        )
        version = ProfileVersion(
            id=uuid.uuid4(), professional_id=profile.id, version_number=1,
            status="approved", content={
                "display_name": "Pessoa Vivaion", "headline": "Fonoaudiologia",
                "about": "Apoio à comunicação e linguagem.", "city": "São Paulo", "state": "SP",
            },
        )
        db.add_all([account, profile, version])
        db.flush()
        profile.approved_version_id = version.id
        db.add(StudentAffiliation(
            account_id=account.id, issuer="https://student.vivaion.com.br",
            subject=str(uuid.uuid4()), status="active", last_event_id=str(uuid.uuid4()),
            source_changed_at=now,
        ))
        db.add(CommercialEntitlement(
            id=uuid.uuid4(), professional_id=profile.id, status="exemption_active",
            source="student_link", starts_at=now - timedelta(minutes=1),
            expires_at=now + timedelta(days=30),
        ))
        db.add(StudentProductBenefit(
            id=uuid.uuid4(), account_id=account.id, provider="vivaion_student",
            source_reference="a" * 64, product_type="curso_livre", status="active",
            purchased_at=now - timedelta(days=2), access_released_at=now - timedelta(days=2),
            benefit_fraction=1, source_changed_at=now, last_event_id=str(uuid.uuid4()),
            benefit_months=3, rule_version=1,
        ))
    result = client.post("/api/v1/public/search", json={}, headers=WRITE_HEADERS)
    assert result.status_code == 200
    assert result.json()["items"][0]["is_vivaion_student"] is True


def product_event_payload(*, event_type, subject, source_reference, product_type, purchased_at, changed_at, event_id=None):
    return {
        "event_id": str(event_id or uuid.uuid4()),
        "event_type": event_type,
        "issuer": "https://student.vivaion.com.br",
        "subject": str(subject),
        "source_reference": source_reference,
        "product_type": product_type,
        "purchased_at": purchased_at.isoformat(),
        "changed_at": changed_at.isoformat(),
    }


def test_student_course_completion_event_is_signature_checked_and_idempotent(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    secret = "c" * 40
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    subject = uuid.uuid4()
    account_id = uuid.uuid4()
    completed_at = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
    source_reference = hashlib.sha256(b"vivaion-student-certificate:v1:synthetic").hexdigest()
    event_id = uuid.uuid4()
    payload = {
        "event_id": str(event_id),
        "event_type": "student.conecta.course_completed",
        "issuer": "https://student.vivaion.com.br",
        "subject": str(subject),
        "source_reference": source_reference,
        "course_id": str(uuid.uuid4()),
        "search_topics": ["CAA", "comunicação alternativa"],
        "product_type": "formacao",
        "completed_at": completed_at.isoformat(),
        "changed_at": completed_at.isoformat(),
    }
    with Session(engine) as db, db.begin():
        account = Account(id=account_id, email_normalized="completion@example.test", status="active")
        db.add_all([
            account,
            ExternalIdentity(
                id=uuid.uuid4(), account_id=account_id,
                issuer="https://student.vivaion.com.br", subject=str(subject),
                provider="vivaion_student",
            ),
            StudentAffiliation(
                account_id=account_id, issuer="https://student.vivaion.com.br",
                subject=str(subject), status="active", last_event_id=str(uuid.uuid4()),
                source_changed_at=completed_at + timedelta(days=1),
            ),
            GamificationConfig(
                config_type="rule", config_key="historical-completion",
                version_number=1, status="published", title="Historical completion",
                payload={"event_key": "course.completed", "recipient": "actor", "points": 4},
                created_by="test", published_at=datetime.now(timezone.utc),
                effective_at=datetime.now(timezone.utc),
            ),
        ])

    first = signed_student_event(client, payload, secret=secret)
    assert first.status_code == 202
    assert first.json()["outcome"] == "course_completion_recorded"
    replay = signed_student_event(client, payload, secret=secret)
    assert replay.status_code == 202

    with Session(engine) as db:
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == str(event_id)))
        assert event is not None
        assert event.processing_status == "processed"
        completion = db.scalar(select(StudentCourseCompletion).where(StudentCourseCompletion.source_reference == source_reference))
        assert completion is not None
        assert completion.search_topics == ["CAA", "comunicação alternativa"]
        assert completion.student_course_id is not None
        assert db.query(ProviderEvent).filter_by(provider_event_id=str(event_id)).count() == 1
        points = db.query(GamificationPointEntry).filter_by(
            account_id=account_id, event_key="course.completed",
            source_reference=source_reference,
        ).all()
        assert len(points) == 1
        assert points[0].points_delta == 4
        assert points[0].award_snapshot["context"]["historical_reconciliation"] is True
        assert points[0].award_snapshot["context"]["historical_completion_at"] == completed_at.isoformat()

def test_student_product_benefits_sum_calendar_months_idempotently_and_revoke(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    subject = uuid.uuid4()
    account_id = uuid.uuid4()
    profile_id = uuid.uuid4()
    purchased_at = datetime(2026, 1, 31, 10, 0, tzinfo=timezone.utc)
    with Session(engine) as db, db.begin():
        account = Account(id=account_id, email_normalized="stacking@example.test", status="active")
        profile = ProfessionalProfile(
            id=profile_id, account_id=account_id, profession_code="fono",
            professional_status="approved", suspended=False,
        )
        version = ProfileVersion(
            id=uuid.uuid4(), professional_id=profile_id, version_number=1,
            status="approved", content={
                "display_name": "Aluno Vivaion", "headline": "Fonoaudiologia",
                "about": "Atendimento de linguagem.", "city": "Campinas", "state": "SP",
            },
        )
        db.add_all([account, profile, version])
        db.flush()
        profile.approved_version_id = version.id
        db.add_all([
            ExternalIdentity(
                id=uuid.uuid4(), account_id=account_id,
                issuer="https://student.vivaion.com.br", subject=str(subject),
                provider="vivaion_student",
            ),
            StudentAffiliation(
                account_id=account_id, issuer="https://student.vivaion.com.br",
                subject=str(subject), status="active", last_event_id=str(uuid.uuid4()),
                source_changed_at=purchased_at,
            ),
            BenefitRule(
                id=uuid.uuid4(), provider="vivaion_student",
                product_reference="pos_graduacao", benefit_type="exemption",
                duration_months=12, version=1, active=True,
            ),
            BenefitRule(
                id=uuid.uuid4(), provider="vivaion_student",
                product_reference="formacao", benefit_type="exemption",
                duration_months=6, version=1, active=True,
            ),
            BenefitRule(
                id=uuid.uuid4(), provider="vivaion_student",
                product_reference="curso_livre", benefit_type="exemption",
                duration_months=3, version=1, active=True,
            ),
        ])

    secret = "s" * 40
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    refs = [hashlib.sha256(f"purchase-{i}".encode()).hexdigest() for i in range(3)]
    product_types = ["pos_graduacao", "formacao", "curso_livre"]
    event_ids = [uuid.uuid4() for _ in refs]
    changed_at = purchased_at + timedelta(minutes=1)
    for ref, product_type, event_id in zip(refs, product_types, event_ids):
        response = signed_student_event(client, product_event_payload(
            event_type="student.conecta.product_granted", subject=subject,
            source_reference=ref, product_type=product_type,
            purchased_at=purchased_at, changed_at=changed_at, event_id=event_id,
        ), secret=secret)
        assert response.status_code == 202
        assert response.json()["outcome"] == "accepted" or response.json()["outcome"] == "benefit_updated"

    with Session(engine) as db:
        entitlement = db.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.professional_id == profile_id,
            CommercialEntitlement.source == "student_link",
        ))
        assert entitlement is not None
        assert entitlement.expires_at.replace(tzinfo=timezone.utc) == datetime(2028, 9, 7, 3, 0, tzinfo=timezone.utc)
        assert db.query(StudentProductBenefit).filter_by(account_id=account_id, status="active").count() == 3

    duplicate = signed_student_event(client, product_event_payload(
        event_type="student.conecta.product_granted", subject=subject,
        source_reference=refs[0], product_type=product_types[0],
        purchased_at=purchased_at, changed_at=changed_at, event_id=event_ids[0],
    ), secret=secret)
    assert duplicate.status_code == 202
    with Session(engine) as db:
        assert db.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.professional_id == profile_id,
            CommercialEntitlement.source == "student_link",
        )).expires_at.replace(tzinfo=timezone.utc) == datetime(2028, 9, 7, 3, 0, tzinfo=timezone.utc)

    revoked_at = changed_at + timedelta(days=1)
    revoke = signed_student_event(client, product_event_payload(
        event_type="student.conecta.product_revoked", subject=subject,
        source_reference=refs[1], product_type=product_types[1],
        purchased_at=purchased_at, changed_at=revoked_at,
    ), secret=secret)
    assert revoke.status_code == 202
    assert revoke.json()["outcome"] == "benefit_updated"
    with Session(engine) as db:
        remaining = db.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.professional_id == profile_id,
            CommercialEntitlement.source == "student_link",
        ))
        assert remaining.expires_at.replace(tzinfo=timezone.utc) == datetime(2028, 3, 7, 3, 0, tzinfo=timezone.utc)
        assert db.query(StudentProductBenefit).filter_by(account_id=account_id, status="active").count() == 2


def test_student_partial_refund_revokes_product_benefit_and_is_auditable(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    secret = "s" * 40
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    now = datetime.now(timezone.utc)
    import app.services.student_benefits as student_benefits
    monkeypatch.setattr(
        student_benefits, "LEGACY_STUDENT_BENEFIT_CUTOFF", now + timedelta(days=2),
    )
    subject = uuid.uuid4()
    account_id = uuid.uuid4()
    released_at = now - timedelta(days=180)
    source_reference = hashlib.sha256(b"partial-refund-purchase").hexdigest()
    with Session(engine) as db, db.begin():
        db.add_all([
            Account(id=account_id, email_normalized="refund@example.test", status="active"),
            ProfessionalProfile(
                id=uuid.uuid4(), account_id=account_id, profession_code="fono",
                professional_status="pending", suspended=False,
            ),
            ExternalIdentity(
                id=uuid.uuid4(), account_id=account_id,
                issuer="https://student.vivaion.com.br", subject=str(subject),
                provider="vivaion_student",
            ),
            StudentAffiliation(
                account_id=account_id, issuer="https://student.vivaion.com.br",
                subject=str(subject), status="active", last_event_id=str(uuid.uuid4()),
                source_changed_at=released_at,
            ),
            BenefitRule(
                id=uuid.uuid4(), provider="vivaion_student", product_reference="pos_graduacao",
                benefit_type="exemption", duration_months=12, version=1, active=True,
            ),
        ])

    grant = product_event_payload(
        event_type="student.conecta.product_granted", subject=subject,
        source_reference=source_reference, product_type="pos_graduacao",
        purchased_at=released_at, changed_at=released_at + timedelta(minutes=1),
    )
    first = signed_student_event(client, grant, secret=secret)
    assert first.status_code == 202
    with Session(engine) as db:
        original_expiry = db.scalar(select(CommercialEntitlement)).expires_at.replace(tzinfo=timezone.utc)
        assert original_expiry > now + timedelta(days=150)

    partial = product_event_payload(
        event_type="student.conecta.product_granted", subject=subject,
        source_reference=source_reference, product_type="pos_graduacao",
        purchased_at=released_at, changed_at=released_at + timedelta(days=181),
    )
    partial["benefit_fraction"] = "0.75"
    adjusted = signed_student_event(client, partial, secret=secret)
    assert adjusted.status_code == 202
    with Session(engine) as db:
        entitlement = db.scalar(select(CommercialEntitlement))
        product = db.scalar(select(StudentProductBenefit).where(StudentProductBenefit.source_reference == source_reference))
        assert product is not None and product.status == "revoked"
        assert entitlement.status == "revoked"
        entry = db.scalar(select(StudentBenefitLedgerEntry).where(StudentBenefitLedgerEntry.action == "revocation"))
        assert entry is not None and entry.consumed_seconds == 0  # Benefit starts at the future launch cutoff.
        assert entry.new_fraction == 0
        assert entry.effective_duration_seconds == entry.consumed_seconds

    revoked = product_event_payload(
        event_type="student.conecta.product_revoked", subject=subject,
        source_reference=source_reference, product_type="pos_graduacao",
        purchased_at=released_at, changed_at=released_at + timedelta(days=182),
    )
    full_reversal = signed_student_event(client, revoked, secret=secret)
    assert full_reversal.status_code == 202
    with Session(engine) as db:
        row = db.scalar(select(StudentProductBenefit).where(StudentProductBenefit.source_reference == source_reference))
        assert row.status == "revoked"
        entries = db.scalars(select(StudentBenefitLedgerEntry).order_by(StudentBenefitLedgerEntry.recorded_at, StudentBenefitLedgerEntry.action)).all()
        assert [entry.action for entry in entries] == ["grant", "revocation", "revocation"]
        assert entries[-1].consumed_seconds == entries[1].consumed_seconds == 0
        assert entries[-1].effective_duration_seconds == entries[-1].consumed_seconds
        assert db.scalar(select(CommercialEntitlement).where(CommercialEntitlement.source == "student_link")).status == "revoked"


def test_student_product_events_ignore_unlinked_and_out_of_order_updates(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    secret = "s" * 40
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    subject = uuid.uuid4()
    purchased_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    changed_at = purchased_at + timedelta(days=1)
    ref = hashlib.sha256(b"unlinked-purchase").hexdigest()
    with Session(engine) as db, db.begin():
        db.add(BenefitRule(
            id=uuid.uuid4(), provider="vivaion_student",
            product_reference="curso_livre", benefit_type="exemption",
            duration_months=3, version=1, active=True,
        ))
    response = signed_student_event(client, product_event_payload(
        event_type="student.conecta.product_granted", subject=subject,
        source_reference=ref, product_type="curso_livre",
        purchased_at=purchased_at, changed_at=changed_at,
    ), secret=secret)
    assert response.status_code == 202
    assert response.json()["outcome"] == "ignored_no_active_student_link"
    with Session(engine) as db:
        assert db.scalar(select(StudentProductBenefit)) is None


def test_student_product_stale_event_cannot_reverse_a_newer_purchase_state(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    secret = "s" * 40
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    subject = uuid.uuid4()
    account_id = uuid.uuid4()
    purchased_at = datetime(2026, 2, 1, tzinfo=timezone.utc)
    changed_at = purchased_at + timedelta(days=4)
    reference = hashlib.sha256(b"stale-event-purchase").hexdigest()
    with Session(engine) as db, db.begin():
        account = Account(id=account_id, email_normalized="stale@example.test", status="active")
        db.add_all([
            account,
            ExternalIdentity(
                id=uuid.uuid4(), account_id=account_id,
                issuer="https://student.vivaion.com.br", subject=str(subject),
                provider="vivaion_student",
            ),
            StudentAffiliation(
                account_id=account_id, issuer="https://student.vivaion.com.br",
                subject=str(subject), status="active", last_event_id=str(uuid.uuid4()),
                source_changed_at=purchased_at,
            ),
            BenefitRule(
                id=uuid.uuid4(), provider="vivaion_student",
                product_reference="curso_livre", benefit_type="exemption",
                duration_months=3, version=1, active=True,
            ),
        ])
    grant = signed_student_event(client, product_event_payload(
        event_type="student.conecta.product_granted", subject=subject,
        source_reference=reference, product_type="curso_livre",
        purchased_at=purchased_at, changed_at=changed_at,
    ), secret=secret)
    assert grant.json()["outcome"] == "benefit_updated"
    stale_revoke = signed_student_event(client, product_event_payload(
        event_type="student.conecta.product_revoked", subject=subject,
        source_reference=reference, product_type="curso_livre",
        purchased_at=purchased_at, changed_at=changed_at - timedelta(days=1),
    ), secret=secret)
    assert stale_revoke.json()["outcome"] == "ignored_stale_event"
    with Session(engine) as db:
        row = db.scalar(select(StudentProductBenefit).where(
            StudentProductBenefit.source_reference == reference,
        ))
        assert row.status == "active"
        assert row.source_changed_at.replace(tzinfo=timezone.utc) == changed_at


def test_document_upload_stays_quarantined_and_submission_is_blocked_without_scanner(setup_api, tmp_path, monkeypatch):
    import app.services.documents as documents_service
    engine, _mailer, client = setup_api
    monkeypatch.setattr("app.services.documents.shutil.which", lambda _name: None)
    monkeypatch.setenv("CONECTA_DOCUMENT_STORAGE", str(tmp_path / "private"))
    with Session(engine) as db, db.begin():
        add_fono_requirement(db)
        account = Account(id=uuid.uuid4(), email_normalized="quarantine@example.test", status="active")
        db.add(account)
        db.flush()
        session_token, csrf, _row = create_session(db, account.id)
    client.cookies.set("conecta_session", session_token)
    client.cookies.set("conecta_csrf", csrf)
    draft = client.put("/api/v1/professionals/draft", json={
        "profession_code": "fono", "display_name": "Dra. Exemplo",
        "headline": "Cuidado em fala e linguagem", "city": "São Paulo", "state": "SP",
        "about": "Atendimento acolhedor para comunicação e linguagem.",
    }, headers={**WRITE_HEADERS, "X-CSRF-Token": csrf})
    assert draft.status_code == 200
    version_id = draft.json()["version_id"]
    uploaded = client.post(
        f"/api/v1/professionals/documents?version_id={version_id}",
        content=b"%PDF-1.4\nfile",
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf, "Content-Type": "application/octet-stream"},
    )
    assert uploaded.status_code == 202
    assert uploaded.json()["scan_status"] == "quarantined"
    assert client.post("/api/v1/professionals/submit", json={}, headers={
        **WRITE_HEADERS, "X-CSRF-Token": csrf,
    }).status_code == 409
    with Session(engine) as db:
        doc = db.scalar(select(ProfessionalDocument))
        assert doc.scan_status == "quarantined"
        assert (tmp_path / "private" / doc.object_key).is_file()
    assert client.get(f"/api/v1/admin/documents/{doc.id}").status_code == 403


def test_profile_submission_requires_professional_evidence_not_only_public_photo(setup_api, tmp_path, monkeypatch):
    import app.product_app as product_app
    import app.services.documents as documents_service

    engine, _mailer, client = setup_api
    storage = tmp_path / "private"
    monkeypatch.setenv("CONECTA_DOCUMENT_STORAGE", str(storage))
    original_store = documents_service.store_private_document
    monkeypatch.setattr(product_app, "store_private_document", lambda data, *, storage_root:
        original_store(data, storage_root=storage_root, scanner=lambda _path: "clean"))
    with Session(engine) as db, db.begin():
        db.add(ProfessionalRequirement(
            id=uuid.uuid4(), profession_code="psicanalise", version=1,
            label="Psicanálise", classification="unregulated_activity",
            requirements={"requires_registration": False, "required_document_types": []},
            source_urls=[], active=True, created_by="test",
        ))
        account = Account(id=uuid.uuid4(), email_normalized="psychoanalyst@example.test", status="active")
        db.add(account)
        db.flush()
        session_token, csrf, _row = create_session(db, account.id)
    client.cookies.set("conecta_session", session_token)
    client.cookies.set("conecta_csrf", csrf)
    draft = client.put("/api/v1/professionals/draft", json={
        "profession_code": "psicanalise", "display_name": "Profissional em revisão",
        "headline": "Atendimento em psicanálise", "city": "São Paulo", "state": "SP",
        "about": "Perfil enviado para verificação humana.",
    }, headers={**WRITE_HEADERS, "X-CSRF-Token": csrf})
    assert draft.status_code == 200
    version_id = draft.json()["version_id"]
    image = b"\x89PNG\r\n\x1a\npublic-profile-photo"
    photo = client.post(
        f"/api/v1/professionals/documents?version_id={version_id}&document_type=profile_photo",
        content=image,
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf, "Content-Type": "application/octet-stream"},
    )
    assert photo.status_code == 202 and photo.json()["scan_status"] == "clean"
    blocked = client.post("/api/v1/professionals/submit", json={}, headers={
        **WRITE_HEADERS, "X-CSRF-Token": csrf,
    })
    assert blocked.status_code == 409
    assert "comprovação profissional" in blocked.json()["detail"].casefold()

    evidence = client.post(
        f"/api/v1/professionals/documents?version_id={version_id}&document_type=other",
        content=b"%PDF-1.4\nqualification evidence",
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf, "Content-Type": "application/octet-stream"},
    )
    assert evidence.status_code == 202 and evidence.json()["scan_status"] == "clean"
    submitted = client.post("/api/v1/professionals/submit", json={}, headers={
        **WRITE_HEADERS, "X-CSRF-Token": csrf,
    })
    assert submitted.status_code == 202 and submitted.json()["status"] == "pending_review"


def test_public_profession_catalog_exposes_alternative_evidence_rules(setup_api):
    engine, _mailer, client = setup_api
    with Session(engine) as db, db.begin():
        db.add(ProfessionalRequirement(
            id=uuid.uuid4(), profession_code="musicoterapia", version=1,
            label="Musicoterapia", classification="regulated_profession",
            requirements={"requires_registration": False, "required_document_types": [],
                          "required_document_any_of": ["diploma", "specialty_certificate", "other"]},
            source_urls=["https://example.test/law"], active=True, created_by="test",
        ))
    response = client.get("/api/v1/public/catalog")
    assert response.status_code == 200
    rule = next(item for item in response.json()["profession_requirements"] if item["code"] == "musicoterapia")
    assert rule["required_document_any_of"] == ["diploma", "specialty_certificate", "other"]


def test_profile_submission_enforces_one_of_legal_evidence_documents(setup_api, tmp_path, monkeypatch):
    import app.product_app as product_app
    import app.services.documents as documents_service

    engine, _mailer, client = setup_api
    storage = tmp_path / "private"
    monkeypatch.setenv("CONECTA_DOCUMENT_STORAGE", str(storage))
    original_store = documents_service.store_private_document
    monkeypatch.setattr(product_app, "store_private_document", lambda data, *, storage_root:
        original_store(data, storage_root=storage_root, scanner=lambda _path: "clean"))
    with Session(engine) as db, db.begin():
        db.add(ProfessionalRequirement(
            id=uuid.uuid4(), profession_code="musicoterapia", version=1,
            label="Musicoterapia", classification="regulated_profession",
            requirements={"requires_registration": False, "required_document_types": [],
                          "required_document_any_of": ["diploma", "specialty_certificate", "other"]},
            source_urls=["https://example.test/law"], active=True, created_by="test",
        ))
        account = Account(id=uuid.uuid4(), email_normalized="music-therapist@example.test", status="active")
        db.add(account)
        db.flush()
        session_token, csrf, _row = create_session(db, account.id)
    client.cookies.set("conecta_session", session_token)
    client.cookies.set("conecta_csrf", csrf)
    draft = client.put("/api/v1/professionals/draft", json={
        "profession_code": "musicoterapia", "display_name": "Profissional em revisão",
        "headline": "Musicoterapia", "city": "São Paulo", "state": "SP",
        "about": "Atendimento musicoterapêutico com comprovação de formação.",
    }, headers={**WRITE_HEADERS, "X-CSRF-Token": csrf})
    assert draft.status_code == 200
    version_id = draft.json()["version_id"]
    photo = client.post(
        f"/api/v1/professionals/documents?version_id={version_id}&document_type=profile_photo",
        content=b"\x89PNG\r\n\x1a\nprofile photo",
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf, "Content-Type": "application/octet-stream"},
    )
    assert photo.status_code == 202
    non_alternative_evidence = client.post(
        f"/api/v1/professionals/documents?version_id={version_id}&document_type=professional_registration",
        content=b"%PDF-1.4\nnot an accepted alternative route",
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf, "Content-Type": "application/octet-stream"},
    )
    assert non_alternative_evidence.status_code == 202
    blocked = client.post("/api/v1/professionals/submit", json={}, headers={
        **WRITE_HEADERS, "X-CSRF-Token": csrf,
    })
    assert blocked.status_code == 409
    assert "tipos de comprovação aceitos" in blocked.json()["detail"].casefold()

    evidence = client.post(
        f"/api/v1/professionals/documents?version_id={version_id}&document_type=specialty_certificate",
        content=b"%PDF-1.4\nqualification evidence",
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf, "Content-Type": "application/octet-stream"},
    )
    assert evidence.status_code == 202
    submitted = client.post("/api/v1/professionals/submit", json={}, headers={
        **WRITE_HEADERS, "X-CSRF-Token": csrf,
    })
    assert submitted.status_code == 202 and submitted.json()["status"] == "pending_review"


def test_clean_document_human_review_and_commercial_publication_gate(setup_api, tmp_path, monkeypatch):
    import app.product_app as product_app
    import app.services.documents as documents_service
    engine, _mailer, client = setup_api
    storage = tmp_path / "private"
    monkeypatch.setenv("CONECTA_DOCUMENT_STORAGE", str(storage))
    original_store = documents_service.store_private_document
    monkeypatch.setattr(product_app, "store_private_document", lambda data, *, storage_root:
        original_store(data, storage_root=storage_root, scanner=lambda _path: "clean"))
    with Session(engine) as db, db.begin():
        add_fono_requirement(db)
        account = Account(id=uuid.uuid4(), email_normalized="professional-clean@example.test", status="active")
        db.add(account)
        db.flush()
        session_token, csrf, _row = create_session(db, account.id)
    client.cookies.set("conecta_session", session_token)
    client.cookies.set("conecta_csrf", csrf)
    draft = client.put("/api/v1/professionals/draft", json={
        "profession_code": "fono", "display_name": "Dra. Exemplo",
        "headline": "Cuidado em fala e linguagem", "city": "São Paulo", "state": "SP",
        "about": "Atendimento acolhedor para comunicação e linguagem.",
    }, headers={**WRITE_HEADERS, "X-CSRF-Token": csrf})
    version_id = draft.json()["version_id"]
    uploaded = client.post(
        f"/api/v1/professionals/documents?version_id={version_id}",
        content=b"%PDF-1.4\nfile",
        headers={**WRITE_HEADERS, "X-CSRF-Token": csrf, "Content-Type": "application/octet-stream"},
    )
    assert uploaded.status_code == 202 and uploaded.json()["scan_status"] == "clean"
    profile_status = client.get("/api/v1/professionals/status")
    assert profile_status.status_code == 200
    listed_version = profile_status.json()["versions"][0]
    assert listed_version["version_id"] == version_id
    assert len(listed_version["documents"]) == 1
    assert listed_version["documents"][0]["scan_status"] == "clean"
    assert listed_version["documents"][0]["document_type"] == "other"
    submitted = client.post("/api/v1/professionals/submit", json={}, headers={
        **WRITE_HEADERS, "X-CSRF-Token": csrf,
    })
    assert submitted.status_code == 202 and submitted.json()["status"] == "pending_review"
    pending_id = submitted.json()["version_id"]
    with Session(engine) as db:
        doc = db.scalar(select(ProfessionalDocument))
        assert str(doc.profile_version_id) == pending_id
        doc_id = doc.id
    assert client.get("/api/v1/admin/reviews").status_code == 403

    with Session(engine) as db, db.begin():
        reviewer = Account(id=uuid.uuid4(), email_normalized="reviewer@example.test", status="active")
        db.add(reviewer)
        db.flush()
        db.add(StaffMembership(account_id=reviewer.id, role="reviewer", active=True))
        reviewer_token, reviewer_csrf, _row = create_session(db, reviewer.id)
    client.cookies.set("conecta_session", reviewer_token)
    client.cookies.set("conecta_csrf", reviewer_csrf)
    queue = client.get("/api/v1/admin/reviews")
    assert queue.status_code == 200 and queue.json()["items"][0]["version_id"] == pending_id
    download = client.get(f"/api/v1/admin/documents/{doc_id}")
    assert download.status_code == 200 and download.content.startswith(b"%PDF-")
    decision = client.post("/api/v1/admin/reviews/decision", json={
        "professional_id": queue.json()["items"][0]["professional_id"],
        "version_id": pending_id, "decision": "approved",
        "reason": "Documentação conferida pela equipe.",
    }, headers={**WRITE_HEADERS, "X-CSRF-Token": reviewer_csrf})
    assert decision.status_code == 200 and decision.json()["status"] == "approved"
    # Professional approval alone never bypasses the independent commercial gate.
    search = client.post("/api/v1/public/search", json={"query": "fono"}, headers=WRITE_HEADERS)
    assert search.status_code == 200 and search.json()["items"] == []
    with Session(engine) as db:
        assert db.scalar(select(AuditEvent).where(
            AuditEvent.action == "professional.review_decided"
        )) is not None


def test_private_document_removal_refuses_symlink_targets(tmp_path):
    from app.services.documents import remove_private_document
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    victim = root / ("a" * 32)
    victim.write_bytes(b"private")
    link = root / ("b" * 32)
    link.symlink_to(victim)
    remove_private_document(root, link.name)
    assert link.is_symlink()
    assert victim.read_bytes() == b"private"


@pytest.mark.parametrize(("return_code", "expected"), [(0, "clean"), (1, "rejected"), (2, "quarantined")])
def test_clamav_exit_status_fails_closed(monkeypatch, tmp_path, return_code, expected):
    import subprocess
    from app.services.documents import scan_private_file
    monkeypatch.setattr("app.services.documents.shutil.which", lambda name: "/usr/bin/clamscan" if name == "clamscan" else None)
    captured = {}
    def run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(command, return_code, b"", b"")
    monkeypatch.setattr("app.services.documents.subprocess.run", run)
    assert scan_private_file(tmp_path / "document") == expected
    assert captured["command"][0] == "/usr/bin/clamscan"
    assert "--max-filesize=9M" in captured["command"]
    assert captured["kwargs"]["timeout"] == 30


def test_clamdscan_streams_private_file(monkeypatch, tmp_path):
    import subprocess
    from app.services.documents import scan_private_file
    monkeypatch.setattr("app.services.documents.shutil.which", lambda name: "/usr/bin/clamdscan" if name == "clamdscan" else "/usr/bin/clamscan" if name == "clamscan" else None)
    captured = {}
    def run(command, **kwargs):
        captured["command"] = command
        return subprocess.CompletedProcess(command, 0, b"", b"")
    monkeypatch.setattr("app.services.documents.subprocess.run", run)
    assert scan_private_file(tmp_path / "private-document") == "clean"
    assert "--stream" in captured["command"]
    assert "--fdpass" not in captured["command"]


def test_production_signup_fails_closed_without_vivaion_identity(setup_api):
    engine, _mailer, _client = setup_api
    app = create_product_app(
        engine=engine, mailer=FakeMailer(),
        allowed_origins={"https://conecta.vivaion.com.br"},
        environment="production", secure_cookies=True,
    )
    with TestClient(app, base_url="https://conecta.vivaion.com.br") as client:
        status = client.get("/api/v1/auth/vivaion/status")
        assert status.status_code == 200
        assert status.json() == {"enabled": False, "signup_available": False}
        response = client.post(
            "/api/v1/auth/register",
            json={"email": "new-account@example.test", "password": "test-only-password-32-chars-long"},
            headers={"Origin": "https://conecta.vivaion.com.br", "X-Conecta-Request": "product"},
        )
        assert response.status_code == 503
        assert "identidade Vivaion" in response.json()["detail"]
    with Session(engine) as db:
        assert db.scalar(select(Account)) is None


def canonical_student_opt_in(*, event_id=None, issuer="https://identity.example.test", subject="opaque-subject-42", consented_at=None):
    return {
        "event_id": event_id or str(uuid.uuid4()),
        "event_type": "student.conecta.opted_in",
        "issuer": issuer,
        "subject": subject,
        "consent_version": "consent-v1",
        "consented_at": consented_at or datetime.now(timezone.utc).isoformat(),
    }


def canonical_student_revoke(*, event_id=None, issuer="https://identity.example.test", subject="opaque-subject-42", revoked_at=None):
    return {
        "event_id": event_id or str(uuid.uuid4()),
        "event_type": "student.conecta.revoked",
        "issuer": issuer,
        "subject": subject,
        "revoked_at": revoked_at or datetime.now(timezone.utc).isoformat(),
    }


def configure_canonical_hml(monkeypatch, *, issuer="https://identity.example.test", secret="canonical-hml-test-key-with-at-least-32-chars"):
    monkeypatch.setenv("VIVAION_CANONICAL_HML_EVENTS_ENABLED", "true")
    monkeypatch.setenv("VIVAION_CANONICAL_HML_ISSUER", issuer)
    monkeypatch.setenv("VIVAION_CANONICAL_HML_WEBHOOK_SECRET", secret)
    return secret


def configure_canonical_production(monkeypatch, *, issuer="https://production-identity.example.test",
                                   secret="canonical-production-test-key-with-at-least-32-chars"):
    monkeypatch.setenv("VIVAION_CANONICAL_PRODUCTION_EVENTS_ENABLED", "true")
    monkeypatch.setenv("VIVAION_CANONICAL_PRODUCTION_ISSUER", issuer)
    monkeypatch.setenv("VIVAION_CANONICAL_PRODUCTION_WEBHOOK_SECRET", secret)
    return secret


def production_student_client(engine, mailer):
    production_app = create_product_app(
        engine=engine, mailer=mailer, allowed_origins={"https://conecta.vivaion.com.br"},
        environment="production", secure_cookies=True,
    )
    return TestClient(production_app, base_url="https://conecta.vivaion.com.br")


def canonical_product_event(*, event_type, source_reference, product_type="curso_livre",
                            event_id=None, issuer="https://identity.example.test",
                            subject="opaque-subject-42", access_released_at=None, changed_at=None):
    changed_at = changed_at or datetime.now(timezone.utc)
    access_released_at = access_released_at or changed_at - timedelta(days=1)
    return {
        "event_id": str(event_id or uuid.uuid4()),
        "event_type": event_type,
        "issuer": issuer,
        "subject": subject,
        "source_reference": source_reference,
        "product_type": product_type,
        "access_released_at": access_released_at.isoformat(),
        "changed_at": changed_at.isoformat(),
    }


def seed_canonical_product_identity(engine, *, account_id=None, subject="opaque-subject-42", status="active",
                                    issuer="https://identity.example.test"):
    account_id = account_id or uuid.uuid4()
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        db.add_all([
            Account(id=account_id, email_normalized=f"{account_id}@example.test", status="active"),
            ExternalIdentity(
                id=uuid.uuid4(), account_id=account_id,
                issuer=issuer, subject=subject, provider="vivaion_oidc",
            ),
        ])
        if status is not None:
            db.add(StudentAffiliation(
                account_id=account_id, issuer=issuer, subject=subject,
                status=status, last_event_id=str(uuid.uuid4()), source_changed_at=now,
            ))
        db.add(BenefitRule(
            id=uuid.uuid4(), provider="vivaion_student", product_reference="curso_livre",
            benefit_type="exemption", duration_months=3, version=1, active=True,
        ))
    return account_id


def test_canonical_hml_product_grant_revoke_and_replay_update_only_linked_account(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    secret = configure_canonical_hml(monkeypatch)
    account_id = seed_canonical_product_identity(engine)
    source_reference = hashlib.sha256(b"canonical-product-fixture").hexdigest()
    purchased_at = datetime.now(timezone.utc) - timedelta(days=1)
    grant = canonical_product_event(
        event_type="student.conecta.product_granted", source_reference=source_reference,
        access_released_at=purchased_at, changed_at=purchased_at + timedelta(minutes=1),
    )

    first = signed_student_event(client, grant, secret=secret)
    assert first.status_code == 202
    assert first.json()["outcome"] == "benefit_updated"
    assert signed_student_event(client, grant, secret=secret).json() == {
        "accepted": True, "outcome": "duplicate", "original_outcome": "benefit_updated",
    }
    conflict = {**grant, "product_type": "formacao"}
    assert signed_student_event(client, conflict, secret=secret).status_code == 409

    revoke = canonical_product_event(
        event_type="student.conecta.product_revoked", source_reference=source_reference,
        access_released_at=purchased_at, changed_at=purchased_at + timedelta(days=1),
    )
    revoked = signed_student_event(client, revoke, secret=secret)
    assert revoked.status_code == 202 and revoked.json()["outcome"] == "benefit_updated"
    assert signed_student_event(client, revoke, secret=secret).json() == {
        "accepted": True, "outcome": "duplicate", "original_outcome": "benefit_updated",
    }
    with Session(engine) as db:
        benefit = db.scalar(select(StudentProductBenefit).where(
            StudentProductBenefit.account_id == account_id,
            StudentProductBenefit.source_reference == source_reference,
        ))
        assert benefit is not None and benefit.status == "revoked"
        assert benefit.last_event_id == revoke["event_id"]
        assert db.scalar(select(StudentBenefitLedgerEntry).where(
            StudentBenefitLedgerEntry.source_reference == source_reference,
            StudentBenefitLedgerEntry.action == "grant",
        )) is not None
        assert db.query(StudentBenefitLedgerEntry).filter_by(
            source_reference=source_reference, action="revocation",
        ).count() == 1
        assert db.query(ExternalIdentity).count() == 1
        assert db.query(StudentAffiliation).count() == 1


def test_canonical_hml_product_requires_dedicated_key_gate_and_pinned_issuer(setup_api, monkeypatch):
    _engine, _mailer, client = setup_api
    payload = canonical_product_event(
        event_type="student.conecta.product_granted",
        source_reference=hashlib.sha256(b"canonical-product-auth").hexdigest(),
    )
    legacy_secret = "legacy-product-test-key-with-at-least-32-chars"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", legacy_secret)
    monkeypatch.delenv("VIVAION_CANONICAL_HML_EVENTS_ENABLED", raising=False)
    assert signed_student_event(client, payload, secret=legacy_secret).status_code == 503

    secret = configure_canonical_hml(monkeypatch)
    assert signed_student_event(client, payload, secret=legacy_secret).status_code == 401
    wrong_issuer = {**payload, "issuer": "https://wrong-issuer.example.test"}
    assert signed_student_event(client, wrong_issuer, secret=secret).status_code == 401


def test_canonical_hml_product_never_provisions_missing_identity_or_affiliation(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    secret = configure_canonical_hml(monkeypatch)
    source_reference = hashlib.sha256(b"canonical-no-provision").hexdigest()
    payload = canonical_product_event(
        event_type="student.conecta.product_granted", source_reference=source_reference,
    )
    missing = signed_student_event(client, payload, secret=secret)
    assert missing.status_code == 202 and missing.json()["outcome"] == "ignored_no_active_student_link"
    with Session(engine) as db:
        assert db.query(Account).count() == 0
        assert db.query(ExternalIdentity).count() == 0
        assert db.query(StudentAffiliation).count() == 0
        assert db.query(StudentProductBenefit).count() == 0

    account_id = seed_canonical_product_identity(engine, subject="opaque-without-affiliation", status=None)
    unlinked_payload = canonical_product_event(
        event_type="student.conecta.product_granted", source_reference=hashlib.sha256(b"no-affiliation").hexdigest(),
        subject="opaque-without-affiliation",
    )
    unlinked = signed_student_event(client, unlinked_payload, secret=secret)
    assert unlinked.status_code == 202 and unlinked.json()["outcome"] == "ignored_no_active_student_link"
    with Session(engine) as db:
        assert db.get(Account, account_id) is not None
        assert db.query(ExternalIdentity).count() == 1
        assert db.query(StudentAffiliation).count() == 0
        assert db.query(StudentProductBenefit).count() == 0


def test_canonical_hml_opt_in_links_only_exact_oidc_identity_and_replays_idempotently(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = configure_canonical_hml(monkeypatch)
    account_id = uuid.uuid4()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="oidc@example.test", status="active"))
        db.add(ExternalIdentity(
            id=uuid.uuid4(), account_id=account_id,
            issuer="https://identity.example.test", subject="opaque-subject-42", provider="vivaion_oidc",
        ))
    payload = canonical_student_opt_in()
    response = signed_student_event(client, payload, secret=secret)
    assert response.status_code == 202
    assert response.json()["outcome"] == "canonical_identity_linked"
    assert signed_student_event(client, payload, secret=secret).json() == {
        "accepted": True, "outcome": "duplicate", "original_outcome": "canonical_identity_linked",
    }
    assert mailer.password_setup == []
    with Session(engine) as db:
        affiliation = db.get(StudentAffiliation, account_id)
        assert affiliation is not None and affiliation.subject == "opaque-subject-42"
        assert db.query(Account).count() == 1
        assert db.query(ExternalIdentity).count() == 1


def test_canonical_hml_requires_its_own_default_off_key_and_pinned_issuer(setup_api, monkeypatch):
    _engine, _mailer, client = setup_api
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", "legacy-generic-webhook-key-with-at-least-32-chars")
    monkeypatch.delenv("VIVAION_CANONICAL_HML_EVENTS_ENABLED", raising=False)
    assert signed_student_event(client, canonical_student_opt_in(), secret="legacy-generic-webhook-key-with-at-least-32-chars").status_code == 503
    secret = configure_canonical_hml(monkeypatch)
    wrong_issuer = canonical_student_opt_in(issuer="https://other-issuer.example.test")
    assert signed_student_event(client, wrong_issuer, secret=secret).status_code == 401
    assert signed_student_event(client, canonical_student_opt_in(), secret=secret, signature_override="0" * 64).status_code == 401


def test_canonical_hml_configuration_rejects_legacy_issuer_or_shared_key(setup_api, monkeypatch):
    engine, mailer, _client = setup_api
    monkeypatch.setenv("VIVAION_CANONICAL_HML_EVENTS_ENABLED", "true")
    monkeypatch.setenv("VIVAION_CANONICAL_HML_ISSUER", "https://student.vivaion.com.br")
    monkeypatch.setenv("VIVAION_CANONICAL_HML_WEBHOOK_SECRET", "same-key-with-at-least-32-characters")
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", "same-key-with-at-least-32-characters")
    with pytest.raises(RuntimeError, match="distinct issuer and dedicated signing key"):
        create_product_app(engine=engine, mailer=mailer, allowed_origins={ORIGIN}, environment="test")


def test_canonical_hml_configuration_rejects_production_key_reuse(setup_api, monkeypatch):
    engine, mailer, _client = setup_api
    shared_secret = "shared-hml-production-key-with-at-least-32-chars"
    configure_canonical_hml(monkeypatch, secret=shared_secret)
    monkeypatch.setenv("VIVAION_CANONICAL_PRODUCTION_WEBHOOK_SECRET", shared_secret)
    with pytest.raises(RuntimeError, match="distinct issuer and dedicated signing key"):
        create_product_app(engine=engine, mailer=mailer, allowed_origins={ORIGIN}, environment="test")


def test_canonical_hml_configuration_rejects_production_issuer_reuse(setup_api, monkeypatch):
    engine, mailer, _client = setup_api
    issuer = "https://shared-hml-production-issuer.example.test"
    configure_canonical_hml(monkeypatch, issuer=issuer)
    monkeypatch.setenv("VIVAION_CANONICAL_PRODUCTION_ISSUER", issuer)
    with pytest.raises(RuntimeError, match="distinct issuer and dedicated signing key"):
        create_product_app(engine=engine, mailer=mailer, allowed_origins={ORIGIN}, environment="test")


def test_canonical_hml_receiver_stays_closed_in_production(setup_api, monkeypatch):
    engine, mailer, _client = setup_api
    secret = configure_canonical_hml(monkeypatch)
    production_app = create_product_app(
        engine=engine,
        mailer=mailer,
        allowed_origins={"https://conecta.vivaion.com.br"},
        environment="production",
        secure_cookies=True,
    )
    with TestClient(production_app, base_url="https://conecta.vivaion.com.br") as client:
        response = signed_student_event(client, canonical_student_opt_in(), secret=secret)
    assert response.status_code == 503


def test_canonical_production_gate_defaults_off_even_when_hml_is_enabled(setup_api, monkeypatch):
    engine, mailer, _client = setup_api
    hml_secret = configure_canonical_hml(monkeypatch)
    monkeypatch.delenv("VIVAION_CANONICAL_PRODUCTION_EVENTS_ENABLED", raising=False)
    monkeypatch.delenv("VIVAION_CANONICAL_PRODUCTION_ISSUER", raising=False)
    monkeypatch.delenv("VIVAION_CANONICAL_PRODUCTION_WEBHOOK_SECRET", raising=False)
    with production_student_client(engine, mailer) as client:
        response = signed_student_event(client, canonical_student_opt_in(), secret=hml_secret)
    assert response.status_code == 503


def test_canonical_production_product_grant_and_revoke_update_only_prelinked_account(setup_api, monkeypatch):
    engine, mailer, _client = setup_api
    secret = configure_canonical_production(monkeypatch)
    issuer = "https://production-identity.example.test"
    account_id = seed_canonical_product_identity(engine, issuer=issuer)
    source_reference = hashlib.sha256(b"canonical-production-product-fixture").hexdigest()
    released_at = datetime.now(timezone.utc) - timedelta(days=1)
    grant = canonical_product_event(
        event_type="student.conecta.product_granted", source_reference=source_reference,
        issuer=issuer, access_released_at=released_at, changed_at=released_at + timedelta(minutes=1),
    )
    revoke = canonical_product_event(
        event_type="student.conecta.product_revoked", source_reference=source_reference,
        issuer=issuer, access_released_at=released_at, changed_at=released_at + timedelta(days=1),
    )
    with production_student_client(engine, mailer) as client:
        granted = signed_student_event(client, grant, secret=secret)
        assert granted.status_code == 202 and granted.json()["outcome"] == "benefit_updated"
        revoked = signed_student_event(client, revoke, secret=secret)
        assert revoked.status_code == 202 and revoked.json()["outcome"] == "benefit_updated"
    with Session(engine) as db:
        benefit = db.scalar(select(StudentProductBenefit).where(
            StudentProductBenefit.account_id == account_id,
            StudentProductBenefit.source_reference == source_reference,
        ))
        assert benefit is not None and benefit.status == "revoked"
        assert db.query(Account).count() == 1
        assert db.query(ExternalIdentity).count() == 1
        assert db.query(StudentAffiliation).count() == 1


def test_canonical_production_rejects_wrong_key_and_unpinned_issuer(setup_api, monkeypatch):
    engine, mailer, _client = setup_api
    secret = configure_canonical_production(monkeypatch)
    payload = canonical_student_opt_in(issuer="https://production-identity.example.test")
    with production_student_client(engine, mailer) as client:
        assert signed_student_event(client, payload, secret="wrong-production-key-with-at-least-32-chars").status_code == 401
        wrong_issuer = {**payload, "issuer": "https://wrong-production-issuer.example.test"}
        assert signed_student_event(client, wrong_issuer, secret=secret).status_code == 401


def test_canonical_production_key_is_isolated_from_hml_and_legacy(setup_api, monkeypatch):
    engine, mailer, _client = setup_api
    hml_secret = configure_canonical_hml(monkeypatch)
    production_secret = configure_canonical_production(monkeypatch)
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", "legacy-production-key-with-at-least-32-chars")
    payload = canonical_student_opt_in(issuer="https://production-identity.example.test")
    with production_student_client(engine, mailer) as client:
        assert signed_student_event(client, payload, secret=hml_secret).status_code == 401
        assert signed_student_event(client, payload, secret="legacy-production-key-with-at-least-32-chars").status_code == 401
        assert signed_student_event(client, payload, secret=production_secret).status_code == 202

    monkeypatch.setenv("VIVAION_CANONICAL_HML_WEBHOOK_SECRET", production_secret)
    with pytest.raises(RuntimeError, match="distinct issuer and dedicated signing key"):
        production_student_client(engine, mailer)


def test_canonical_hml_revocation_uses_opaque_identity_and_blocks_stale_opt_in(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = configure_canonical_hml(monkeypatch)
    revoked_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    revocation = canonical_student_revoke(revoked_at=revoked_at.isoformat())
    account_id = uuid.uuid4()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="oidc@example.test", status="active"))
        db.add(ExternalIdentity(
            id=uuid.uuid4(), account_id=account_id,
            issuer="https://identity.example.test", subject="opaque-subject-42", provider="vivaion_oidc",
        ))
        db.add(StudentAffiliation(
            account_id=account_id, issuer="https://identity.example.test", subject="opaque-subject-42",
            status="active", last_event_id=str(uuid.uuid4()), source_changed_at=revoked_at - timedelta(minutes=1),
        ))

    response = signed_student_event(client, revocation, secret=secret)
    assert response.status_code == 202
    assert response.json()["outcome"] == "accepted"
    assert signed_student_event(client, revocation, secret=secret).json() == {
        "accepted": True, "outcome": "duplicate", "original_outcome": "accepted",
    }

    stale_opt_in = canonical_student_opt_in(consented_at=(revoked_at - timedelta(seconds=1)).isoformat())
    stale_response = signed_student_event(client, stale_opt_in, secret=secret)
    assert stale_response.status_code == 202
    assert stale_response.json()["outcome"] == "ignored_revoked_student_opt_in"
    assert signed_student_event(client, stale_opt_in, secret=secret).json() == {
        "accepted": True, "outcome": "duplicate", "original_outcome": "ignored_revoked_student_opt_in",
    }
    with Session(engine) as db:
        affiliation = db.get(StudentAffiliation, account_id)
        assert affiliation is not None and affiliation.status == "revoked"

    fresh_opt_in = canonical_student_opt_in(consented_at=(revoked_at + timedelta(seconds=1)).isoformat())
    fresh_response = signed_student_event(client, fresh_opt_in, secret=secret)
    assert fresh_response.status_code == 202
    assert fresh_response.json()["outcome"] == "canonical_identity_linked"
    with Session(engine) as db:
        affiliation = db.get(StudentAffiliation, account_id)
        assert affiliation is not None and affiliation.status == "active"
        assert db.query(Account).count() == 1
    assert mailer.password_setup == []


def test_canonical_hml_unknown_identity_never_creates_or_links_account(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = configure_canonical_hml(monkeypatch)
    with Session(engine) as db, db.begin():
        db.add(Account(id=uuid.uuid4(), email_normalized="same-email@example.test", status="active"))
    payload = canonical_student_opt_in()
    response = signed_student_event(client, payload, secret=secret)
    assert response.status_code == 202
    assert response.json()["outcome"] == "manual_link_required"
    assert signed_student_event(client, payload, secret=secret).json() == {
        "accepted": True, "outcome": "duplicate", "original_outcome": "manual_link_required",
    }
    assert mailer.password_setup == []
    with Session(engine) as db:
        assert db.query(Account).count() == 1
        assert db.query(ExternalIdentity).count() == 0
        assert db.query(StudentAffiliation).count() == 0


def test_canonical_hml_historical_event_has_no_replay_disposition(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    secret = configure_canonical_hml(monkeypatch)
    payload = canonical_student_opt_in()
    assert signed_student_event(client, payload, secret=secret).status_code == 202
    with Session(engine) as db, db.begin():
        stored = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == payload["event_id"]))
        historical_data = dict(stored.normalized_data)
        del historical_data["original_outcome"]
        stored.normalized_data = historical_data

    assert signed_student_event(client, payload, secret=secret).json() == {
        "accepted": True, "outcome": "duplicate",
    }


def test_canonical_hml_blocks_legacy_account_provisioning_but_keeps_legacy_withdrawal(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    legacy_secret = "test-vivaion-webhook-secret-at-least-32-chars"
    configure_canonical_hml(monkeypatch)
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", legacy_secret)
    legacy_subject = str(uuid.uuid4())
    legacy_opt_in = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
        "issuer": "https://student.vivaion.com.br", "subject": legacy_subject,
        "email": "must-not-provision@example.test", "email_verified": False,
        "consent_version": "consent-v1", "consented_at": datetime.now(timezone.utc).isoformat(),
    }
    blocked = signed_student_event(client, legacy_opt_in, secret=legacy_secret)
    assert blocked.status_code == 409
    with Session(engine) as db:
        assert db.scalar(select(Account)) is None
        assert db.scalar(select(ProviderEvent)) is None

    account_id = uuid.uuid4()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="legacy-linked@example.test", status="active"))
        db.add(ExternalIdentity(
            id=uuid.uuid4(), account_id=account_id, issuer="https://student.vivaion.com.br",
            subject=legacy_subject, provider="vivaion_student",
        ))
        db.add(StudentAffiliation(
            account_id=account_id, issuer="https://student.vivaion.com.br", subject=legacy_subject,
            status="active", last_event_id=str(uuid.uuid4()),
            source_changed_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        ))
    legacy_revoke = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.revoked",
        "issuer": "https://student.vivaion.com.br", "subject": legacy_subject,
        "revoked_at": datetime.now(timezone.utc).isoformat(),
    }
    withdrawn = signed_student_event(client, legacy_revoke, secret=legacy_secret)
    assert withdrawn.status_code == 202
    with Session(engine) as db:
        assert db.get(StudentAffiliation, account_id).status == "revoked"
