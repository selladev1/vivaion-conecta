"""API-verified trial grants tied exclusively to a signed checkout reference."""
from datetime import datetime, timedelta, timezone
import os
import re
import uuid

from sqlalchemy import select, func
from app.db.models import Account, AuditEvent, CommercialCheckoutAttempt, CommercialEntitlement, CommercialSubscription, ProfessionalProfile, ProviderEvent
from app.services import eduzz_api


def trial_access_enabled():
    return os.getenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED', '').strip().lower() in {'1', 'true', 'yes'}


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def revoke_trial(db, subscription, now, status):
    subscription.status = status
    for entitlement in db.scalars(select(CommercialEntitlement).where(
        CommercialEntitlement.professional_id == subscription.professional_id,
        CommercialEntitlement.source == 'subscription',
        CommercialEntitlement.source_reference == subscription.provider_subscription_id,
        CommercialEntitlement.status == 'trialing',
    ).with_for_update()).all():
        entitlement.status = 'expired' if status == 'expired' else 'revoked'
        entitlement.expires_at = min(utc(entitlement.expires_at), now) if entitlement.expires_at else now


def expire_trials(factory, *, now=None):
    if not trial_access_enabled():
        return 0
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
    if not trial_access_enabled():
        return False
    with factory() as db:
        event = db.scalar(select(ProviderEvent).where(ProviderEvent.provider == 'eduzz', ProviderEvent.provider_event_id == event_id))
        if event is None or event.processing_status != 'received':
            return False
        source = dict(event.normalized_data or {})
        if source.get('event') not in {'myeduzz.contract_created', 'myeduzz.contract_updated'}:
            return False
        contract = source.get('contract_id')
        reference = source.get('checkout_reference') or ''
        existing = db.scalar(select(CommercialSubscription).where(
            CommercialSubscription.provider == 'eduzz', CommercialSubscription.provider_subscription_id == contract))
        if existing is not None and not (existing.status == 'trialing' or (existing.status == 'expired' and existing.provider_status == 'trial')):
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
        if not contract:
            return False
    # No provider mutation. API errors propagate to a retryable 503 at the receiver.
    verified = await eduzz_api.verify_subscription(contract)
    now = datetime.now(timezone.utc)
    if verified.subscription_id != contract or not verified.product_verified or set(verified.product_ids) != {'3161694'}:
        return False
    canceled = verified.status in {'canceled', 'defaulter', 'suspended', 'finished', 'late', 'awaitingPayment'}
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
        if existing_id is None and end <= now:
            return False
    elif not canceled:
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
            if subscription.account_id != account_id or not (subscription.status == 'trialing' or (subscription.status == 'expired' and subscription.provider_status == 'trial')):
                return False
            if attempt is not None and attempt.account_id != account_id:
                return False
            if canceled:
                if verified.status == 'canceled':
                    status = 'canceled'
                elif verified.status in {'defaulter', 'late', 'awaitingPayment'}:
                    status = 'past_due'
                else:
                    status = 'suspended'
                revoke_trial(db, subscription, now, status)
            elif end <= now or subscription.current_period_ends_at is None or utc(subscription.current_period_ends_at) <= now:
                revoke_trial(db, subscription, now, 'expired')
            # Repeated contract events never extend an already granted trial.
        else:
            if canceled or attempt is None or not source.get('trial_checkout_eligible'):
                return False
            if (attempt.provider != 'eduzz' or attempt.status != 'review' or attempt.account_id != account_id
                    or attempt.provider_subscription_id != contract or attempt.professional_id is None
                    or verified.price_value * 100 != attempt.amount_cents):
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
