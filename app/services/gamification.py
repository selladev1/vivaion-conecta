"""Versioned point awards with deterministic idempotency and compensating entries."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import GamificationConfig, GamificationPointEntry


def _idempotency_key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def award_points(
    session: Session,
    *,
    account_id: uuid.UUID,
    event_key: str,
    source_reference: str,
    rule_key: str,
    multiplier: int = 1,
    context: dict | None = None,
    at: datetime | None = None,
) -> GamificationPointEntry:
    """Apply the rule version effective when this event occurs; never rewrite prior awards."""
    if not source_reference or len(source_reference) > 160:
        raise ValueError("A stable event source reference is required")
    if not isinstance(multiplier, int) or isinstance(multiplier, bool) or multiplier < 1 or multiplier > 1000:
        raise ValueError("Multiplier must be a positive integer")
    happened_at = at or datetime.now(timezone.utc)
    config = session.scalar(
        select(GamificationConfig)
        .where(
            GamificationConfig.config_type == "rule",
            GamificationConfig.config_key == rule_key,
            GamificationConfig.status == "published",
            GamificationConfig.effective_at <= happened_at,
        )
        .order_by(GamificationConfig.version_number.desc())
        .limit(1)
    )
    if config is None:
        raise LookupError("No published rule is effective for this event")
    if config.payload.get("event_key") != event_key:
        raise ValueError("Event does not match the published rule")
    value_key = "points_per_star" if event_key == "review.received" else "points"
    base_points = config.payload.get(value_key)
    if not isinstance(base_points, int) or isinstance(base_points, bool) or base_points < 1:
        raise ValueError("Published rule has an invalid points value")
    delta = base_points * multiplier
    if delta > 2_000_000:
        raise ValueError("Points award exceeds the maximum allowed")
    key = _idempotency_key(str(account_id), event_key, source_reference, rule_key)
    prior = session.scalar(select(GamificationPointEntry).where(GamificationPointEntry.idempotency_key == key))
    if prior is not None:
        return prior
    snapshot = {
        "rule_title": config.title,
        "rule_key": config.config_key,
        "rule_version": config.version_number,
        "base_points": base_points,
        "multiplier": multiplier,
        "event_key": event_key,
        "context": context or {},
    }
    row = GamificationPointEntry(
        account_id=account_id,
        event_key=event_key,
        source_reference=source_reference,
        rule_key=config.config_key,
        rule_version=config.version_number,
        points_delta=delta,
        idempotency_key=key,
        award_snapshot=snapshot,
    )
    session.add(row)
    session.flush()
    return row


def compensate_points(
    session: Session,
    *,
    entry_id: uuid.UUID,
    correction_reference: str,
    reason: str,
    points_delta: int | None = None,
) -> GamificationPointEntry:
    """Append an opposite-sign correction without changing the original row."""
    if len(reason.strip()) < 8:
        raise ValueError("A correction reason is required")
    if not correction_reference or len(correction_reference) > 100:
        raise ValueError("A stable correction reference is required")
    original = session.get(GamificationPointEntry, entry_id)
    if original is None or original.reversal_of is not None:
        raise LookupError("Original point entry not found")
    delta = -original.points_delta if points_delta is None else points_delta
    if not isinstance(delta, int) or isinstance(delta, bool) or delta == 0 or delta * original.points_delta >= 0:
        raise ValueError("Correction must have the opposite sign from the original entry")
    key = _idempotency_key("compensation", str(original.id), correction_reference)
    prior = session.scalar(select(GamificationPointEntry).where(GamificationPointEntry.idempotency_key == key))
    if prior is not None:
        return prior
    already_corrected = session.scalar(
        select(func.coalesce(func.sum(GamificationPointEntry.points_delta), 0))
        .where(GamificationPointEntry.reversal_of == original.id)
    ) or 0
    if abs(int(already_corrected)) + abs(delta) > abs(original.points_delta):
        raise ValueError("Cumulative corrections cannot exceed the original award")
    row = GamificationPointEntry(
        account_id=original.account_id,
        event_key="admin.compensation",
        source_reference=correction_reference,
        rule_key=original.rule_key,
        rule_version=original.rule_version,
        points_delta=delta,
        idempotency_key=key,
        award_snapshot={"original_entry_id": str(original.id), "reason": reason.strip(), "rule_snapshot": original.award_snapshot},
        reversal_of=original.id,
    )
    session.add(row)
    session.flush()
    return row
