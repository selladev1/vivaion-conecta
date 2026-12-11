from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
import uuid

import pytest
from sqlalchemy import select, create_engine
from sqlalchemy.engine import make_url
from app.commercial_access import commercial_entitlement_accessible
from app.db.models import Account, CommercialCheckoutAttempt, CommercialEntitlement, CommercialPayment, CommercialSubscription, ProfessionalProfile, ProviderEvent
from app.services import eduzz_api
from app.services.eduzz_trial import expire_trials
from test_eduzz_webhook import make_client, signed_headers, SECRET


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.setenv('CONECTA_EDUZZ_WEBHOOK_SECRET', SECRET)
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED', '1')
    database_url = os.getenv('C2_TRIAL_TEST_DATABASE_URL')
    engine = None
    if database_url:
        target = make_url(database_url)
        assert target.database == 'c2_trial' and str(target.query.get('host', '')).startswith('/tmp/c2-trial-pg-')
        engine = create_engine(database_url)
    client, factory, engine = make_client(engine)
    account, profile, attempt = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    end = datetime.now(timezone.utc) + timedelta(days=7)
    verified = eduzz_api.VerifiedSubscription('trial-contract', True, ('3161694',), 'trial', None, None, None,
        end.isoformat(), None, 'monthly', 1, 0, 0, 'BRL', Decimal('9.90'))
    calls = []
    async def verify(contract):
        calls.append(contract)
        return verified
    monkeypatch.setattr(eduzz_api, 'verify_subscription', verify)
    with factory() as db, db.begin():
        db.add(Account(id=account, email_normalized='trial-synthetic@example.test', status='active'))
        db.flush()
        db.add(ProfessionalProfile(id=profile, account_id=account, profession_code='psi', professional_status='pending', suspended=False))
        db.flush()
        db.add(CommercialCheckoutAttempt(id=attempt, account_id=account, professional_id=profile, provider='eduzz',
            idempotency_key='synthetic-trial', status='payment_pending', amount_cents=990, policy_version=1))
    def send(event='trial-event', kind='myeduzz.contract_created', reference=True):
        data = {'id':'trial-contract','productId':3161694,'status':'trial'}
        if reference:
            data['utm']={'content':'vc_'+attempt.hex}
        body=json.dumps({'id':event,'event':kind,'data':data}).encode()
        return client.post('/api/v1/integrations/eduzz/webhook', content=body, headers=signed_headers(body))
    send.client = client
    yield factory, engine, send, verified, calls, account, profile, attempt
    client.close()
    if database_url:
        from app.db.models import Base
        Base.metadata.drop_all(engine)
    engine.dispose()


def accessible(factory, profile, now=None):
    with factory() as db:
        return db.scalar(select(CommercialEntitlement.id).where(CommercialEntitlement.professional_id==profile,
            commercial_entitlement_accessible(now or datetime.now(timezone.utc)))) is not None


def test_signed_trial_grants_bounded_access_and_replays_once(trial):
    factory, engine, send, verified, calls, account, profile, attempt = trial
    assert send().status_code == 202
    assert accessible(factory, profile)
    assert not accessible(factory, profile, datetime.fromisoformat(verified.next_due_at))
    assert send().status_code == 200
    assert send('second', 'myeduzz.contract_updated').status_code == 202
    with factory() as db:
        subscription=db.scalars(select(CommercialSubscription)).one()
        assert subscription.status=='trialing' and subscription.account_id==account
        assert db.query(CommercialSubscription).count()==1 and db.query(CommercialEntitlement).count()==1
        assert db.query(CommercialPayment).count()==0
        assert db.get(CommercialCheckoutAttempt,attempt).status=='active'


def test_api_failure_is_retryable_without_grant(trial,monkeypatch):
    factory, _, send, verified, calls, _, profile, _=trial
    async def fail(_):raise eduzz_api.EduzzApiError('synthetic failure')
    monkeypatch.setattr(eduzz_api,'verify_subscription',fail)
    assert send().status_code==503
    assert not accessible(factory,profile)
    with factory() as db:assert db.scalars(select(ProviderEvent)).one().processing_status=='received'
    async def recover(_):return verified
    monkeypatch.setattr(eduzz_api,'verify_subscription',recover)
    assert send().status_code==200
    assert accessible(factory,profile)


@pytest.mark.parametrize('disabled,reference',[(True,True),(False,False)])
def test_flag_off_or_missing_reference_cannot_grant(trial,monkeypatch,disabled,reference):
    factory,_,send,_,calls,_,profile,_=trial
    if disabled:monkeypatch.delenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED')
    assert send(reference=reference).status_code==202
    assert not accessible(factory,profile) and not calls


