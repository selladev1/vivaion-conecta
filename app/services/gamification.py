"""Versioned point awards with deterministic idempotency and compensating entries."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.taxonomy import normalize

from app.db.models import (
    Account, GamificationBadgeEvent, GamificationConfig, GamificationPointEntry,
    ReferralAttribution, StudentAffiliation, StudentCourseCompletion, StudentProductBenefit,
)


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
    session.scalar(select(Account.id).where(Account.id == account_id).with_for_update())
    key = _idempotency_key(str(account_id), event_key, source_reference, rule_key)
    prior = session.scalar(select(GamificationPointEntry).where(GamificationPointEntry.idempotency_key == key))
    if prior is not None:
        return prior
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
    expected_product = config.payload.get("product_reference")
    actual_product = (context or {}).get("product_reference")
    if expected_product and expected_product != actual_product:
        raise LookupError("No published rule is effective for this product")
    value_key = "points_per_star" if event_key == "review.received" else "points"
    base_points = config.payload.get(value_key)
    if not isinstance(base_points, int) or isinstance(base_points, bool) or base_points < 1:
        raise ValueError("Published rule has an invalid points value")
    delta = base_points * multiplier
    if delta > 2_000_000:
        raise ValueError("Points award exceeds the maximum allowed")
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


def award_points_for_event(
    session: Session, *, account_id: uuid.UUID, event_key: str,
    source_reference: str, multiplier: int = 1, context: dict | None = None,
    at: datetime | None = None,
) -> GamificationPointEntry:
    """Resolve the latest effective rule for this event and optional product."""
    happened_at = at or datetime.now(timezone.utc)
    session.scalar(select(Account.id).where(Account.id == account_id).with_for_update())
    prior = session.scalar(select(GamificationPointEntry).where(
        GamificationPointEntry.account_id == account_id,
        GamificationPointEntry.event_key == event_key,
        GamificationPointEntry.source_reference == source_reference,
    ).limit(1))
    if prior is not None:
        return prior
    product_reference = (context or {}).get("product_reference")
    configs = session.scalars(
        select(GamificationConfig).where(
            GamificationConfig.config_type == "rule",
            GamificationConfig.status == "published",
            GamificationConfig.effective_at <= happened_at,
        ).order_by(GamificationConfig.config_key, GamificationConfig.version_number.desc())
    ).all()
    latest_by_key: dict[str, GamificationConfig] = {}
    for config in configs:
        latest_by_key.setdefault(config.config_key, config)
    matching = [
        config for config in latest_by_key.values()
        if config.payload.get("event_key") == event_key
        and (not config.payload.get("product_reference") or config.payload.get("product_reference") == product_reference)
    ]
    matching.sort(key=lambda config: (bool(config.payload.get("product_reference")), config.version_number), reverse=True)
    if not matching:
        raise LookupError("No published rule is effective for this event")
    config = matching[0]
    return award_points(
        session, account_id=account_id, event_key=event_key,
        source_reference=source_reference, rule_key=config.config_key,
        multiplier=multiplier, context=context, at=happened_at,
    )


def reconcile_historical_course_completion_points(
    session: Session, *, effective_at: datetime,
) -> int:
    """Award current course-completion rules once for previously imported history.

    Historical point entries are append-only. A source completion with any existing
    course.completed ledger entry is left untouched when rules are later versioned.
    """
    completions = session.execute(
        select(StudentCourseCompletion).join(
            StudentAffiliation,
            StudentAffiliation.account_id == StudentCourseCompletion.account_id,
        ).where(
            StudentAffiliation.status == "active",
        ).order_by(
            StudentCourseCompletion.account_id,
            StudentCourseCompletion.completed_at,
            StudentCourseCompletion.source_reference,
        )
    ).scalars().all()
    awarded = 0
    for completion in completions:
        # One completion is one point event, even after later rule edits.
        existing = session.scalar(select(GamificationPointEntry.id).where(
            GamificationPointEntry.account_id == completion.account_id,
            GamificationPointEntry.event_key == "course.completed",
            GamificationPointEntry.source_reference == completion.source_reference,
        ).limit(1))
        if existing is not None:
            continue
        context = {
            "product_reference": completion.product_type,
            "historical_reconciliation": True,
            "historical_completion_at": completion.completed_at.isoformat(),
        }
        try:
            entry = award_points_for_event(
                session, account_id=completion.account_id, event_key="course.completed",
                source_reference=completion.source_reference, context=context, at=effective_at,
            )
        except LookupError:
            # No applicable published rule, or this product has no matching rule.
            continue
        if entry.source_reference == completion.source_reference:
            awarded += 1
    return awarded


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
    original = session.scalar(select(GamificationPointEntry).where(
        GamificationPointEntry.id == entry_id,
    ).with_for_update())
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


def _compensate_remaining_points(
    session: Session, *, entry_id: uuid.UUID, correction_reference: str, reason: str,
) -> GamificationPointEntry | None:
    """Reverse only the uncorrected balance, including after another refund event."""
    original = session.scalar(select(GamificationPointEntry).where(
        GamificationPointEntry.id == entry_id,
    ).with_for_update())
    if original is None or original.reversal_of is not None:
        raise LookupError("Original point entry not found")
    corrected = int(session.scalar(select(func.coalesce(func.sum(GamificationPointEntry.points_delta), 0)).where(
        GamificationPointEntry.reversal_of == original.id,
    )) or 0)
    remaining = original.points_delta + corrected
    if remaining <= 0:
        return None
    return compensate_points(
        session, entry_id=original.id, correction_reference=correction_reference,
        reason=reason, points_delta=-remaining,
    )


def _badge_idempotency_key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _award_badge_points(
    session: Session, *, account_id: uuid.UUID, badge_event: GamificationBadgeEvent,
    config: GamificationConfig,
) -> GamificationPointEntry | None:
    """Append the badge's point value as an immutable award tied to this grant."""
    points = config.payload.get("points_awarded", 0)
    if not isinstance(points, int) or isinstance(points, bool) or points <= 0:
        return None
    key = _idempotency_key("badge-points", str(badge_event.id))
    prior = session.scalar(select(GamificationPointEntry).where(GamificationPointEntry.idempotency_key == key))
    if prior is not None:
        return prior
    row = GamificationPointEntry(
        account_id=account_id,
        event_key="badge.awarded",
        source_reference=str(badge_event.id),
        rule_key=config.config_key,
        rule_version=config.version_number,
        points_delta=points,
        idempotency_key=key,
        award_snapshot={
            "source": "badge_award",
            "badge_event_id": str(badge_event.id),
            "badge_key": config.config_key,
            "badge_title": config.title,
            "badge_version": config.version_number,
            "badge_category": config.payload.get("category", "custom"),
            "badge_description": config.payload.get("description", ""),
            "badge_icon": config.payload.get("icon", "award"),
            "points_awarded": points,
            "badge_config_id": str(config.id),
        },
    )
    session.add(row)
    session.flush()
    return row


