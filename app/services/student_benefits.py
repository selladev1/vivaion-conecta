"""Calendar-month product benefits for explicitly linked Vivaion Student accounts."""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Account, BenefitRule, CommercialEntitlement, ProfessionalProfile,
    StudentAffiliation, StudentProductBenefit,
)

PRODUCT_TYPES = {"pos_graduacao", "formacao", "curso_livre", "mentoria", "evento", "imersao", "seminario", "outro"}
BUNDLE_REFERENCE_PREFIX = "student-benefits:"


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def add_calendar_months(value: datetime, months: int) -> datetime:
    """Add whole calendar months, clamping the day to the target month."""
    value = _utc(value)
    target = value.year * 12 + (value.month - 1) + months
    year, month0 = divmod(target, 12)
    month = month0 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def benefit_rule_for(session: Session, product_type: str) -> BenefitRule | None:
    references = [product_type]
    if product_type not in {"pos_graduacao", "formacao", "curso_livre"}:
        references.append("outro")
    rules = session.scalars(
        select(BenefitRule).where(
            BenefitRule.provider == "vivaion_student",
            BenefitRule.product_reference.in_(references),
            BenefitRule.benefit_type == "exemption",
            BenefitRule.active.is_(True),
        ).order_by(BenefitRule.version.desc())
    ).all()
    if not rules:
        return None
    return next((rule for rule in rules if rule.product_reference == product_type), rules[0])


def calculate_student_benefit_period(session: Session, account_id: uuid.UUID) -> tuple[datetime | None, datetime | None, int]:
    """Return the current stacked Student benefit period for one linked account."""
    affiliation = session.get(StudentAffiliation, account_id)
    active_purchases = session.scalars(
        select(StudentProductBenefit).where(
            StudentProductBenefit.account_id == account_id,
            StudentProductBenefit.provider == "vivaion_student",
            StudentProductBenefit.status == "active",
        ).order_by(StudentProductBenefit.access_released_at, StudentProductBenefit.benefit_months.desc(), StudentProductBenefit.source_reference)
    ).all()
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    max_rule_version = 0
    if affiliation is not None and affiliation.status == "active":
        for purchase in active_purchases:
            released_at = _utc(purchase.access_released_at)
            base = released_at if expires_at is None else max(released_at, expires_at)
            full_end = add_calendar_months(base, purchase.benefit_months)
            fraction = Decimal(str(purchase.benefit_fraction))
            expires_at = base + timedelta(seconds=(full_end - base).total_seconds() * float(fraction))
            starts_at = released_at if starts_at is None else min(starts_at, released_at)
            max_rule_version = max(max_rule_version, purchase.rule_version)
    return starts_at, expires_at, max_rule_version


def refresh_student_benefit_entitlement(session: Session, account_id: uuid.UUID,
                                        *, now: datetime | None = None) -> datetime | None:
    """Recompute one aggregate entitlement from idempotent active purchase rows."""
    now = _utc(now or datetime.now(timezone.utc))
    account = session.scalar(select(Account).where(Account.id == account_id).with_for_update())
    if account is None:
        return None
    profile = session.scalar(select(ProfessionalProfile).where(
        ProfessionalProfile.account_id == account_id
    ).with_for_update())
    starts_at, expires_at, max_rule_version = calculate_student_benefit_period(session, account_id)

    from app.services.subscription_sync import queue_benefit_subscription_sync
    queue_benefit_subscription_sync(session, account_id, expires_at, now=now)

    if profile is None:
        return expires_at

    reference = f"student-benefits:{account_id}"
    entitlement = session.scalar(select(CommercialEntitlement).where(
        CommercialEntitlement.professional_id == profile.id,
        CommercialEntitlement.source == "student_link",
        CommercialEntitlement.source_reference == reference,
    ).with_for_update())
    if expires_at is None or starts_at is None:
        if entitlement is not None and entitlement.status == "exemption_active":
            entitlement.status = "revoked"
        return None

    if entitlement is None:
        entitlement = CommercialEntitlement(
            id=uuid.uuid4(), professional_id=profile.id,
            source="student_link", source_reference=reference,
            status="exemption_active", starts_at=starts_at, expires_at=expires_at,
            rule_version=max_rule_version,
        )
        session.add(entitlement)
    else:
        entitlement.status = "exemption_active"
        entitlement.starts_at = starts_at
        entitlement.expires_at = expires_at
        entitlement.rule_version = max_rule_version
    session.flush()
    return expires_at


def apply_student_product_event(session: Session, *, account_id: uuid.UUID,
                                event_id: str, source_reference: str,
                                product_type: str, access_released_at: datetime,
                                changed_at: datetime, active: bool,
                                benefit_fraction: Decimal | float | str = Decimal("1")) -> str:
    """Apply a grant/revocation from a trusted, opted-in Vivaion Student source."""
    if product_type not in PRODUCT_TYPES:
        raise ValueError("Unsupported Vivaion product type")
    account = session.scalar(select(Account).where(Account.id == account_id).with_for_update())
    affiliation = session.get(StudentAffiliation, account_id)
    if account is None or affiliation is None or affiliation.status != "active":
        return "ignored_no_active_student_link"

    source_changed_at = _utc(changed_at)
    access_released_at = _utc(access_released_at)
    try:
        fraction = Decimal(str(benefit_fraction))
    except (InvalidOperation, ValueError):
        raise ValueError("Invalid benefit fraction") from None
    if not fraction.is_finite() or fraction <= 0 or fraction > 1:
        raise ValueError("Invalid benefit fraction")
    if active and fraction != Decimal("1"):
        raise ValueError("Conecta benefit requires the product to be fully paid")
    if not active:
        fraction = Decimal("1")
    row = session.scalar(select(StudentProductBenefit).where(
        StudentProductBenefit.provider == "vivaion_student",
        StudentProductBenefit.source_reference == source_reference,
    ).with_for_update())
    if row is not None and row.account_id != account_id:
        raise ValueError("Purchase reference belongs to another account")
    if row is not None:
        previous = _utc(row.source_changed_at)
        if source_changed_at < previous:
            return "ignored_stale_event"
        if row.product_type != product_type:
            raise ValueError("Purchase reference product type changed")
        row.status = "active" if active else "revoked"
        row.purchased_at = access_released_at
        row.access_released_at = access_released_at
        row.benefit_fraction = fraction
        row.source_changed_at = source_changed_at
        row.last_event_id = event_id
    else:
        rule = benefit_rule_for(session, product_type)
        if rule is None or rule.duration_months is None:
            raise ValueError("No active calendar-month rule for product")
        row = StudentProductBenefit(
            id=uuid.uuid4(), account_id=account_id, provider="vivaion_student",
            source_reference=source_reference, product_type=product_type,
            status="active" if active else "revoked", purchased_at=access_released_at,
            access_released_at=access_released_at,
            benefit_fraction=fraction, source_changed_at=source_changed_at, last_event_id=event_id,
            benefit_months=rule.duration_months, rule_version=rule.version,
        )
        session.add(row)
        session.flush()
    session.flush()
    refresh_student_benefit_entitlement(session, account_id)
    return "benefit_updated"