def test_reference_cannot_take_a_contract_from_another_account(trial):
    factory,_,send,_,calls,_,profile,attempt=trial
    with factory() as db,db.begin():
        owner=uuid.uuid4();db.add(Account(id=owner,email_normalized='other-synthetic@example.test',status='active'));db.flush()
        db.add(CommercialSubscription(id=uuid.uuid4(),account_id=owner,provider='eduzz',provider_subscription_id='trial-contract',status='trialing',provider_status='trial',monthly_price_cents=990,policy_version=1))
    assert send().status_code==202
    assert not accessible(factory,profile) and not calls
    with factory() as db:
        assert db.get(CommercialCheckoutAttempt,attempt).status == 'payment_pending'
        assert db.get(CommercialCheckoutAttempt,attempt).provider_subscription_id is None


@pytest.mark.parametrize('status,expected',[('canceled','revoked'),('defaulter','expired')])
def test_cancel_or_default_revokes_trial_without_touching_student(trial,monkeypatch,status,expected):
    factory,_,send,verified,_,_,profile,_=trial
    assert send().status_code==202
    with factory() as db,db.begin():
        student=CommercialEntitlement(id=uuid.uuid4(),professional_id=profile,status='exemption_active',source='student_link',source_reference='student-synthetic',starts_at=datetime.now(timezone.utc),expires_at=None)
        db.add(student)
    async def cancel(_):return replace(verified,status=status)
    monkeypatch.setattr(eduzz_api,'verify_subscription',cancel)
    assert send('canceled-event','myeduzz.contract_updated',reference=False).status_code==202
    with factory() as db:
        assert db.scalars(select(CommercialEntitlement).where(CommercialEntitlement.source=='subscription')).one().status==expected
        assert db.scalars(select(CommercialEntitlement).where(CommercialEntitlement.source=='student_link')).one().status=='exemption_active'


@pytest.mark.parametrize('flag','01')
def test_expiry_runs_and_existing_trial_stays_bounded_regardless_of_flag(trial,monkeypatch,flag):
    factory,_,send,verified,_,_,profile,_=trial
    send()
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED',flag)
    # The gate controls only new grants; the granted trial keeps its verified deadline.
    assert accessible(factory,profile)
    assert not accessible(factory,profile,datetime.fromisoformat(verified.next_due_at))
    assert expire_trials(factory,now=datetime.fromisoformat(verified.next_due_at)+timedelta(seconds=1))==1
    assert expire_trials(factory,now=datetime.fromisoformat(verified.next_due_at)+timedelta(seconds=1))==0
    with factory() as db:assert db.scalars(select(CommercialSubscription)).one().status=='expired'