def evaluate_badges_for_event(
    session: Session, *, account_id: uuid.UUID, event_key: str,
    source_reference: str, product_reference: str | None = None,
    purchase_reference: str | None = None, course_topics: list[str] | None = None,
    at: datetime | None = None, only_badge_key: str | None = None,
) -> list[GamificationBadgeEvent]:
    """Award effective badges without rewriting past awards.

    Normal verified events use their event time. Explicit historical reconciliation
    may pass a newly published badge key and its effective time; this creates a new
    immutable award and never changes an earlier grant.
    """
    happened_at = at or datetime.now(timezone.utc)
    session.scalar(select(Account.id).where(Account.id == account_id).with_for_update())
    configs = session.scalars(
        select(GamificationConfig).where(
            GamificationConfig.config_type == "badge",
            GamificationConfig.status == "published",
            GamificationConfig.effective_at <= happened_at,
            *([GamificationConfig.config_key == only_badge_key] if only_badge_key else []),
        ).order_by(GamificationConfig.config_key, GamificationConfig.version_number.desc())
    ).all()
    point_total = None
    awards: list[GamificationBadgeEvent] = []
    seen_badge_keys: set[str] = set()
    for config in configs:
        if config.config_key in seen_badge_keys:
            continue
        seen_badge_keys.add(config.config_key)
        points_awarded = config.payload.get("points_awarded")
        if not isinstance(points_awarded, int) or isinstance(points_awarded, bool) or points_awarded < 1:
            continue
        criteria = config.payload.get("criteria", {})
        kind = criteria.get("type")
        threshold = criteria.get("threshold")
        if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold < 1:
            continue
        required_product = criteria.get("product_reference")
        if required_product and product_reference != required_product:
            continue
        configured_search_topics = config.payload.get("search_topics", [])
        if kind in {"course_access", "course_completion"} and configured_search_topics:
            event_topics = {normalize(str(topic)) for topic in (course_topics or []) if normalize(str(topic))}
            badge_topics = {normalize(str(topic)) for topic in configured_search_topics if normalize(str(topic))}
            if not event_topics.intersection(badge_topics):
                continue
        if kind == "referral_count" and event_key != "referral.verified":
            continue
        if kind == "review_count" and event_key not in {"review.submitted", "review.received"}:
            continue
        if kind == "course_access" and event_key != "course.access_released":
            continue
        if kind == "course_completion" and event_key != "course.completed":
            continue
        matched = False
        if kind == "points_total":
            if point_total is None:
                point_total = int(session.scalar(
                    select(func.coalesce(func.sum(GamificationPointEntry.points_delta), 0))
                    .where(GamificationPointEntry.account_id == account_id)
                ) or 0)
            matched = point_total >= threshold
        elif kind == "referral_count":
            # A verified referral is a fact even when no point rule was published.
            count = session.scalar(select(func.count(ReferralAttribution.id)).where(
                ReferralAttribution.referrer_account_id == account_id,
                ReferralAttribution.status == "verified",
            )) or 0
            matched = int(count) >= threshold
        elif kind == "review_count":
            source_event = "review.received" if criteria.get("review_scope", "actor") == "target" else "review.submitted"
            count = session.scalar(
                select(func.count(func.distinct(GamificationPointEntry.source_reference)))
                .where(GamificationPointEntry.account_id == account_id, GamificationPointEntry.event_key == source_event)
            ) or 0
            matched = int(count) >= threshold
        elif kind == "course_access":
            query = select(StudentProductBenefit.id).where(
                StudentProductBenefit.account_id == account_id,
                StudentProductBenefit.status == "active",
            )
            if required_product:
                query = query.where(StudentProductBenefit.product_type == required_product)
            count = session.scalar(select(func.count()).select_from(query.subquery())) or 0
            matched = int(count) >= threshold
        elif kind == "course_completion":
            query = select(StudentCourseCompletion).where(StudentCourseCompletion.account_id == account_id)
            if required_product:
                query = query.where(StudentCourseCompletion.product_type == required_product)
            if configured_search_topics:
                completion_rows = session.scalars(query).all()
                configured_topics = {normalize(str(topic)) for topic in configured_search_topics if normalize(str(topic))}
                count = sum(
                    1 for completion in completion_rows
                    if configured_topics.intersection(
                        normalize(str(topic)) for topic in (completion.search_topics or [])
                        if normalize(str(topic))
                    )
                )
            else:
                count = session.scalar(select(func.count()).select_from(query.with_only_columns(StudentCourseCompletion.id).subquery())) or 0
            matched = int(count) >= threshold
        if not matched:
            continue
        grant_rows = session.scalars(
            select(GamificationBadgeEvent).where(
                GamificationBadgeEvent.account_id == account_id,
                GamificationBadgeEvent.badge_key == config.config_key,
                GamificationBadgeEvent.action == "awarded",
            )
        ).all()
        revoked_ids = set(session.scalars(
            select(GamificationBadgeEvent.reversal_of).where(
                GamificationBadgeEvent.action == "revoked",
                GamificationBadgeEvent.reversal_of.in_([row.id for row in grant_rows] or [uuid.UUID(int=0)]),
            )
        ).all())
        if any(row.id not in revoked_ids for row in grant_rows):
            continue
        grant_source = source_reference[:160] or f"{event_key}:{account_id}"
        key = _badge_idempotency_key(str(account_id), config.config_key, str(config.version_number), grant_source)
        prior = session.scalar(select(GamificationBadgeEvent).where(GamificationBadgeEvent.idempotency_key == key))
        if prior is not None:
            continue
        row = GamificationBadgeEvent(
            account_id=account_id, badge_key=config.config_key, badge_version=config.version_number,
            action="awarded", source_reference=grant_source, idempotency_key=key,
            event_snapshot={
                "badge_title": config.title, "badge_config_id": str(config.id),
                "badge_category": config.payload.get("category", "custom"),
                "badge_description": config.payload.get("description", ""),
                "badge_icon": config.payload.get("icon", "award"),
                "search_visible": config.payload.get("search_visible", True),
                "criteria": criteria, "event_key": event_key, "source_reference": source_reference,
                "purchase_reference": purchase_reference,
                "priority": config.payload.get("priority", 0),
                "search_topics": config.payload.get("search_topics", []),
            },
        )
        session.add(row)
        session.flush()
        awards.append(row)
        _award_badge_points(session, account_id=account_id, badge_event=row, config=config)
    return awards


