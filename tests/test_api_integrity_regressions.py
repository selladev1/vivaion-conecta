"""Local synthetic regression checks for administrative mutations and reviewed discovery fields."""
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
    Account, AuditEvent, Base, CommercialEntitlement, CommercialSubscription,
    CommercialSubscriptionOperation, DashboardAdminRequest,
    ProfessionalDocument, ProfessionalProfile, ProfessionalRequirement, ProfileVersion,
    StaffMembership,
)
from app.product_app import create_product_app
from app.services.auth import create_session

ORIGIN = "http://testserver"
ADMIN_TEST_KEY = "synthetic-admin-integrity-test-key-not-a-credential"
WRITE_HEADERS = {"Origin": ORIGIN, "X-Conecta-Request": "product"}


def admin_headers(method, path, body=b"", permission="conecta:reviews:read", request_id=None,
                  reviewer_conecta_account=None, actor_id=None):
    request_id = request_id or str(uuid.uuid4())
    actor = actor_id or str(uuid.UUID(int=101))
    timestamp = str(int(time.time()))
    canonical = "\n".join((timestamp, request_id, method, path, hashlib.sha256(body).hexdigest(), actor, permission))
    if path == "/api/v1/admin/reviews/decision" and reviewer_conecta_account is not None:
        canonical += "\nreviewer_conecta_account=" + reviewer_conecta_account
    return {
        "Content-Type": "application/json",
        "X-Conecta-Dashboard-Timestamp": timestamp,
        "X-Conecta-Dashboard-Request-Id": request_id,
        "X-Conecta-Dashboard-Actor": actor,
        "X-Conecta-Dashboard-Permission": permission,
        "X-Conecta-Dashboard-Signature": hmac.new(ADMIN_TEST_KEY.encode(), canonical.encode(), hashlib.sha256).hexdigest(),
        **({"X-Conecta-Dashboard-Reviewer-Conecta-Account": reviewer_conecta_account}
           if reviewer_conecta_account is not None else {}),
    }


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", ADMIN_TEST_KEY)
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("CONECTA_DOCUMENT_STORAGE", str(root))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    with TestClient(app, base_url=ORIGIN) as client:
        yield engine, client, root
    engine.dispose()


def seed_professional(engine, root, *, scan_status="quarantined", published=False, eligible=False):
    account_id, profile_id, version_id, document_id = [uuid.uuid4() for _ in range(4)]
    content = {
        "profession_code": "fono", "display_name": "Pessoa sintética",
        "headline": "Perfil de homologação sintética", "city": "Curitiba", "state": "PR",
        "about": "Descrição sintética de atendimento profissional para testes.",
        "education": "Formação sintética", "experience": "Experiência sintética",
        "modes": ["online"], "audiences": ["crianca"], "topics": ["linguagem"],
        "accepting": True, "public_contact_whatsapp": "+5541999990000",
        "public_contact_consent": True, "public_photo_consent": False,
    }
    document_data = b"%PDF-1.4 synthetic document for local tests"
    object_key = uuid.uuid4().hex
    (root / object_key).write_bytes(document_data)
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized=f"synthetic-{account_id}@example.test", status="active"))
        db.flush()
        profile = ProfessionalProfile(id=profile_id, account_id=account_id, profession_code="fono",
                                      professional_status="approved" if published else "pending")
        db.add(profile)
        db.flush()
        db.add(ProfileVersion(id=version_id, professional_id=profile_id, version_number=1, content=content,
                              status="approved" if published else "pending_review",
                              submitted_at=datetime.now(timezone.utc)))
        db.flush()
        if published:
            profile.approved_version_id = version_id
        db.add(ProfessionalDocument(id=document_id, profile_version_id=version_id, object_key=object_key,
                                   sha256=hashlib.sha256(document_data).hexdigest(), media_type="application/pdf",
                                   size_bytes=len(document_data), document_type="diploma", scan_status=scan_status))
        if eligible:
            db.add(CommercialEntitlement(professional_id=profile_id, status="exemption_active", source="manual",
                                         starts_at=datetime.now(timezone.utc) - timedelta(days=1),
                                         expires_at=datetime.now(timezone.utc) + timedelta(days=30)))
    return account_id, profile_id, version_id, document_id, object_key


