from datetime import datetime, timedelta, timezone
import hashlib
import uuid

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Account, AccountCredential, Base, EmailOutbox, PasswordSetupToken, StudentAffiliation
from app.services.email_outbox import derive_password_setup_token, process_email_outbox


class RetryMailer:
    def __init__(self):
        self.calls = []

    def send_password_setup(self, email, token):
        self.calls.append((email, token))
        if len(self.calls) == 1:
            raise RuntimeError("smtp failure")


def test_outbox_retries_same_one_time_link_after_smtp_failure():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    secret = b"x" * 32
    event_id = "student-event-123"
    now = datetime(2026, 11, 13, tzinfo=timezone.utc)
    account_id = uuid.uuid4()
    raw_token = derive_password_setup_token(event_id, secret)
    with Session(engine) as db, db.begin():
        db.add(Account(id=account_id, email_normalized="student@example.test", status="pending_verification"))
        db.add(StudentAffiliation(account_id=account_id, issuer="student", subject="opaque-subject",
                                  status="active", last_event_id=event_id, source_changed_at=now))
        db.add(PasswordSetupToken(account_id=account_id,
                                  token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                                  expires_at=now + timedelta(hours=24)))
        db.add(EmailOutbox(id=uuid.uuid4(), provider="vivaion_student", provider_event_id=event_id,
                           account_id=account_id, template="password_setup", status="pending",
                           attempt_count=0, next_attempt_at=now))
    mailer = RetryMailer()
    first = process_email_outbox(factory, mailer, secret=secret, event_id=event_id, now=now, limit=1)
    assert first == {"sent": 0, "retrying": 1, "dead": 0}
    with Session(engine) as db:
        queued = db.scalar(select(EmailOutbox))
        assert queued.status == "pending"
        assert queued.last_error_code == "smtp_delivery_failed"
        scheduled = queued.next_attempt_at
        if scheduled.tzinfo is None:
            scheduled = scheduled.replace(tzinfo=timezone.utc)
        assert scheduled == now + timedelta(minutes=2)
    second = process_email_outbox(factory, mailer, secret=secret, event_id=event_id,
                                  now=now + timedelta(minutes=2), limit=1)
    assert second == {"sent": 1, "retrying": 0, "dead": 0}
    assert mailer.calls[0] == mailer.calls[1]
    with Session(engine) as db:
        queued = db.scalar(select(EmailOutbox))
        assert queued.status == "sent"
        assert queued.sent_at is not None
        assert db.get(AccountCredential, account_id) is None
    engine.dispose()
