"""Queue benefit-driven Appmax pause/resume operations; never call providers inline."""
from __future__ import annotations

from datetime import datetime, timezone
import os
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CommercialSubscription, CommercialSubscriptionOperation, CommercialSubscriptionPolicy

_ACTIVE_OPERATION_STATES = ("queued", "retry", "processing")


def appmax_sync_enabled() -> bool:
    return os.getenv("CONECTA_APPMAX_BENEFIT_SYNC_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def queue_benefit_subscription_sync(session: Session, account_id: uuid.UUID,
                                    expires_at: datetime | None, *, now: datetime | None = None) -> int:
    """Queue one desired provider state per linked Appmax subscription."""
    now = now or datetime.now(timezone.utc)
    policy = session.scalar(select(CommercialSubscriptionPolicy).where(
        CommercialSubscriptionPolicy.active.is_(True)
    ).order_by(CommercialSubscriptionPolicy.version.desc()).limit(1))
    should_pause = bool(policy and policy.pause_during_student_benefit and expires_at and expires_at > now)
    subscriptions = session.scalars(select(CommercialSubscription).where(
        CommercialSubscription.account_id == account_id,
        CommercialSubscription.provider == "appmax",
        CommercialSubscription.status.in_(("active", "paused")),
    ).with_for_update()).all()
    queued = 0
    for subscription in subscriptions:
        if should_pause:
            if subscription.status == "paused" and not subscription.benefit_pause_active:
                continue  # A manual/provider pause is never taken over by benefit automation.
            if subscription.status not in {"active", "paused"}:
                continue
            desired = expires_at
            action = "pause"
            if subscription.status == "paused" and subscription.benefit_pause_active and subscription.benefit_pause_until == desired:
                continue
        elif subscription.benefit_pause_active and subscription.status == "paused":
            action = "activate"
            desired = None
        else:
            continue

        pending = session.scalars(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription.id,
            CommercialSubscriptionOperation.status.in_(_ACTIVE_OPERATION_STATES),
        ).with_for_update()).all()
        same = next((row for row in pending if row.action == action and row.desired_until == desired), None)
        if same is not None:
            continue
        for row in pending:
            row.status = "superseded"
            row.updated_at = now
        key_suffix = desired.isoformat() if desired else "now"
        key = f"{subscription.id}:{action}:{key_suffix}:{uuid.uuid4()}"
        session.add(CommercialSubscriptionOperation(
            id=uuid.uuid4(), subscription_id=subscription.id,
            operation_key=key, action=action, status="queued",
            desired_until=desired, attempts=0, next_attempt_at=now,
        ))
        queued += 1
    if queued:
        session.flush()
    return queued
