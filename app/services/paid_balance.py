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


def _check_credit_sources(credits: list[PaidCycleCredit]) -> None:
    """Two paid orders covering the same service days are not two earned cycles.

    Never silently void either financial fact; an operator must decide whether
    the orders are duplicate charges, an adjustment, or truly distinct service.
    """
    ordered = sorted(credits, key=lambda row: (
        utc(row.source_period_starts_at), utc(row.source_period_ends_at), str(row.id),
    ))
    for prior, following in zip(ordered, ordered[1:]):
        if utc(following.source_period_starts_at) < utc(prior.source_period_ends_at):
            raise PaidBalanceReviewRequired("Overlapping paid order periods require financial review")


def reconcile_paid_credits(session: Session, subscription: CommercialSubscription,
                           free_until: datetime | None, *, now: datetime) -> datetime | None:
    """Spend independent verified paid cycles *serially*, earliest period first.

    A future credit is scheduled after the previous one's expiry, not at the
    same moment. All rows are locked under the subscription lock. A concurrent
    callback cannot create two grants or spend the same second twice.
    """
    now = utc(now)
    free_until = utc(free_until) if free_until else None
    session.scalar(select(CommercialSubscription.id).where(
        CommercialSubscription.id == subscription.id,
    ).with_for_update())
    credit_rows = session.scalars(select(PaidCycleCredit).where(
        PaidCycleCredit.subscription_id == subscription.id,
    ).order_by(
        PaidCycleCredit.source_period_starts_at, PaidCycleCredit.source_period_ends_at,
        PaidCycleCredit.captured_at, PaidCycleCredit.id,
    ).with_for_update()).all()
    _check_credit_sources(credit_rows)
    # Previously overlapping *credit release* windows that have already begun
    # consumption cannot be repaired safely by guessing which payment was used.
    # Two future windows may be reordered without changing any consumed time.
    previous_end = None
    for credit in credit_rows:
        if credit.state in {"void", "consumed"}:
            continue
        start, end = utc(credit.release_at), utc(credit.release_at) + timedelta(seconds=credit.remaining_seconds)
        if previous_end is not None and start < previous_end and start < now:
            raise PaidBalanceReviewRequired("Overlapping already-used paid credit windows require review")
        if previous_end is None or end > previous_end:
            previous_end = end

    cursor = max(now, free_until) if free_until and free_until > now else now
    for credit in credit_rows:
        payment = session.scalar(select(CommercialPayment).where(
            CommercialPayment.id == credit.payment_id,
        ).with_for_update())
        if payment is None or payment.subscription_id != subscription.id:
            raise PaidBalanceReviewRequired("Paid credit source payment is missing or mismatched")
        if credit.state == "review":
            raise PaidBalanceReviewRequired("Paid credit requires operator review")
        _apply_source_change(session, credit, payment, now=now)
        if credit.state in {"void", "consumed"}:
            continue
        remaining = _balance(credit, now)
        if remaining <= 0:
            previous, old_release = credit.remaining_seconds, credit.release_at
            credit.consumed_seconds += credit.remaining_seconds
            credit.remaining_seconds = 0
            credit.state = "consumed"
            _event(session, credit, action="consumed", now=now,
                   previous=previous, old_release=old_release,
                   reason="paid_cycle_time_exhausted")
            continue

        target = cursor
        old_release = utc(credit.release_at)
        target_state = "held" if target > now else "consuming"
        # An already-running first credit needs no daily rewrite. Its computed
        # remaining time falls with the clock, preserving the original expiry.
        keep_running = (target == now and old_release <= now and credit.state == "consuming")
        if not keep_running and (old_release != target or credit.state != target_state):
            previous = credit.remaining_seconds
            used = credit.remaining_seconds - remaining
            credit.consumed_seconds += used
            credit.remaining_seconds = remaining
            credit.release_at = target
            credit.state = target_state
            action = "deferred" if free_until and free_until > now else (
                "released" if target == now else "stacked")
            _event(session, credit, action=action, now=now,
                   previous=previous, old_release=old_release,
                   reason="student_benefit_updated" if free_until and free_until > now
                   else "paid_credit_serial_schedule")
        # In the keep_running branch old_release + stored remaining equals
        # now + the computed current balance: both yield the same cursor.
        cursor = target + timedelta(seconds=remaining)

    baseline = max(now, free_until) if free_until and free_until > now else now
    max_end = cursor if cursor > baseline else None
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
    credited = session.scalars(select(PaidCycleCredit).where(
        PaidCycleCredit.subscription_id == subscription.id,
    ).with_for_update()).all()
    for credit in credited:
        if credit.payment_id != matches[0].id and (
            utc(credit.source_period_starts_at) < end
            and start < utc(credit.source_period_ends_at)
        ):
            raise PaidBalanceReviewRequired("Overlapping paid order periods require financial review")
    return matches[0]


def capture_paid_cycle_credit(session: Session, subscription: CommercialSubscription,
                              free_until: datetime | None, *, now: datetime) -> PaidCycleCredit | None:
    """Called only after confirmed provider pause; never invent a paid cycle."""
    now = utc(now)
    session.scalar(select(CommercialSubscription.id).where(
        CommercialSubscription.id == subscription.id,
    ).with_for_update())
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