@pytest.mark.parametrize('changes',[{'product_verified':False},{'status':'upToDate'},{'frequency_type':'yearly'},{'price_currency':'USD'},{'next_due_at':None},{'next_due_at':(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()}])
def test_provider_must_verify_every_trial_fact(trial,monkeypatch,changes):
    factory,_,send,verified,_,_,profile,_=trial
    async def wrong(_):return replace(verified,**changes)
    monkeypatch.setattr(eduzz_api,'verify_subscription',wrong)
    assert send().status_code==202
    assert not accessible(factory,profile)


def test_invalid_hmac_cannot_trigger_trial_verification(trial,monkeypatch):
    factory,_,send,_,calls,_,profile,_=trial
    monkeypatch.setenv('CONECTA_EDUZZ_WEBHOOK_SECRET','different-synthetic-secret-at-least-32-characters')
    assert send().status_code==401
    assert not calls and not accessible(factory,profile)
    with factory() as db:assert db.query(ProviderEvent).count()==0


def test_student_benefit_blocks_a_racing_trial_grant(trial):
    factory,_,send,_,_,_,profile,_=trial
    with factory() as db,db.begin():
        db.add(CommercialEntitlement(id=uuid.uuid4(),professional_id=profile,status='exemption_active',source='student_link',starts_at=datetime.now(timezone.utc),expires_at=None))
    send()
    with factory() as db:assert db.query(CommercialSubscription).count()==0


@pytest.mark.parametrize('flag_enabled',[True,False])
@pytest.mark.parametrize('prior_state',['trialing','expired','defaulter','late'])
def test_trial_moves_to_paid_through_existing_renewal_without_duplicate(trial,monkeypatch,prior_state,flag_enabled):
    from fastapi.testclient import TestClient
    from app.product_app import create_product_app
    from app.db.models import CommercialSubscriptionPolicy
    from test_eduzz_reconciliation import sign_request,verified_api
    from test_api_integrity_regressions import ADMIN_TEST_KEY,ORIGIN
    factory,engine,send,trial_facts,_,_,profile,attempt=trial
    assert send().status_code==202
    # Conversion and expiry of an existing trial never depend on the grant gate.
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED','1' if flag_enabled else '0')
    if prior_state != 'trialing':
        with factory() as db,db.begin():
            row = db.scalars(select(CommercialSubscription)).one()
            row.current_period_starts_at = datetime.now(timezone.utc)-timedelta(days=8)
            row.current_period_ends_at = datetime.now(timezone.utc)-timedelta(days=1)
            row.next_billing_at = row.current_period_ends_at
        if prior_state == 'expired':
            expire_trials(factory)
        else:
            async def overdue(_):return replace(trial_facts,status=prior_state)
            monkeypatch.setattr(eduzz_api,'verify_subscription',overdue)
            send('default-before-paid','myeduzz.contract_updated')
        with factory() as db:
            assert db.scalars(select(CommercialSubscription)).one().status=='expired'
    with factory() as db,db.begin():
        original_id=db.scalars(select(CommercialSubscription.id)).one()
        db.add(CommercialSubscriptionPolicy(id=uuid.uuid4(),version=1,monthly_price_cents=990,grace_days=60,pause_during_student_benefit=True,active=True,changed_by='synthetic'))
        paid_at=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat()
        db.add(ProviderEvent(id=uuid.uuid4(),provider='eduzz',provider_event_id='paid-after-trial',payload_sha256='b'*64,processing_status='received',normalized_data={
            'event':'myeduzz.invoice_paid','contract_id':'trial-contract','invoice_id':'first-trial-invoice',
            'paid_at':paid_at,'checkout_reference':'vc_'+attempt.hex,'checkout_reference_status':'attempt_not_open'}))
    verify,invoice=verified_api('trial-contract','first-trial-invoice',paid_at)
    monkeypatch.setenv('CONECTA_ADMIN_HMAC_SECRET',ADMIN_TEST_KEY)
    monkeypatch.setattr(eduzz_api,'is_configured',lambda:True)
    monkeypatch.setattr(eduzz_api,'verify_subscription',verify)
    monkeypatch.setattr(eduzz_api,'verify_invoice',invoice)
    app=create_product_app(engine=engine,allowed_origins={ORIGIN},environment='test')
    with TestClient(app,base_url=ORIGIN) as client:
        response=sign_request(client,'paid-after-trial')
        assert response.status_code==200,response.text
        assert sign_request(client,'paid-after-trial').status_code==409
    with factory() as db:
        row=db.scalars(select(CommercialSubscription)).one()
        assert row.id==original_id and row.status=='active'
        assert db.query(CommercialPayment).count()==1
        assert db.scalars(select(CommercialEntitlement).where(CommercialEntitlement.source=='subscription')).one().status=='subscription_active'
    assert accessible(factory,profile)


def _trial_migration():
    import importlib.util
    from pathlib import Path
    path=Path(__file__).parents[1]/'alembic/versions/0046_eduzz_trial_access.py'
    spec=importlib.util.spec_from_file_location('trial_migration',path)
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    return migration


def _run_migration(conn, step):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(conn)):
        step()


def test_trial_migration_downgrade_keeps_marker_and_index_and_reupgrade_is_idempotent(trial):
    from sqlalchemy import inspect, text, update
    from sqlalchemy.exc import IntegrityError
    factory,engine,send,_,_,account,profile,_=trial
    send()
    migration=_trial_migration()
    with factory() as db:
        marker=db.scalars(select(CommercialSubscription.trial_started_at)).one()
    assert marker is not None
    with engine.begin() as conn:
        # upgrade (already applied by the fixture) -> upgrade again is a no-op.
        _run_migration(conn, migration.upgrade)
        _run_migration(conn, migration.downgrade)
        assert conn.execute(select(CommercialSubscription.status)).scalar_one()=='expired'
        assert conn.execute(select(CommercialEntitlement.status)).scalar_one()=='expired'
        # Non-destructive: the column, its data and the index survive the downgrade.
        assert 'trial_started_at' in {c['name'] for c in inspect(conn).get_columns('commercial_subscriptions')}
        assert migration.TRIAL_INDEX in {i['name'] for i in inspect(conn).get_indexes('commercial_subscriptions')}
        assert conn.execute(select(CommercialSubscription.trial_started_at)).scalar_one() is not None
        # The predecessor's status set is restored.
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(text("UPDATE commercial_subscriptions SET status='trialing'"))
        # A predecessor-style insert (no trial marker) still works with the kept column.
        conn.execute(text("INSERT INTO commercial_subscriptions (id, account_id, provider, provider_subscription_id, status, "
                          "monthly_price_cents, policy_version, benefit_pause_active) VALUES "
                          "(:id, :account, 'eduzz', 'predecessor-contract', 'active', 990, 1, false)"),
                     {'id': uuid.uuid4() if conn.dialect.name == 'postgresql' else uuid.uuid4().hex,
                      'account': account if conn.dialect.name == 'postgresql' else account.hex})
        _run_migration(conn, migration.upgrade)
        _run_migration(conn, migration.upgrade)
        assert migration.TRIAL_INDEX in {i['name'] for i in inspect(conn).get_indexes('commercial_subscriptions')}
        conn.execute(update(CommercialSubscription).where(
            CommercialSubscription.provider_subscription_id=='trial-contract').values(status='trialing'))
        assert conn.execute(select(CommercialSubscription.status).where(
            CommercialSubscription.provider_subscription_id=='trial-contract')).scalar_one()=='trialing'
        # The kept index still enforces one trial per account after the cycle.
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(update(CommercialSubscription).where(
                    CommercialSubscription.provider_subscription_id=='predecessor-contract').values(trial_started_at=marker))


