import hashlib
from datetime import datetime, timedelta, timezone
import hmac
import json
import time
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import Account, AuditEvent, Base, BenefitRule, DashboardAdminRequest, DashboardReviewerLink, GamificationBadgeEvent, GamificationConfig, GamificationPointEntry, StudentAffiliation, StudentCourseCatalogMapping, StudentCourseCompletion, StaffMembership, StudentProductBenefit
from app.services.gamification import award_points, compensate_points
from app.services.student_benefits import apply_student_product_event
from app.product_app import create_product_app

ORIGIN = "http://testserver"
SECRET = "unit-test-dashboard-hmac-secret-32-bytes-minimum"


def sign(method, path, body, permission, actor, request_id, *, reviewer_conecta_account=None):
    timestamp = str(int(time.time()))
    digest = hashlib.sha256(body).hexdigest()
    canonical = "\n".join((timestamp, request_id, method, path, digest, actor, permission))
    if path in {"/api/v1/admin/reviews/decision", "/api/v1/admin/service-reviews/decision"} and reviewer_conecta_account is not None:
        canonical += "\nreviewer_conecta_account=" + reviewer_conecta_account
    signature = hmac.new(SECRET.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Conecta-Dashboard-Timestamp": timestamp,
        "X-Conecta-Dashboard-Request-Id": request_id,
        "X-Conecta-Dashboard-Actor": actor,
        "X-Conecta-Dashboard-Permission": permission,
        "X-Conecta-Dashboard-Signature": signature,
        **({"X-Conecta-Dashboard-Reviewer-Conecta-Account": reviewer_conecta_account}
           if reviewer_conecta_account is not None else {}),
    }


def test_eduzz_offer_validation_reports_credentials_pending_without_opening_checkout(monkeypatch):
    from app.services import eduzz_api

    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    monkeypatch.setattr(eduzz_api, "is_configured", lambda: False)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    path = "/api/v1/admin/integrations/eduzz/offer-validation"
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.get(path, headers=sign(
            "GET", path, b"", "conecta:subscriptions:read", actor, str(uuid.uuid4())
        ))
        assert response.status_code == 200
        assert response.json()["status"] == "oauth_credentials_pending"
        assert response.json()["catalog_validation"] is None
        assert response.json()["webhook_setup"]["status"] == "credentials_pending"
    engine.dispose()


def test_eduzz_manual_recurrence_attestation_is_audited_and_never_releases_checkout(monkeypatch):
    from app.services import eduzz_api

    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    monkeypatch.setattr(eduzz_api, "is_configured", lambda: True)

    async def catalog():
        return {
            "product_id": "3161694", "offer_id": "2406162", "offer_currency": "BRL", "offer_price": "9.90",
            "catalog_details_passed": True, "monthly_recurrence_data_available": False,
            "monthly_recurrence_verified": False, "catalog_validation_passed": False, "checkout_released": False,
        }

    monkeypatch.setattr(eduzz_api, "verify_product_offer", catalog)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    get_path = "/api/v1/admin/integrations/eduzz/offer-validation"
    post_path = "/api/v1/admin/integrations/eduzz/recurrence-attestation"
    body = b'{"confirmed":true}'
    request_id = str(uuid.uuid4())
    with TestClient(app, base_url=ORIGIN) as client:
        before = client.get(get_path, headers=sign("GET", get_path, b"", "conecta:subscriptions:read", actor, str(uuid.uuid4())))
        assert before.status_code == 200
        assert before.json()["catalog_validation"]["manual_recurrence_attestation"]["verified"] is False

        saved = client.post(post_path, content=body, headers=sign(
            "POST", post_path, body, "conecta:subscriptions:attest", actor, request_id,
        ))
        assert saved.status_code == 201
        assert saved.json() == {"status": "manual_recurrence_attested", "offer_id": "2406162", "checkout_released": False}

        repeated = client.post(post_path, content=body, headers=sign(
            "POST", post_path, body, "conecta:subscriptions:attest", actor, request_id,
        ))
        assert repeated.status_code == 409

        after = client.get(get_path, headers=sign("GET", get_path, b"", "conecta:subscriptions:read", actor, str(uuid.uuid4())))
        attestation = after.json()["catalog_validation"]["manual_recurrence_attestation"]
        assert attestation["verified"] is True
        assert attestation["checked_by"] == actor
        assert after.json()["catalog_validation"]["checkout_released"] is False
    engine.dispose()