def test_rescan_cookie_mutation_requires_csrf(api, monkeypatch):
    engine, client, root = api
    _, _, _, document_id, _ = seed_professional(engine, root)
    monkeypatch.setattr("app.product_app.scan_private_file", lambda _path: "quarantined")
    with Session(engine) as db, db.begin():
        actor = Account(id=uuid.uuid4(), email_normalized="reviewer@example.test", status="active")
        db.add(actor)
        db.flush()
        db.add(StaffMembership(account_id=actor.id, role="reviewer", active=True))
        session_cookie, csrf, _ = create_session(db, actor.id)
    client.cookies.set("conecta_session", session_cookie)
    client.cookies.set("conecta_csrf", csrf)
    path = f"/api/v1/admin/documents/{document_id}/rescan"
    rejected = client.post(path, json={}, headers=WRITE_HEADERS)
    assert rejected.status_code == 403
    assert client.post(path, json={}, headers={**WRITE_HEADERS, "X-CSRF-Token": csrf}).status_code == 200
    with Session(engine) as db:
        assert len(db.scalars(select(AuditEvent).where(AuditEvent.action == "professional.document_rescanned")).all()) == 1


def test_rescan_signed_mutation_rejects_replay_even_if_scanner_stays_unavailable(api, monkeypatch):
    engine, client, root = api
    _, _, _, document_id, _ = seed_professional(engine, root)
    monkeypatch.setattr("app.product_app.scan_private_file", lambda _path: "quarantined")
    path = f"/api/v1/admin/documents/{document_id}/rescan"
    request_id = str(uuid.uuid4())
    headers = admin_headers("POST", path, b"{}", "conecta:reviews:write", request_id)
    assert client.post(path, content=b"{}", headers=headers).status_code == 200
    assert client.post(path, content=b"{}", headers=headers).status_code == 409
    with Session(engine) as db:
        assert db.scalar(select(DashboardAdminRequest).where(DashboardAdminRequest.request_id == request_id)) is not None
        event = db.scalar(select(AuditEvent).where(AuditEvent.action == "professional.document_rescanned"))
        assert event.details["dashboard_request_id"] == request_id


def test_document_download_refuses_bytes_changed_after_clean_scan(api):
    engine, client, root = api
    _, _, _, document_id, object_key = seed_professional(engine, root, scan_status="clean")
    path = f"/api/v1/admin/documents/{document_id}"
    valid = client.get(path, headers=admin_headers("GET", path))
    assert valid.status_code == 200
    original = (root / object_key).read_bytes()
    (root / object_key).write_bytes(b"!" + original[1:])
    invalid = client.get(path, headers=admin_headers("GET", path))
    assert invalid.status_code == 409
    assert b"synthetic document" not in invalid.content


def test_admin_review_contains_all_fields_that_can_be_published(api):
    engine, client, root = api
    seed_professional(engine, root, scan_status="clean")
    path = "/api/v1/admin/reviews"
    response = client.get(path, headers=admin_headers("GET", path))
    assert response.status_code == 200
    preview = response.json()["items"][0]["public_profile"]
    assert preview["education"] == "Formação sintética"
    assert preview["experience"] == "Experiência sintética"
    assert preview["topics"] == ["linguagem"]
    assert preview["audiences"] == ["crianca"]
    assert preview["modes"] == ["online"]
    assert preview["accepting"] is True
    assert preview["public_contact_consent"] is True