def test_trial_migration_upgrade_creates_missing_column_and_index(trial):
    from sqlalchemy import inspect, text
    factory,engine,send,_,_,_,_,_=trial
    migration=_trial_migration()
    with engine.begin() as conn:
        _run_migration(conn, migration.downgrade)
        # True 0045 shape: neither the column nor the index exist.
        conn.execute(text('DROP INDEX ' + migration.TRIAL_INDEX))
        _run_migration(conn, lambda: __import__('alembic').op.drop_column('commercial_subscriptions', 'trial_started_at'))
        assert 'trial_started_at' not in {c['name'] for c in inspect(conn).get_columns('commercial_subscriptions')}
        _run_migration(conn, migration.upgrade)
        assert 'trial_started_at' in {c['name'] for c in inspect(conn).get_columns('commercial_subscriptions')}
        assert migration.TRIAL_INDEX in {i['name'] for i in inspect(conn).get_indexes('commercial_subscriptions')}


@pytest.mark.skipif(not os.getenv('C2_TRIAL_TEST_DATABASE_URL'),reason='requires disposable PostgreSQL')
def test_postgresql_alembic_cycle_upgrade_downgrade_upgrade_keeps_trial_data():
    import subprocess, sys
    from pathlib import Path
    from sqlalchemy import inspect, text
    from sqlalchemy.orm import Session
    base=make_url(os.environ['C2_TRIAL_TEST_DATABASE_URL'])
    assert base.database=='c2_trial' and str(base.query.get('host','')).startswith('/tmp/c2-trial-pg-')
    admin=create_engine(base.set(database='postgres'),isolation_level='AUTOCOMMIT')
    with admin.connect() as conn:
        conn.execute(text('DROP DATABASE IF EXISTS c2_trial_cycle'));conn.execute(text('CREATE DATABASE c2_trial_cycle'))
    url=base.set(database='c2_trial_cycle')
    root=Path(__file__).parents[1]
    def alembic(*args):
        env=dict(os.environ,CONECTA_DATABASE_URL=url.render_as_string(hide_password=False))
        result=subprocess.run([sys.executable,'-m','alembic',*args],cwd=root,env=env,capture_output=True,text=True,timeout=300)
        assert result.returncode==0,result.stderr[-3000:]
    engine=create_engine(url)
    try:
        alembic('upgrade','head')
        account,trial_id,paid_id=uuid.uuid4(),uuid.uuid4(),uuid.uuid4()
        started=datetime.now(timezone.utc)
        with Session(engine) as db,db.begin():
            db.add(Account(id=account,email_normalized='cycle-synthetic@example.test',status='active'));db.flush()
            db.add(CommercialSubscription(id=trial_id,account_id=account,provider='eduzz',provider_subscription_id='cycle-trial',
                status='trialing',provider_status='trial',monthly_price_cents=990,policy_version=1,trial_started_at=started))
        def state():
            with engine.connect() as conn:
                inspector=inspect(conn)
                return (conn.execute(text('SELECT version_num FROM alembic_version')).scalar_one(),
                        'trial_started_at' in {c['name'] for c in inspector.get_columns('commercial_subscriptions')},
                        'uq_commercial_subscription_one_trial_per_account' in {i['name'] for i in inspector.get_indexes('commercial_subscriptions')},
                        tuple(conn.execute(text("SELECT status, trial_started_at IS NOT NULL FROM commercial_subscriptions WHERE id=:id"),{'id':trial_id}).one()))
        from sqlalchemy.exc import IntegrityError
        def status_checks():
            with engine.connect() as conn:
                return {table: conn.execute(text(
                    "SELECT count(*) FROM pg_constraint c JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attname='status' "
                    "WHERE c.conrelid=CAST(:t AS regclass) AND c.contype='c' AND c.conkey=ARRAY[a.attnum]"),{'t':table}).scalar_one()
                    for table in ('commercial_subscriptions','commercial_entitlements')}
        def trialing_allowed():
            try:
                with engine.begin() as conn:
                    conn.execute(text("UPDATE commercial_subscriptions SET status='trialing' WHERE id=:id"),{'id':trial_id})
                    raise LookupError  # roll back the probe
            except IntegrityError:
                return False
            except LookupError:
                return True
        assert state()==('0046_eduzz_trial_access',True,True,('trialing',True))
        assert status_checks()=={'commercial_subscriptions':1,'commercial_entitlements':1} and trialing_allowed()
        alembic('downgrade','0045_eduzz_default_provider')
        assert state()==('0045_eduzz_default_provider',True,True,('expired',True))
        assert status_checks()=={'commercial_subscriptions':1,'commercial_entitlements':1} and not trialing_allowed()
        alembic('upgrade','head')
        assert state()==('0046_eduzz_trial_access',True,True,('expired',True)) and trialing_allowed()
        alembic('downgrade','0045_eduzz_default_provider');alembic('upgrade','head')
        assert state()==('0046_eduzz_trial_access',True,True,('expired',True))
        assert status_checks()=={'commercial_subscriptions':1,'commercial_entitlements':1} and trialing_allowed()
    finally:
        engine.dispose()
        with admin.connect() as conn:conn.execute(text('DROP DATABASE IF EXISTS c2_trial_cycle'))
        admin.dispose()