def test_dashboard_bff_can_read_and_publish_immutable_rule_versions(monkeypatch):
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    with TestClient(app, base_url=ORIGIN) as client:
        summary = client.get("/api/v1/admin/dashboard", headers=sign(
            "GET", "/api/v1/admin/dashboard", b"", "conecta:admin:read", actor, str(uuid.uuid4())
        ))
        assert summary.status_code == 200
        assert summary.json()["environment"] == "test"

        path = "/api/v1/admin/gamification/rules"
        body = json.dumps({
            "config_type": "rule", "config_key": "referral.verified", "title": "Indicação válida",
            "payload": {"event_key": "referral.verified", "recipient": "actor", "points": 1},
        }, separators=(",", ":")).encode()
        request_id = str(uuid.uuid4())
        created = client.post(path, content=body, headers=sign(
            "POST", path, body, "conecta:gamification:write", actor, request_id
        ))
        assert created.status_code == 201
        assert created.json()["status"] == "draft"

        duplicate = client.post(path, content=body, headers=sign(
            "POST", path, body, "conecta:gamification:write", actor, request_id
        ))
        assert duplicate.status_code == 409

        publish_path = "/api/v1/admin/gamification/publish"
        publish_body = json.dumps({"config_id": created.json()["id"]}, separators=(",", ":")).encode()
        published = client.post(publish_path, content=publish_body, headers=sign(
            "POST", publish_path, publish_body, "conecta:gamification:publish", actor, str(uuid.uuid4())
        ))
        assert published.status_code == 200
        assert published.json()["status"] == "published"

        loaded = client.get("/api/v1/admin/gamification", headers=sign(
            "GET", "/api/v1/admin/gamification", b"", "conecta:gamification:read", actor, str(uuid.uuid4())
        ))
        assert loaded.status_code == 200
        rule = next(row for row in loaded.json()["configs"] if row["id"] == created.json()["id"])
        assert rule["status"] == "published"
        assert rule["payload"]["points"] == 1
    engine.dispose()


def test_point_awards_keep_the_original_rule_snapshot_and_corrections_are_append_only():
    from sqlalchemy.orm import Session
    from datetime import datetime, timezone

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    account_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="gamification@example.test", status="active"))
        first = GamificationConfig(
            config_type="rule", config_key="review.submitted", version_number=1, status="published",
            title="Avaliação enviada", payload={"event_key":"review.submitted","recipient":"actor","points":2},
            created_by="test", published_at=now, effective_at=now,
        )
        db.add(first); db.flush()
        original = award_points(db, account_id=account_id, event_key="review.submitted", source_reference="review-1", rule_key="review.submitted", at=now)
        duplicate = award_points(db, account_id=account_id, event_key="review.submitted", source_reference="review-1", rule_key="review.submitted", at=now)
        assert original.id == duplicate.id
        db.add(GamificationConfig(
            config_type="rule", config_key="review.submitted", version_number=2, status="published",
            title="Nova regra", payload={"event_key":"review.submitted","recipient":"actor","points":5},
            created_by="test", published_at=now, effective_at=now,
        )); db.flush()
        replay_after_new_version = award_points(db, account_id=account_id, event_key="review.submitted", source_reference="review-1", rule_key="review.submitted", at=now)
        later = award_points(db, account_id=account_id, event_key="review.submitted", source_reference="review-2", rule_key="review.submitted", at=now)
        correction = compensate_points(db, entry_id=original.id, correction_reference="support-case-1", reason="Correção administrativa aprovada")
        assert original.points_delta == 2 and original.rule_version == 1
        assert replay_after_new_version.id == original.id
        assert later.points_delta == 5 and later.rule_version == 2
        assert correction.points_delta == -2 and correction.reversal_of == original.id
        assert db.scalar(select(GamificationPointEntry).where(GamificationPointEntry.id == original.id)).award_snapshot["base_points"] == 2
    engine.dispose()


