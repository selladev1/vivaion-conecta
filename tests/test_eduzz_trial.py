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


@pytest.mark.parametrize('status',['canceled','defaulter'])
def test_cancel_or_default_revokes_trial_without_touching_student(trial,monkeypatch,status):
    factory,_,send,verified,_,_,profile,_=trial
    assert send().status_code==202
    with factory() as db,db.begin():
        student=CommercialEntitlement(id=uuid.uuid4(),professional_id=profile,status='exemption_active',source='student_link',source_reference='student-synthetic',starts_at=datetime.now(timezone.utc),expires_at=None)
        db.add(student)
    async def cancel(_):return replace(verified,status=status)
    monkeypatch.setattr(eduzz_api,'verify_subscription',cancel)
    assert send('canceled-event','myeduzz.contract_updated',reference=False).status_code==202
    with factory() as db:
        assert db.scalars(select(CommercialEntitlement).where(CommercialEntitlement.source=='subscription')).one().status=='revoked'
        assert db.scalars(select(CommercialEntitlement).where(CommercialEntitlement.source=='student_link')).one().status=='exemption_active'


def test_expiry_and_disabling_flag_remove_trial_access(trial,monkeypatch):
    factory,_,send,verified,_,_,profile,_=trial
    send()
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED','0')
    assert not accessible(factory,profile)
    monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED','1')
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


@pytest.mark.parametrize('prior_state',['trialing','expired','defaulter'])
def test_trial_moves_to_paid_through_existing_renewal_without_duplicate(trial,monkeypatch,prior_state):
    from fastapi.testclient import TestClient
    from app.product_app import create_product_app
    from app.db.models import CommercialSubscriptionPolicy
    from test_eduzz_reconciliation import sign_request,verified_api
    from test_api_integrity_regressions import ADMIN_TEST_KEY,ORIGIN
    factory,engine,send,trial_facts,_,_,profile,attempt=trial
    assert send().status_code==202
    if prior_state != 'trialing':
        with factory() as db,db.begin():
            row = db.scalars(select(CommercialSubscription)).one()
            row.current_period_starts_at = datetime.now(timezone.utc)-timedelta(days=8)
            row.current_period_ends_at = datetime.now(timezone.utc)-timedelta(days=1)
            row.next_billing_at = row.current_period_ends_at
        if prior_state == 'expired':
            expire_trials(factory)
        else:
            async def overdue(_):return replace(trial_facts,status='defaulter')
            monkeypatch.setattr(eduzz_api,'verify_subscription',overdue)
            send('default-before-paid','myeduzz.contract_updated')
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


def test_trial_migration_downgrade_expires_new_states_and_restores_checks(trial):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError
    factory,engine,send,_,_,_,profile,_=trial
    send()
    path=Path(__file__).parents[1]/'alembic/versions/0046_eduzz_trial_access.py'
    spec=importlib.util.spec_from_file_location('trial_migration',path)
    migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
        assert conn.execute(select(CommercialSubscription.status)).scalar_one()=='expired'
        assert conn.execute(select(CommercialEntitlement.status)).scalar_one()=='expired'
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(update(CommercialSubscription).values(status='trialing'))
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        conn.execute(update(CommercialSubscription).values(status='trialing'))
        assert conn.execute(select(CommercialSubscription.status)).scalar_one()=='trialing'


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
        assert client.get(path).status_code==404
        monkeypatch.setenv('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED','1')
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
    assert output.get('trials_expired',0)==int(flag_enabled)
    assert len(calls)==1
    with factory() as db:assert db.scalars(select(CommercialSubscription)).one().status==('expired' if flag_enabled else 'trialing')
