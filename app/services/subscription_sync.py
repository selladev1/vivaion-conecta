"""Queue benefit-driven Appmax pause/resume operations; never call providers inline."""
from __future__ import annotations

from datetime import datetime, timezone
import os
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CommercialSubscription, CommercialSubscriptionOperation, CommercialSubscriptionPolicy

_ACTIVE_OPERATION_STATES = ("queued", "retry", "processing")


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def appmax_sync_enabled() -> bool:
    return os.getenv("CONECTA_APPMAX_BENEFIT_SYNC_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def queue_benefit_subscription_sync(session: Session, account_id: uuid.UUID,
                                    expires_at: datetime | None, *, now: datetime | None = None) -> int:
    """Reconcile desired state and supersede obsolete work, including no-op transitions."""
    now = _utc(now or datetime.now(timezone.utc))
    expires_at = _utc(expires_at)
    policy = session.scalar(select(CommercialSubscriptionPolicy).where(
        CommercialSubscriptionPolicy.active.is_(True)
    ).order_by(CommercialSubscriptionPolicy.version.desc()).limit(1))
    should_pause = bool(policy and policy.pause_during_student_benefit and expires_at and expires_at > now)
    # Terminal subscriptions must also cancel any queued automation. Ignoring them
    # here would allow a stale request to reactivate or pause a canceled account.
    subscriptions = session.scalars(select(CommercialSubscription).where(
        CommercialSubscription.account_id == account_id,
        CommercialSubscription.provider == "appmax",
    ).with_for_update()).all()
    queued = 0
    changed = False
    for subscription in subscriptions:
        pending = session.scalars(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription.id,
            CommercialSubscriptionOperation.status.in_(_ACTIVE_OPERATION_STATES),
        ).with_for_update()).all()

        action = None
        desired = None
        if should_pause:
            if subscription.status == "active" or (
                subscription.status == "paused" and subscription.benefit_pause_active
                and _utc(subscription.benefit_pause_until) != expires_at
            ):
                action, desired = "pause", expires_at
        elif subscription.benefit_pause_active and subscription.status == "paused":
            action = "activate"

        same = next((
            row for row in pending
            if action is not None and row.action == action and _utc(row.desired_until) == desired
        ), None)
        for row in pending:
            if row is not same:
                # A provider call already in flight cannot be canceled. The worker
                # records its verified result, then reconciles the latest benefit.
                row.status = "superseded"
                row.updated_at = now
                changed = True
        if action is None or same is not None:
            continue

        key_suffix = desired.isoformat() if desired else "now"
        key = f"{subscription.id}:{action}:{key_suffix}:{uuid.uuid4()}"
        session.add(CommercialSubscriptionOperation(
            id=uuid.uuid4(), subscription_id=subscription.id,
            operation_key=key, action=action, status="queued",
            desired_until=desired, attempts=0, next_attempt_at=now,
        ))
        queued += 1
    if queued or changed:
        session.flush()
    return queued
