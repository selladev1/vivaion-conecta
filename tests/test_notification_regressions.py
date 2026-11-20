"""Synthetic local checks for notification windows and durable outbox handling."""
from datetime import datetime, timedelta, timezone
import hashlib
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Account, AccountNotification, Base, EmailOutbox, PasswordSetupToken, StudentAffiliation
from app.services import benefit_notifications, email_outbox


@pytest.fixture
def notification_store():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield engine, factory
    engine.dispose()


class RecordingMailer:
    def __init__(self):
        self.benefits = []
        self.setups = []

    def send_benefit_expiry(self, email, payload):
        self.benefits.append((email, payload))

    def send_password_setup(self, email, token):
        self.setups.append((email, token))


def synthetic_account(db, now, *, status="active"):
    account = Account(id=uuid.uuid4(), email_normalized="synthetic-reminder@example.test", status=status)
    db.add(account)
    db.add(StudentAffiliation(
        account_id=account.id, issuer="https://student.example.test", subject=str(uuid.uuid4()),
        status="active", last_event_id="synthetic-link", source_changed_at=now,
    ))
    db.flush()
    return account.id


@pytest.mark.parametrize("days,expected", [(30, 1), (7, 1), (1, 1), (2, 0), (0, 0)])
def test_reminders_use_sao_paulo_day_and_deduplicate(notification_store, monkeypatch, days, expected):
    engine, factory = notification_store
    # 01:30 UTC is still the prior day in Sao Paulo.
    now = datetime(2026, 11, 20, 1, 30, tzinfo=timezone.utc)
    expiry = now + timedelta(days=days)
    with Session(engine) as db, db.begin():
        account_id = synthetic_account(db, now)
    monkeypatch.setattr(benefit_notifications, "calculate_student_benefit_period",
                        lambda db, account_id: (now-timedelta(days=60), expiry, 1))
    first = benefit_notifications.process_benefit_expiry_notifications(factory, now=now)
    repeated = benefit_notifications.process_benefit_expiry_notifications(factory, now=now)
    assert first == {"scanned": 1, "scheduled": expected, "skipped": 0}
    assert repeated == {"scanned": 1, "scheduled": 0, "skipped": expected}
    with Session(engine) as db:
        assert db.query(AccountNotification).count() == expected
        assert db.query(EmailOutbox).count() == expected
        if expected:
            notification = db.scalar(select(AccountNotification))
            assert notification.account_id == account_id
            assert notification.payload_json["days_remaining"] == days
            assert notification.payload_json["expires_on"] == (now+timedelta(days=days)).astimezone(
                benefit_notifications.BUSINESS_TZ).date().isoformat()


def queue_benefit(db, account_id, now, expiry, *, index, days_remaining):
    notification_id = uuid.uuid4()
    db.add(AccountNotification(
        id=notification_id, account_id=account_id, notification_key=f"synthetic-reminder-{index}",
        category="benefit_expiry", title="Synthetic reminder", message="Synthetic expiry message",
        payload_json={"expires_on": expiry.astimezone(benefit_notifications.BUSINESS_TZ).date().isoformat(),
                      "days_remaining": days_remaining},
        benefit_expires_at=expiry,
    ))
    outbox_id = uuid.UUID(int=index)
    db.add(EmailOutbox(
        id=outbox_id, provider="conecta_notifications", provider_event_id=f"synthetic-reminder-{index}",
        account_id=account_id, template="benefit_expiry", payload_json={"notification_id": str(notification_id)},
        status="pending", attempt_count=0, next_attempt_at=now, created_at=now+timedelta(seconds=index),
    ))
    return outbox_id


def test_invalid_outbox_item_is_counted_and_does_not_stop_valid_delivery(notification_store, monkeypatch):
    engine, factory = notification_store
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    current_expiry = now + timedelta(days=30)
    with Session(engine) as db, db.begin():
        account_id = synthetic_account(db, now)
        invalid = queue_benefit(db, account_id, now, now+timedelta(days=7), index=1, days_remaining=7)
        valid = queue_benefit(db, account_id, now, current_expiry, index=2, days_remaining=30)
    monkeypatch.setattr(email_outbox, "calculate_student_benefit_period",
                        lambda db, account_id: (now-timedelta(days=30), current_expiry, 1))
    mailer = RecordingMailer()
    result = email_outbox.process_email_outbox(factory, mailer, secret=b"synthetic-secret"*3, now=now, limit=5)
    assert result == {"sent": 1, "retrying": 0, "dead": 1}
    assert len(mailer.benefits) == 1
    with Session(engine) as db:
        assert db.get(EmailOutbox, invalid).status == "dead"
        assert db.get(EmailOutbox, valid).status == "sent"


def test_late_benefit_retry_cannot_send_wrong_remaining_days(notification_store, monkeypatch):
    engine, factory = notification_store
    queued_at = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    expiry = queued_at+timedelta(days=1)
    with Session(engine) as db, db.begin():
        account_id = synthetic_account(db, queued_at)
        outbox_id = queue_benefit(db, account_id, queued_at, expiry, index=1, days_remaining=1)
    monkeypatch.setattr(email_outbox, "calculate_student_benefit_period",
                        lambda db, account_id: (queued_at-timedelta(days=89), expiry, 1))
    mailer = RecordingMailer()
    result = email_outbox.process_email_outbox(factory, mailer, secret=b"synthetic-secret"*3,
                                               now=queued_at+timedelta(days=1), limit=5)
    assert result == {"sent": 0, "retrying": 0, "dead": 1}
    assert mailer.benefits == []
    with Session(engine) as db:
        assert db.get(EmailOutbox, outbox_id).status == "dead"


def test_superseded_setup_invitation_is_not_sent_or_extended(notification_store):
    engine, factory = notification_store
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    secret = b"synthetic-setup-secret"*3
    current_token = email_outbox.derive_password_setup_token("newer-event", secret)
    expiry = now+timedelta(hours=2)
    with Session(engine) as db, db.begin():
        account_id = synthetic_account(db, now, status="pending_verification")
        db.add(PasswordSetupToken(account_id=account_id,
                                  token_hash=hashlib.sha256(current_token.encode()).hexdigest(), expires_at=expiry))
        db.add(EmailOutbox(
            id=uuid.UUID(int=1), provider="vivaion_student", provider_event_id="old-event",
            account_id=account_id, template="password_setup", payload_json={},
            status="pending", attempt_count=0, next_attempt_at=now,
        ))
    mailer = RecordingMailer()
    result = email_outbox.process_email_outbox(factory, mailer, secret=secret, now=now, limit=5)
    assert result == {"sent": 0, "retrying": 0, "dead": 1}
    assert mailer.setups == []
    with Session(engine) as db:
        assert db.get(EmailOutbox, uuid.UUID(int=1)).status == "dead"
        saved_expiry = db.get(PasswordSetupToken, account_id).expires_at.replace(tzinfo=timezone.utc)
        assert saved_expiry == expiry