def test_admin_professionals_distinguishes_approval_from_publication(api):
    engine, client, root = api
    _, hidden_id, _, _, _ = seed_professional(engine, root, scan_status="clean", published=True)
    _, visible_id, _, _, _ = seed_professional(engine, root, scan_status="clean", published=True, eligible=True)
    path = "/api/v1/admin/professionals"
    response = client.get(path, headers=admin_headers("GET", path))
    assert response.status_code == 200
    rows = {row["professional_id"]: row for row in response.json()["items"]}
    assert rows[str(hidden_id)]["professional_status"] == "approved"
    assert rows[str(hidden_id)]["publicly_visible"] is False
    assert rows[str(hidden_id)]["commercial_eligible"] is False
    assert rows[str(visible_id)]["publicly_visible"] is True
    assert rows[str(visible_id)]["commercial_eligible"] is True
    assert client.get(f"/api/v1/public/professionals/{hidden_id}").status_code == 404
    assert client.get(f"/api/v1/public/professionals/{visible_id}").status_code == 200


def test_discovery_fields_are_validated_saved_privately_and_shown_in_catalog(api):
    engine, client, _ = api
    with Session(engine) as db, db.begin():
        account = Account(id=uuid.uuid4(), email_normalized="draft@example.test", status="active")
        db.add(account)
        db.add(ProfessionalRequirement(profession_code="fono", version=1, label="Fonoaudiologia",
                                      classification="regulated_profession", requirements={},
                                      source_urls=[], active=True, created_by="synthetic"))
        db.flush()
        cookie, csrf, _ = create_session(db, account.id)
    client.cookies.set("conecta_session", cookie)
    client.cookies.set("conecta_csrf", csrf)
    payload = {
        "profession_code": "fono", "display_name": "Perfil sintético",
        "headline": "Atendimento em cenário sintético", "city": "Curitiba", "state": "PR",
        "about": "Texto sintético para avaliação de preenchimento do perfil.",
        "modes": ["online", "online"], "audiences": ["crianca"], "topics": ["linguagem"], "accepting": True,
    }
    headers = {**WRITE_HEADERS, "X-CSRF-Token": csrf}
    created = client.put("/api/v1/professionals/draft", json=payload, headers=headers)
    assert created.status_code == 200
    assert created.json()["content"]["modes"] == ["online"]
    assert created.json()["content"]["topics"] == ["linguagem"]
    assert client.get(f"/api/v1/public/professionals/{created.json()['professional_id']}").status_code == 404
    catalog = client.get("/api/v1/public/catalog").json()
    assert catalog["topics"]["linguagem"] == "Linguagem infantil"
    for field, bad in (("modes", ["inventado"]), ("audiences", ["inventado"]), ("topics", ["inventado"])):
        rejected = client.put("/api/v1/professionals/draft", json={**payload, field: bad}, headers=headers)
        assert rejected.status_code == 422


def test_integration_indicators_do_not_mix_student_with_latest_payment_event(api, monkeypatch):
    from app.db.models import ProviderEvent

    engine, client, _ = api
    for key in ("APPMAX_SANDBOX_CLIENT_ID", "APPMAX_SANDBOX_CLIENT_SECRET",
                "APPMAX_SANDBOX_SITE_ID", "APPMAX_SANDBOX_APP_ID",
                "CONECTA_APPMAX_BENEFIT_SYNC_ENABLED"):
        monkeypatch.delenv(key, raising=False)
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        db.add(ProviderEvent(
            provider="vivaion_student", provider_event_id=str(uuid.uuid4()), payload_sha256="a" * 64,
            normalized_data={"event_type": "student.conecta.course_completed"},
            processing_status="processed", received_at=now - timedelta(days=1), processed_at=now - timedelta(days=1),
        ))
        db.add(ProviderEvent(
            provider="appmax", provider_event_id="b" * 64, payload_sha256="c" * 64,
            normalized_data={"event": "subscription_charge_failed"},
            processing_status="received", received_at=now,
        ))
    path = "/api/v1/admin/events"
    response = client.get(path, headers=admin_headers("GET", path, permission="conecta:admin:read"))
    assert response.status_code == 200
    body = response.json()
    assert body["integration"]["last_event_type"] == "student.conecta.course_completed"
    assert body["integration"]["consent_backfill_status"] == "requires_student_source"
    assert body["billing_integration"]["status"] == "awaiting_provider_configuration"
    assert body["billing_integration"]["entitlements_automated"] is False
    assert body["billing_integration"]["benefit_sync_enabled"] is False
    assert body["billing_integration"]["unlinked_events"] == 1


