"""API-verified trial grants tied exclusively to a signed checkout reference.

The feature gate controls only the *grant* of new trials. Lifecycle handling
of trials that already exist (expiry, provider cancellation/default, shorter
provider deadline and the paid conversion) always runs, so turning the gate
off never strands a trialing account.
"""
from datetime import datetime, timedelta, timezone
import os
import re
import uuid

from sqlalchemy import select, func, or_
from app.db.models import Account, AuditEvent, CommercialCheckoutAttempt, CommercialEntitlement, CommercialPayment, CommercialSubscription, ProfessionalProfile, ProviderEvent
from app.services import eduzz_api

# Provider states of a contract that never paid: default or lateness ends the
# trial terminally. past_due is reserved for subscriptions with a paid cycle.
TRIAL_DEFAULT_STATES = frozenset({'defaulter', 'late', 'awaitingPayment'})
TRIAL_ENDING_STATES = frozenset({'canceled', 'suspended', 'finished'}) | TRIAL_DEFAULT_STATES


def trial_access_enabled():
    return os.getenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED', '').strip().lower() in {'1', 'true', 'yes'}


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def is_trial_subscription(db, subscription):
    """A trial that has not converted: still trialing or ended, and never paid.
    Any CommercialPayment makes it a paid subscription, even once expired."""
    if not (subscription.status == 'trialing' or (
            subscription.status == 'expired' and subscription.trial_started_at is not None)):
        return False
    return db.scalar(select(CommercialPayment.id).where(
        CommercialPayment.subscription_id == subscription.id).limit(1)) is None


def trial_conversion_allowed(db, subscription):
    """The paid path may convert a trial only if the contract never paid and
    the account holds no other live subscription."""
    if not is_trial_subscription(db, subscription):
        return False
    other = db.scalar(select(CommercialSubscription.id).where(
        CommercialSubscription.account_id == subscription.account_id,
        CommercialSubscription.id != subscription.id,
        CommercialSubscription.status.in_(['active', 'trialing', 'paused', 'past_due']),
    ).limit(1))
    return other is None


def account_had_trial(db, account_id):
    """True when the account ever received an Eduzz trial or holds a trialing entitlement."""
    subscription = db.scalar(select(CommercialSubscription.id).where(
        CommercialSubscription.account_id == account_id,
        CommercialSubscription.provider == 'eduzz',
        or_(CommercialSubscription.trial_started_at.is_not(None),
            CommercialSubscription.status == 'trialing',
            CommercialSubscription.provider_status == 'trial'),
    ).limit(1))
    if subscription is not None:
        return True
    return db.scalar(select(CommercialEntitlement.id).join(
        ProfessionalProfile, ProfessionalProfile.id == CommercialEntitlement.professional_id,
    ).where(
        ProfessionalProfile.account_id == account_id,
        CommercialEntitlement.status == 'trialing',
    ).limit(1)) is not None


def trial_entitlements(db, subscription):
    return db.scalars(select(CommercialEntitlement).where(
        CommercialEntitlement.professional_id == subscription.professional_id,
        CommercialEntitlement.source == 'subscription',
        CommercialEntitlement.source_reference == subscription.provider_subscription_id,
        CommercialEntitlement.status == 'trialing',
    ).with_for_update()).all()


def revoke_trial(db, subscription, now, status):
    subscription.status = status
    for entitlement in trial_entitlements(db, subscription):
        entitlement.status = 'expired' if status == 'expired' else 'revoked'
        entitlement.expires_at = min(utc(entitlement.expires_at), now) if entitlement.expires_at else now


def expire_trials(factory, *, now=None):
    """Always runs, independent of the grant gate."""
    now = now or datetime.now(timezone.utc)
    with factory() as db, db.begin():
        rows = db.scalars(select(CommercialSubscription).where(
            CommercialSubscription.provider == 'eduzz', CommercialSubscription.status == 'trialing',
            CommercialSubscription.current_period_ends_at <= now,
        ).with_for_update()).all()
        for row in rows:
            revoke_trial(db, row, now, 'expired')
            db.add(AuditEvent(action='eduzz.trial_expired', target_type='subscription', target_id=str(row.id), details={}))
        return len(rows)