def test_partial_product_payment_cannot_leave_a_partial_conecta_benefit():
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.orm import Session

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    account_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="benefit@example.test", status="active"))
        db.add(StudentAffiliation(account_id=account_id, issuer="https://student.example.test", subject="student-1", status="active", last_event_id="link-1", source_changed_at=now))
        db.add(BenefitRule(provider="vivaion_student", product_reference="curso_livre", benefit_type="exemption", duration_months=3, version=1, active=True))
        db.flush()
        partial = apply_student_product_event(
            db, account_id=account_id, event_id="event-partial", source_reference="purchase-1",
            product_type="curso_livre", access_released_at=now, changed_at=now,
            active=True, benefit_fraction="0.5",
        )
        assert partial == "ignored_incomplete_purchase"
        assert db.query(StudentProductBenefit).filter_by(source_reference="purchase-1").count() == 0
        result = apply_student_product_event(db, account_id=account_id, event_id="event-paid", source_reference="purchase-1", product_type="curso_livre", access_released_at=now, changed_at=now, active=True, benefit_fraction="1")
        assert result == "benefit_updated"
        benefit = db.query(StudentProductBenefit).filter_by(source_reference="purchase-1").one()
        assert benefit.status == "active" and benefit.benefit_fraction == 1
        initial_months, initial_rule = benefit.benefit_months, benefit.rule_version
        first_rule = db.query(BenefitRule).filter_by(product_reference="curso_livre", version=1).one()
        first_rule.active = False
        db.add(BenefitRule(provider="vivaion_student", product_reference="curso_livre", benefit_type="exemption", duration_months=9, version=2, active=True))
        apply_student_product_event(db, account_id=account_id, event_id="event-unpaid", source_reference="purchase-1", product_type="curso_livre", access_released_at=now, changed_at=now + timedelta(days=1), active=False)
        assert benefit.status == "revoked"
        assert benefit.benefit_months == initial_months and benefit.rule_version == initial_rule
    engine.dispose()