def test_eduzz_readiness_is_reported_separately_from_appmax(api, monkeypatch):
    from app.db.models import ProviderEvent

    engine, client, _root = api
    monkeypatch.setattr("app.product_app.eduzz_ingress_health_status", lambda: "healthy")
    monkeypatch.setattr("app.product_app.eduzz_relay_health_status", lambda: "healthy")
    for key in ("CONECTA_EDUZZ_WEBHOOK_SECRET", "CONECTA_EDUZZ_ACCESS_TOKEN", "CONECTA_EDUZZ_CHECKOUT_URL"):
        monkeypatch.delenv(key, raising=False)
    with Session(engine) as db, db.begin():
        db.add(ProviderEvent(
            provider="eduzz", provider_event_id="synthetic-eduzz-readiness", payload_sha256="e" * 64,
            normalized_data={"event": "myeduzz.contract_updated", "product_id": "3161694"},
            processing_status="received", received_at=datetime.now(timezone.utc),
        ))
    path = "/api/v1/admin/events"
    response = client.get(path, headers=admin_headers("GET", path, permission="conecta:admin:read"))
    assert response.status_code == 200
    body = response.json()
    assert body["eduzz_integration"]["provider"] == "eduzz"
    assert body["eduzz_integration"]["status"] == "receiver_not_configured"
    assert body["eduzz_integration"]["events_received"] == 1
    assert body["eduzz_integration"]["ingress_status"] == "healthy"
    assert body["eduzz_integration"]["relay_status"] == "healthy"
    assert body["eduzz_integration"]["unlinked_events"] == 1
    assert body["eduzz_integration"]["entitlements_automated"] is False
    engine.dispose()



def test_eduzz_ingress_health_probe_checks_existing_webhook_process(monkeypatch):
    from app.product_app import eduzz_ingress_health_status

    class Response:
        def __init__(self, status_code): self.status_code = status_code

    monkeypatch.setattr("app.product_app.httpx.get", lambda *args, **kwargs: Response(200))
    assert eduzz_ingress_health_status() == "healthy"
    monkeypatch.setattr("app.product_app.httpx.get", lambda *args, **kwargs: Response(503))
    assert eduzz_ingress_health_status() == "unavailable"