def test_rollback_guard_sql_counts_live_and_unpaid_expired_trials_only(trial):
    import importlib.util
    from pathlib import Path
    from sqlalchemy import text
    factory,engine,send,_,_,account,profile,_=trial
    assert send().status_code==202
    spec=importlib.util.spec_from_file_location('trial_guard',Path(__file__).parents[1]/'ops/promote_eduzz_trial.py')
    op=importlib.util.module_from_spec(spec);spec.loader.exec_module(op)
    def rows():
        with engine.connect() as conn:
            return [tuple(row) for row in conn.execute(text(op.TRIAL_CONTRACTS_SQL))]
    assert rows()==[('trialing','trial-contract')]
    now=datetime.now(timezone.utc)
    with factory() as db,db.begin():
        for index,paid in enumerate([False,True]):
            other=uuid.uuid4();db.add(Account(id=other,email_normalized=f'guard-{index}@example.test',status='active'));db.flush()
            row=CommercialSubscription(id=uuid.uuid4(),account_id=other,provider='eduzz',provider_subscription_id=f'expired-{paid}',
                status='expired',provider_status='trial',monthly_price_cents=990,policy_version=1,trial_started_at=now)
            db.add(row);db.flush()
            if paid:
                db.add(CommercialPayment(id=uuid.uuid4(),subscription_id=row.id,provider='eduzz',provider_order_id='paid-order',
                    status='paid',amount_cents=990,paid_at=now))
        db.add(CommercialSubscription(id=uuid.uuid4(),account_id=account,provider='eduzz',provider_subscription_id='never-trial',
            status='expired',provider_status='defaulter',monthly_price_cents=990,policy_version=1))
    assert rows()==[('expired','expired-False'),('trialing','trial-contract')]


def test_paid_then_expired_subscription_is_not_a_trial(trial):
    from app.services.eduzz_trial import is_trial_subscription, trial_conversion_allowed
    factory,engine,send,_,_,_,_,_=trial
    assert send().status_code==202
    now=datetime.now(timezone.utc)
    with factory() as db,db.begin():
        row=db.scalars(select(CommercialSubscription)).one()
        assert is_trial_subscription(db,row)
        row.status='expired'
        assert is_trial_subscription(db,row)
        db.add(CommercialPayment(id=uuid.uuid4(),subscription_id=row.id,provider='eduzz',provider_order_id='paid-order',
            status='paid',amount_cents=990,paid_at=now))
        db.flush()
        assert not is_trial_subscription(db,row)
        assert not trial_conversion_allowed(db,row)


def test_paid_then_expired_contract_cannot_be_regranted_as_trial(trial):
    factory,engine,send,_,calls,_,profile,_=trial
    assert send().status_code==202
    now=datetime.now(timezone.utc)
    with factory() as db,db.begin():
        row=db.scalars(select(CommercialSubscription)).one()
        row.status='expired'
        for ent in db.scalars(select(CommercialEntitlement)): ent.status='expired'
        db.add(CommercialPayment(id=uuid.uuid4(),subscription_id=row.id,provider='eduzz',provider_order_id='paid-order',
            status='paid',amount_cents=990,paid_at=now))
    calls.clear()
    assert send('after-paid-expiry','myeduzz.contract_updated').status_code in (200,202)
    assert calls==[]
    with factory() as db:
        assert db.scalars(select(CommercialSubscription)).one().status=='expired'
    assert not accessible(factory,profile)


