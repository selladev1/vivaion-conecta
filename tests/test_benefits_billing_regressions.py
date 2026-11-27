"""Regression cases for consumed benefits and asynchronous subscription state changes.

All identities and provider references are synthetic; no provider/network call is made.
"""
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Account, Base, BenefitRule, CommercialSubscription,
    CommercialSubscriptionOperation, CommercialSubscriptionPolicy,
    StudentAffiliation, StudentBenefitLedgerEntry, StudentProductBenefit,
)
from app.services.student_benefits import (
    apply_student_product_event, calculate_student_benefit_period,
    compensate_duplicate_student_benefit,
)
from app.services.subscription_sync import queue_benefit_subscription_sync

NOW = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def seed_account(db):
    account = Account(id=uuid.uuid4(), email_normalized="synthetic-ledger@example.test", status="active")
    db.add(account)
    db.flush()
    return account


def seed_subscription(db, *, status="active", benefit_pause_active=False, until=None):
    account = seed_account(db)
    db.add(CommercialSubscriptionPolicy(
        version=1, monthly_price_cents=990, grace_days=60,
        pause_during_student_benefit=True, active=True, changed_by="synthetic-test",
    ))
    subscription = CommercialSubscription(
        id=uuid.uuid4(), account_id=account.id, provider="appmax",
        provider_subscription_id="123456", status=status, monthly_price_cents=990,
        policy_version=1, benefit_pause_active=benefit_pause_active, benefit_pause_until=until,
    )
    db.add(subscription)
    db.flush()
    return account, subscription


def test_partial_refund_revokes_full_product_benefit_and_full_payment_restores_it(db, monkeypatch):
    import app.services.student_benefits as benefits

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(benefits, "datetime", Clock)
    account = seed_account(db)
    release = NOW - timedelta(days=180)
    db.add_all([
        StudentAffiliation(
            account_id=account.id, issuer="https://student.example.test", subject="synthetic-student",
            status="active", last_event_id="synthetic-link", source_changed_at=release,
        ),
        BenefitRule(
            provider="vivaion_student", product_reference="pos_graduacao",
            benefit_type="exemption", duration_months=12, version=1, active=True,
        ),
    ])
    db.flush()
    grant = apply_student_product_event(
        db, account_id=account.id, event_id="synthetic-grant",
        source_reference="synthetic-purchase", product_type="pos_graduacao",
        access_released_at=release, changed_at=release + timedelta(minutes=1),
        active=True, benefit_fraction="1",
    )
    assert grant == "benefit_updated"
    revoked = apply_student_product_event(
        db, account_id=account.id, event_id="synthetic-partial-refund",
        source_reference="synthetic-purchase", product_type="pos_graduacao",
        access_released_at=release, changed_at=release + timedelta(minutes=2),
        active=True, benefit_fraction="0.20",
    )
    assert revoked == "benefit_updated"
    with db.no_autoflush:
        assert db.query(StudentProductBenefit).filter_by(source_reference="synthetic-purchase").one().status == "revoked"
    assert calculate_student_benefit_period(db, account.id) == (None, None, 0)

    restored = apply_student_product_event(
        db, account_id=account.id, event_id="synthetic-full-payment",
        source_reference="synthetic-purchase", product_type="pos_graduacao",
        access_released_at=release, changed_at=release + timedelta(minutes=3),
        active=True, benefit_fraction="1",
    )
    assert restored == "benefit_updated"
    _, final_expiry, _ = calculate_student_benefit_period(db, account.id)
    assert final_expiry is not None and final_expiry > NOW
    entries = db.scalars(select(StudentBenefitLedgerEntry).order_by(StudentBenefitLedgerEntry.source_changed_at)).all()
    assert len(entries) == 3
    assert [entry.action for entry in entries] == ["grant", "revocation", "compensation"]
    assert entries[1].new_fraction == 0
    assert entries[1].consumed_seconds == 0  # Pre-launch benefit time has not started yet.
    assert entries[2].effective_duration_seconds >= entries[1].effective_duration_seconds


