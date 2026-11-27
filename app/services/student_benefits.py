"""Calendar-month product benefits for explicitly linked Vivaion Student accounts."""
from __future__ import annotations

import calendar
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Account, BenefitRule, CommercialEntitlement, ProfessionalProfile,
    StudentAffiliation, StudentProductBenefit, StudentBenefitLedgerEntry,
)

PRIORITY_PRODUCT_TYPES = {"pos_graduacao", "formacao", "curso_livre"}
PRODUCT_TYPE_PATTERN = r"^[a-z][a-z0-9_]{1,31}$"
BUNDLE_REFERENCE_PREFIX = "student-benefits:"
BENEFIT_TIMEZONE = timezone(timedelta(hours=-3))  # Brazil (America/Sao_Paulo).
# Product access released before the public launch receives its full grant starting at launch.
LEGACY_STUDENT_BENEFIT_CUTOFF = datetime(2026, 12, 7, tzinfo=BENEFIT_TIMEZONE)


def valid_product_type(value: object) -> bool:
    """Accept stable LMS nature codes while preserving configured priority tiers."""
    return isinstance(value, str) and re.fullmatch(PRODUCT_TYPE_PATTERN, value) is not None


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
    if product_type not in PRIORITY_PRODUCT_TYPES:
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


def _student_benefit_segments(session: Session, account_id: uuid.UUID) -> list[dict]:
    rows = session.scalars(
        select(StudentProductBenefit).where(
            StudentProductBenefit.account_id == account_id,
            StudentProductBenefit.provider == "vivaion_student",
        ).order_by(StudentProductBenefit.access_released_at, StudentProductBenefit.benefit_months.desc(), StudentProductBenefit.source_reference)
    ).all()
    if not rows:
        return []
    adjustments = session.scalars(
        select(StudentBenefitLedgerEntry).where(
            StudentBenefitLedgerEntry.account_id == account_id,
        ).order_by(StudentBenefitLedgerEntry.source_changed_at, StudentBenefitLedgerEntry.recorded_at, StudentBenefitLedgerEntry.id)
    ).all()
    latest_by_source = {}
    for entry in adjustments:
        latest_by_source[entry.source_reference] = entry

    segments: list[dict] = []
    expires_at: datetime | None = None
    for purchase in rows:
        adjustment = latest_by_source.get(purchase.source_reference)
        if purchase.status != "active" and adjustment is None:
            # Legacy reversals before the append-only ledger do not affect new awards.
            continue
        released_at = _utc(purchase.access_released_at)
        effective_release = (
            _utc(LEGACY_STUDENT_BENEFIT_CUTOFF)
            if released_at < _utc(LEGACY_STUDENT_BENEFIT_CUTOFF)
            else released_at
        )
        base = effective_release if expires_at is None else max(effective_release, expires_at)
        full_end = add_calendar_months(base, purchase.benefit_months)
        calendar_seconds = max(0, int((full_end - base).total_seconds()))
        gross_seconds = int(Decimal(calendar_seconds) * Decimal(str(purchase.benefit_fraction)))
        # Reaffirmations and compensations also retain time already consumed.
        # Falling back to the reduced gross grant would erase that time after
        # a partial refund whose remaining fraction is below prior usage.
        effective_seconds = (
            max(0, int(adjustment.effective_duration_seconds))
            if adjustment is not None and adjustment.action in {"partial_refund", "revocation", "compensation"}
            else max(gross_seconds, int(adjustment.consumed_seconds) if adjustment else 0)
        )
        end = base + timedelta(seconds=effective_seconds)
        segments.append({
            "source_reference": purchase.source_reference,
            "status": purchase.status,
            "start": base,
            "end": end,
            "calendar_seconds": calendar_seconds,
            "gross_seconds": gross_seconds,
            "effective_seconds": effective_seconds,
            "purchase": purchase,
        })
        expires_at = end
    return segments


