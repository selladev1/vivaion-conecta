"""Queue benefit-driven Appmax pause/resume operations; never call providers inline."""
from __future__ import annotations

from datetime import datetime, timezone
import os
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CommercialEntitlement, CommercialSubscription, CommercialSubscriptionOperation, CommercialSubscriptionPolicy, PaidCycleCredit
from app.services.paid_balance import PaidBalanceReviewRequired, reconcile_paid_credits

_ACTIVE_OPERATION_STATES = ("queued", "retry", "processing")


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def balance_release_homologated() -> bool:
    # Explicit operational gate, separate from merely having sandbox credentials.
    return os.getenv("CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED", "").strip().lower() in {"1", "true", "yes"}


def appmax_sync_enabled() -> bool:
    return os.getenv("CONECTA_APPMAX_BENEFIT_SYNC_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def _queue_eduzz_manual_operations(session: Session, account_id: uuid.UUID,
                                      active_benefit_until: datetime | None,
                                      should_pause: bool, now: datetime) -> tuple[int, bool]:
    """Queue Eduzz work without changing paid credits before pause is verified."""
    from app.services import eduzz_api

    subscriptions = session.scalars(select(CommercialSubscription).where(
        CommercialSubscription.account_id == account_id,
        CommercialSubscription.provider == "eduzz",
    ).with_for_update()).all()
    queued = 0
    changed = False
    for subscription in subscriptions:
        pending = session.scalars(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.subscription_id == subscription.id,
            CommercialSubscriptionOperation.status.in_(("queued", "retry", "processing", "review")),
        ).with_for_update()).all()

        action = None
        error_code = ""
        desired_until = active_benefit_until

        if subscription.status == "active" and should_pause:
            if eduzz_api.cancellation_enabled(account_id):
                # Cancellation is permanent at Eduzz. Production requires this
                # account to be explicitly allowlisted; the worker verifies the
                # contract and exact Student entitlement before mutation.
                action = "cancel"
            else:
                # Keep the existing attended flow until the shared app's write
                # scope and explicit cancellation gate are verified.
                action = "pause"
                error_code = "eduzz_manual_pause_required"
        elif subscription.status == "paused" and subscription.benefit_pause_active:
            # Only a provider-confirmed benefit pause may reconcile paid time.
            try:
                # Keep a review exception from committing partial ledger edits.
                with session.begin_nested():
                    credit_until = reconcile_paid_credits(
                        session, subscription, active_benefit_until, now=now,
                    )
            except PaidBalanceReviewRequired:
                # Keep a visible review item, but never call the gateway or
                # automatically reactivate when the source ledger is ambiguous.
                action = "activate"
                error_code = "eduzz_paid_credit_sources_require_review"
            else:
                desired_until = max(
                    (value for value in (active_benefit_until, credit_until) if value and value > now),
                    default=None,
                )
                if subscription.provider_status == "canceled":
                    future_benefit = session.scalar(select(CommercialEntitlement.id).where(
                        CommercialEntitlement.professional_id == subscription.professional_id,
                        CommercialEntitlement.source == "student_link",
                        CommercialEntitlement.status == "exemption_active",
                        CommercialEntitlement.starts_at > now,
                        CommercialEntitlement.expires_at > now,
                    ).limit(1)) if subscription.professional_id else None
                    if desired_until is None and future_benefit is None:
                        # Cancellation is terminal. Ask the professional to
                        # choose a new offer after current and scheduled benefits
                        # plus paid credits end; never call Eduzz reactivation.
                        # Mark the local contract terminal so checkout can create
                        # a distinct future subscription ID.
                        action = "activate"
                        error_code = "eduzz_new_contract_required"
                        subscription.status = "canceled"
                        subscription.benefit_pause_active = False
                        subscription.benefit_pause_until = None
                        subscription.paused_until = None
                elif desired_until is None:
                    action = "activate"
                    error_code = "" if eduzz_api.reactivation_enabled() else "eduzz_activation_api_requires_homologation"

        suffix = desired_until.isoformat() if desired_until else "now"
        operation_key = f"eduzz:{subscription.id}:{action}:{suffix}" if action is not None else None
        blocked_review = next((
            row for row in pending
            if action == "activate" and row.operation_key == operation_key
            and row.status == "review"
            and row.last_error_code in {
                "eduzz_reactivation_pending_confirmation",
                "eduzz_reactivation_requires_provider_review",
                "eduzz_new_contract_required",
            }
        ), None)
        if blocked_review is not None:
            for row in pending:
                if row is not blocked_review:
                    row.status = "superseded"
                    row.last_error_code = "eduzz_benefit_state_changed"
                    row.updated_at = now
                    changed = True
            continue

        same = next((
            row for row in pending
            if action is not None and row.action == action
            and (row.last_error_code or "") == error_code
            and _utc(row.desired_until) == desired_until
        ), None)
        for row in pending:
            if row is not same:
                row.status = "superseded"
                row.last_error_code = "eduzz_benefit_state_changed"
                row.updated_at = now
                changed = True
        if action is None or same is not None:
            continue

        existing = session.scalar(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.operation_key == operation_key,
        ).limit(1))
        target_status = "queued" if action == "activate" and not error_code else "review"
        if action == "cancel" and eduzz_api.cancellation_enabled(account_id):
            target_status = "queued"
        if existing is not None:
            if existing.status == "completed":
                continue
            if (target_status == "queued" and existing.status == "review"
                    and existing.last_error_code != "eduzz_activation_api_requires_homologation"):
                continue
            if existing.status != target_status or existing.last_error_code != (error_code or None):
                existing.status = target_status
                existing.last_error_code = error_code or None
                existing.next_attempt_at = now
                existing.updated_at = now
                changed = True
            continue
        session.add(CommercialSubscriptionOperation(
            id=uuid.uuid4(),
            subscription_id=subscription.id,
            operation_key=operation_key,
            action=action,
            status=target_status,
            desired_until=desired_until,
            attempts=0,
            next_attempt_at=now,
            last_error_code=error_code or None,
        ))
        queued += 1
    return queued, changed

