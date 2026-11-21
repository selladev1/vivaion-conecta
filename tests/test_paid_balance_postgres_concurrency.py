"""Real PostgreSQL row-lock tests, *only* with an explicit isolated local socket.

Never run this fixture against an HML, live, TCP, or non-synthetic database.
The normal suite skips these tests unless CONECTA_TEST_LOCAL_PG_URL is set.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import threading
import uuid

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.models import (
    Account, Base, CommercialPayment, CommercialSubscription, PaidCycleCredit,
    PaidCycleCreditEvent,
)
from app.services.paid_balance import capture_paid_cycle_credit, reconcile_paid_credits, utc


@pytest.fixture(scope="module")
def postgres_synthetic():
    raw = os.getenv("CONECTA_TEST_LOCAL_PG_URL", "")
    if not raw:
        pytest.skip("Requires explicit local synthetic PostgreSQL URL")
    url = make_url(raw)
    if (url.drivername != "postgresql+psycopg"
            or not (url.database or "").startswith("conecta_workspace_")
            or url.query.get("host") != "/tmp/conecta-pg-socket"
            or int(url.query.get("port", 0)) != 55432):
        pytest.fail("Only isolated synthetic DB on the approved local socket is allowed")
    engine = create_engine(url, pool_pre_ping=True)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def setup_paid(pg):
    account_id, sub_id = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with Session(pg) as db, db.begin():
        db.add(Account(id=account_id, email_normalized=f"concurrency-{account_id}@example.test", status="active"))
        db.flush()
        db.add(CommercialSubscription(
            id=sub_id, account_id=account_id, provider="appmax",
            provider_subscription_id=str(int(sub_id.hex[:12], 16)), status="active",
            monthly_price_cents=990, policy_version=1,
            current_period_starts_at=now - timedelta(days=5),
            current_period_ends_at=now + timedelta(days=20),
        ))
        db.flush()
        db.add(CommercialPayment(
            id=uuid.uuid4(), subscription_id=sub_id, provider="appmax",
            provider_order_id=str(int(uuid.uuid4().hex[:12], 16)),
            amount_cents=990, refunded_amount_cents=0, status="paid", currency="BRL",
            paid_at=now - timedelta(days=5), settled_at=now - timedelta(days=5),
            period_starts_at=now - timedelta(days=5), period_ends_at=now + timedelta(days=20),
        ))
    return sub_id, now


def test_simultaneous_paid_credit_capture_is_single_snapshot_and_one_event(postgres_synthetic):
    engine = postgres_synthetic
    sub_id, now = setup_paid(engine)
    barrier = threading.Barrier(2)

    def capture_once():
        barrier.wait(timeout=8)
        with Session(engine) as db, db.begin():
            subscription = db.get(CommercialSubscription, sub_id)
            credit = capture_paid_cycle_credit(
                db, subscription, now + timedelta(days=30), now=now,
            )
            assert credit is not None
            return credit.id

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(capture_once) for _ in range(2)]
        results = [f.result(timeout=25) for f in futures]
    assert results[0] == results[1]
    with Session(engine) as db:
        rows = db.scalars(select(PaidCycleCredit).where(PaidCycleCredit.subscription_id == sub_id)).all()
        assert len(rows) == 1
        assert db.scalar(select(func.count()).select_from(PaidCycleCreditEvent)
                         .where(PaidCycleCreditEvent.credit_id == rows[0].id)) == 1


def test_concurrent_reconciliation_serializes_two_nonoverlapping_paid_cycles(postgres_synthetic):
    engine = postgres_synthetic
    sub_id, now = setup_paid(engine)
    with Session(engine) as db, db.begin():
        sub = db.get(CommercialSubscription, sub_id)
        first = capture_paid_cycle_credit(db, sub, now + timedelta(days=30), now=now)
        assert first is not None
        second_payment = CommercialPayment(
            id=uuid.uuid4(), subscription_id=sub_id, provider="appmax",
            provider_order_id=str(int(uuid.uuid4().hex[:12], 16)),
            amount_cents=990, refunded_amount_cents=0, status="paid", currency="BRL",
            paid_at=now, settled_at=now,
            period_starts_at=now + timedelta(days=20),
            period_ends_at=now + timedelta(days=50),
        )
        db.add(second_payment)
        db.flush()
        second = PaidCycleCredit(
            id=uuid.uuid4(), subscription_id=sub_id, payment_id=second_payment.id,
            source_period_starts_at=second_payment.period_starts_at,
            source_period_ends_at=second_payment.period_ends_at,
            captured_at=now + timedelta(seconds=1),
            original_seconds=30 * 86400, remaining_seconds=30 * 86400,
            consumed_seconds=0, release_at=now + timedelta(days=30), state="held",
        )
        db.add(second)
        db.flush()
        db.add(PaidCycleCreditEvent(
            id=uuid.uuid4(), credit_id=second.id, event_key=f"synthetic-second-{second.id}",
            action="captured", occurred_at=now, previous_seconds=0,
            remaining_seconds=30 * 86400, old_release_at=None,
            new_release_at=second.release_at, reason="provider_pause_verified",
        ))
        second_id = second.id
    barrier = threading.Barrier(2)

    def reconcile_once():
        barrier.wait(timeout=8)
        with Session(engine) as db, db.begin():
            subscription = db.get(CommercialSubscription, sub_id)
            return reconcile_paid_credits(db, subscription, now + timedelta(days=30), now=now)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reconcile_once) for _ in range(2)]
        results = [f.result(timeout=25) for f in futures]
    assert results == [now + timedelta(days=80)] * 2
    with Session(engine) as db:
        second = db.get(PaidCycleCredit, second_id)
        assert utc(second.release_at) == now + timedelta(days=50)
        assert db.scalar(select(func.count()).select_from(PaidCycleCreditEvent).where(
            PaidCycleCreditEvent.credit_id == second_id, PaidCycleCreditEvent.action == "deferred")) == 1