def reconcile_historical_course_completion_badge(
    session: Session, *, config: GamificationConfig, effective_at: datetime,
) -> int:
    """Apply a newly published nature-based badge to already imported completions.

    Historical awards use only verified completion rows and their catalog topics.
    Prior awards are left intact; each account can receive this badge key once.
    """
    criteria = config.payload.get("criteria", {})
    if config.config_type != "badge" or criteria.get("type") != "course_completion":
        return 0
    threshold = criteria.get("threshold")
    if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold < 1:
        return 0
    query = select(StudentCourseCompletion.account_id).join(
        StudentAffiliation, StudentAffiliation.account_id == StudentCourseCompletion.account_id,
    ).where(StudentAffiliation.status == "active").group_by(StudentCourseCompletion.account_id).having(
        func.count(StudentCourseCompletion.id) >= threshold
    )
    product_reference = criteria.get("product_reference")
    if product_reference:
        query = query.where(StudentCourseCompletion.product_type == product_reference)
    account_ids = session.scalars(query).all()
    awards = 0
    for account_id in account_ids:
        prior_award = session.scalar(select(GamificationBadgeEvent.id).where(
            GamificationBadgeEvent.account_id == account_id,
            GamificationBadgeEvent.badge_key == config.config_key,
            GamificationBadgeEvent.action == "awarded",
        ).limit(1))
        if prior_award is not None:
            continue
        completion_query = select(StudentCourseCompletion).where(StudentCourseCompletion.account_id == account_id)
        if product_reference:
            completion_query = completion_query.where(StudentCourseCompletion.product_type == product_reference)
        verified_topics = sorted({
            str(topic) for completion in session.scalars(completion_query).all()
            for topic in (completion.search_topics or []) if str(topic).strip()
        })
        grants = evaluate_badges_for_event(
            session, account_id=account_id, event_key="course.completed",
            source_reference=f"historical-course-completions:{config.id}:{account_id}",
            product_reference=product_reference, at=effective_at,
            only_badge_key=config.config_key, course_topics=verified_topics,
        )
        awards += sum(1 for grant in grants if grant.badge_version == config.version_number)
    return awards