def test_eduzz_queue_is_exposed_to_signed_subscription_admin_without_buyer_data(api, monkeypatch):
    from app.db.models import CommercialCheckoutAttempt, ProviderEvent

    engine, client, _root = api
    monkeypatch.setattr("app.product_app.eduzz_relay_health_status", lambda: "unavailable")
    for key in ("CONECTA_EDUZZ_WEBHOOK_SECRET", "CONECTA_EDUZZ_ACCESS_TOKEN", "CONECTA_EDUZZ_CHECKOUT_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CONECTA_SUBSCRIPTION_PROVIDER", "eduzz")
    account_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="conecta-buyer@example.test", status="active"))
        db.add(CommercialCheckoutAttempt(
            id=attempt_id, account_id=account_id, provider="eduzz", idempotency_key="synthetic-idempotency",
            provider_subscription_id="synthetic-contract", status="review", amount_cents=990, policy_version=1,
        ))
        db.add(ProviderEvent(
            provider="eduzz", provider_event_id="synthetic-eduzz-event", payload_sha256="d" * 64,
            normalized_data={
                "event": "myeduzz.invoice_paid", "product_id": "3161694",
                "invoice_id": "synthetic-invoice", "contract_id": "synthetic-contract",
                "checkout_reference": f"vc_{attempt_id.hex}",
                "checkout_reference_status": "matched_api_verification_required",
                "status": "paid", "reason": None,
            },
            processing_status="received", received_at=datetime.now(timezone.utc),
        ))
    path = "/api/v1/admin/subscriptions"
    response = client.get(path, headers=admin_headers("GET", path, permission="conecta:subscriptions:read"))
    assert response.status_code == 200
    body = response.json()
    assert body["eduzz_integration"]["status"] == "receiver_not_configured"
    assert body["eduzz_integration"]["selected_provider"] == "eduzz"
    assert body["eduzz_integration"]["product_id"] == "3161694"
    assert body["eduzz_integration"]["relay_status"] == "unavailable"
    assert body["eduzz_integration"]["entitlements_automated"] is False
    assert body["unlinked_eduzz_count"] == 1
    event = body["unlinked_eduzz_events"][0]
    assert event["event_id"] == "synthetic-eduzz-event"
    assert event["contract_id"] == "synthetic-contract"
    assert event["checkout_match_status"] == "matched_api_verification_required"
    assert event["account_email_masked"] == "c***@example.test"
    assert event["checkout_attempt_status"] == "review"
    assert f"vc_{attempt_id.hex}" not in str(body)
    assert "conecta-buyer@example.test" not in str(body)
    assert "cpf" not in str(body).lower()
    assert "buyer" not in str(body).lower()


def test_paid_balance_ledger_events_require_signed_subscription_read_permission(api):
    from app.db.models import CommercialPayment, CommercialSubscription, PaidCycleCredit, PaidCycleCreditEvent
    engine, client, _root = api
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    with Session(engine) as db, db.begin():
        account = Account(id=uuid.uuid4(), email_normalized="credit-admin-synthetic@example.test", status="active")
        db.add(account)
        db.flush()
        subscription = CommercialSubscription(
            id=uuid.uuid4(), account_id=account.id, provider="appmax",
            provider_subscription_id="123456797", status="paused",
            monthly_price_cents=990, policy_version=1,
        )
        db.add(subscription)
        db.flush()
        payment = CommercialPayment(
            id=uuid.uuid4(), subscription_id=subscription.id, provider="appmax",
            provider_order_id="123456799", amount_cents=990, refunded_amount_cents=0,
            currency="BRL", status="paid",
        )
        db.add(payment)
        db.flush()
        credit = PaidCycleCredit(
            id=uuid.uuid4(), subscription_id=subscription.id, payment_id=payment.id,
            source_period_starts_at=now - timedelta(days=10),
            source_period_ends_at=now + timedelta(days=20), captured_at=now,
            original_seconds=20 * 86400, remaining_seconds=20 * 86400,
            consumed_seconds=0, release_at=now + timedelta(days=30), state="held",
        )
        db.add(credit)
        db.flush()
        db.add(PaidCycleCreditEvent(
            id=uuid.uuid4(), credit_id=credit.id, event_key="synthetic-admin-credit-event",
            action="captured", occurred_at=now, previous_seconds=0,
            remaining_seconds=20 * 86400, old_release_at=None,
            new_release_at=credit.release_at, reason="provider_pause_verified",
        ))
        subscription_id = str(subscription.id)
    path = "/api/v1/admin/subscriptions/paid-balance/events"
    assert client.get(path).status_code in {401, 403}
    denied = client.get(path, headers=admin_headers("GET", path, permission="conecta:reviews:read"))
    assert denied.status_code in {401, 403}
    path_with_query = f"{path}?subscription_id={subscription_id}&page=1&page_size=50"
    response = client.get(path_with_query, headers=admin_headers("GET", path_with_query, permission="conecta:subscriptions:read"))
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["previous_seconds"] == 0
    assert payload["items"][0]["remaining_seconds"] == 20 * 86400
    assert "cpf" not in str(payload).lower()
    assert "email" not in str(payload).lower()