def test_benefit_rule_updates_create_versions_and_keep_previous_rules(monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    with TestClient(app, base_url=ORIGIN) as client:
        path = "/api/v1/admin/benefits/rules"
        created_rows = []
        for months in (6, 9):
            body = json.dumps({"product_reference":"formacao","duration_months":months}, separators=(",", ":")).encode()
            response = client.post(path, content=body, headers=sign(
                "POST", path, body, "conecta:benefits:write", actor, str(uuid.uuid4())
            ))
            assert response.status_code == 201
            created_rows.append(response.json())
        assert [row["version"] for row in created_rows] == [1, 2]
        assert [row["duration_months"] for row in created_rows] == [6, 9]
        loaded = client.get("/api/v1/admin/benefits", headers=sign(
            "GET", "/api/v1/admin/benefits", b"", "conecta:benefits:read", actor, str(uuid.uuid4())
        ))
        assert loaded.status_code == 200
        rules = [row for row in loaded.json()["rules"] if row["product_reference"] == "formacao"]
        assert [(row["version"], row["duration_months"], row["active"]) for row in rules] == [(2, 9, True), (1, 6, False)]
    with Session(engine) as db:
        assert db.scalar(select(BenefitRule).where(BenefitRule.product_reference == "formacao", BenefitRule.version == 1)).duration_months == 6
    engine.dispose()


def test_badge_studio_metadata_is_validated_and_stored_in_immutable_config(monkeypatch):
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    path = "/api/v1/admin/gamification/badges"
    payload = {
        "criteria": {"type": "review_count", "threshold": 5, "review_scope": "target"},
        "category": "reviews", "description": "Profissional bem avaliado pela comunidade",
        "icon": "star", "search_visible": False, "priority": 10,
        "points_awarded": 3, "search_topics": [],
    }
    body = json.dumps({
        "config_type": "badge", "config_key": "avaliacao-comunidade",
        "title": "Reconhecimento da comunidade", "payload": payload,
    }, separators=(",", ":")).encode()
    with TestClient(app, base_url=ORIGIN) as client:
        created = client.post(path, content=body, headers=sign(
            "POST", path, body, "conecta:gamification:write", actor, str(uuid.uuid4())
        ))
        assert created.status_code == 201
        loaded = client.get("/api/v1/admin/gamification", headers=sign(
            "GET", "/api/v1/admin/gamification", b"", "conecta:gamification:read", actor, str(uuid.uuid4())
        ))
        stored = next(row for row in loaded.json()["configs"] if row["id"] == created.json()["id"])
        assert stored["payload"]["category"] == "reviews"
        assert stored["payload"]["icon"] == "star"
        assert stored["payload"]["search_visible"] is False
        assert stored["payload"]["criteria"]["review_scope"] == "target"

        invalid_payload = {**payload, "category": "custom"}
        invalid_body = json.dumps({
            "config_type": "badge", "config_key": "categoria-invalida",
            "title": "Categoria inválida", "payload": invalid_payload,
        }, separators=(",", ":")).encode()
        invalid = client.post(path, content=invalid_body, headers=sign(
            "POST", path, invalid_body, "conecta:gamification:write", actor, str(uuid.uuid4())
        ))
        assert invalid.status_code == 422

        zero_points_body = json.dumps({
            "config_type": "badge", "config_key": "selo-sem-pontos",
            "title": "Selo sem pontos", "payload": {**payload, "points_awarded": 0},
        }, separators=(",", ":")).encode()
        zero_points = client.post(path, content=zero_points_body, headers=sign(
            "POST", path, zero_points_body, "conecta:gamification:write", actor, str(uuid.uuid4())
        ))
        assert zero_points.status_code == 422
    engine.dispose()


def test_student_course_override_is_local_audited_and_backfills_historical_completion_topics(monkeypatch):
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    course_id = uuid.uuid4()
    account_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(Account.__table__.insert().values(
            id=account_id, email_normalized="course-map@example.test", status="active",
        ))
        connection.execute(StudentCourseCompletion.__table__.insert().values(
            id=uuid.uuid4(), account_id=account_id, provider="vivaion_student",
            source_reference="a" * 64, student_course_id=course_id, search_topics=[],
            product_type="pos_graduacao", completed_at=datetime.now(timezone.utc),
            source_changed_at=datetime.now(timezone.utc), last_event_id=str(uuid.uuid4()),
        ))
    path = f"/api/v1/admin/student-course-overrides/{course_id}"
    body = json.dumps({"course_title": "Pós-graduação em CAA", "search_topics": ["CAA", "comunicação alternativa"]}, separators=(",", ":")).encode()
    with TestClient(app, base_url=ORIGIN) as client:
        saved = client.put(path, content=body, headers=sign(
            "PUT", path, body, "conecta:admin:write", actor, str(uuid.uuid4())
        ))
        assert saved.status_code == 200, saved.text
        assert saved.json()["historical_completions_updated"] == 1
        query = f"/api/v1/admin/student-course-overrides?course_ids={course_id}"
        loaded = client.get(query, headers=sign(
            "GET", query, b"", "conecta:admin:read", actor, str(uuid.uuid4())
        ))
        assert loaded.status_code == 200
        assert loaded.json()["items"][0]["search_topics"] == ["CAA", "comunicação alternativa"]
    with Session(engine) as db:
        completion = db.scalar(select(StudentCourseCompletion).where(StudentCourseCompletion.student_course_id == course_id))
        assert completion.search_topics == ["CAA", "comunicação alternativa"]
        mapping = db.get(StudentCourseCatalogMapping, course_id)
        assert mapping.updated_by == actor
    engine.dispose()


def test_dashboard_gamification_ledger_search_is_filtered_paginated_and_masks_email(monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    account_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        connection.execute(Account.__table__.insert().values(
            id=account_id, email_normalized="points@example.test", status="active", created_at=now,
        ))
        for index in range(3):
            connection.execute(GamificationPointEntry.__table__.insert().values(
                id=uuid.uuid4(), account_id=account_id,
                event_key="referral.verified" if index < 2 else "review.submitted",
                source_reference=f"source-{index}", rule_key="test-rule", rule_version=1,
                points_delta=index + 1, idempotency_key=f"ledger-entry-{index}",
                award_snapshot={"base_points": index + 1}, reversal_of=None,
                created_at=now + timedelta(seconds=index),
            ))

    path = "/api/v1/admin/gamification/ledger/search"
    with TestClient(app, base_url=ORIGIN) as client:
        def search(body_data):
            body = json.dumps(body_data, separators=(",", ":")).encode()
            return client.post(path, content=body, headers=sign(
                "POST", path, body, "conecta:gamification:read", actor, str(uuid.uuid4())
            ))

        first = search({"page": 1, "page_size": 1})
        second = search({"page": 2, "page_size": 1})
        filtered = search({"page": 1, "page_size": 10, "event_key": "referral.verified", "email": " POINTS@example.test "})
        assert first.status_code == second.status_code == filtered.status_code == 200
        assert first.json()["total"] == 3 and first.json()["pages"] == 3
        assert len(first.json()["items"]) == len(second.json()["items"]) == 1
        assert first.json()["items"][0]["id"] != second.json()["items"][0]["id"]
        assert first.json()["items"][0]["email_masked"] == "p***@example.test"
        assert filtered.json()["total"] == 2
        assert all(row["event_key"] == "referral.verified" for row in filtered.json()["items"])
        assert "email_normalized" not in filtered.json()["items"][0]
    engine.dispose()


def test_dashboard_admin_audit_is_paginated_and_does_not_expose_details(monkeypatch):
    from datetime import datetime, timezone
    from app.db.models import AuditEvent

    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    with engine.begin() as connection:
        connection.execute(AuditEvent.__table__.insert().values(
            id=uuid.uuid4(), actor_account_id=None, action="gamification.config_published",
            target_type="gamification_config", target_id="badge:v2",
            details={"dashboard_actor_id": actor, "secret": "must-not-leak"},
            created_at=datetime.now(timezone.utc),
        ))
    with TestClient(app, base_url=ORIGIN) as client:
        path = "/api/v1/admin/audit?page=1&page_size=10"
        response = client.get(path, headers=sign(
            "GET", path, b"", "conecta:admin:read", actor, str(uuid.uuid4())
        ))
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert payload["items"][0]["action"] == "gamification.config_published"
        assert payload["items"][0]["actor_id"] == actor
        assert "details" not in payload["items"][0]
        assert "must-not-leak" not in response.text

        invalid_path = "/api/v1/admin/audit?page=1&page_size=101"
        invalid = client.get(invalid_path, headers=sign(
            "GET", invalid_path, b"", "conecta:admin:read", actor, str(uuid.uuid4())
        ))
        assert invalid.status_code == 422
    engine.dispose()


def test_published_course_completion_badge_reconciles_history_without_rewriting_points(monkeypatch):
    from sqlalchemy.orm import Session

    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[
        Account.__table__, AuditEvent.__table__, DashboardAdminRequest.__table__,
        GamificationBadgeEvent.__table__, GamificationConfig.__table__, GamificationPointEntry.__table__,
        StudentAffiliation.__table__, StudentCourseCompletion.__table__,
    ])
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    account_id = uuid.uuid4()
    completed_at = datetime.now(timezone.utc) - timedelta(days=400)
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="history@example.test", status="active"))
        db.add(StudentAffiliation(
            account_id=account_id, issuer="https://student.example.test", subject="history-student",
            status="active", last_event_id="student-link", source_changed_at=completed_at,
        ))
        for index in range(3):
            db.add(StudentCourseCompletion(
                account_id=account_id, provider="vivaion_student", source_reference=f"course-history-{index}",
                product_type="curso_livre", completed_at=completed_at + timedelta(days=index),
                source_changed_at=completed_at + timedelta(days=index), last_event_id=f"completion-{index}",
            ))

    badge_path = "/api/v1/admin/gamification/badges"
    rule_path = "/api/v1/admin/gamification/rules"
    publish_path = "/api/v1/admin/gamification/publish"
    with TestClient(app, base_url=ORIGIN) as client:
        def create_and_publish_rule(version_points):
            body = json.dumps({
                "config_type": "rule", "config_key": "historico-conclusao-curso",
                "title": "Pontos por conclusão", "payload": {
                    "event_key": "course.completed", "recipient": "actor",
                    "points": version_points, "product_reference": "curso_livre",
                },
            }, separators=(",", ":")).encode()
            created = client.post(rule_path, content=body, headers=sign(
                "POST", rule_path, body, "conecta:gamification:write", actor, str(uuid.uuid4())
            ))
            assert created.status_code == 201
            publish_body = json.dumps({"config_id": created.json()["id"]}, separators=(",", ":")).encode()
            published = client.post(publish_path, content=publish_body, headers=sign(
                "POST", publish_path, publish_body, "conecta:gamification:publish", actor, str(uuid.uuid4())
            ))
            assert published.status_code == 200
            return published.json()

        first_points = create_and_publish_rule(2)
        assert first_points["historical_course_completion_points"] == 3
        second_points = create_and_publish_rule(99)
        assert second_points["historical_course_completion_points"] == 0

        def create_and_publish(version_points):
            payload = {
                "criteria": {"type": "course_completion", "threshold": 3, "product_reference": "curso_livre"},
                "category": "vivaion_course_completion", "description": "Concluiu cursos livres",
                "icon": "graduation", "search_visible": True, "priority": 100,
                "points_awarded": version_points, "search_topics": [],
            }
            body = json.dumps({
                "config_type": "badge", "config_key": "historico-cursos-livres",
                "title": "Histórico de cursos livres", "payload": payload,
            }, separators=(",", ":")).encode()
            created = client.post(badge_path, content=body, headers=sign(
                "POST", badge_path, body, "conecta:gamification:write", actor, str(uuid.uuid4())
            ))
            assert created.status_code == 201
            publish_body = json.dumps({"config_id": created.json()["id"]}, separators=(",", ":")).encode()
            published = client.post(publish_path, content=publish_body, headers=sign(
                "POST", publish_path, publish_body, "conecta:gamification:publish", actor, str(uuid.uuid4())
            ))
            assert published.status_code == 200
            return published.json()

        first = create_and_publish(5)
        assert first["historical_course_completion_status"] == "reconciled"
        assert first["historical_course_completion_awards"] == 1
        second = create_and_publish(20)
        assert second["historical_course_completion_awards"] == 0

        reconcile_path = "/api/v1/admin/gamification/reconcile"
        reconciled = client.post(reconcile_path, content=b"{}", headers=sign(
            "POST", reconcile_path, b"{}", "conecta:gamification:publish", actor, str(uuid.uuid4())
        ))
        assert reconciled.status_code == 200, reconciled.text
        assert reconciled.json()["historical_course_completion_points"] == 0

    with Session(engine) as db:
        grants = db.query(GamificationBadgeEvent).filter_by(account_id=account_id, action="awarded").all()
        badge_entries = db.query(GamificationPointEntry).filter_by(account_id=account_id, event_key="badge.awarded").all()
        course_entries = db.query(GamificationPointEntry).filter_by(account_id=account_id, event_key="course.completed").all()
        assert len(grants) == 1
        assert len(badge_entries) == 1
        assert badge_entries[0].points_delta == 5
        assert badge_entries[0].rule_version == 1
        assert len(course_entries) == 3
        assert {entry.points_delta for entry in course_entries} == {2}
        assert {entry.rule_version for entry in course_entries} == {1}
        assert all(entry.award_snapshot["context"]["historical_reconciliation"] for entry in course_entries)
    engine.dispose()