def test_partial_refund_cancels_only_that_product_and_preserves_other_product_benefit(db, monkeypatch):
    import app.services.student_benefits as benefits

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(benefits, "datetime", Clock)
    account = seed_account(db)
    pos_release = NOW - timedelta(days=180)
    course_release = NOW - timedelta(days=90)
    db.add_all([
        StudentAffiliation(
            account_id=account.id, issuer="https://student.example.test", subject="student-with-two-products",
            status="active", last_event_id="link-two-products", source_changed_at=pos_release,
        ),
        BenefitRule(provider="vivaion_student", product_reference="pos_graduacao", benefit_type="exemption", duration_months=12, version=1, active=True),
        BenefitRule(provider="vivaion_student", product_reference="curso_livre", benefit_type="exemption", duration_months=3, version=1, active=True),
    ])
    db.flush()
    apply_student_product_event(
        db, account_id=account.id, event_id="pos-paid", source_reference="pos-purchase",
        product_type="pos_graduacao", access_released_at=pos_release,
        changed_at=pos_release, active=True,
    )
    apply_student_product_event(
        db, account_id=account.id, event_id="course-paid", source_reference="course-purchase",
        product_type="curso_livre", access_released_at=course_release,
        changed_at=course_release, active=True,
    )
    apply_student_product_event(
        db, account_id=account.id, event_id="pos-partial-refund", source_reference="pos-purchase",
        product_type="pos_graduacao", access_released_at=pos_release,
        changed_at=NOW + timedelta(seconds=1), active=True, benefit_fraction="0.5",
    )
    products = {row.source_reference: row.status for row in db.query(StudentProductBenefit).all()}
    assert products == {"pos-purchase": "revoked", "course-purchase": "active"}
    _, expiry, _ = calculate_student_benefit_period(db, account.id)
    assert expiry is not None and expiry > NOW


def test_benefit_revoked_before_pause_is_sent_supersedes_pending_pause(db):
    account, subscription = seed_subscription(db)
    assert queue_benefit_subscription_sync(db, account.id, NOW + timedelta(days=30), now=NOW) == 1
    assert queue_benefit_subscription_sync(db, account.id, None, now=NOW) == 0
    operation = db.scalar(select(CommercialSubscriptionOperation))
    assert operation.status == "superseded"
    assert subscription.status == "active"


def test_returning_benefit_supersedes_pending_activation_even_if_already_paused(db):
    until = NOW + timedelta(days=30)
    account, subscription = seed_subscription(db, status="paused", benefit_pause_active=True, until=until)
    assert queue_benefit_subscription_sync(db, account.id, None, now=NOW) == 1
    assert queue_benefit_subscription_sync(db, account.id, until, now=NOW) == 0
    operation = db.scalar(select(CommercialSubscriptionOperation))
    assert operation.action == "activate" and operation.status == "superseded"
    assert subscription.status == "paused"


def test_queue_idempotency_survives_database_round_trip(db):
    account, _subscription = seed_subscription(db)
    account_id = account.id
    until = NOW + timedelta(days=30)
    assert queue_benefit_subscription_sync(db, account_id, until, now=NOW) == 1
    db.commit()
    db.expunge_all()
    assert queue_benefit_subscription_sync(db, account_id, until, now=NOW) == 0
    assert len(db.scalars(select(CommercialSubscriptionOperation)).all()) == 1


def test_manual_pause_never_queues_automatic_activation_and_cancels_stale_work(db):
    account, subscription = seed_subscription(db)
    queue_benefit_subscription_sync(db, account.id, NOW + timedelta(days=30), now=NOW)
    subscription.status = "paused"
    subscription.benefit_pause_active = False
    db.flush()
    assert queue_benefit_subscription_sync(db, account.id, None, now=NOW) == 0
    assert db.scalar(select(CommercialSubscriptionOperation)).status == "superseded"
    assert not db.scalars(select(CommercialSubscriptionOperation).where(
        CommercialSubscriptionOperation.action == "activate",
    )).all()


def test_canceled_subscription_cancels_pending_automation(db):
    account, subscription = seed_subscription(db)
    queue_benefit_subscription_sync(db, account.id, NOW + timedelta(days=30), now=NOW)
    subscription.status = "canceled"
    db.flush()
    assert queue_benefit_subscription_sync(db, account.id, NOW + timedelta(days=30), now=NOW) == 0
    assert db.scalar(select(CommercialSubscriptionOperation)).status == "superseded"


def test_duplicate_installment_compensation_removes_only_duplicate_extension(db, monkeypatch):
    import app.services.student_benefits as benefits

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(benefits, "datetime", Clock)
    account = seed_account(db)
    duplicate_release = NOW - timedelta(days=500)
    product_release = NOW - timedelta(days=300)
    db.add_all([
        StudentAffiliation(
            account_id=account.id, issuer="https://student.example.test", subject="student-dedup",
            status="active", last_event_id="dedup-link", source_changed_at=duplicate_release,
        ),
        BenefitRule(provider="vivaion_student", product_reference="pos_graduacao", benefit_type="exemption", duration_months=12, version=1, active=True),
    ])
    db.flush()
    apply_student_product_event(
        db, account_id=account.id, event_id="duplicate-grant", source_reference="duplicate-installment",
        product_type="pos_graduacao", access_released_at=duplicate_release,
        changed_at=duplicate_release, active=True,
    )
    apply_student_product_event(
        db, account_id=account.id, event_id="duplicate-revoke", source_reference="duplicate-installment",
        product_type="pos_graduacao", access_released_at=duplicate_release,
        changed_at=NOW, active=False,
    )
    apply_student_product_event(
        db, account_id=account.id, event_id="canonical-grant", source_reference="canonical-contract-product",
        product_type="pos_graduacao", access_released_at=product_release,
        changed_at=product_release, active=True,
    )
    _, before, _ = calculate_student_benefit_period(db, account.id)
    assert before is not None and before > benefits.add_calendar_months(product_release, 12)

    assert compensate_duplicate_student_benefit(
        db, account_id=account.id, source_reference="duplicate-installment",
        event_id="duplicate-correction", now=NOW,
    ) == "compensated_duplicate"
    _, after, _ = calculate_student_benefit_period(db, account.id)
    assert after == benefits.add_calendar_months(benefits.LEGACY_STUDENT_BENEFIT_CUTOFF, 12)
    assert compensate_duplicate_student_benefit(
        db, account_id=account.id, source_reference="duplicate-installment",
        event_id="duplicate-correction-retry", now=NOW + timedelta(seconds=1),
    ) == "already_compensated"
    entries = db.scalars(select(StudentBenefitLedgerEntry).where(
        StudentBenefitLedgerEntry.source_reference == "duplicate-installment",
    ).order_by(StudentBenefitLedgerEntry.source_changed_at)).all()
    assert [entry.action for entry in entries] == ["grant", "revocation", "compensation"]
    assert entries[-1].effective_duration_seconds == 0
    assert entries[-1].duration_delta_seconds <= 0  # Pre-launch duplicate had not consumed or started time.