def test_signed_dashboard_cannot_approve_own_professional_account_and_requires_verified_mapping(api):
    engine, client, root = api
    owner, professional_id, version_id, _document_id, _ = seed_professional(engine, root, scan_status="clean")
    path = "/api/v1/admin/reviews/decision"
    body = json.dumps({"professional_id": str(professional_id), "version_id": str(version_id),
                       "decision": "approved", "reason": "Verificação documental humana sintética"},
                      separators=(",", ":")).encode()
    base = dict(permission="conecta:reviews:write", actor_id=str(owner))
    missing_attestation = client.post(path, content=body, headers=admin_headers("POST", path, body, **base))
    assert missing_attestation.status_code == 403
    signed_self = client.post(path, content=body, headers=admin_headers(
        "POST", path, body, reviewer_conecta_account=str(owner), **base))
    assert signed_self.status_code == 403
    # Even a BFF attestation of 'unlinked' cannot mask identical actor and owner IDs.
    same_actor = client.post(path, content=body, headers=admin_headers(
        "POST", path, body, reviewer_conecta_account="unlinked", **base))
    assert same_actor.status_code == 403
    with Session(engine) as db:
        assert db.get(ProfileVersion, version_id).status == "pending_review"
        assert db.get(ProfessionalProfile, professional_id).approved_version_id is None
    different_actor = client.post(path, content=body, headers=admin_headers(
        "POST", path, body, reviewer_conecta_account="unlinked", permission="conecta:reviews:write"))
    assert different_actor.status_code == 200
    with Session(engine) as db:
        assert db.get(ProfileVersion, version_id).status == "approved"
        assert db.get(ProfessionalProfile, professional_id).approved_version_id == version_id


def test_admin_professional_filters_are_server_side_and_pagination_matches_total(api):
    engine, client, root = api
    first = seed_professional(engine, root, scan_status="clean", published=True, eligible=True)
    second = seed_professional(engine, root, scan_status="clean", published=True, eligible=False)
    third = seed_professional(engine, root, scan_status="clean", published=True, eligible=True)
    with Session(engine) as db, db.begin():
        db.get(ProfessionalProfile, second[1]).profession_code = "psi"
        suspended = db.get(ProfessionalProfile, third[1])
        suspended.professional_status = "suspended"
        suspended.suspended = True
    base = "/api/v1/admin/professionals"

    def get(query):
        path = base + query
        return client.get(path, headers=admin_headers("GET", path, permission="conecta:reviews:read"))

    published = get("?publication=visible&page=1&page_size=1")
    assert published.status_code == 200, published.text
    assert published.json()["total"] == 1
    assert len(published.json()["items"]) == 1
    assert published.json()["items"][0]["professional_id"] == str(first[1])
    assert published.json()["items"][0]["publicly_visible"] is True

    hidden = get("?publication=hidden&page=1&page_size=1")
    assert hidden.status_code == 200
    assert hidden.json()["total"] == 2 and hidden.json()["pages"] == 2
    assert len(hidden.json()["items"]) == 1

    restricted = get("?profession=psi&status=approved&publication=hidden")
    assert restricted.status_code == 200
    assert restricted.json()["total"] == 1
    assert restricted.json()["items"][0]["professional_id"] == str(second[1])
    assert restricted.json()["items"][0]["publicly_visible"] is False

    for query in ("?page_size=0", "?page_size=101", "?publication=unexpected",
                  "?profession=not_a_profession", "?status=pending"):
        assert get(query).status_code == 422