def test_dashboard_reviewer_link_is_self_service_scoped_active_unique_and_audited(monkeypatch):
    from sqlalchemy.orm import Session
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor, other_actor = str(uuid.uuid4()), str(uuid.uuid4())
    reviewer_id, inactive_id = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(Account.__table__.insert(), [
            {"id": reviewer_id, "email_normalized": "reviewer@example.test", "status": "active"},
            {"id": inactive_id, "email_normalized": "inactive@example.test", "status": "pending_verification"},
        ])
        connection.execute(StaffMembership.__table__.insert().values(account_id=reviewer_id, role="reviewer", active=True))
        connection.execute(StaffMembership.__table__.insert().values(account_id=inactive_id, role="admin", active=True))

    with TestClient(app, base_url=ORIGIN) as client:
        path = "/api/v1/admin/dashboard-reviewer-links/current"
        accounts_path = "/api/v1/admin/dashboard-reviewer-links/accounts"
        current = client.get(path, headers=sign("GET", path, b"", "conecta:reviews:read", actor, str(uuid.uuid4())))
        assert current.status_code == 200
        assert current.json() == {"available": True, "mapped": False, "account": None}

        accounts = client.get(accounts_path, headers=sign("GET", accounts_path, b"", "conecta:admin:read", actor, str(uuid.uuid4())))
        assert accounts.status_code == 200
        assert accounts.json()["items"] == [{"id": str(reviewer_id), "email_masked": "r***@example.test", "role": "reviewer"}]

        body = json.dumps({"conecta_account_id": str(reviewer_id)}, separators=(",", ":")).encode()
        request_id = str(uuid.uuid4())
        linked = client.post(path, content=body, headers=sign("POST", path, body, "conecta:admin:write", actor, request_id))
        assert linked.status_code == 200
        assert linked.json()["mapped"] is True
        assert linked.json()["account"]["id"] == str(reviewer_id)
        assert linked.json()["account"]["email_masked"] == "r***@example.test"

        current = client.get(path, headers=sign("GET", path, b"", "conecta:reviews:read", actor, str(uuid.uuid4())))
        assert current.json()["mapped"] is True
        assert current.json()["account"]["id"] == str(reviewer_id)

        other_body = json.dumps({"conecta_account_id": str(reviewer_id)}, separators=(",", ":")).encode()
        conflict = client.post(path, content=other_body, headers=sign("POST", path, other_body, "conecta:admin:write", other_actor, str(uuid.uuid4())))
        assert conflict.status_code == 409

        inactive_body = json.dumps({"conecta_account_id": str(inactive_id)}, separators=(",", ":")).encode()
        inactive = client.post(path, content=inactive_body, headers=sign("POST", path, inactive_body, "conecta:admin:write", other_actor, str(uuid.uuid4())))
        assert inactive.status_code == 422

        unlink_path = path + "/unlink"
        unlinked = client.post(unlink_path, content=b"{}", headers=sign("POST", unlink_path, b"{}", "conecta:admin:write", actor, str(uuid.uuid4())))
        assert unlinked.status_code == 200, unlinked.text
        assert unlinked.json() == {"available": True, "mapped": False, "removed": True}
        current = client.get(path, headers=sign("GET", path, b"", "conecta:reviews:read", actor, str(uuid.uuid4())))
        assert current.json()["mapped"] is False

    with Session(engine) as db:
        assert db.query(DashboardReviewerLink).count() == 0
        audit_actions = {row.action for row in db.query(AuditEvent).all()}
        assert audit_actions == {"dashboard.reviewer_link.created", "dashboard.reviewer_link.removed"}
    engine.dispose()