def calculate_student_benefit_period(session: Session, account_id: uuid.UUID) -> tuple[datetime | None, datetime | None, int]:
    """Return the stacked Student benefit period, retaining consumed time after reversals."""
    affiliation = session.get(StudentAffiliation, account_id)
    active_purchases = session.scalars(
        select(StudentProductBenefit).where(
            StudentProductBenefit.account_id == account_id,
            StudentProductBenefit.provider == "vivaion_student",
            StudentProductBenefit.status == "active",
        ).order_by(StudentProductBenefit.access_released_at, StudentProductBenefit.benefit_months.desc(), StudentProductBenefit.source_reference)
    ).all()
    if affiliation is None or affiliation.status != "active" or not active_purchases:
        return None, None, 0
    segments = _student_benefit_segments(session, account_id)
    if not segments:
        return None, None, 0
    starts_at = min(
        max(_utc(purchase.access_released_at), _utc(LEGACY_STUDENT_BENEFIT_CUTOFF))
        for purchase in active_purchases
    )
    expires_at = segments[-1]["end"]
    max_rule_version = max(purchase.rule_version for purchase in active_purchases)
    return starts_at, expires_at, max_rule_version


def compensate_duplicate_student_benefit(session: Session, *, account_id: uuid.UUID,
                                            source_reference: str, event_id: str,
                                            now: datetime | None = None) -> str:
    """Append an auditable zero-duration correction for a duplicate provider grant.

    This is only for known ingestion duplicates after their provider grant has
    already been revoked. Ordinary refunds must continue to retain consumed time.
    """
    recorded_at = _utc(now or datetime.now(timezone.utc))
    account = session.scalar(select(Account).where(Account.id == account_id).with_for_update())
    if account is None:
        raise ValueError("student_benefit_account_missing")
    purchase = session.scalar(select(StudentProductBenefit).where(
        StudentProductBenefit.account_id == account_id,
        StudentProductBenefit.provider == "vivaion_student",
        StudentProductBenefit.source_reference == source_reference,
    ).with_for_update())
    if purchase is None:
        raise ValueError("student_benefit_purchase_missing")
    if purchase.status != "revoked":
        raise ValueError("duplicate_student_benefit_must_be_revoked")
    existing = session.scalar(select(StudentBenefitLedgerEntry).where(
        StudentBenefitLedgerEntry.provider_event_id == event_id,
    ))
    if existing is not None:
        return "already_compensated"
    latest = session.scalar(select(StudentBenefitLedgerEntry).where(
        StudentBenefitLedgerEntry.account_id == account_id,
        StudentBenefitLedgerEntry.source_reference == source_reference,
    ).order_by(StudentBenefitLedgerEntry.source_changed_at.desc(),
               StudentBenefitLedgerEntry.recorded_at.desc(),
               StudentBenefitLedgerEntry.id.desc()).limit(1))
    if latest is None:
        raise ValueError("duplicate_student_benefit_ledger_missing")
    if latest.action == "compensation" and (latest.details or {}).get("reason") == "duplicate_installment_reconciliation":
        return "already_compensated"
    previous_duration = max(0, int(latest.effective_duration_seconds))
    changed_at = max(recorded_at, _utc(latest.source_changed_at) + timedelta(microseconds=1))
    session.add(StudentBenefitLedgerEntry(
        id=uuid.uuid4(), account_id=account_id, source_reference=source_reference,
        provider_event_id=event_id, action="compensation", source_changed_at=changed_at,
        recorded_at=recorded_at, product_type=purchase.product_type,
        benefit_months=purchase.benefit_months, rule_version=purchase.rule_version,
        previous_fraction=latest.new_fraction, new_fraction=Decimal("0"),
        consumed_seconds=0, duration_delta_seconds=-previous_duration,
        effective_duration_seconds=0,
        details={"status": "revoked", "reason": "duplicate_installment_reconciliation"},
    ))
    session.flush()
    refresh_student_benefit_entitlement(session, account_id, now=recorded_at)
    return "compensated_duplicate"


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
    queue_benefit_subscription_sync(session, account_id, expires_at, starts_at=starts_at, now=now)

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
    """Apply a trusted Student product grant or revoke its full benefit.

    A product only grants Conecta time while it is fully paid. A later partial
    refund or unpaid balance revokes the remaining benefit for that product;
    time already used remains in the append-only ledger.
    """
    if not valid_product_type(product_type):
        raise ValueError("Unsupported Vivaion product type")
    account = session.scalar(select(Account).where(Account.id == account_id).with_for_update())
    affiliation = session.get(StudentAffiliation, account_id)
    if account is None or affiliation is None or affiliation.status != "active":
        return "ignored_no_active_student_link"

    source_changed_at = _utc(changed_at)
    access_released_at = _utc(access_released_at)
    recorded_at = datetime.now(timezone.utc)
    try:
        fraction = Decimal(str(benefit_fraction))
    except (InvalidOperation, ValueError):
        raise ValueError("Invalid benefit fraction") from None
    if not fraction.is_finite() or fraction <= 0 or fraction > 1:
        raise ValueError("Invalid benefit fraction")
    row = session.scalar(select(StudentProductBenefit).where(
        StudentProductBenefit.provider == "vivaion_student",
        StudentProductBenefit.source_reference == source_reference,
    ).with_for_update())
    if row is not None and row.account_id != account_id:
        raise ValueError("Purchase reference belongs to another account")
    if row is not None:
        previous = _utc(row.source_changed_at)
        if source_changed_at <= previous:
            return "ignored_stale_event"
        if row.product_type != product_type:
            raise ValueError("Purchase reference product type changed")
        if _utc(row.access_released_at) != access_released_at:
            raise ValueError("Purchase reference access release date changed")
    elif active and fraction != Decimal("1"):
        # A new purchase is not eligible until Student confirms full payment.
        return "ignored_incomplete_purchase"

    if row is not None and active and fraction < Decimal("1"):
        # A later partial refund or unpaid installment cancels this product's
        # remaining benefit instead of shortening it proportionally.
        active = False

    segments_before = {item["source_reference"]: item for item in _student_benefit_segments(session, account_id)}
    previous_fraction = Decimal(str(row.benefit_fraction)) if row is not None else None
    previous_status = row.status if row is not None else None
    previous_segment = segments_before.get(source_reference)
    previous_duration = previous_segment["effective_seconds"] if previous_segment else 0
    consumed_seconds = 0
    effective_seconds = 0
    if row is None:
        rule = benefit_rule_for(session, product_type)
        if rule is None or rule.duration_months is None:
            raise ValueError("No active calendar-month rule for product")
        row = StudentProductBenefit(
            id=uuid.uuid4(), account_id=account_id, provider="vivaion_student",
            source_reference=source_reference, product_type=product_type,
            status="active" if active else "revoked", purchased_at=access_released_at,
            access_released_at=access_released_at,
            benefit_fraction=fraction if active else Decimal("1"), source_changed_at=source_changed_at,
            last_event_id=event_id, benefit_months=rule.duration_months, rule_version=rule.version,
        )
        session.add(row)
        session.flush()
        if active:
            segment = next((item for item in _student_benefit_segments(session, account_id) if item["source_reference"] == source_reference), None)
            effective_seconds = segment["effective_seconds"] if segment else 0
    else:
        if previous_segment is not None:
            consumed_seconds = min(
                previous_duration,
                max(0, int((recorded_at - previous_segment["start"]).total_seconds())),
            )
        elif previous_status == "revoked":
            consumed_seconds = previous_duration
        if active:
            base = previous_segment["start"] if previous_segment is not None else max(
                access_released_at,
                max((item["end"] for item in segments_before.values()), default=access_released_at),
            )
            calendar_seconds = max(0, int((add_calendar_months(base, row.benefit_months) - base).total_seconds()))
            new_gross_seconds = int(Decimal(calendar_seconds) * fraction)
            effective_seconds = max(consumed_seconds, new_gross_seconds)
            if previous_status == "active" and previous_fraction == fraction and previous_segment is not None:
                effective_seconds = previous_duration
            row.status = "active"
            row.benefit_fraction = fraction
        else:
            effective_seconds = consumed_seconds
            row.status = "revoked"
        row.purchased_at = access_released_at
        row.source_changed_at = source_changed_at
        row.last_event_id = event_id
    session.flush()

    if not active:
        action = "revocation"
        ledger_fraction = Decimal("0")
    elif previous_status == "revoked" or (previous_fraction is not None and fraction > previous_fraction):
        action = "compensation"
        ledger_fraction = fraction
    elif previous_fraction is not None and (
        fraction < previous_fraction
        or (previous_segment is not None and previous_duration < previous_segment["gross_seconds"])
    ):
        action = "partial_refund"
        ledger_fraction = fraction
    else:
        action = "grant"
        ledger_fraction = fraction
    session.add(StudentBenefitLedgerEntry(
        id=uuid.uuid4(), account_id=account_id, source_reference=source_reference,
        provider_event_id=event_id, action=action, source_changed_at=source_changed_at,
        recorded_at=recorded_at, product_type=product_type,
        benefit_months=row.benefit_months, rule_version=row.rule_version,
        previous_fraction=previous_fraction, new_fraction=ledger_fraction,
        consumed_seconds=consumed_seconds,
        duration_delta_seconds=effective_seconds - previous_duration,
        effective_duration_seconds=effective_seconds,
        details={"status": row.status, "access_released_at": access_released_at.isoformat()},
    ))
    session.flush()
    refresh_student_benefit_entitlement(session, account_id, now=recorded_at)
    return "benefit_updated"