def test_admin_review_queue_filters_pending_versions_without_sending_private_identity(api):
    engine, client, root = api
    first = seed_professional(engine, root, scan_status="clean", published=False)
    second = seed_professional(engine, root, scan_status="clean", published=False)
    with Session(engine) as db, db.begin():
        db.get(ProfessionalProfile, second[1]).profession_code = "psi"
    base = "/api/v1/admin/reviews"
    path = base + "?profession=psi&page=1&page_size=1"
    response = client.get(path, headers=admin_headers("GET", path, permission="conecta:reviews:read"))
    assert response.status_code == 200, response.text
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["professional_id"] == str(second[1])
    assert "cpf" not in str(response.json()).lower()
    bad_path = base + "?profession=invalid&page_size=200"
    assert client.get(bad_path, headers=admin_headers(
        "GET", bad_path, permission="conecta:reviews:read",
    )).status_code == 422


def test_admin_profession_filters_follow_database_catalog_including_inactive_categories(api):
    engine, client, _ = api
    with Session(engine) as db, db.begin():
        db.add(ProfessionalRequirement(
            profession_code="sanitarista", version=1, label="Sanitarista · Saúde Coletiva",
            classification="regulated_profession", requirements={}, source_urls=[],
            active=False, created_by="synthetic-retired-catalog-entry",
        ))

    for base in ("/api/v1/admin/reviews", "/api/v1/admin/professionals"):
        path = base + "?profession=sanitarista"
        response = client.get(path, headers=admin_headers("GET", path))
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 0

        unknown = base + "?profession=valid_but_unconfigured"
        rejected = client.get(unknown, headers=admin_headers("GET", unknown))
        assert rejected.status_code == 422

        malformed = base + "?profession=not-a-code"
        rejected = client.get(malformed, headers=admin_headers("GET", malformed))
        assert rejected.status_code == 422



def test_subscription_operations_are_paginated_by_nearest_billing_deadline(api):
    engine, client, _ = api
    now = datetime.now(timezone.utc)
    operation_ids = {}
    with Session(engine) as db, db.begin():
        for index, due_in_days in enumerate((20, 1, 5)):
            account = Account(
                id=uuid.uuid4(), email_normalized=f"billing-{index}@example.test", status="active",
            )
            db.add(account)
            db.flush()
            subscription = CommercialSubscription(
                id=uuid.uuid4(), account_id=account.id, provider="eduzz",
                provider_subscription_id=f"synthetic-contract-{index}", status="active",
                monthly_price_cents=990, policy_version=1,
                next_billing_at=now + timedelta(days=due_in_days),
            )
            db.add(subscription)
            db.flush()
            operation = CommercialSubscriptionOperation(
                id=uuid.uuid4(), subscription_id=subscription.id,
                operation_key=f"synthetic-operation-{index}", action="pause", status="review",
                desired_until=now + timedelta(days=90), last_error_code="eduzz_manual_pause_required",
            )
            db.add(operation)
            operation_ids[due_in_days] = str(operation.id)

    base = "/api/v1/admin/subscriptions"
    first_path = base + "?subscription_page=1&payment_page=1&event_page=1&operation_page=1&page_size=1"
    first = client.get(first_path, headers=admin_headers("GET", first_path, permission="conecta:subscriptions:read"))
    assert first.status_code == 200, first.text
    assert first.json()["subscription_operations_pagination"] == {"page": 1, "pages": 3, "total": 3}
    assert first.json()["eduzz_manual_pause_attention"] == {
        "overdue": 0, "within_24_hours": 1, "within_7_days": 2,
        "within_30_days": 3, "without_billing_date": 0, "total": 3,
    }
    assert first.json()["subscription_operations"][0]["id"] == operation_ids[1]

    second_path = base + "?subscription_page=1&payment_page=1&event_page=1&operation_page=2&page_size=1"
    second = client.get(second_path, headers=admin_headers("GET", second_path, permission="conecta:subscriptions:read"))
    assert second.status_code == 200, second.text
    assert second.json()["subscription_operations"][0]["id"] == operation_ids[5]