def test_eduzz_relay_health_status_is_sanitized(monkeypatch):
    import httpx
    from app import product_app

    request = httpx.Request("GET", "http://127.0.0.1:8094/healthz")
    monkeypatch.setattr(product_app.httpx, "get", lambda *args, **kwargs: httpx.Response(200, json={"status": "ok"}, request=request))
    assert product_app.eduzz_relay_health_status() == "healthy"

    monkeypatch.setattr(product_app.httpx, "get", lambda *args, **kwargs: httpx.Response(503, json={"status": "down"}, request=request))
    assert product_app.eduzz_relay_health_status() == "unavailable"

    def fail(*args, **kwargs):
        raise httpx.ConnectError("not available", request=request)
    monkeypatch.setattr(product_app.httpx, "get", fail)
    assert product_app.eduzz_relay_health_status() == "unavailable"


def test_service_review_submission_requires_recipient_confirmation():
    import pytest
    from pydantic import ValidationError
    from app.product_app import ServiceReviewSubmissionInput

    payload = {
        "token": "a" * 32, "stars": 5, "full_name": "Pessoa Teste",
        "email": "pessoa@example.test", "phone": "41999998888",
        "cpf": "52998224725", "password": "senha-de-teste-123",
        "privacy_consent": True,
    }
    with pytest.raises(ValidationError):
        ServiceReviewSubmissionInput.model_validate(payload)
    with pytest.raises(ValidationError):
        ServiceReviewSubmissionInput.model_validate({**payload, "confirm_service_received": False})
    accepted = ServiceReviewSubmissionInput.model_validate({**payload, "confirm_service_received": True})
    assert accepted.confirm_service_received is True


