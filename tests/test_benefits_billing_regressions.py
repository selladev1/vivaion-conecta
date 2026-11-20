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
    StudentAffiliation, StudentBenefitLedgerEntry,
)
from app.services.student_benefits import (
    apply_student_product_event, calculate_student_benefit_period,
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


@pytest.mark.parametrize("next_fraction", ["0.20", "0.30"])
def test_adjustment_reaffirmation_or_compensation_never_erases_consumed_time(db, monkeypatch, next_fraction):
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
    for index, fraction in enumerate(["1", "0.20", next_fraction]):
        result = apply_student_product_event(
            db, account_id=account.id, event_id=f"synthetic-adjustment-{index}",
            source_reference="synthetic-purchase", product_type="pos_graduacao",
            access_released_at=release, changed_at=release + timedelta(minutes=index + 1),
            active=True, benefit_fraction=fraction,
        )
        assert result == "benefit_updated"
        if index == 1:
            _, refund_expiry, _ = calculate_student_benefit_period(db, account.id)
            assert refund_expiry == NOW
    _, final_expiry, _ = calculate_student_benefit_period(db, account.id)
    assert final_expiry >= refund_expiry
    entries = db.scalars(select(StudentBenefitLedgerEntry).order_by(StudentBenefitLedgerEntry.source_changed_at)).all()
    assert len(entries) == 3
    assert entries[0].new_fraction == 1
    assert entries[1].consumed_seconds == 180 * 86400
    assert entries[2].effective_duration_seconds >= entries[1].effective_duration_seconds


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