def test_student_benefit_legacy_grants_start_at_december_7_launch_and_new_grants_stack_normally(db, monkeypatch):
    import app.services.student_benefits as benefits

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(benefits, "datetime", Clock)
    account = seed_account(db)
    launch_at = datetime(2026, 12, 7, 3, tzinfo=timezone.utc)
    old_pos_release = datetime(2025, 8, 11, 12, 43, 8, tzinfo=timezone.utc)
    old_course_release = datetime(2026, 11, 20, 10, tzinfo=timezone.utc)
    after_launch_release = datetime(2026, 12, 8, 9, tzinfo=timezone.utc)
    db.add_all([
        StudentAffiliation(
            account_id=account.id, issuer="https://student.example.test", subject="legacy-launch-student",
            status="active", last_event_id="legacy-launch-link", source_changed_at=old_pos_release,
        ),
        BenefitRule(provider="vivaion_student", product_reference="pos_graduacao", benefit_type="exemption", duration_months=12, version=1, active=True),
        BenefitRule(provider="vivaion_student", product_reference="curso_livre", benefit_type="exemption", duration_months=3, version=1, active=True),
    ])
    db.flush()

    for event_id, source, release in [
        ("legacy-pos", "legacy-pos-source", old_pos_release),
        ("legacy-course", "legacy-course-source", old_course_release),
        ("post-launch-course", "post-launch-course-source", after_launch_release),
    ]:
        apply_student_product_event(
            db, account_id=account.id, event_id=event_id, source_reference=source,
            product_type="pos_graduacao" if event_id == "legacy-pos" else "curso_livre",
            access_released_at=release, changed_at=release, active=True,
        )

    starts_at, expires_at, _ = calculate_student_benefit_period(db, account.id)
    assert starts_at == launch_at
    assert expires_at == datetime(2028, 6, 7, 3, tzinfo=timezone.utc)

    post_launch_account = Account(id=uuid.uuid4(), email_normalized="post-launch-ledger@example.test", status="active")
    db.add(post_launch_account)
    db.flush()
    db.add(StudentAffiliation(
        account_id=post_launch_account.id, issuer="https://student.example.test",
        subject="post-launch-student", status="active", last_event_id="post-launch-link",
        source_changed_at=after_launch_release,
    ))
    db.flush()
    apply_student_product_event(
        db, account_id=post_launch_account.id, event_id="post-launch-only",
        source_reference="post-launch-only-source", product_type="curso_livre",
        access_released_at=after_launch_release, changed_at=after_launch_release, active=True,
    )
    post_start, post_expiry, _ = calculate_student_benefit_period(db, post_launch_account.id)
    assert post_start == after_launch_release
    assert post_expiry == datetime(2027, 3, 8, 9, tzinfo=timezone.utc)


def test_future_launch_benefit_does_not_pause_subscription_before_launch(db):
    account, subscription = seed_subscription(db)
    launch_at = datetime(2026, 12, 7, 3, tzinfo=timezone.utc)
    expires_at = datetime(2027, 12, 7, 3, tzinfo=timezone.utc)

    assert queue_benefit_subscription_sync(
        db, account.id, expires_at, starts_at=launch_at, now=NOW,
    ) == 0
    assert db.scalar(select(CommercialSubscriptionOperation)) is None

    assert queue_benefit_subscription_sync(
        db, account.id, expires_at, starts_at=launch_at, now=launch_at,
    ) == 1
    operation = db.scalar(select(CommercialSubscriptionOperation))
    assert operation.action == "pause"
    assert operation.desired_until.replace(tzinfo=timezone.utc) == expires_at
    assert subscription.status == "active"