def test_trial_panel_and_publication_obey_existing_profile_rules(trial,monkeypatch):
    from fastapi.testclient import TestClient
    from app.product_app import create_product_app
    from app.db.models import ProfileVersion
    from app.services.auth import create_session
    from test_api_integrity_regressions import ORIGIN
    factory,engine,send,_,_,account,profile,_=trial
    send()
    with factory() as db,db.begin():
        version=ProfileVersion(id=uuid.uuid4(),professional_id=profile,version_number=1,status='approved',content={'display_name':'Synthetic profile','city':'Test city','state':'SP'})
        db.add(version);db.flush()
        db.get(ProfessionalProfile,profile).approved_version_id=version.id
        token,csrf,_=create_session(db,account)
    app=create_product_app(engine=engine,allowed_origins={ORIGIN},environment='test')
    with TestClient(app,base_url=ORIGIN) as client:
        client.cookies.set('conecta_session',token)
        assert client.get('/api/v1/professionals/status').json()['commercial_status']=='trialing'
        path='/api/v1/public/professionals/'+str(profile)
        assert client.get(path).status_code==404
        with factory() as db,db.begin():db.get(ProfessionalProfile,profile).professional_status='approved'
        assert client.get(path).status_code==200
        monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED','0')
        assert client.get(path).status_code==200
        assert client.get('/api/v1/professionals/status').json()['commercial_status']=='trialing'
        with factory() as db,db.begin():
            db.scalars(select(CommercialEntitlement)).one().expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)
        assert client.get(path).status_code==404
        assert client.get('/api/v1/professionals/status').json()['commercial_status']=='expired'


@pytest.mark.skipif(not os.getenv('C2_TRIAL_TEST_DATABASE_URL'),reason='requires disposable PostgreSQL row locking')
def test_concurrent_signed_replays_grant_once(trial):
    from concurrent.futures import ThreadPoolExecutor
    factory,_,send,_,_,_,_,_=trial
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses=list(executor.map(lambda _:send(),range(2)))
    assert sorted(row.status_code for row in responses)==[200,202]
    with factory() as db:
        assert db.query(CommercialSubscription).count()==1
        assert db.query(CommercialEntitlement).count()==1
        assert db.query(ProviderEvent).count()==1


@pytest.mark.parametrize('flag_enabled',[False,True])
def test_expiry_worker_runs_without_enabling_financial_provider_writes(trial,monkeypatch,capsys,flag_enabled):
    from types import SimpleNamespace
    from tools import process_subscription_sync as worker
    factory,_,send,_,calls,_,profile,_=trial
    send()
    with factory() as db,db.begin():
        row = db.scalars(select(CommercialSubscription)).one()
        row.current_period_starts_at = datetime.now(timezone.utc) - timedelta(days=7)
        row.current_period_ends_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        row.next_billing_at = row.current_period_ends_at
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED','1' if flag_enabled else '0')
    monkeypatch.setattr(worker,'create_product_engine',lambda:SimpleNamespace(dispose=lambda:None))
    monkeypatch.setattr(worker,'create_session_factory',lambda _:factory)
    monkeypatch.setattr(worker,'appmax_sync_enabled',lambda:False)
    monkeypatch.setattr(eduzz_api,'reactivation_enabled',lambda:False)
    monkeypatch.setattr(eduzz_api,'cancellation_processing_enabled',lambda:False)
    worker.main()
    output=json.loads(capsys.readouterr().out)
    assert output['trials_expired']==1
    assert len(calls)==1
    with factory() as db:assert db.scalars(select(CommercialSubscription)).one().status=='expired'
    assert not accessible(factory,profile)


# --- One trial per account, terminal default, shortened deadline ---------------------------------

def new_checkout(factory, account, profile, key):
    attempt = uuid.uuid4()
    with factory() as db, db.begin():
        db.add(CommercialCheckoutAttempt(id=attempt, account_id=account, professional_id=profile, provider='eduzz',
            idempotency_key=key, status='payment_pending', amount_cents=990, policy_version=1))
    return attempt


def send_contract(trial_fixture, contract, attempt, event):
    body = json.dumps({'id': event, 'event': 'myeduzz.contract_created',
                       'data': {'id': contract, 'productId': 3161694, 'status': 'trial',
                                'utm': {'content': 'vc_' + attempt.hex}}}).encode()
    return trial_fixture[2].client.post('/api/v1/integrations/eduzz/webhook', content=body, headers=signed_headers(body))