def revoke_student_products_on_consent_withdrawal(
    session: Session, *, account_id: uuid.UUID, event_id: str,
    revoked_at: datetime,
) -> list[tuple[str, str, str]]:
    """Deactivate every Student grant even if affiliation is already revoked.

    Only call from a validated, signed consent-withdrawal event. This is not an
    ordinary product refund: source timestamps may predate a later product
    amendment, but withdrawal must block future free access until a new valid
    purchase/renewal event is received after a new consent.
    """
    revoked_at = _utc(revoked_at)
    recorded_at = datetime.now(timezone.utc)
    rows = session.scalars(select(StudentProductBenefit).where(
        StudentProductBenefit.account_id == account_id,
        StudentProductBenefit.provider == "vivaion_student",
        StudentProductBenefit.status == "active",
    ).order_by(
        StudentProductBenefit.access_released_at,
        StudentProductBenefit.benefit_months.desc(),
        StudentProductBenefit.source_reference,
    ).with_for_update()).all()
    if not rows:
        return []
    prior_segments = {row["source_reference"]: row for row in _student_benefit_segments(session, account_id)}
    reversed_products: list[tuple[str, str, str]] = []
    for row in rows:
        event_reference = "student-revoke:" + uuid.uuid5(
            uuid.NAMESPACE_URL, f"{event_id}:{row.source_reference}"
        ).hex
        # The provider ledger's unique event reference is a second dedupe layer.
        prior_ledger = session.scalar(select(StudentBenefitLedgerEntry.id).where(
            StudentBenefitLedgerEntry.provider_event_id == event_reference
        ).limit(1))
        if prior_ledger is not None:
            continue
        previous = prior_segments.get(row.source_reference)
        previous_seconds = previous["effective_seconds"] if previous else 0
        used = min(previous_seconds, max(0, int(
            (recorded_at - previous["start"]).total_seconds()
        ))) if previous else 0
        previous_fraction = Decimal(str(row.benefit_fraction))
        changed_at = max(revoked_at, _utc(row.source_changed_at))
        row.status = "revoked"
        row.source_changed_at = changed_at
        row.last_event_id = event_reference
        session.add(StudentBenefitLedgerEntry(
            id=uuid.uuid4(), account_id=account_id,
            source_reference=row.source_reference, provider_event_id=event_reference,
            action="revocation", source_changed_at=changed_at,
            recorded_at=recorded_at, product_type=row.product_type,
            benefit_months=row.benefit_months, rule_version=row.rule_version,
            previous_fraction=previous_fraction, new_fraction=Decimal("0"),
            consumed_seconds=used,
            duration_delta_seconds=used - previous_seconds,
            effective_duration_seconds=used,
            details={
                "status": "revoked", "cause": "student_consent_withdrawn",
                "revoked_at": revoked_at.isoformat(),
                "access_released_at": _utc(row.access_released_at).isoformat(),
            },
        ))
        reversed_products.append((row.product_type, row.source_reference, event_reference))
    session.flush()
    return reversed_products