async def reconcile_trial_event(factory, event_id):
    with factory() as db:
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider == 'eduzz', ProviderEvent.provider_event_id == event_id))
        if event is None or event.processing_status != 'received':
            return False
        source = dict(event.normalized_data or {})
        if source.get('event') not in {'myeduzz.contract_created', 'myeduzz.contract_updated'}:
            return False
        contract = source.get('contract_id')
        reference = source.get('checkout_reference') or ''
        if not contract:
            return False
        existing = db.scalar(select(CommercialSubscription).where(
            CommercialSubscription.provider == 'eduzz', CommercialSubscription.provider_subscription_id == contract))
        if existing is not None and not is_trial_subscription(db, existing):
            return False
        if existing is None and not trial_access_enabled():
            # The gate only blocks new grants; existing trials keep their lifecycle.
            return False
        attempt_id = uuid.UUID(hex=reference[3:]) if re.fullmatch(r'vc_[0-9a-f]{32}', reference) else None
        attempt = db.get(CommercialCheckoutAttempt, attempt_id) if attempt_id else None
        if existing is None and (attempt is None or not source.get('trial_checkout_eligible')):
            return False
        if attempt is not None and (attempt.provider != 'eduzz' or (existing and existing.account_id != attempt.account_id)):
            return False
        if existing is None and (attempt.status != 'review' or attempt.provider_subscription_id != contract):
            return False
        account_id = existing.account_id if existing else attempt.account_id
        existing_id = existing.id if existing else None
        if existing is None and account_had_trial(db, account_id):
            # Cheap pre-check to avoid a provider call; re-verified under the account lock.
            return False
    # No provider mutation. API errors propagate to a retryable 503 at the receiver.
    verified = await eduzz_api.verify_subscription(contract)
    now = datetime.now(timezone.utc)
    if verified.subscription_id != contract or not verified.product_verified or set(verified.product_ids) != {'3161694'}:
        return False
    ending = verified.status in TRIAL_ENDING_STATES
    end = None
    if verified.status == 'trial':
        try:
            end = datetime.fromisoformat((verified.next_due_at or '').replace('Z', '+00:00'))
        except ValueError:
            return False
        if (end.tzinfo is None or verified.frequency_type != 'monthly' or verified.frequency_value != 1
                or verified.price_currency != 'BRL' or verified.price_value is None
                or verified.price_value <= 0 or end > now + timedelta(days=7, minutes=5)):
            return False
        end = end.astimezone(timezone.utc)
        if existing_id is None and end <= now:
            return False
    elif not ending:
        return False
    with factory() as db, db.begin():
        if db.bind.dialect.name == 'postgresql':
            db.execute(select(func.pg_advisory_xact_lock(func.hashtext('eduzz:subscription:' + contract))))
        account = db.scalar(select(Account).where(Account.id == account_id).with_for_update())
        attempt = db.scalar(select(CommercialCheckoutAttempt).where(CommercialCheckoutAttempt.id == attempt_id).with_for_update()) if attempt_id else None
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider == 'eduzz', ProviderEvent.provider_event_id == event_id).with_for_update())
        if (event is None or event.processing_status != 'received' or event.normalized_data != source
                or account is None or account.status != 'active'):
            return False
        subscription = db.scalar(select(CommercialSubscription).where(
            CommercialSubscription.provider == 'eduzz', CommercialSubscription.provider_subscription_id == contract,
        ).with_for_update())
        if subscription is not None:
            if subscription.account_id != account_id or not is_trial_subscription(db, subscription):
                return False
            if attempt is not None and attempt.account_id != account_id:
                return False
            if ending:
                if verified.status == 'canceled':
                    status = 'canceled'
                elif verified.status in TRIAL_DEFAULT_STATES:
                    # Never paid: terminal, so it neither blocks a new paid checkout
                    # nor enters paid grace or the paid-subscription worker paths.
                    status = 'expired'
                else:
                    status = 'suspended'
                revoke_trial(db, subscription, now, status)
            elif subscription.status == 'trialing':
                stored = utc(subscription.current_period_ends_at)
                deadline = min(stored, end) if stored is not None else None
                if deadline is None or deadline <= now:
                    revoke_trial(db, subscription, now, 'expired')
                elif deadline < stored:
                    # The provider may shorten a trial; repeated events never extend one.
                    subscription.current_period_ends_at = deadline
                    subscription.next_billing_at = deadline
                    for entitlement in trial_entitlements(db, subscription):
                        current = utc(entitlement.expires_at)
                        entitlement.expires_at = min(current, deadline) if current else deadline
        else:
            if (not trial_access_enabled() or ending or attempt is None
                    or not source.get('trial_checkout_eligible')):
                return False
            if (attempt.provider != 'eduzz' or attempt.status != 'review' or attempt.account_id != account_id
                    or attempt.provider_subscription_id != contract or attempt.professional_id is None
                    or verified.price_value * 100 != attempt.amount_cents):
                return False
            if account_had_trial(db, account_id):
                # One trial per account, checked under the Account row lock. Access
                # for this checkout comes only from a paid invoice (normal path).
                event.normalized_data = {**source, 'trial_checkout_eligible': False,
                                         'trial_resolution': 'denied_prior_trial'}
                db.add(AuditEvent(action='eduzz.trial_denied', target_type='provider_event', target_id=event_id,
                                  details={'reason': 'prior_trial'}))
                return False
            profile = db.scalar(select(ProfessionalProfile).where(
                ProfessionalProfile.id == attempt.professional_id, ProfessionalProfile.account_id == account_id))
            other = db.scalar(select(CommercialSubscription.id).where(
                CommercialSubscription.account_id == account_id, CommercialSubscription.status.in_(['active', 'trialing', 'paused', 'past_due'])))
            benefit = db.scalar(select(CommercialEntitlement.id).where(
                CommercialEntitlement.professional_id == attempt.professional_id,
                CommercialEntitlement.source == 'student_link', CommercialEntitlement.status == 'exemption_active',
                CommercialEntitlement.starts_at <= now,
                (CommercialEntitlement.expires_at.is_(None) | (CommercialEntitlement.expires_at > now))))
            if profile is None or other is not None or benefit is not None:
                return False
            subscription = CommercialSubscription(
                id=uuid.uuid4(), account_id=account_id, professional_id=profile.id, provider='eduzz',
                provider_subscription_id=contract, status='trialing', provider_status='trial',
                monthly_price_cents=attempt.amount_cents, policy_version=attempt.policy_version,
                current_period_starts_at=now, current_period_ends_at=end, next_billing_at=end, last_verified_at=now,
                trial_started_at=now,
            )
            db.add(subscription)
            db.add(CommercialEntitlement(
                id=uuid.uuid4(), professional_id=profile.id, status='trialing', source='subscription',
                source_reference=contract, starts_at=now, expires_at=end, rule_version=attempt.policy_version,
            ))
            attempt.status = 'active'
        subscription.provider_status = verified.status
        subscription.last_verified_at = now
        event.processing_status = 'processed'
        event.processed_at = now
        event.normalized_data = {**source, 'trial_resolution': subscription.status, 'trial_api_verified': True,
                                 'entitlement_applied': subscription.status == 'trialing' and utc(subscription.current_period_ends_at) > now}
        db.add(AuditEvent(action='eduzz.trial_reconciled', target_type='provider_event', target_id=event_id,
                          details={'subscription_id': str(subscription.id), 'status': subscription.status}))
        return event.normalized_data['entitlement_applied']