def admin_first_invoice(trial_fixture, monkeypatch, contract, attempt, event_id):
    from fastapi.testclient import TestClient
    from app.product_app import create_product_app
    from app.db.models import CommercialSubscriptionPolicy
    from test_eduzz_reconciliation import sign_request, verified_api
    from test_api_integrity_regressions import ADMIN_TEST_KEY, ORIGIN
    factory, engine = trial_fixture[0], trial_fixture[1]
    paid_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    with factory() as db, db.begin():
        if db.query(CommercialSubscriptionPolicy).count() == 0:
            db.add(CommercialSubscriptionPolicy(id=uuid.uuid4(), version=1, monthly_price_cents=990, grace_days=60,
                pause_during_student_benefit=True, active=True, changed_by='synthetic'))
        db.add(ProviderEvent(id=uuid.uuid4(), provider='eduzz', provider_event_id=event_id, payload_sha256='c' * 64,
            processing_status='received', normalized_data={
                'event': 'myeduzz.invoice_paid', 'contract_id': contract, 'invoice_id': 'invoice-' + event_id,
                'paid_at': paid_at, 'checkout_reference': 'vc_' + attempt.hex,
                'checkout_reference_status': 'matched_api_verification_required'}))
    verify, invoice = verified_api(contract, 'invoice-' + event_id, paid_at)
    monkeypatch.setenv('CONECTA_ADMIN_HMAC_SECRET', ADMIN_TEST_KEY)
    monkeypatch.setattr(eduzz_api, 'is_configured', lambda: True)
    monkeypatch.setattr(eduzz_api, 'verify_subscription', verify)
    monkeypatch.setattr(eduzz_api, 'verify_invoice', invoice)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment='test')
    with TestClient(app, base_url=ORIGIN) as client:
        return sign_request(client, event_id)


@pytest.mark.parametrize('flag', ['0', '1'])
@pytest.mark.parametrize('history', ['expired', 'canceled_after_paid', 'trialing'])
def test_second_checkout_never_gets_a_second_trial(trial, monkeypatch, history, flag):
    factory, engine, send, verified, calls, account, profile, _ = trial
    assert send().status_code == 202
    with factory() as db, db.begin():
        row = db.scalars(select(CommercialSubscription)).one()
        if history == 'expired':
            row.status = 'expired'
            for ent in db.scalars(select(CommercialEntitlement)): ent.status = 'expired'
        elif history == 'canceled_after_paid':
            # Conversion overwrites status and provider_status; the durable marker remains.
            row.status, row.provider_status = 'canceled', 'upToDate'
            for ent in db.scalars(select(CommercialEntitlement)): ent.status = 'revoked'
    second = new_checkout(factory, account, profile, 'second-checkout')
    calls.clear()
    response = send_contract(trial, 'second-contract', second, 'second-contract-event')
    assert response.status_code == 202 and response.json()['entitlement_applied'] is False
    assert calls == []  # denied before any provider call
    with factory() as db:
        assert db.query(CommercialSubscription).filter_by(provider_subscription_id='second-contract').count() == 0
        assert db.get(CommercialCheckoutAttempt, second).status == 'review'
    if history == 'trialing':
        return
    # Access for the second checkout comes only from a paid invoice, through the normal path,
    # with the grant gate on or off.
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED', flag)
    response = admin_first_invoice(trial, monkeypatch, 'second-contract', second, 'second-paid')
    assert response.status_code == 200, response.text
    with factory() as db:
        paid = db.scalars(select(CommercialSubscription).where(
            CommercialSubscription.provider_subscription_id == 'second-contract')).one()
        assert paid.status == 'active' and paid.trial_started_at is None
        assert db.query(CommercialPayment).count() == 1
    assert accessible(factory, profile)


def test_prior_trial_is_rechecked_under_account_lock(trial, monkeypatch):
    from app.services import eduzz_trial
    factory, engine, send, verified, calls, account, profile, _ = trial
    assert send().status_code == 202
    with factory() as db, db.begin():
        db.scalars(select(CommercialSubscription)).one().status = 'expired'
        for ent in db.scalars(select(CommercialEntitlement)): ent.status = 'expired'
    real = eduzz_trial.account_had_trial
    seen = []
    def racing(db, account_id):
        seen.append(account_id)
        # The unlocked pre-check misses the history (as in a race); the locked check must not.
        return False if len(seen) == 1 else real(db, account_id)
    monkeypatch.setattr(eduzz_trial, 'account_had_trial', racing)
    second = new_checkout(factory, account, profile, 'second-checkout')
    async def verify(contract): return replace(verified, subscription_id=contract)
    monkeypatch.setattr(eduzz_api, 'verify_subscription', verify)
    response = send_contract(trial, 'second-contract', second, 'raced-event')
    assert response.status_code == 202 and response.json()['entitlement_applied'] is False
    assert len(seen) == 2
    with factory() as db:
        assert db.query(CommercialSubscription).count() == 1
        event = db.scalars(select(ProviderEvent).where(ProviderEvent.provider_event_id == 'raced-event')).one()
        assert event.processing_status == 'received'
        assert event.normalized_data['trial_resolution'] == 'denied_prior_trial'
        assert event.normalized_data['trial_checkout_eligible'] is False