def revoke_access_badges(
    session: Session, *, account_id: uuid.UUID, product_reference: str,
    source_reference: str, event_reference: str, reason: str = "product_access_revoked",
) -> list[GamificationBadgeEvent]:
    """Revoke invalid access badges and reverse the purchase's outstanding points."""
    session.scalar(select(Account.id).where(Account.id == account_id).with_for_update())
    grants = session.scalars(
        select(GamificationBadgeEvent).where(
            GamificationBadgeEvent.account_id == account_id,
            GamificationBadgeEvent.action == "awarded",
        )
    ).all()
    revoked_ids = set(session.scalars(
        select(GamificationBadgeEvent.reversal_of).where(
            GamificationBadgeEvent.action == "revoked",
            GamificationBadgeEvent.reversal_of.in_([row.id for row in grants]),
        )
    ).all())
    created: list[GamificationBadgeEvent] = []
    for grant in grants:
        if grant.id in revoked_ids:
            continue
        snapshot = grant.event_snapshot if isinstance(grant.event_snapshot, dict) else {}
        criteria = snapshot.get("criteria", {})
        if criteria.get("type") != "course_access":
            continue
        required_product = criteria.get("product_reference")
        query = select(StudentProductBenefit.id).where(
            StudentProductBenefit.account_id == account_id,
            StudentProductBenefit.status == "active",
        )
        if required_product:
            query = query.where(StudentProductBenefit.product_type == required_product)
        remaining = int(session.scalar(select(func.count()).select_from(query.subquery())) or 0)
        threshold = criteria.get("threshold", 1)
        if remaining >= threshold:
            continue
        key = _badge_idempotency_key("revoke", str(grant.id), event_reference)
        if session.scalar(select(GamificationBadgeEvent.id).where(GamificationBadgeEvent.idempotency_key == key)):
            continue
        row = GamificationBadgeEvent(
            account_id=account_id, badge_key=grant.badge_key, badge_version=grant.badge_version,
            action="revoked", source_reference=event_reference[:160], idempotency_key=key,
            event_snapshot={
                "reason": reason, "product_reference": product_reference,
                "purchase_reference": source_reference, "remaining_qualifying_products": remaining,
                "original_award_id": str(grant.id),
            },
            reversal_of=grant.id,
        )
        session.add(row)
        session.flush()
        created.append(row)
        badge_point_entries = session.scalars(
            select(GamificationPointEntry).where(
                GamificationPointEntry.account_id == account_id,
                GamificationPointEntry.event_key == "badge.awarded",
                GamificationPointEntry.source_reference == str(grant.id),
                GamificationPointEntry.reversal_of.is_(None),
            )
        ).all()
        for entry in badge_point_entries:
            _compensate_remaining_points(
                session, entry_id=entry.id,
                correction_reference=f"badge-revoke:{row.id}:{entry.id}",
                reason="Badge de acesso revogado após perda do acesso ao produto.",
            )
    access_point_entries = session.scalars(
        select(GamificationPointEntry).where(
            GamificationPointEntry.account_id == account_id,
            GamificationPointEntry.event_key == "course.access_released",
            GamificationPointEntry.source_reference == source_reference,
            GamificationPointEntry.reversal_of.is_(None),
        )
    ).all()
    for entry in access_point_entries:
        _compensate_remaining_points(
            session, entry_id=entry.id,
            correction_reference=f"access-revoke:{hashlib.sha256(event_reference.encode()).hexdigest()[:32]}:{entry.id}",
            reason="Pontos de acesso removidos após cancelamento do produto.",
        )
    return created