def queue_benefit_subscription_sync(session: Session, account_id: uuid.UUID,
                                    expires_at: datetime | None, *, starts_at: datetime | None = None,
                                    now: datetime | None = None) -> int:
    """Reconcile desired state and supersede obsolete work, including no-op transitions."""
    now = _utc(now or datetime.now(timezone.utc))
    expires_at = _utc(expires_at)
    starts_at = _utc(starts_at)
    benefit_window_until = expires_at if expires_at and expires_at > now else None
    active_benefit_until = (
        benefit_window_until if benefit_window_until and (starts_at is None or starts_at <= now) else None
    )
    policy = session.scalar(select(CommercialSubscriptionPolicy).where(
        CommercialSubscriptionPolicy.active.is_(True)
    ).order_by(CommercialSubscriptionPolicy.version.desc()).limit(1))
    should_pause = bool(policy and policy.pause_during_student_benefit and active_benefit_until)
    # Eduzz cancellation is terminal and is requested as soon as a verified
    # future benefit exists, so a renewal cannot slip in before its start date.
    # The worker rechecks the exact Student entitlement immediately before the
    # API mutation; revocation or date changes therefore block stale requests.
    eduzz_benefit_until = benefit_window_until if policy and policy.pause_during_student_benefit else None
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

        try:
            credit_until = reconcile_paid_credits(session, subscription, active_benefit_until, now=now)
        except PaidBalanceReviewRequired:
            # A Student event must still be persistable: quarantine the *billing
            # automation* for human financial review, not the signed Student event.
            for row in pending:
                row.status = "superseded"
                row.last_error_code = "paid_credit_sources_require_review"
                row.updated_at = now
                changed = True
            key = f"{subscription.id}:paid-credit-sources:review"
            existing = session.scalar(select(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.operation_key == key,
            ).limit(1))
            if existing is None:
                session.add(CommercialSubscriptionOperation(
                    id=uuid.uuid4(), subscription_id=subscription.id,
                    operation_key=key, action="pause", status="review",
                    attempts=0, next_attempt_at=now,
                    last_error_code="paid_credit_sources_require_review",
                ))
                changed = True
            elif existing.status != "review":
                existing.status = "review"
                existing.last_error_code = "paid_credit_sources_require_review"
                existing.updated_at = now
                changed = True
            continue
        desired_until = max((value for value in (active_benefit_until, credit_until) if value and value > now), default=None)
        action = None
        desired = None
        if should_pause or (credit_until is not None and credit_until > now):
            if subscription.status == "active" or (
                subscription.status == "paused" and subscription.benefit_pause_active
                and (_utc(subscription.benefit_pause_until) != desired_until
                     or subscription.provider_status == "active")
            ):
                action, desired = "pause", desired_until
        elif subscription.benefit_pause_active and subscription.status == "paused":
            # Never hand the gateway control of a preserved paid balance until
            # exact next-billing semantics have been verified in real sandbox.
            has_credit = session.scalar(select(PaidCycleCredit.id).where(
                PaidCycleCredit.subscription_id == subscription.id,
            ).limit(1)) is not None
            if not has_credit or balance_release_homologated():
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
    eduzz_queued, eduzz_changed = _queue_eduzz_manual_operations(
        session, account_id, eduzz_benefit_until, bool(eduzz_benefit_until), now,
    )
    queued += eduzz_queued
    changed = changed or eduzz_changed
    if queued or changed:
        session.flush()
    return queued