def test_trialing_entitlement_alone_counts_as_prior_trial(trial):
    from app.services.eduzz_trial import account_had_trial
    factory, engine, send, verified, calls, account, profile, _ = trial
    with factory() as db, db.begin():
        assert not account_had_trial(db, account)
        db.add(CommercialEntitlement(id=uuid.uuid4(), professional_id=profile, status='trialing', source='subscription',
            source_reference='legacy', starts_at=datetime.now(timezone.utc), expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
        db.flush()
        assert account_had_trial(db, account)


def test_database_allows_one_trial_marker_per_account(trial):
    from sqlalchemy.exc import IntegrityError
    factory, engine, send, verified, calls, account, profile, _ = trial
    assert send().status_code == 202
    with pytest.raises(IntegrityError):
        with factory() as db, db.begin():
            db.add(CommercialSubscription(id=uuid.uuid4(), account_id=account, provider='eduzz',
                provider_subscription_id='duplicate-trial', status='expired', provider_status='trial',
                monthly_price_cents=990, policy_version=1, trial_started_at=datetime.now(timezone.utc)))


@pytest.mark.parametrize('flag', ['0', '1'])
@pytest.mark.parametrize('status', ['late', 'awaitingPayment', 'defaulter'])
def test_never_paid_default_is_terminal_and_does_not_block_paid_checkout(trial, monkeypatch, status, flag):
    factory, engine, send, verified, calls, account, profile, _ = trial
    assert send().status_code == 202
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED', flag)
    async def overdue(_): return replace(verified, status=status)
    monkeypatch.setattr(eduzz_api, 'verify_subscription', overdue)
    assert send('late-event', 'myeduzz.contract_updated', reference=False).status_code == 202
    with factory() as db:
        row = db.scalars(select(CommercialSubscription)).one()
        assert row.status == 'expired' and row.provider_status == status
        assert db.scalars(select(CommercialEntitlement)).one().status == 'expired'
    assert not accessible(factory, profile)
    second = new_checkout(factory, account, profile, 'paid-checkout')
    with factory() as db, db.begin():
        attempt = db.get(CommercialCheckoutAttempt, second)
        attempt.status, attempt.provider_subscription_id = 'review', 'paid-contract'
    response = admin_first_invoice(trial, monkeypatch, 'paid-contract', second, 'paid-invoice-event')
    assert response.status_code == 200, response.text
    with factory() as db:
        assert db.scalars(select(CommercialSubscription).where(
            CommercialSubscription.provider_subscription_id == 'paid-contract')).one().status == 'active'
    assert accessible(factory, profile)


def test_expired_trial_cannot_convert_while_account_has_other_live_subscription(trial):
    from app.services.eduzz_trial import trial_conversion_allowed
    factory, engine, send, verified, calls, account, profile, _ = trial
    assert send().status_code == 202
    with factory() as db, db.begin():
        row = db.scalars(select(CommercialSubscription)).one()
        row.status = 'expired'
        assert trial_conversion_allowed(db, row)
        db.add(CommercialSubscription(id=uuid.uuid4(), account_id=account, provider='eduzz',
            provider_subscription_id='other-live', status='active', provider_status='upToDate',
            monthly_price_cents=990, policy_version=1))
        db.flush()
        assert not trial_conversion_allowed(db, row)


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


@pytest.mark.parametrize('flag', ['0', '1'])
def test_trial_deadline_uses_min_of_stored_and_verified(trial, monkeypatch, flag):
    factory, engine, send, verified, calls, account, profile, _ = trial
    assert send().status_code == 202
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED', flag)
    stored = datetime.fromisoformat(verified.next_due_at)
    later = stored + timedelta(minutes=2)
    async def extend(_): return replace(verified, next_due_at=later.isoformat())
    monkeypatch.setattr(eduzz_api, 'verify_subscription', extend)
    assert send('later-event', 'myeduzz.contract_updated', reference=False).status_code == 202
    with factory() as db:
        assert abs(_utc(db.scalars(select(CommercialSubscription)).one().current_period_ends_at) - stored) < timedelta(seconds=1)
    earlier = datetime.now(timezone.utc) + timedelta(days=2)
    async def shorten(_): return replace(verified, next_due_at=earlier.isoformat())
    monkeypatch.setattr(eduzz_api, 'verify_subscription', shorten)
    assert send('earlier-event', 'myeduzz.contract_updated', reference=False).status_code == 202
    with factory() as db:
        row = db.scalars(select(CommercialSubscription)).one()
        assert row.status == 'trialing'
        assert abs(_utc(row.current_period_ends_at) - earlier) < timedelta(seconds=1)
        assert abs(_utc(row.next_billing_at) - earlier) < timedelta(seconds=1)
        assert abs(_utc(db.scalars(select(CommercialEntitlement)).one().expires_at) - earlier) < timedelta(seconds=1)
    assert accessible(factory, profile)
    assert not accessible(factory, profile, earlier + timedelta(seconds=1))
    assert expire_trials(factory, now=earlier + timedelta(seconds=1)) == 1
