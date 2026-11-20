"""Idempotent in-app and email reminders for expiring Student benefits."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import uuid

from sqlalchemy import select

from app.db.models import Account, AccountNotification, EmailOutbox, StudentAffiliation
from app.services.student_benefits import calculate_student_benefit_period

BUSINESS_TZ = ZoneInfo("America/Sao_Paulo")
REMINDER_DAYS = {30, 7, 1}


def process_benefit_expiry_notifications(session_factory, *, now: datetime | None = None) -> dict[str, int]:
    """Queue each 30/7/1-day reminder once for the current aggregate expiry."""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    today = now_utc.astimezone(BUSINESS_TZ).date()
    result = {"scanned": 0, "scheduled": 0, "skipped": 0}
    with session_factory() as db, db.begin():
        accounts = db.scalars(
            select(Account).join(StudentAffiliation, StudentAffiliation.account_id == Account.id)
            .where(Account.status == "active", StudentAffiliation.status == "active")
            .order_by(Account.id).with_for_update(of=Account, skip_locked=True)
        ).all()
        for account in accounts:
            result["scanned"] += 1
            _starts_at, expires_at, _rule_version = calculate_student_benefit_period(db, account.id)
            if expires_at is None:
                continue
            expires_on = expires_at.astimezone(BUSINESS_TZ).date()
            days_remaining = (expires_on - today).days
            if days_remaining not in REMINDER_DAYS:
                continue

            key = f"student-benefit-expiry:{expires_on.isoformat()}:{days_remaining}"
            existing = db.scalar(select(AccountNotification.id).where(
                AccountNotification.account_id == account.id,
                AccountNotification.notification_key == key,
            ))
            if existing is not None:
                result["skipped"] += 1
                continue

            date_label = expires_on.strftime("%d/%m/%Y")
            if days_remaining == 1:
                title = "Seu período gratuito termina amanhã"
                lead = "Seu período gratuito do Vivaion Conecta termina amanhã"
            else:
                title = f"Seu período gratuito termina em {days_remaining} dias"
                lead = f"Seu período gratuito do Vivaion Conecta termina em {days_remaining} dias"
            message = (
                f"{lead}, em {date_label}. Para manter seu perfil publicado, acesse sua conta "
                "e confira a mensalidade vigente e as ofertas disponíveis. As condições serão "
                "mostradas antes de qualquer contratação."
            )
            notification_id = uuid.uuid4()
            payload = {
                "notification_id": str(notification_id),
                "days_remaining": days_remaining,
                "expires_on": expires_on.isoformat(),
                "message": message,
            }
            db.add(AccountNotification(
                id=notification_id, account_id=account.id, notification_key=key,
                category="benefit_expiry", title=title, message=message,
                payload_json=payload, benefit_expires_at=expires_at,
            ))
            db.add(EmailOutbox(
                id=uuid.uuid4(), provider="conecta_notifications",
                provider_event_id=f"{account.id}:{key}", account_id=account.id,
                template="benefit_expiry", payload_json=payload, status="pending",
                attempt_count=0, next_attempt_at=now_utc,
            ))
            result["scheduled"] += 1
    return result
