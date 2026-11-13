"""Durable, retryable delivery of one-time Conecta account emails."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    Account, AccountCredential, EmailOutbox, PasswordSetupToken, StudentAffiliation,
)

TOKEN_TTL = timedelta(hours=24)
LOCK_TTL = timedelta(minutes=10)
MAX_ATTEMPTS = 12


def password_setup_secret(value: str | None = None) -> bytes:
    raw = (os.getenv("PASSWORD_SETUP_TOKEN_SECRET", "") if value is None else value).strip()
    if len(raw) == 64:
        try:
            secret = bytes.fromhex(raw)
        except ValueError:
            secret = raw.encode("utf-8")
    else:
        secret = raw.encode("utf-8")
    if len(secret) < 32:
        raise RuntimeError("PASSWORD_SETUP_TOKEN_SECRET must contain at least 32 bytes")
    return secret


def derive_password_setup_token(event_id: str, secret: bytes) -> str:
    if len(secret) < 32:
        raise ValueError("password setup secret is too short")
    return hmac.new(secret, b"vivaion-conecta-password-setup:" + event_id.encode("utf-8"), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class ClaimedEmail:
    outbox_id: uuid.UUID
    account_id: uuid.UUID
    recipient: str
    event_id: str
    token: str


def _claim(session_factory, *, secret: bytes, now: datetime, event_id: str | None) -> ClaimedEmail | None:
    reclaim_before = now - LOCK_TTL
    with session_factory() as db, db.begin():
        query = select(EmailOutbox).where(
            or_(
                (EmailOutbox.status == "pending") & (EmailOutbox.next_attempt_at <= now),
                (EmailOutbox.status == "processing") & (EmailOutbox.locked_at <= reclaim_before),
            )
        )
        if event_id is not None:
            query = query.where(EmailOutbox.provider_event_id == event_id)
        row = db.scalar(query.order_by(EmailOutbox.created_at, EmailOutbox.id).limit(1).with_for_update(skip_locked=True))
        if row is None:
            return None
        account = db.get(Account, row.account_id)
        affiliation = db.get(StudentAffiliation, row.account_id)
        credential = db.get(AccountCredential, row.account_id)
        token_row = db.get(PasswordSetupToken, row.account_id)
        if (account is None or account.status != "pending_verification" or affiliation is None
                or affiliation.status != "active" or credential is not None or token_row is None
                or token_row.consumed_at is not None):
            row.status = "dead"
            row.locked_at = None
            row.last_error_code = "account_not_pending_setup"
            return None
        row.status = "processing"
        row.attempt_count += 1
        row.locked_at = now
        row.last_error_code = None
        token_row.expires_at = now + TOKEN_TTL
        return ClaimedEmail(
            outbox_id=row.id, account_id=account.id, recipient=account.email_normalized,
            event_id=row.provider_event_id, token=derive_password_setup_token(row.provider_event_id, secret),
        )


def process_email_outbox(session_factory, mailer, *, secret: bytes,
                         limit: int = 25, event_id: str | None = None,
                         now: datetime | None = None) -> dict[str, int]:
    """Attempt email delivery; SMTP failure persists a bounded exponential retry."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    result = {"sent": 0, "retrying": 0, "dead": 0}
    for _ in range(limit):
        claim = _claim(session_factory, secret=secret, now=now, event_id=event_id)
        if claim is None:
            break
        try:
            mailer.send_password_setup(claim.recipient, claim.token)
        except Exception:
            with session_factory() as db, db.begin():
                row = db.scalar(select(EmailOutbox).where(EmailOutbox.id == claim.outbox_id).with_for_update())
                if row is not None and row.status == "processing":
                    row.locked_at = None
                    row.last_error_code = "smtp_delivery_failed"
                    if row.attempt_count >= MAX_ATTEMPTS:
                        row.status = "dead"
                        result["dead"] += 1
                    else:
                        row.status = "pending"
                        delay_minutes = min(360, 2 ** min(row.attempt_count, 8))
                        row.next_attempt_at = now + timedelta(minutes=delay_minutes)
                        result["retrying"] += 1
        else:
            with session_factory() as db, db.begin():
                row = db.scalar(select(EmailOutbox).where(EmailOutbox.id == claim.outbox_id).with_for_update())
                if row is not None and row.status == "processing":
                    row.status = "sent"
                    row.sent_at = datetime.now(timezone.utc)
                    row.locked_at = None
                    row.last_error_code = None
                    result["sent"] += 1
        if event_id is not None:
            break
    return result
