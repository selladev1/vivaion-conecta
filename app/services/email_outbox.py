"""Durable, retryable delivery of Conecta account and benefit emails."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    Account, AccountCredential, AccountNotification, EmailOutbox, PasswordSetupToken, StudentAffiliation,
)
from app.services.student_benefits import calculate_student_benefit_period
from app.services.benefit_notifications import BUSINESS_TZ, REMINDER_DAYS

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


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@dataclass(frozen=True)
class DiscardedEmail:
    outbox_id: uuid.UUID


@dataclass(frozen=True)
class ClaimedEmail:
    outbox_id: uuid.UUID
    account_id: uuid.UUID
    recipient: str
    event_id: str
    template: str
    token: str | None
    payload: dict[str, Any]


def _claim(session_factory, *, secret: bytes, now: datetime, event_id: str | None) -> ClaimedEmail | DiscardedEmail | None:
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
        if row.template == "password_setup":
            affiliation = db.get(StudentAffiliation, row.account_id)
            credential = db.get(AccountCredential, row.account_id)
            token_row = db.get(PasswordSetupToken, row.account_id)
            if (account is None or account.status != "pending_verification" or affiliation is None
                    or affiliation.status != "active" or credential is not None or token_row is None
                    or token_row.consumed_at is not None):
                row.status = "dead"
                row.locked_at = None
                row.last_error_code = "account_not_pending_setup"
                return DiscardedEmail(row.id)
            derived_token = derive_password_setup_token(row.provider_event_id, secret)
            if not hmac.compare_digest(token_row.token_hash, hashlib.sha256(derived_token.encode()).hexdigest()):
                row.status = "dead"
                row.locked_at = None
                row.last_error_code = "password_setup_superseded"
                return DiscardedEmail(row.id)
            row.status = "processing"
            row.attempt_count += 1
            row.locked_at = now
            row.last_error_code = None
            token_row.expires_at = now + TOKEN_TTL
            return ClaimedEmail(
                outbox_id=row.id, account_id=account.id, recipient=account.email_normalized,
                event_id=row.provider_event_id, template=row.template,
                token=derive_password_setup_token(row.provider_event_id, secret), payload={},
            )

        if row.template == "benefit_expiry":
            try:
                notification_id = uuid.UUID(str(row.payload_json.get("notification_id", "")))
            except (TypeError, ValueError):
                notification_id = None
            notification = db.get(AccountNotification, notification_id) if notification_id else None
            if (account is None or account.status != "active" or notification is None
                    or notification.account_id != account.id or notification.category != "benefit_expiry"
                    or notification.benefit_expires_at is None):
                row.status = "dead"
                row.locked_at = None
                row.last_error_code = "benefit_notification_invalid"
                return DiscardedEmail(row.id)
            _starts_at, current_expiry, _rule_version = calculate_student_benefit_period(db, account.id)
            if current_expiry is None or _utc(current_expiry) != _utc(notification.benefit_expires_at):
                row.status = "dead"
                row.locked_at = None
                row.last_error_code = "benefit_period_changed"
                notification.read_at = notification.read_at or now
                return DiscardedEmail(row.id)
            days_remaining = (_utc(current_expiry).astimezone(BUSINESS_TZ).date()
                              - now.astimezone(BUSINESS_TZ).date()).days
            if (days_remaining not in REMINDER_DAYS
                    or days_remaining != notification.payload_json.get("days_remaining")
                    or _utc(current_expiry) <= now):
                row.status = "dead"
                row.locked_at = None
                row.last_error_code = "benefit_reminder_window_elapsed"
                notification.read_at = notification.read_at or now
                return DiscardedEmail(row.id)
            row.status = "processing"
            row.attempt_count += 1
            row.locked_at = now
            row.last_error_code = None
            return ClaimedEmail(
                outbox_id=row.id, account_id=account.id, recipient=account.email_normalized,
                event_id=row.provider_event_id, template=row.template, token=None,
                payload={"title": notification.title, "message": notification.message,
                         "expires_on": notification.payload_json.get("expires_on"),
                         "days_remaining": notification.payload_json.get("days_remaining")},
            )

        row.status = "dead"
        row.locked_at = None
        row.last_error_code = "email_template_unsupported"
        return DiscardedEmail(row.id)


def process_email_outbox(session_factory, mailer, *, secret: bytes,
                         limit: int = 25, event_id: str | None = None,
                         now: datetime | None = None) -> dict[str, int]:
    """Attempt delivery; SMTP failure persists a bounded exponential retry."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    result = {"sent": 0, "retrying": 0, "dead": 0}
    for _ in range(limit):
        claim = _claim(session_factory, secret=secret, now=now, event_id=event_id)
        if claim is None:
            break
        if isinstance(claim, DiscardedEmail):
            result["dead"] += 1
            if event_id is not None:
                break
            continue
        try:
            if claim.template == "password_setup" and claim.token is not None:
                mailer.send_password_setup(claim.recipient, claim.token)
            elif claim.template == "benefit_expiry":
                mailer.send_benefit_expiry(claim.recipient, claim.payload)
            else:
                raise RuntimeError("unsupported email template")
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
