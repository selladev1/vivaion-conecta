"""Reconcile and process a bounded batch of HML Appmax benefit operations."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.db.models import CommercialEntitlement, CommercialSubscription, CommercialSubscriptionOperation, PaidCycleCredit
from app.db.session import create_product_engine, create_session_factory
from app.services.appmax_api import AppmaxConfigurationError, AppmaxAmbiguousSubscriptionState, set_subscription_benefit_pause
from app.services import eduzz_api
from app.services.eduzz_api import (
    EduzzApiError, EduzzCancellationPending, EduzzCancellationUncertain,
    EduzzReactivationPending, EduzzReactivationUncertain,
)
from app.services.student_benefits import refresh_student_benefit_entitlement
from app.services.subscription_sync import appmax_sync_enabled, balance_release_homologated, _utc
from app.services.paid_balance import (
    PaidBalanceReviewRequired, capture_paid_cycle_credit, validate_paid_cycle_source,
)

LIMIT = 20
MAX_ATTEMPTS = 8


def reconcile(session_factory, providers: tuple[str, ...]) -> int:
    queued = 0
    if not providers:
        return queued
    with session_factory() as db:
        accounts = db.scalars(select(CommercialSubscription.account_id).where(
            CommercialSubscription.provider.in_(providers),
            CommercialSubscription.status.in_(("active", "paused")),
        ).distinct().limit(500)).all()
        for account_id in accounts:
            queued += int(refresh_student_benefit_entitlement(db, account_id) is not None)
        db.commit()
    return int(queued)


def process_one(session_factory, operation_id) -> str:
    now = datetime.now(timezone.utc)
    with session_factory() as db:
        # Match the queue's subscription -> operation lock order to avoid an
        # inversion while a Student event is replacing pending work.
        target_id = db.scalar(select(CommercialSubscriptionOperation.subscription_id).where(
            CommercialSubscriptionOperation.id == operation_id,
        ))
        subscription = db.scalar(select(CommercialSubscription).where(
            CommercialSubscription.id == target_id,
        ).with_for_update()) if target_id else None
        operation = db.scalar(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.id == operation_id,
        ).with_for_update(skip_locked=True))
        if operation is None or operation.status not in {"queued", "retry"} or _utc(operation.next_attempt_at) > now:
            return "skipped"
        if subscription is None or subscription.provider not in {"appmax", "eduzz"}:
            operation.status = "review"
            operation.last_error_code = "invalid_subscription_target"
            operation.updated_at = now
            db.commit()
            return "review"
        provider = subscription.provider
        if provider == "eduzz":
            if operation.action == "activate" and not eduzz_api.reactivation_enabled():
                operation.status = "review"
                operation.last_error_code = "eduzz_reactivation_not_enabled_or_not_authorized"
                operation.updated_at = now
                db.commit()
                return "review"
            if operation.action == "cancel" and not eduzz_api.cancellation_enabled(subscription.account_id):
                operation.status = "review"
                operation.last_error_code = "eduzz_cancellation_not_enabled_or_not_authorized"
                operation.updated_at = now
                db.commit()
                return "review"
            if operation.action == "cancel":
                if (subscription.professional_id is None or operation.desired_until is None
                        or _utc(operation.desired_until) <= now):
                    operation.status = "review"
                    operation.last_error_code = "eduzz_cancellation_benefit_not_current"
                    operation.updated_at = now
                    db.commit()
                    return "review"
                entitlement = db.scalar(select(CommercialEntitlement.id).where(
                    CommercialEntitlement.professional_id == subscription.professional_id,
                    CommercialEntitlement.source == "student_link",
                    CommercialEntitlement.status == "exemption_active",
                    CommercialEntitlement.starts_at <= operation.desired_until,
                    CommercialEntitlement.expires_at == operation.desired_until,
                ).with_for_update())
                if entitlement is None:
                    operation.status = "review"
                    operation.last_error_code = "eduzz_cancellation_benefit_not_current"
                    operation.updated_at = now
                    db.commit()
                    return "review"
            if operation.action not in {"activate", "cancel"}:
                operation.status = "review"
                operation.last_error_code = "eduzz_operation_requires_human"
                operation.updated_at = now
                db.commit()
                return "review"
        if subscription.status not in {"active", "paused"}:
            operation.status = "superseded"
            operation.last_error_code = "subscription_not_eligible"
            operation.updated_at = now
            db.commit()
            return "superseded"
        if operation.action == "pause" and subscription.status == "paused" and not subscription.benefit_pause_active:
            operation.status = "review"
            operation.last_error_code = "provider_paused_without_benefit_ownership"
            operation.updated_at = now
            db.commit()
            return "review"
        if operation.action == "activate" and not subscription.benefit_pause_active:
            operation.status = "superseded"
            operation.last_error_code = "pause_not_owned_by_benefit"
            operation.updated_at = now
            db.commit()
            return "superseded"
        if provider == "eduzz" and operation.action == "activate":
            if subscription.status != "paused" or not subscription.benefit_pause_active or operation.desired_until is not None:
                operation.status = "review"
                operation.last_error_code = "eduzz_reactivation_preconditions_changed"
                operation.updated_at = now
                db.commit()
                return "review"
            remaining_credit = db.scalar(select(PaidCycleCredit.id).where(
                PaidCycleCredit.subscription_id == subscription.id,
                PaidCycleCredit.state.in_(("held", "consuming", "review")),
                PaidCycleCredit.remaining_seconds > 0,
            ).limit(1))
            if remaining_credit is not None:
                operation.status = "review"
                operation.last_error_code = "eduzz_paid_credit_still_remaining"
                operation.updated_at = now
                db.commit()
                return "review"
        if operation.action in {"pause", "cancel"} and subscription.status == "active":
            try:
                validate_paid_cycle_source(db, subscription, now=now)
            except PaidBalanceReviewRequired:
                operation.status = "review"
                operation.last_error_code = "paid_period_evidence_missing"
                operation.updated_at = now
                db.commit()
                return "review"
        if provider == "appmax" and operation.action == "activate" and not balance_release_homologated():
            existing_credit = db.scalar(select(PaidCycleCredit.id).where(
                PaidCycleCredit.subscription_id == subscription.id,
            ).limit(1)) is not None
            if existing_credit:
                operation.status = "review"
                operation.last_error_code = "paid_balance_release_not_homologated"
                operation.updated_at = now
                db.commit()
                return "review"
        operation.status = "processing"
        operation.attempts += 1
        operation.updated_at = now
        provider_id = subscription.provider_subscription_id
        provider_account_id = subscription.account_id
        known_owned = bool(subscription.benefit_pause_active and subscription.status == "paused")
        action = operation.action
        desired_until = operation.desired_until
        monthly_price_cents = subscription.monthly_price_cents
        db.commit()

    provider_result_recorded = False
    verified_eduzz = None
    try:
        if provider == "eduzz":
            if action == "cancel":
                verified_eduzz = asyncio.run(eduzz_api.cancel_subscription(
                    provider_id, expected_monthly_price_cents=monthly_price_cents,
                    account_id=provider_account_id,
                ))
                confirmed = "canceled" if verified_eduzz.status == "canceled" else "review"
            else:
                verified_eduzz = asyncio.run(eduzz_api.reactivate_subscription(
                    provider_id, expected_monthly_price_cents=monthly_price_cents,
                ))
                confirmed = "active" if verified_eduzz.status == "upToDate" else "review"
        else:
            # Do not use provider paused_until as a credit release schedule: its
            # timezone/automatic billing semantics are not established by the API.
            confirmed = asyncio.run(set_subscription_benefit_pause(
                provider_id, pause_until=None, action=action, known_owned=known_owned,
            ))
        with session_factory() as db:
            subscription = db.scalar(select(CommercialSubscription).where(
                CommercialSubscription.id == target_id,
            ).with_for_update())
            operation = db.scalar(select(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.id == operation_id,
            ).with_for_update())
            if operation is None or subscription is None:
                return "lost_after_provider_confirmation"
            now = datetime.now(timezone.utc)
            expected = "canceled" if action == "cancel" else "paused" if action == "pause" else "active"
            if confirmed != expected:
                operation.status = "review"
                operation.last_error_code = "provider_status_mismatch"
                db.commit()
                return "review"
            subscription.provider_status = verified_eduzz.status if verified_eduzz else confirmed
            subscription.last_verified_at = now
            if verified_eduzz and action == "activate":
                due_raw = verified_eduzz.next_due_at or verified_eduzz.current_due_at
                try:
                    due = datetime.fromisoformat((due_raw or "").replace("Z", "+00:00"))
                except ValueError:
                    due = None
                if due is None or due.tzinfo is None:
                    operation.status = "review"
                    operation.last_error_code = "eduzz_reactivation_due_date_missing"
                    operation.updated_at = now
                    db.commit()
                    return "review"
                subscription.next_billing_at = due
                subscription.current_period_ends_at = due
            if subscription.status not in {"active", "paused"} or (
                subscription.status == "paused" and not subscription.benefit_pause_active
            ):
                # A manual pause/cancellation made during the provider call keeps
                # ownership. Record the remote discrepancy for human review.
                operation.status = "review"
                operation.last_error_code = "subscription_changed_during_provider_call"
                operation.updated_at = now
                db.commit()
                return "review"
            account_id = subscription.account_id
            stale_operation = operation.status != "processing"
            if action in {"pause", "cancel"}:
                if subscription.status == "active":
                    # Snapshot only AFTER remote pause was confirmed. A repeated
                    # provider callback cannot re-freeze the same payment.
                    try:
                        capture_paid_cycle_credit(db, subscription, desired_until, now=now)
                    except PaidBalanceReviewRequired:
                        operation.status = "review"
                        operation.last_error_code = "paid_snapshot_requires_reconciliation"
                        operation.updated_at = now
                        db.commit()
                        return "review"
                subscription.status = "paused"
                subscription.paused_at = subscription.paused_at or now
                subscription.paused_until = desired_until
                subscription.benefit_pause_active = True
                subscription.benefit_pause_until = desired_until
                if action == "cancel":
                    subscription.canceled_at = now
            else:
                subscription.status = "active"
                subscription.paused_at = None
                subscription.paused_until = None
                subscription.benefit_pause_active = False
                subscription.benefit_pause_until = None
            if not stale_operation:
                operation.status = "completed"
                operation.last_error_code = None
                operation.completed_at = now
            else:
                operation.last_error_code = "provider_confirmed_after_supersede"
            operation.updated_at = now
            db.commit()
            provider_result_recorded = True
        # Reconcile outside the operation transaction, following the usual
        # account -> subscription -> operation lock order. A response to work
        # superseded in flight must immediately queue the current desired state.
        with session_factory() as db:
            refresh_student_benefit_entitlement(db, account_id)
            db.commit()
        return "superseded_provider_state_applied" if stale_operation else "completed"
    except EduzzReactivationPending:
        with session_factory() as db:
            operation = db.scalar(select(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.id == operation_id,
            ).with_for_update())
            if operation is not None and operation.status == "processing":
                operation.status = "review"
                operation.last_error_code = "eduzz_reactivation_pending_confirmation"
                operation.updated_at = datetime.now(timezone.utc)
                db.commit()
        return "review"
    except EduzzCancellationPending:
        with session_factory() as db:
            operation = db.scalar(select(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.id == operation_id,
            ).with_for_update())
            if operation is not None and operation.status == "processing":
                operation.status = "review"
                operation.last_error_code = "eduzz_cancellation_pending_confirmation"
                operation.updated_at = datetime.now(timezone.utc)
                db.commit()
        return "review"
    except (EduzzReactivationUncertain, EduzzApiError):
        # A retry could repeat a successful provider request and cause another
        # billing transition. Require provider review for all uncertain failures.
        with session_factory() as db:
            operation = db.scalar(select(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.id == operation_id,
            ).with_for_update())
            if operation is not None and operation.status == "processing":
                operation.status = "review"
                operation.last_error_code = (
                    "eduzz_cancellation_requires_provider_review" if action == "cancel"
                    else "eduzz_reactivation_requires_provider_review"
                )
                operation.updated_at = datetime.now(timezone.utc)
                db.commit()
        return "review"
    except AppmaxAmbiguousSubscriptionState:
        with session_factory() as db:
            operation = db.scalar(select(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.id == operation_id,
            ).with_for_update())
            if operation is not None and operation.status == "processing":
                operation.status = "review"
                operation.last_error_code = (
                    "provider_activation_ambiguous" if action == "activate"
                    else "provider_pause_ownership_ambiguous"
                )
                operation.updated_at = datetime.now(timezone.utc)
                db.commit()
        return "review"
    except AppmaxConfigurationError:
        with session_factory() as db:
            operation = db.scalar(select(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.id == operation_id,
            ).with_for_update())
            if operation and operation.status != "processing":
                return "superseded"
            if operation:
                operation.status = "queued"
                operation.attempts = max(0, operation.attempts - 1)
                operation.last_error_code = "provider_not_configured"
                operation.updated_at = datetime.now(timezone.utc)
                db.commit()
        return "waiting_configuration"
    except Exception as exc:
        if provider_result_recorded:
            # The provider mutation was already verified and committed. A local
            # reconciliation failure must not resubmit that mutation; the next
            # worker cycle will reconcile the account again.
            return "reconciliation_pending"
        with session_factory() as db:
            operation = db.scalar(select(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.id == operation_id,
            ).with_for_update())
            if operation and operation.status != "processing":
                return "superseded"
            if operation:
                now = datetime.now(timezone.utc)
                operation.status = "review" if operation.attempts >= MAX_ATTEMPTS else "retry"
                delay = min(60 * (2 ** min(operation.attempts, 8)), 21600)
                operation.next_attempt_at = now + timedelta(seconds=delay)
                operation.last_error_code = type(exc).__name__[:80]
                operation.updated_at = now
                db.commit()
        return "review" if operation and operation.status == "review" else "retry"


def main() -> None:
    engine = create_product_engine()
    try:
        session_factory = create_session_factory(engine)
        from app.services.eduzz_trial import expire_trials
        # Expiry of existing trials always runs; the gate only controls new grants.
        trial_results = {'trials_expired': expire_trials(session_factory)}
        appmax_enabled = appmax_sync_enabled()
        eduzz_reactivation_enabled = eduzz_api.reactivation_enabled()
        eduzz_cancellation_enabled = eduzz_api.cancellation_processing_enabled()
        eduzz_enabled = eduzz_reactivation_enabled or eduzz_cancellation_enabled
        if not appmax_enabled and not eduzz_enabled:
            with session_factory() as db:
                pending = int(db.scalar(select(func.count()).select_from(CommercialSubscriptionOperation).where(
                    CommercialSubscriptionOperation.status.in_(("queued", "retry")),
                )) or 0)
            print(json.dumps({"enabled": False, "pending": pending, "processed": 0, **trial_results}, sort_keys=True))
            return
        enabled_providers = tuple(
            provider for provider, enabled in (("appmax", appmax_enabled), ("eduzz", eduzz_enabled)) if enabled
        )
        reconciled = reconcile(session_factory, enabled_providers)
        with session_factory() as db:
            stale = db.scalars(select(CommercialSubscriptionOperation).join(
                CommercialSubscription, CommercialSubscription.id == CommercialSubscriptionOperation.subscription_id,
            ).where(
                CommercialSubscription.provider.in_(enabled_providers),
                CommercialSubscriptionOperation.status == "processing",
                CommercialSubscriptionOperation.updated_at < datetime.now(timezone.utc) - timedelta(minutes=10),
            ).with_for_update(skip_locked=True).limit(LIMIT)).all()
            for row in stale:
                row.status = "retry"
                row.next_attempt_at = datetime.now(timezone.utc)
                row.last_error_code = "recovered_after_worker_timeout"
            db.commit()
            ids = db.scalars(select(CommercialSubscriptionOperation.id).join(
                CommercialSubscription, CommercialSubscription.id == CommercialSubscriptionOperation.subscription_id,
            ).where(
                CommercialSubscription.provider.in_(enabled_providers),
                CommercialSubscriptionOperation.status.in_(("queued", "retry")),
                CommercialSubscriptionOperation.next_attempt_at <= datetime.now(timezone.utc),
            ).order_by(CommercialSubscriptionOperation.created_at).limit(LIMIT)).all()
        outcomes = {}
        for operation_id in ids:
            result = process_one(session_factory, operation_id)
            outcomes[result] = outcomes.get(result, 0) + 1
        print(json.dumps({"enabled": True, "appmax_enabled": appmax_enabled,
                          "eduzz_reactivation_enabled": eduzz_reactivation_enabled,
                          "eduzz_cancellation_enabled": eduzz_cancellation_enabled,
                          "accounts_with_benefit": reconciled, **trial_results,
                          "processed": len(ids), "outcomes": outcomes}, sort_keys=True))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
