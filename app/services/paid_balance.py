"""Local, auditable paid-service-time protection; no assumed Appmax billing semantics.

Provider pause/activate describes recurring status, NOT a promise about prorated
remaining days. Freeze time only after a verified pause and only from one paid
period. The remote release is gated separately until sandbox verification.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    CommercialEntitlement, CommercialPayment, CommercialSubscription,
    PaidCycleCredit, PaidCycleCreditEvent,
)


class PaidBalanceReviewRequired(ValueError):
    """No safe automatic balance or billing action without reconciliation."""


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _event(session: Session, credit: PaidCycleCredit, *, action: str, now: datetime,
           previous: int, old_release: datetime | None, reason: str) -> None:
    session.add(PaidCycleCreditEvent(
        id=uuid.uuid4(), credit_id=credit.id,
        event_key=f"{credit.id}:{action}:{uuid.uuid4().hex}",
        action=action, occurred_at=now,
        previous_seconds=previous, remaining_seconds=credit.remaining_seconds,
        old_release_at=old_release, new_release_at=credit.release_at, reason=reason,
    ))


def _balance(credit: PaidCycleCredit, now: datetime) -> int:
    """Account for credit already used after its release, without mutating the ledger."""
    if credit.state in {"void", "consumed", "review"}:
        return 0
    elapsed = max(0, int((now - utc(credit.release_at)).total_seconds()))
    return max(0, credit.remaining_seconds - elapsed)


def credit_end(credit: PaidCycleCredit, now: datetime) -> datetime | None:
    if _balance(credit, now) <= 0:
        return None
    return utc(credit.release_at) + timedelta(seconds=credit.remaining_seconds)


def _apply_source_change(session: Session, credit: PaidCycleCredit,
                         payment: CommercialPayment, *, now: datetime) -> None:
    """Reduce only unconsumed time; never generate debt after a refund."""
    if credit.state in {"void", "consumed"}:
        return
    allowed_seconds = (credit.original_seconds *
                       max(0, payment.amount_cents - payment.refunded_amount_cents) //
                       max(1, payment.amount_cents))
    if payment.status not in {"paid", "partially_refunded"}:
        allowed_seconds = 0
    if allowed_seconds >= credit.consumed_seconds + _balance(credit, now):
        return
    old, old_release = credit.remaining_seconds, credit.release_at
    # Commit consumption at the point of financial correction.
    consumed_since_release = max(0, credit.remaining_seconds - _balance(credit, now))
    credit.consumed_seconds += consumed_since_release
    credit.remaining_seconds = max(0, allowed_seconds - credit.consumed_seconds)
    credit.release_at = now
    credit.state = "void" if allowed_seconds == 0 else ("consuming" if credit.remaining_seconds else "consumed")
    _event(session, credit, action="source_adjusted", now=now, previous=old,
           old_release=old_release, reason="payment_refund_or_dispute")


def reconcile_paid_credits(session: Session, subscription: CommercialSubscription,
                           free_until: datetime | None, *, now: datetime) -> datetime | None:
    """Adjust held time when a benefit is extended, shortened or revoked.

    Returns the latest local protected expiry; does not call Appmax. All writes
    must occur while the subscription row is locked in a caller transaction.
    """
    now = utc(now)
    free_until = utc(free_until) if free_until else None
    credit_rows = session.scalars(select(PaidCycleCredit).where(
        PaidCycleCredit.subscription_id == subscription.id,
    ).order_by(PaidCycleCredit.captured_at, PaidCycleCredit.id).with_for_update()).all()
    max_end = None
    for credit in credit_rows:
        payment = session.get(CommercialPayment, credit.payment_id)
        if payment is None or payment.subscription_id != subscription.id:
            raise PaidBalanceReviewRequired("Paid credit source payment is missing or mismatched")
        if credit.state == "review":
            raise PaidBalanceReviewRequired("Paid credit requires operator review")
        _apply_source_change(session, credit, payment, now=now)
        if credit.state in {"void", "consumed"}:
            continue
        current = _balance(credit, now)
        if current == 0:
            old, old_release = credit.remaining_seconds, credit.release_at
            credit.consumed_seconds += credit.remaining_seconds
            credit.remaining_seconds = 0
            credit.state = "consumed"
            _event(session, credit, action="consumed", now=now, previous=old,
                   old_release=old_release, reason="paid_cycle_time_exhausted")
            continue
        future_free = free_until is not None and free_until > now
        if future_free:
            new_release = free_until
            old_seconds, old_release = credit.remaining_seconds, credit.release_at
            if utc(credit.release_at) <= now:
                # The credit had begun; preserve only unused seconds when a new
                # Student benefit arrives, rather than granting time twice.
                used = credit.remaining_seconds - current
                if used:
                    credit.consumed_seconds += used
                    credit.remaining_seconds = current
            if utc(credit.release_at) != new_release or credit.state != "held":
                credit.release_at = new_release
                credit.state = "held"
                _event(session, credit, action="deferred", now=now, previous=old_seconds,
                       old_release=old_release, reason="student_benefit_updated")
        else:
            if utc(credit.release_at) > now:
                old, old_release = credit.remaining_seconds, credit.release_at
                credit.release_at = now
                credit.state = "consuming"
                _event(session, credit, action="released", now=now, previous=old,
                       old_release=old_release, reason="student_benefit_ended_or_revoked")
            elif credit.state == "held":
                old, old_release = credit.remaining_seconds, credit.release_at
                credit.state = "consuming"
                _event(session, credit, action="released", now=now, previous=old,
                       old_release=old_release, reason="student_benefit_elapsed")
        until = credit_end(credit, now)
        if until is not None and (max_end is None or until > max_end):
            max_end = until

    # The paid-credit time has its own publication window. Never mutate the
    # provider payment's original period, and never infer provider next_charge.
    if subscription.professional_id is not None and subscription.benefit_pause_active:
        entitlement = session.scalar(select(CommercialEntitlement).where(
            CommercialEntitlement.professional_id == subscription.professional_id,
            CommercialEntitlement.source == "subscription",
            CommercialEntitlement.source_reference == subscription.provider_subscription_id,
        ).with_for_update())
        if entitlement is not None:
            if max_end is not None and not (free_until and free_until > now):
                entitlement.status = "subscription_active"
                entitlement.starts_at = now
                entitlement.expires_at = max_end
            elif not (free_until and free_until > now) and max_end is None:
                entitlement.status = "expired"
    return max_end


def validate_paid_cycle_source(session: Session, subscription: CommercialSubscription, *, now: datetime) -> CommercialPayment | None:
    """Fail before a remote pause if known paid time lacks matching evidence."""
    now = utc(now)
    end = utc(subscription.current_period_ends_at) if subscription.current_period_ends_at else None
    if end is None or end <= now:
        return None
    start = utc(subscription.current_period_starts_at) if subscription.current_period_starts_at else None
    if start is None or start > now:
        raise PaidBalanceReviewRequired("Cannot freeze a paid cycle without its verified start")
    payments = session.scalars(select(CommercialPayment).where(
        CommercialPayment.subscription_id == subscription.id,
        CommercialPayment.provider == subscription.provider,
        CommercialPayment.status == "paid",
        CommercialPayment.refunded_amount_cents == 0,
        CommercialPayment.period_starts_at.is_not(None),
        CommercialPayment.period_ends_at.is_not(None),
    ).with_for_update()).all()
    matches = [p for p in payments if utc(p.period_starts_at) <= now < utc(p.period_ends_at)
               and utc(p.period_starts_at) == start and utc(p.period_ends_at) == end
               and p.amount_cents == subscription.monthly_price_cents]
    if len(matches) != 1:
        raise PaidBalanceReviewRequired("Paid cycle must match exactly one settled provider order")
    return matches[0]


def capture_paid_cycle_credit(session: Session, subscription: CommercialSubscription,
                              free_until: datetime | None, *, now: datetime) -> PaidCycleCredit | None:
    """Called only after confirmed provider pause; never invent a paid cycle."""
    now = utc(now)
    payment = validate_paid_cycle_source(session, subscription, now=now)
    if payment is None:
        return None
    start = utc(payment.period_starts_at)
    end = utc(payment.period_ends_at)
    existing = session.scalar(select(PaidCycleCredit).where(
        PaidCycleCredit.payment_id == payment.id,
    ).with_for_update())
    if existing is not None:
        if existing.subscription_id != subscription.id:
            raise PaidBalanceReviewRequired("Paid cycle already assigned to another subscription")
        return existing
    seconds = max(0, int((end - now).total_seconds()))
    if seconds < 1:
        return None
    release = max(now, utc(free_until)) if free_until else now
    credit = PaidCycleCredit(
        id=uuid.uuid4(), subscription_id=subscription.id, payment_id=payment.id,
        source_period_starts_at=start, source_period_ends_at=end, captured_at=now,
        original_seconds=seconds, remaining_seconds=seconds, consumed_seconds=0,
        release_at=release, state="held" if release > now else "consuming",
    )
    session.add(credit)
    _event(session, credit, action="captured", now=now, previous=0,
           old_release=None, reason="provider_pause_verified")
    session.flush()
    return credit


def balance_snapshot(credit: PaidCycleCredit, *, now: datetime) -> dict:
    now = utc(now)
    return {
        "credit_id": str(credit.id), "source_payment_id": str(credit.payment_id),
        "captured_at": utc(credit.captured_at).isoformat(),
        "source_period_ends_at": utc(credit.source_period_ends_at).isoformat(),
        "original_seconds": credit.original_seconds, "consumed_seconds": credit.consumed_seconds,
        "remaining_seconds": _balance(credit, now),
        "release_at": utc(credit.release_at).isoformat(),
        "protected_until": credit_end(credit, now).isoformat() if credit_end(credit, now) else None,
        "state": credit.state,
    }
