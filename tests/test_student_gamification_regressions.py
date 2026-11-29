"""Regression coverage for Student identity/history and append-only gamification.

All accounts, events, credentials and integrations in this module are synthetic.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import uuid

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Account, Base, ExternalIdentity, GamificationBadgeEvent, GamificationConfig,
    GamificationPointEntry, ProfessionalProfile, ProviderEvent, ServiceReview,
    ServiceReviewInvitation, StudentAffiliation, StudentCourseCompletion,
    StudentProductBenefit,
)
from app.services.gamification import (
    award_points, compensate_points, evaluate_badges_for_event,
    reconcile_historical_course_completion_badge, revoke_access_badges,
)
from test_product_auth_api import setup_api, signed_student_event
from test_dashboard_admin_api import SECRET, sign


@pytest.fixture
def game_session():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db, db.begin():
        account = Account(id=uuid.uuid4(), email_normalized="synthetic-ledger@example.test", status="active")
        db.add(account)
        db.flush()
        yield db, account.id
    engine.dispose()


def point_rule(db, event_key, *, points=10, version=1, product=None):
    now = datetime.now(timezone.utc)
    payload = {"event_key": event_key, "recipient": "actor", "points": points}
    if event_key == "review.received":
        payload = {"event_key": event_key, "recipient": "target", "points_per_star": points}
    if product:
        payload["product_reference"] = product
    rule = GamificationConfig(
        config_type="rule", config_key=event_key, version_number=version,
        status="published", title="Synthetic rule", payload=payload,
        created_by="synthetic-test", published_at=now, effective_at=now-timedelta(days=1),
    )
    db.add(rule)
    db.flush()
    return rule


def completion_badge(db, *, version=1, points=7, topics=None, threshold=1):
    now = datetime.now(timezone.utc)
    badge = GamificationConfig(
        config_type="badge", config_key="synthetic-completion", version_number=version,
        status="published", title="Synthetic completion badge",
        payload={"criteria": {"type": "course_completion", "threshold": threshold, "product_reference": "curso_livre"},
                 "category": "vivaion_course_completion", "points_awarded": points,
                 "search_topics": topics or [], "search_visible": True},
        created_by="synthetic-test", published_at=now, effective_at=now-timedelta(days=1),
    )
    db.add(badge)
    db.flush()
    return badge


def completion(db, account_id, *, source="completion-1", topics=None, product="curso_livre"):
    now = datetime.now(timezone.utc)
    row = StudentCourseCompletion(
        account_id=account_id, provider="vivaion_student",
        source_reference=hashlib.sha256(source.encode()).hexdigest(),
        product_type=product, search_topics=topics or [],
        completed_at=now-timedelta(days=400), source_changed_at=now,
        last_event_id=str(uuid.uuid4()),
    )
    db.add(row)
    db.flush()
    return row


def test_access_points_are_revoked_without_a_badge_and_replays_are_idempotent(game_session):
    db, account_id = game_session
    point_rule(db, "course.access_released", points=10)
    original = award_points(db, account_id=account_id, event_key="course.access_released",
                            source_reference="purchase-1", rule_key="course.access_released")
    for event_reference in ("refund-1", "refund-1", "refund-2"):
        revoke_access_badges(db, account_id=account_id, product_reference="curso_livre",
                             source_reference="purchase-1", event_reference=event_reference)
    corrections = db.scalars(select(GamificationPointEntry).where(
        GamificationPointEntry.reversal_of == original.id)).all()
    assert len(corrections) == 1
    assert corrections[0].points_delta == -10
    assert original.points_delta == 10
    assert db.scalar(select(func.sum(GamificationPointEntry.points_delta))) == 0


def test_access_refund_compensates_only_remaining_points_after_manual_adjustment(game_session):
    db, account_id = game_session
    point_rule(db, "course.access_released", points=10)
    original = award_points(db, account_id=account_id, event_key="course.access_released",
                            source_reference="purchase-1", rule_key="course.access_released")
    compensate_points(db, entry_id=original.id, correction_reference="manual-1",
                      reason="Synthetic manual correction", points_delta=-3)
    revoke_access_badges(db, account_id=account_id, product_reference="curso_livre",
                         source_reference="purchase-1", event_reference="refund-1")
    assert original.points_delta == 10
    corrections = db.scalars(select(GamificationPointEntry).where(
        GamificationPointEntry.reversal_of == original.id)).all()
    assert sorted(row.points_delta for row in corrections) == [-7, -3]
    assert db.scalar(select(func.sum(GamificationPointEntry.points_delta))) == 0


def test_historical_badge_reconciliation_matches_verified_topics_and_threshold(game_session):
    db, account_id = game_session
    now = datetime.now(timezone.utc)
    db.add(StudentAffiliation(account_id=account_id, issuer="https://student.example.test",
                              subject=str(uuid.uuid4()), status="active",
                              last_event_id="synthetic-link", source_changed_at=now))
    completion(db, account_id, source="speech-1", topics=["comunicação alternativa"])
    completion(db, account_id, source="different-topic", topics=["gestão"])
    badge = completion_badge(db, topics=["comunicacao alternativa"], threshold=2)
    assert reconcile_historical_course_completion_badge(db, config=badge, effective_at=now) == 0
    completion(db, account_id, source="speech-2", topics=["comunicação alternativa"])
    assert reconcile_historical_course_completion_badge(db, config=badge, effective_at=now) == 1
    assert reconcile_historical_course_completion_badge(db, config=badge, effective_at=now) == 0
    assert db.query(GamificationBadgeEvent).filter_by(action="awarded").count() == 1
    assert db.scalar(select(func.sum(GamificationPointEntry.points_delta))) == 7


def test_later_badge_version_does_not_reaward_existing_badge_or_points(game_session):
    db, account_id = game_session
    first_completion = completion(db, account_id)
    completion_badge(db, version=1, points=7)
    first = evaluate_badges_for_event(db, account_id=account_id, event_key="course.completed",
                                     source_reference=first_completion.source_reference,
                                     product_reference="curso_livre")
    assert len(first) == 1
    second_completion = completion(db, account_id, source="completion-2")
    completion_badge(db, version=2, points=70)
    assert evaluate_badges_for_event(db, account_id=account_id, event_key="course.completed",
                                    source_reference=second_completion.source_reference,
                                    product_reference="curso_livre") == []
    assert db.query(GamificationBadgeEvent).filter_by(action="awarded").count() == 1
    points = db.scalars(select(GamificationPointEntry)).all()
    assert len(points) == 1 and points[0].points_delta == 7 and points[0].rule_version == 1


def test_existing_award_can_be_replayed_after_rule_archival(game_session):
    db, account_id = game_session
    rule = point_rule(db, "referral.verified", points=1)
    original = award_points(db, account_id=account_id, event_key="referral.verified",
                            source_reference="referral-1", rule_key="referral.verified")
    rule.status = "archived"
    db.flush()
    replay = award_points(db, account_id=account_id, event_key="referral.verified",
                         source_reference="referral-1", rule_key="referral.verified")
    assert replay.id == original.id
    assert db.query(GamificationPointEntry).count() == 1


def test_student_unverified_email_cannot_bind_cpf_to_existing_local_account(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "synthetic-student-hmac-for-regression-tests"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    account_id = uuid.uuid4()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="synthetic-existing@example.test", status="active"))
    payload = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
        "issuer": "https://student.vivaion.com.br", "subject": str(uuid.uuid4()),
        "email": "synthetic-existing@example.test", "email_verified": False,
        "cpf_fingerprint": hashlib.sha256(b"synthetic-unmatched-identity").hexdigest(),
        "consent_version": "synthetic-v4", "consented_at": datetime.now(timezone.utc).isoformat(),
    }
    response = signed_student_event(client, payload, secret=secret)
    assert response.status_code == 202, response.text
    assert response.json()["outcome"] == "manual_link_required"
    with Session(engine) as db:
        assert db.get(Account, account_id).cpf_fingerprint is None
        assert db.scalar(select(ExternalIdentity)) is None
        assert db.scalar(select(StudentAffiliation)) is None
    assert mailer.password_setup == []


def test_stale_completion_does_not_award_using_obsolete_product_or_topics(setup_api, monkeypatch):
    engine, _, client = setup_api
    secret = "synthetic-student-hmac-for-regression-tests"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    now = datetime.now(timezone.utc)
    account_id, subject = uuid.uuid4(), uuid.uuid4()
    source = hashlib.sha256(b"synthetic-stale-completion").hexdigest()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="synthetic-history@example.test", status="active"))
        db.add(ExternalIdentity(account_id=account_id, issuer="https://student.vivaion.com.br",
                                subject=str(subject), provider="vivaion_student"))
        db.add(StudentAffiliation(account_id=account_id, issuer="https://student.vivaion.com.br",
                                  subject=str(subject), status="active",
                                  last_event_id="synthetic-link", source_changed_at=now))
        db.add(StudentCourseCompletion(account_id=account_id, provider="vivaion_student",
                                       source_reference=source, product_type="formacao",
                                       search_topics=["gestão"], completed_at=now-timedelta(days=400),
                                       source_changed_at=now, last_event_id="latest-completion"))
        point_rule(db, "course.completed", points=99, product="curso_livre")
    payload = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.course_completed",
        "issuer": "https://student.vivaion.com.br", "subject": str(subject),
        "source_reference": source, "product_type": "curso_livre",
        "search_topics": ["comunicação alternativa"],
        "completed_at": (now-timedelta(days=401)).isoformat(),
        "changed_at": (now-timedelta(days=1)).isoformat(),
    }
    response = signed_student_event(client, payload, secret=secret)
    assert response.status_code == 202, response.text
    with Session(engine) as db:
        row = db.scalar(select(StudentCourseCompletion))
        assert row.product_type == "formacao" and row.search_topics == ["gestão"]
        assert row.last_event_id == "latest-completion"
        assert db.scalar(select(GamificationPointEntry)) is None
        assert db.scalar(select(GamificationBadgeEvent)) is None
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == payload["event_id"]))
        assert event.processing_status == "ignored"


def test_moderated_review_awards_both_sides_once_and_stays_private(setup_api, monkeypatch):
    engine, _, client = setup_api
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    now = datetime.now(timezone.utc)
    owner_id, reviewer_id, profile_id, invitation_id, review_id = [uuid.uuid4() for _ in range(5)]
    with Session(engine) as db, db.begin():
        db.add_all([
            Account(id=owner_id, email_normalized="synthetic-provider@example.test", status="active"),
            Account(id=reviewer_id, email_normalized="synthetic-client@example.test", status="active"),
        ])
        db.add(ProfessionalProfile(id=profile_id, account_id=owner_id, profession_code="fono",
                                   professional_status="approved", suspended=False))
        db.add(ServiceReviewInvitation(
            id=invitation_id, professional_id=profile_id, issuer_account_id=owner_id,
            token_hash=hashlib.sha256(b"synthetic-review-invitation").hexdigest(),
            service_completed_at=now, status="used", expires_at=now+timedelta(days=1),
            claimed_account_id=reviewer_id, claimed_at=now, used_at=now,
        ))
        db.add(ServiceReview(
            id=review_id, invitation_id=invitation_id, professional_id=profile_id,
            reviewer_account_id=reviewer_id, stars=4, status="pending_review",
            email_verified_at=now, submitted_at=now,
            service_recipient_confirmed=True,
        ))
        point_rule(db, "review.submitted", points=2)
        point_rule(db, "review.received", points=1)
    path = "/api/v1/admin/service-reviews/decision"
    actor = str(uuid.uuid4())
    body = json.dumps({"review_id": str(review_id), "decision": "approved",
                       "reason": "Synthetic moderation approved"}, separators=(",", ":")).encode()
    response = client.post(path, content=body, headers=sign(
        "POST", path, body, "conecta:reviews:write", actor, str(uuid.uuid4()),
        reviewer_conecta_account="unlinked"))
    assert response.status_code == 200, response.text
    assert response.json()["public"] is False
    repeated = client.post(path, content=body, headers=sign(
        "POST", path, body, "conecta:reviews:write", actor, str(uuid.uuid4()),
        reviewer_conecta_account="unlinked"))
    assert repeated.status_code == 404
    with Session(engine) as db:
        assert db.get(ServiceReview, review_id).status == "approved"
        awards = db.scalars(select(GamificationPointEntry).order_by(GamificationPointEntry.points_delta)).all()
        assert [(row.account_id, row.points_delta) for row in awards] == [(reviewer_id, 2), (owner_id, 4)]


def test_unconfirmed_service_recipient_cannot_earn_review_points(setup_api, monkeypatch):
    engine, _mailer, client = setup_api
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    now = datetime.now(timezone.utc)
    owner_id, reviewer_id, profile_id, invitation_id, review_id = [uuid.uuid4() for _ in range(5)]
    with Session(engine) as db, db.begin():
        db.add_all([
            Account(id=owner_id, email_normalized="synthetic-unconfirmed-owner@example.test", status="active"),
            Account(id=reviewer_id, email_normalized="synthetic-unconfirmed-reviewer@example.test", status="active"),
        ])
        db.add(ProfessionalProfile(id=profile_id, account_id=owner_id, profession_code="fono",
                                   professional_status="approved", suspended=False))
        db.add(ServiceReviewInvitation(
            id=invitation_id, professional_id=profile_id, issuer_account_id=owner_id,
            token_hash=hashlib.sha256(b"synthetic-unconfirmed-review").hexdigest(),
            service_completed_at=now, status="used", expires_at=now + timedelta(days=1),
            claimed_account_id=reviewer_id, claimed_at=now, used_at=now,
        ))
        db.add(ServiceReview(
            id=review_id, invitation_id=invitation_id, professional_id=profile_id,
            reviewer_account_id=reviewer_id, stars=5, status="pending_review",
            email_verified_at=now, submitted_at=now, service_recipient_confirmed=False,
        ))
        point_rule(db, "review.submitted", points=2)
        point_rule(db, "review.received", points=1)
    path = "/api/v1/admin/service-reviews/decision"
    body = json.dumps({"review_id": str(review_id), "decision": "approved",
                       "reason": "Confirmação de atendimento ausente"}, separators=(",", ":")).encode()
    response = client.post(path, content=body, headers=sign(
        "POST", path, body, "conecta:reviews:write", str(uuid.uuid4()), str(uuid.uuid4()),
        reviewer_conecta_account="unlinked"))
    assert response.status_code == 409, response.text
    with Session(engine) as db:
        assert db.get(ServiceReview, review_id).status == "pending_review"
        assert db.scalar(select(GamificationPointEntry)) is None


def test_zero_point_legacy_badge_is_not_awarded(game_session):
    from app.db.models import ReferralAttribution
    db, account_id = game_session
    now = datetime.now(timezone.utc)
    referred = Account(id=uuid.uuid4(), email_normalized="synthetic-referred@example.test", status="active")
    db.add(referred)
    db.add(ReferralAttribution(
        referrer_account_id=account_id, referred_account_id=referred.id,
        referral_code="synthetic-referral-code", status="verified", verified_at=now,
    ))
    db.add(GamificationConfig(
        config_type="badge", config_key="synthetic-referral-milestone", version_number=1,
        status="published", title="Synthetic referral milestone",
        payload={"criteria": {"type": "referral_count", "threshold": 1},
                 "category": "referrals", "points_awarded": 0},
        created_by="synthetic-test", published_at=now, effective_at=now-timedelta(days=1),
    ))
    db.flush()
    assert db.query(GamificationPointEntry).count() == 0
    grants = evaluate_badges_for_event(db, account_id=account_id, event_key="referral.verified",
                                      source_reference="synthetic-referral-event")
    assert grants == []
    assert db.query(GamificationBadgeEvent).count() == 0
    assert db.query(GamificationPointEntry).count() == 0


def test_revocation_before_first_link_prevents_delayed_opt_in(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "synthetic-student-hmac-for-regression-tests"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASSWORD_SETUP_TOKEN_SECRET", "synthetic-password-setup-regression-secret")
    now = datetime.now(timezone.utc)
    subject = str(uuid.uuid4())
    revoked = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.revoked",
        "issuer": "https://student.vivaion.com.br", "subject": subject,
        "revoked_at": now.isoformat(),
    }
    assert signed_student_event(client, revoked, secret=secret).status_code == 202
    stale = {
        "event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
        "issuer": "https://student.vivaion.com.br", "subject": subject,
        "email": "synthetic-revoked-before-link@example.test", "email_verified": False,
        "consent_version": "synthetic-v4", "consented_at": (now-timedelta(minutes=1)).isoformat(),
    }
    response = signed_student_event(client, stale, secret=secret)
    assert response.status_code == 202, response.text
    with Session(engine) as db:
        assert db.scalar(select(ExternalIdentity)) is None
        assert db.scalar(select(StudentAffiliation)) is None
        assert db.scalar(select(Account)) is None
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == stale["event_id"]))
        assert event.processing_status == "ignored"
    assert mailer.password_setup == []


def test_new_consent_after_pre_link_revocation_is_accepted(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "synthetic-student-hmac-for-regression-tests"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASSWORD_SETUP_TOKEN_SECRET", "synthetic-password-setup-regression-secret")
    now = datetime.now(timezone.utc)
    subject = str(uuid.uuid4())
    revoked = {"event_id": str(uuid.uuid4()), "event_type": "student.conecta.revoked",
               "issuer": "https://student.vivaion.com.br", "subject": subject,
               "revoked_at": (now-timedelta(minutes=1)).isoformat()}
    assert signed_student_event(client, revoked, secret=secret).status_code == 202
    consent = {"event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
               "issuer": "https://student.vivaion.com.br", "subject": subject,
               "email": "synthetic-new-consent@example.test", "email_verified": False,
               "consent_version": "synthetic-v4", "consented_at": now.isoformat()}
    response = signed_student_event(client, consent, secret=secret)
    assert response.status_code == 202, response.text
    with Session(engine) as db:
        assert db.scalar(select(StudentAffiliation)).status == "active"
        assert db.scalar(select(ExternalIdentity)).subject == subject
        assert db.query(Account).count() == 1
    assert len(mailer.password_setup) == 1


def test_legacy_pre_link_revocation_without_source_time_requires_review(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "synthetic-student-hmac-for-regression-tests"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("PASSWORD_SETUP_TOKEN_SECRET", "synthetic-password-setup-regression-secret")
    subject = str(uuid.uuid4())
    with Session(engine) as db, db.begin():
        db.add(ProviderEvent(provider="vivaion_student", provider_event_id=str(uuid.uuid4()),
                             payload_sha256="0"*64, processing_status="processed",
                             normalized_data={"issuer": "https://student.vivaion.com.br", "subject": subject,
                                              "event_type": "student.conecta.revoked"}))
    consent = {"event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
               "issuer": "https://student.vivaion.com.br", "subject": subject,
               "email": "synthetic-legacy-revocation@example.test", "email_verified": False,
               "consent_version": "synthetic-v4", "consented_at": datetime.now(timezone.utc).isoformat()}
    response = signed_student_event(client, consent, secret=secret)
    assert response.status_code == 202, response.text
    with Session(engine) as db:
        assert db.scalar(select(Account)) is None
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id == consent["event_id"]))
        assert event.processing_status == "ignored"
        assert event.normalized_data["reason"] == "prior_revocation_requires_review"
    assert mailer.password_setup == []


def test_revocation_wins_equal_time_opt_in_for_existing_identity(setup_api, monkeypatch):
    engine, mailer, client = setup_api
    secret = "synthetic-student-hmac-for-regression-tests"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", secret)
    now, account_id, subject = datetime.now(timezone.utc), uuid.uuid4(), str(uuid.uuid4())
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="synthetic-tied-consent@example.test", status="active"))
        db.add(ExternalIdentity(account_id=account_id, issuer="https://student.vivaion.com.br",
                                subject=subject, provider="vivaion_student"))
        db.add(StudentAffiliation(account_id=account_id, issuer="https://student.vivaion.com.br",
                                  subject=subject, status="revoked",
                                  last_event_id="synthetic-revocation", source_changed_at=now))
    consent = {"event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
               "issuer": "https://student.vivaion.com.br", "subject": subject,
               "email": "synthetic-tied-consent@example.test", "email_verified": False,
               "consent_version": "synthetic-v4", "consented_at": now.isoformat()}
    response = signed_student_event(client, consent, secret=secret)
    assert response.status_code == 202, response.text
    with Session(engine) as db:
        affiliation = db.get(StudentAffiliation, account_id)
        assert affiliation.status == "revoked"
        assert affiliation.last_event_id == "synthetic-revocation"
    assert mailer.password_setup == []


def test_access_badge_threshold_uses_all_active_products_and_reverses_remaining_points(game_session):
    db, account_id = game_session
    now = datetime.now(timezone.utc)
    benefits = []
    for index in range(2):
        row = StudentProductBenefit(
            account_id=account_id, provider="vivaion_student", source_reference=f"synthetic-purchase-{index}",
            product_type="curso_livre", status="active", purchased_at=now, access_released_at=now,
            source_changed_at=now, last_event_id=f"synthetic-product-{index}",
            benefit_months=3, rule_version=1,
        )
        db.add(row)
        benefits.append(row)
    db.add(GamificationConfig(
        config_type="badge", config_key="synthetic-two-courses", version_number=1,
        status="published", title="Synthetic access badge",
        payload={"criteria": {"type": "course_access", "threshold": 2, "product_reference": "curso_livre"},
                 "category": "vivaion_course_access", "points_awarded": 10},
        created_by="synthetic-test", published_at=now, effective_at=now-timedelta(days=1),
    ))
    db.flush()
    grants = evaluate_badges_for_event(db, account_id=account_id, event_key="course.access_released",
                                      source_reference="synthetic-event-2", product_reference="curso_livre",
                                      purchase_reference=benefits[1].source_reference)
    assert len(grants) == 1
    point = db.scalar(select(GamificationPointEntry))
    compensate_points(db, entry_id=point.id, correction_reference="synthetic-manual",
                      reason="Synthetic partial badge correction", points_delta=-4)
    benefits[1].status = "revoked"
    db.flush()
    assert len(revoke_access_badges(db, account_id=account_id, product_reference="curso_livre",
                                   source_reference=benefits[1].source_reference, event_reference="synthetic-refund")) == 1
    assert revoke_access_badges(db, account_id=account_id, product_reference="curso_livre",
                               source_reference=benefits[1].source_reference, event_reference="synthetic-refund-again") == []
    assert db.scalar(select(func.sum(GamificationPointEntry.points_delta))) == 0
    assert point.points_delta == 10


@pytest.mark.parametrize("product_change_day", [-20, 2])
def test_student_revocation_disables_purchases_before_affiliation_is_closed(setup_api, monkeypatch, product_change_day):
    """An opted-out Student must not regain old free months on a new consent."""
    from decimal import Decimal
    from app.db.models import StudentBenefitLedgerEntry, CommercialEntitlement
    engine, _mailer, client = setup_api
    test_key = "local-only-student-v4-callback-test-key-123456"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", test_key)
    now = datetime.now(timezone.utc)
    previous = now - timedelta(days=20)
    account_id, subject = uuid.uuid4(), str(uuid.uuid4())
    reference = hashlib.sha256(b"synthetic-historic-paid-course-v1").hexdigest()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="synthetic-consent-revoke@example.test", status="active"))
        db.add(ExternalIdentity(account_id=account_id, issuer="https://student.vivaion.com.br",
                                subject=subject, provider="vivaion_student"))
        db.add(StudentAffiliation(account_id=account_id, issuer="https://student.vivaion.com.br",
                                  subject=subject, status="active", last_event_id="linked-v4",
                                  source_changed_at=previous))
        db.add(StudentProductBenefit(account_id=account_id, provider="vivaion_student",
                                      source_reference=reference, product_type="curso_livre",
                                      status="active", purchased_at=previous,
                                      access_released_at=previous, benefit_fraction=Decimal("1"),
                                      source_changed_at=now + timedelta(days=product_change_day), last_event_id="old-grant",
                                      benefit_months=3, rule_version=1))
    revoke = {"event_id": str(uuid.uuid4()), "event_type": "student.conecta.revoked",
              "issuer": "https://student.vivaion.com.br", "subject": subject,
              "revoked_at": now.isoformat()}
    response = signed_student_event(client, revoke, secret=test_key)
    assert response.status_code == 202, response.text
    with Session(engine) as db:
        assert db.get(StudentAffiliation, account_id).status == "revoked"
        assert db.scalar(select(StudentProductBenefit).where(
            StudentProductBenefit.source_reference == reference)).status == "revoked"
        ledger = db.scalars(select(StudentBenefitLedgerEntry).where(
            StudentBenefitLedgerEntry.source_reference == reference)).all()
        assert len(ledger) == 1 and ledger[0].action == "revocation"
    consent = {"event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
               "issuer": "https://student.vivaion.com.br", "subject": subject,
               "email": "synthetic-consent-revoke@example.test", "email_verified": True,
               "consent_version": "synthetic-v4", "consented_at": (now + timedelta(seconds=1)).isoformat()}
    response = signed_student_event(client, consent, secret=test_key)
    assert response.status_code == 202, response.text
    with Session(engine) as db:
        assert db.get(StudentAffiliation, account_id).status == "active"
        assert db.scalar(select(StudentProductBenefit).where(
            StudentProductBenefit.source_reference == reference)).status == "revoked"


def test_new_consent_repairs_legacy_active_benefits_left_from_old_revocation_receiver(setup_api, monkeypatch):
    from decimal import Decimal
    from app.db.models import StudentBenefitLedgerEntry
    engine, _mailer, client = setup_api
    test_key = "local-only-v4-revocation-repair-key-123456789"
    monkeypatch.setenv("VIVAION_WEBHOOK_SECRET", test_key)
    now = datetime.now(timezone.utc)
    previously_revoked = now - timedelta(days=1)
    account_id, subject = uuid.uuid4(), str(uuid.uuid4())
    purchase = hashlib.sha256(b"synthetic-legacy-revoked-purchase").hexdigest()
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="synthetic-legacy-repair@example.test", status="active"))
        db.add(ExternalIdentity(account_id=account_id, issuer="https://student.vivaion.com.br",
                                subject=subject, provider="vivaion_student"))
        db.add(StudentAffiliation(account_id=account_id, issuer="https://student.vivaion.com.br",
                                  subject=subject, status="revoked", last_event_id="old-revocation",
                                  source_changed_at=previously_revoked))
        db.add(StudentProductBenefit(account_id=account_id, provider="vivaion_student",
                                     source_reference=purchase, product_type="formacao",
                                     status="active", purchased_at=now - timedelta(days=70),
                                     access_released_at=now - timedelta(days=70),
                                     benefit_fraction=Decimal("1"), source_changed_at=now-timedelta(days=5),
                                     last_event_id="old-grant", benefit_months=6, rule_version=1))
    consent = {"event_id": str(uuid.uuid4()), "event_type": "student.conecta.opted_in",
               "issuer": "https://student.vivaion.com.br", "subject": subject,
               "email": "synthetic-legacy-repair@example.test", "email_verified": True,
               "consent_version": "synthetic-v4", "consented_at": now.isoformat()}
    response = signed_student_event(client, consent, secret=test_key)
    assert response.status_code == 202, response.text
    repeated = signed_student_event(client, consent, secret=test_key)
    assert repeated.status_code == 202 and repeated.json()["outcome"] == "duplicate"
    with Session(engine) as db:
        assert db.get(StudentAffiliation, account_id).status == "active"
        row = db.scalar(select(StudentProductBenefit).where(StudentProductBenefit.source_reference == purchase))
        assert row.status == "revoked"
        entries = db.scalars(select(StudentBenefitLedgerEntry).where(
            StudentBenefitLedgerEntry.source_reference == purchase)).all()
        assert len(entries) == 1 and entries[0].details["cause"] == "student_consent_withdrawn"


@pytest.mark.parametrize("reviewer_identity", ["owner", "evaluator", "missing", "actor_owner"])
def test_signed_moderator_cannot_approve_own_or_unattested_service_rating(setup_api, monkeypatch, reviewer_identity):
    """A signed HMAC must bind the reviewer account and deny self-moderation."""
    from app.db.models import ServiceReview, ServiceReviewInvitation
    engine, _mailer, client = setup_api
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    now = datetime.now(timezone.utc)
    owner_id, evaluator_id, profile_id, invitation_id, review_id = [uuid.uuid4() for _ in range(5)]
    with Session(engine) as db, db.begin():
        db.add_all([
            Account(id=owner_id, email_normalized="synthetic-self-review-owner@example.test", status="active"),
            Account(id=evaluator_id, email_normalized="synthetic-self-review-evaluator@example.test", status="active"),
        ])
        db.add(ProfessionalProfile(id=profile_id, account_id=owner_id, profession_code="fono",
                                   professional_status="approved", suspended=False))
        db.add(ServiceReviewInvitation(
            id=invitation_id, professional_id=profile_id, issuer_account_id=owner_id,
            token_hash=hashlib.sha256(b"synthetic-self-review-invitation").hexdigest(),
            service_completed_at=now, status="used", expires_at=now + timedelta(days=1),
            claimed_account_id=evaluator_id, claimed_at=now, used_at=now,
        ))
        db.add(ServiceReview(
            id=review_id, invitation_id=invitation_id, professional_id=profile_id,
            reviewer_account_id=evaluator_id, stars=3, status="pending_review",
            email_verified_at=now, submitted_at=now,
            service_recipient_confirmed=True,
        ))
        point_rule(db, "review.submitted", points=2)
        point_rule(db, "review.received", points=1)
    path = "/api/v1/admin/service-reviews/decision"
    actor = str(owner_id) if reviewer_identity == "actor_owner" else str(uuid.uuid4())
    attested = {
        "owner": str(owner_id), "evaluator": str(evaluator_id),
        "missing": None, "actor_owner": "unlinked",
    }[reviewer_identity]
    raw = json.dumps({"review_id": str(review_id), "decision": "approved",
                      "reason": "Moderação sintética com prova de conflito"}, separators=(",", ":")).encode()
    response = client.post(path, content=raw, headers=sign(
        "POST", path, raw, "conecta:reviews:write", actor, str(uuid.uuid4()),
        reviewer_conecta_account=attested,
    ))
    assert response.status_code in {401, 403}, response.text
    with Session(engine) as db:
        assert db.get(ServiceReview, review_id).status == "pending_review"
        assert db.scalar(select(GamificationPointEntry)) is None


@pytest.mark.parametrize("local_actor", ["provider", "evaluator"])
def test_local_staff_cannot_approve_own_service_rating(setup_api, local_actor):
    from app.db.models import StaffMembership, ServiceReview, ServiceReviewInvitation
    from app.services.auth import create_session
    engine, _mailer, client = setup_api
    now = datetime.now(timezone.utc)
    owner_id, evaluator_id, profile_id, invitation_id, review_id = [uuid.uuid4() for _ in range(5)]
    moderator_id = owner_id if local_actor == "provider" else evaluator_id
    with Session(engine) as db, db.begin():
        db.add_all([
            Account(id=owner_id, email_normalized="synthetic-local-review-owner@example.test", status="active"),
            Account(id=evaluator_id, email_normalized="synthetic-local-reviewer@example.test", status="active"),
        ])
        db.add(StaffMembership(account_id=moderator_id, role="reviewer", active=True))
        db.add(ProfessionalProfile(id=profile_id, account_id=owner_id, profession_code="fono",
                                   professional_status="approved", suspended=False))
        db.add(ServiceReviewInvitation(
            id=invitation_id, professional_id=profile_id, issuer_account_id=owner_id,
            token_hash=hashlib.sha256(b"synthetic-local-moderator-invite").hexdigest(),
            service_completed_at=now, status="used", expires_at=now + timedelta(days=1),
            claimed_account_id=evaluator_id, claimed_at=now, used_at=now,
        ))
        db.add(ServiceReview(
            id=review_id, invitation_id=invitation_id, professional_id=profile_id,
            reviewer_account_id=evaluator_id, stars=4, status="pending_review",
            email_verified_at=now, submitted_at=now,
            service_recipient_confirmed=True,
        ))
        session_cookie, csrf_cookie, _session = create_session(db, moderator_id)
    client.cookies.set("conecta_session", session_cookie)
    client.cookies.set("conecta_csrf", csrf_cookie)
    response = client.post("/api/v1/admin/service-reviews/decision", json={
        "review_id": str(review_id), "decision": "approved",
        "reason": "Moderação simulada em conflito de interesses",
    }, headers={"Origin": "http://testserver", "X-Conecta-Request": "product",
               "X-CSRF-Token": csrf_cookie})
    assert response.status_code == 403, response.text
    with Session(engine) as db:
        assert db.get(ServiceReview, review_id).status == "pending_review"
        assert db.scalar(select(GamificationPointEntry)) is None