def test_eduzz_hml_webhook_configuration_is_mfa_authorized_and_audited(monkeypatch):
    from app.services import eduzz_api

    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)

    async def create():
        return {"status": "created_active", "message": "Synthetic HML webhook configured."}

    monkeypatch.setattr(eduzz_api, "create_hml_webhook_configuration", create)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    path = "/api/v1/admin/integrations/eduzz/webhook-configuration"
    body = b'{"confirmed":true}'
    with TestClient(app, base_url=ORIGIN) as client:
        denied = client.post(path, content=b'{"confirmed":false}', headers=sign(
            "POST", path, b'{"confirmed":false}', "conecta:subscriptions:write", actor, str(uuid.uuid4()),
        ))
        assert denied.status_code == 422
        response = client.post(path, content=body, headers=sign(
            "POST", path, body, "conecta:subscriptions:write", actor, str(uuid.uuid4()),
        ))
        assert response.status_code == 201
        assert response.json()["status"] == "created_active"
    with Session(engine) as session:
        actions = session.scalars(select(AuditEvent.action).where(
            AuditEvent.action.in_(["eduzz.hml_webhook.configuration_requested", "eduzz.hml_webhook.configuration_result"])
        )).all()
        assert actions.count("eduzz.hml_webhook.configuration_requested") == 1
        assert actions.count("eduzz.hml_webhook.configuration_result") == 1
    engine.dispose()
