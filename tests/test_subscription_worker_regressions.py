"""Asynchronous worker safety with simulated provider responses only."""
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import (
    Account, Base, CommercialEntitlement, CommercialSubscription,
    CommercialSubscriptionOperation, CommercialSubscriptionPolicy, ProfessionalProfile,
    StudentAffiliation, StudentProductBenefit,
)
from app.services.appmax_api import AppmaxConfigurationError
from tools import process_subscription_sync as worker

NOW = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)


@pytest.fixture
def worker_state(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(worker, "datetime", Clock)
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    account_id, subscription_id, operation_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with factory() as db:
        db.add(Account(id=account_id, email_normalized="synthetic-worker@example.test", status="active"))
        db.add(CommercialSubscriptionPolicy(
            version=1, monthly_price_cents=990, grace_days=60, active=True,
            pause_during_student_benefit=True, changed_by="synthetic-test",
        ))
        db.add(CommercialSubscription(
            id=subscription_id, account_id=account_id, provider="appmax", provider_subscription_id="123456",
            status="active", monthly_price_cents=990, policy_version=1, benefit_pause_active=False,
        ))
        db.flush()
        db.add(CommercialSubscriptionOperation(
            id=operation_id, subscription_id=subscription_id, operation_key="synthetic-operation",
            action="pause", status="queued", attempts=0, next_attempt_at=NOW - timedelta(minutes=1),
            desired_until=NOW + timedelta(days=30),
        ))
        db.commit()
    yield factory, subscription_id, operation_id
    engine.dispose()


@pytest.mark.parametrize("error_type", [RuntimeError, AppmaxConfigurationError])
def test_failure_after_supersede_never_resurrects_obsolete_operation(worker_state, monkeypatch, error_type):
    factory, _, operation_id = worker_state

    async def simulated_provider(*args, **kwargs):
        with factory() as db:
            row = db.get(CommercialSubscriptionOperation, operation_id)
            row.status = "superseded"
            db.commit()
        raise error_type("synthetic provider failure")

    monkeypatch.setattr(worker, "set_subscription_benefit_pause", simulated_provider)
    assert worker.process_one(factory, operation_id) == "superseded"
    with factory() as db:
        assert db.get(CommercialSubscriptionOperation, operation_id).status == "superseded"


def test_confirmed_superseded_pause_queues_current_state_compensation(worker_state, monkeypatch):
    factory, subscription_id, operation_id = worker_state

    async def simulated_provider(*args, **kwargs):
        with factory() as db:
            db.get(CommercialSubscriptionOperation, operation_id).status = "superseded"
            db.commit()
        return "paused"

    monkeypatch.setattr(worker, "set_subscription_benefit_pause", simulated_provider)
    assert worker.process_one(factory, operation_id) == "superseded_provider_state_applied"
    with factory() as db:
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        subscription = db.get(CommercialSubscription, subscription_id)
        pending = db.scalars(select(CommercialSubscriptionOperation).where(
            CommercialSubscriptionOperation.status == "queued",
        )).all()
        assert operation.status == "superseded"
        assert operation.last_error_code == "provider_confirmed_after_supersede"
        assert subscription.status == "paused" and subscription.benefit_pause_active
        assert len(pending) == 1 and pending[0].action == "activate"


@pytest.mark.parametrize("state, owned, action", [
    ("canceled", False, "pause"), ("paused", False, "activate"),
])
def test_terminal_or_manually_paused_subscription_never_calls_provider(worker_state, monkeypatch, state, owned, action):
    factory, subscription_id, operation_id = worker_state
    with factory() as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.status = state
        subscription.benefit_pause_active = owned
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        operation.action = action
        operation.desired_until = None if action == "activate" else operation.desired_until
        db.commit()

    async def must_not_call(*args, **kwargs):
        pytest.fail("No provider call is allowed for this local state")

    monkeypatch.setattr(worker, "set_subscription_benefit_pause", must_not_call)
    assert worker.process_one(factory, operation_id) == "superseded"
    with factory() as db:
        assert db.get(CommercialSubscription, subscription_id).status == state


def test_manual_pause_during_provider_call_is_not_taken_over_by_automation(worker_state, monkeypatch):
    factory, subscription_id, operation_id = worker_state

    async def simulated_provider(*args, **kwargs):
        with factory() as db:
            subscription = db.get(CommercialSubscription, subscription_id)
            subscription.status = "paused"
            subscription.benefit_pause_active = False
            db.commit()
        return "paused"

    monkeypatch.setattr(worker, "set_subscription_benefit_pause", simulated_provider)
    assert worker.process_one(factory, operation_id) == "review"
    with factory() as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        assert subscription.status == "paused" and not subscription.benefit_pause_active
        assert operation.last_error_code == "subscription_changed_during_provider_call"


def test_local_reconciliation_failure_does_not_retry_a_confirmed_provider_mutation(worker_state, monkeypatch):
    factory, _, operation_id = worker_state

    async def simulated_provider(*args, **kwargs):
        return "paused"

    def unavailable_reconciliation(*args, **kwargs):
        raise RuntimeError("synthetic local reconciliation failure")

    monkeypatch.setattr(worker, "set_subscription_benefit_pause", simulated_provider)
    monkeypatch.setattr(worker, "refresh_student_benefit_entitlement", unavailable_reconciliation)
    assert worker.process_one(factory, operation_id) == "reconciliation_pending"
    with factory() as db:
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        assert operation.status == "completed"
        assert operation.attempts == 1


def test_remote_activation_state_ambiguous_requires_review_without_second_patch(worker_state, monkeypatch):
    from app.services.appmax_api import AppmaxAmbiguousSubscriptionState
    factory, subscription_id, operation_id = worker_state
    with factory() as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.status = "paused"
        subscription.benefit_pause_active = True
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        operation.action = "activate"
        operation.desired_until = None
        db.commit()

    async def simulated_already_active(*args, **kwargs):
        raise AppmaxAmbiguousSubscriptionState("synthetic provider activation may have completed")

    monkeypatch.setattr(worker, "set_subscription_benefit_pause", simulated_already_active)
    assert worker.process_one(factory, operation_id) == "review"
    with factory() as db:
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        subscription = db.get(CommercialSubscription, subscription_id)
        assert operation.last_error_code == "provider_activation_ambiguous"
        assert operation.status == "review"
        assert subscription.status == "paused" and subscription.benefit_pause_active


def test_eduzz_cancellation_requires_gate_and_records_only_verified_terminal_state(worker_state, monkeypatch):
    from types import SimpleNamespace

    factory, subscription_id, operation_id = worker_state
    professional_id = uuid.uuid4()
    with factory() as db:
        account_id = db.get(CommercialSubscription, subscription_id).account_id
        db.add(ProfessionalProfile(
            id=professional_id, account_id=account_id, profession_code="fono",
            professional_status="pending", suspended=False,
        ))
        db.flush()
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.provider = "eduzz"
        subscription.provider_subscription_id = "synthetic-eduzz-cancel"
        subscription.professional_id = professional_id
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        operation.action = "cancel"
        operation.desired_until = NOW.replace(month=12, day=7) + timedelta(days=90)
        student_start = NOW.replace(month=12, day=7)
        db.add(StudentAffiliation(
            account_id=account_id, issuer="https://student.example.test",
            subject="synthetic-student-subject", status="active",
            last_event_id="synthetic-student-link", source_changed_at=NOW,
        ))
        db.add(StudentProductBenefit(
            account_id=account_id, provider="vivaion_student",
            source_reference="synthetic-student-product", product_type="curso_livre",
            status="active", purchased_at=NOW, access_released_at=NOW,
            benefit_fraction=1, source_changed_at=NOW,
            last_event_id="synthetic-student-product-event", benefit_months=3, rule_version=1,
        ))
        db.add(CommercialEntitlement(
            professional_id=professional_id, status="exemption_active", source="student_link",
            starts_at=student_start, expires_at=operation.desired_until, rule_version=1,
        ))
        db.commit()
    monkeypatch.setattr(worker.eduzz_api, "cancellation_enabled", lambda _account_id=None: True)

    async def verified_cancel(*_args, **_kwargs):
        return SimpleNamespace(status="canceled", interruption_type="cancel")

    monkeypatch.setattr(worker.eduzz_api, "cancel_subscription", verified_cancel)
    assert worker.process_one(factory, operation_id) == "completed"
    with factory() as db:
        subscription = db.get(CommercialSubscription, subscription_id)
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        assert operation.status == "completed"
        assert subscription.provider_status == "canceled"
        assert subscription.status == "paused" and subscription.benefit_pause_active


def test_eduzz_cancellation_unconfirmed_is_reviewed_and_never_retried(worker_state, monkeypatch):
    from app.services.eduzz_api import EduzzCancellationUncertain

    factory, subscription_id, operation_id = worker_state
    with factory() as db:
        professional_id = uuid.uuid4()
        account_id = db.get(CommercialSubscription, subscription_id).account_id
        db.add(ProfessionalProfile(
            id=professional_id, account_id=account_id, profession_code="fono",
            professional_status="pending", suspended=False,
        ))
        db.flush()
        subscription = db.get(CommercialSubscription, subscription_id)
        subscription.provider = "eduzz"
        subscription.provider_subscription_id = "synthetic-eduzz-uncertain"
        subscription.professional_id = professional_id
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        operation.action = "cancel"
        operation.desired_until = NOW + timedelta(days=30)
        db.add(CommercialEntitlement(
            professional_id=professional_id, status="exemption_active", source="student_link",
            starts_at=NOW, expires_at=operation.desired_until, rule_version=1,
        ))
        db.commit()
    monkeypatch.setattr(worker.eduzz_api, "cancellation_enabled", lambda _account_id=None: True)

    async def uncertain_cancel(*_args, **_kwargs):
        raise EduzzCancellationUncertain("synthetic ambiguous result")

    monkeypatch.setattr(worker.eduzz_api, "cancel_subscription", uncertain_cancel)
    assert worker.process_one(factory, operation_id) == "review"
    with factory() as db:
        operation = db.get(CommercialSubscriptionOperation, operation_id)
        assert operation.status == "review"
        assert operation.last_error_code == "eduzz_cancellation_requires_provider_review"
