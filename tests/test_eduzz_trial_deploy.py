import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shlex
import tarfile
from types import SimpleNamespace
import pytest

PASSWORD = 'synthetic-secret-pw'
DATABASE_URL = 'postgresql+psycopg://synthetic:' + PASSWORD + '@127.0.0.1/vivaion_conecta_prod'


def load_operator(name='trial_deploy'):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / 'ops/promote_eduzz_trial.py')
    op = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(op)
    return op


def make_bundle(path, members=(('app/product_entrypoint.py', b'# synthetic app\n'),)):
    with tarfile.open(path, 'w') as archive:
        for name, data in members:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return path


@pytest.fixture
def operator(tmp_path, monkeypatch):
    op = load_operator()
    op.STATE = tmp_path / 'state'; op.STATE.mkdir()
    op.RELEASES = tmp_path / 'releases'; op.RELEASES.mkdir()
    op.DROP = tmp_path / 'api.d/trial.conf'; op.DROP.parent.mkdir()
    op.WORKER_DROP = tmp_path / 'worker.d/trial.conf'; op.WORKER_DROP.parent.mkdir()
    fragment = tmp_path / 'api.service'; fragment.write_text('[Service]\n')
    worker_fragment = tmp_path / 'worker.service'; worker_fragment.write_text('[Service]\n')
    previous = tmp_path / 'previous'; previous.mkdir()
    op.CURRENT = tmp_path / 'current'; op.CURRENT.symlink_to(previous, target_is_directory=True)
    env_file = tmp_path / 'api.env'; env_file.write_text('CONECTA_DATABASE_URL=' + DATABASE_URL + '\n')
    bundle = make_bundle(tmp_path / 'trial.tar')
    original_resolve = Path.resolve; original_read = Path.read_bytes
    monkeypatch.setattr(Path, 'resolve', lambda self, *a, **kw: previous if str(self) == '/proc/9999/cwd' else original_resolve(self, *a, **kw))
    def read(path):
        if str(path) == '/proc/9999/cmdline': return b'/srv/vivaion-conecta/product-prod/previous/venv/bin/python\0-m\0uvicorn\0app.product_entrypoint:app\0'
        if str(path) == '/proc/9999/environ': return ('CONECTA_DATABASE_URL=' + DATABASE_URL + '\0').encode()
        return original_read(path)
    monkeypatch.setattr(Path, 'read_bytes', read)
    state = SimpleNamespace(calls=[], revision=op.OLD_REVISION, trialing=[], expired_unpaid=[], fail={}, health_fail=False, op=op,
                            bundle=bundle, previous=previous, env_file=env_file, tmp=tmp_path)
    def run(args):
        state.calls.append(args)
        key = ' '.join(args[:2] + args[-1:]) if args[:2] != ['systemctl', 'show'] else None
        if key in state.fail and state.fail[key] > 0:
            state.fail[key] -= 1
            raise RuntimeError('synthetic ' + key + ' failure')
        if args[:3] == ['systemctl', 'show', '-p']:
            worker = args[-1] == op.WORKER
            if args[3] == 'Environment':
                # Emulate systemd: the effective Environment= of the loaded worker drop-in.
                if not op.WORKER_DROP.exists(): return ''
                return ' '.join(line.split('=', 1)[1] for line in op.WORKER_DROP.read_text().splitlines() if line.startswith('Environment='))
            if args[3] == 'DropInPaths':
                return str(op.WORKER_DROP) if worker and op.WORKER_DROP.exists() else ''
            return {'ActiveState': 'inactive', 'MainPID': '0' if worker else '9999',
                    'FragmentPath': str(worker_fragment if worker else fragment),
                    'EnvironmentFiles': '' if worker else str(env_file) + ' (ignore_errors=no)'}[args[3]]
        return ''
    monkeypatch.setattr(op, 'run', run)
    monkeypatch.setattr(op.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0))
    monkeypatch.setattr(op, 'schema_revision', lambda record: state.revision)
    def trial_contracts(record):
        if state.fail.get('guard'):
            state.fail['guard'] -= 1
            raise RuntimeError('Cannot query production schema')
        state.calls.append(['guard'])
        return {'trialing': list(state.trialing), 'expired_unpaid': list(state.expired_unpaid)}
    monkeypatch.setattr(op, 'trial_contracts', trial_contracts)
    def migrate(record, revision):
        if state.fail.get('migrate ' + revision):
            state.fail['migrate ' + revision] -= 1
            raise RuntimeError('Trial schema migration failed; output suppressed')
        state.revision = revision; state.calls.append(['migrate', revision])
    monkeypatch.setattr(op, 'migrate', migrate)
    def healthy(target, enable=None):
        if Path(target) != previous and state.health_fail: raise RuntimeError('synthetic failed health')
        if enable is not None: op.worker_flag_matches(enable)
    monkeypatch.setattr(op, 'healthy', healthy)
    state.journal = lambda: next(op.STATE.glob('C2-TRIAL-DEPLOY-*.json'))
    state.record = lambda: json.loads(state.journal().read_text())
    state.stops = lambda: [row for row in state.calls if row[:2] == ['systemctl', 'stop']]
    return state


def other_process(op):
    """Rollback runs in a new process: fresh in-memory key and no live MAC."""
    op._RUN_KEY = b'another-process-key-' + b'0' * 12
    op._live_url_mac = None


@pytest.mark.parametrize('fail_health', [False, True])
@pytest.mark.parametrize('enable_trial', [False, True])
def test_trial_operator_migration_health_and_rollback(operator, fail_health, enable_trial):
    op = operator.op
    operator.health_fail = fail_health
    if fail_health:
        with pytest.raises(RuntimeError, match='synthetic failed health'):
            op.apply(operator.bundle, op.digest(operator.bundle), enable_trial)
    else:
        op.apply(operator.bundle, op.digest(operator.bundle), enable_trial)
    record = operator.record()
    if not fail_health:
        assert operator.revision == op.NEW_REVISION and record['status'] == 'published'
        for drop in [op.DROP, op.WORKER_DROP]:
            assert 'CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=' + ('1' if enable_trial else '0') in drop.read_text()
        other_process(op)
        op.rollback(operator.journal(), record)
    assert operator.revision == op.OLD_REVISION
    assert operator.record()['status'] == 'rolled_back'
    assert not op.DROP.exists() and not op.WORKER_DROP.exists()
    assert [row[1] for row in operator.calls if row[0] == 'migrate'] == [op.NEW_REVISION, op.OLD_REVISION]
    assert all(row[-1] in {op.UNIT, op.WORKER, op.TIMER} for row in operator.calls if row[:2] in [['systemctl', 'stop'], ['systemctl', 'start']])


def test_journal_holds_only_password_free_database_fingerprint(operator):
    op = operator.op
    op.apply(operator.bundle, op.digest(operator.bundle), True)
    text = operator.journal().read_text()
    record = json.loads(text)
    assert PASSWORD not in text
    assert hashlib.sha256(DATABASE_URL.encode()).hexdigest() not in text
    assert 'database_url_sha256' not in record
    redacted = 'postgresql+psycopg://synthetic:***@127.0.0.1/vivaion_conecta_prod'
    assert record['database_url_redacted_sha256'] == hashlib.sha256(redacted.encode()).hexdigest()
    # The in-memory MAC is keyed per run; it is not the plain digest and never reaches disk.
    assert op._live_url_mac and op._live_url_mac not in text
    assert op._live_url_mac != hashlib.sha256(DATABASE_URL.encode()).hexdigest()
    # Same process: a password change is detected through the keyed MAC.
    operator.env_file.write_text('CONECTA_DATABASE_URL=' + DATABASE_URL.replace(PASSWORD, 'rotated') + '\n')
    with pytest.raises(AssertionError, match='Database environment drift'):
        op.database_environment(record)
    # Another process compares the password-free fingerprint: rotation is accepted,
    # a different target database is not.
    other_process(op)
    op.database_environment(record)
    operator.env_file.write_text('CONECTA_DATABASE_URL=' + DATABASE_URL.replace('127.0.0.1', 'localhost') + '\n')
    with pytest.raises(AssertionError, match='Database environment drift'):
        op.database_environment(record)


@pytest.mark.parametrize('trialing,expired_unpaid', [(['c-1', 'c-2', 'c-3'], []), ([], ['c-old']), (['c-1'], ['c-old'])])
def test_manual_rollback_blocked_by_trials_keeps_api_and_timer_running(operator, capsys, trialing, expired_unpaid):
    op = operator.op
    op.apply(operator.bundle, op.digest(operator.bundle), True)
    other_process(op)
    stops_before = len(operator.stops())
    operator.trialing, operator.expired_unpaid = trialing, expired_unpaid
    live = len(trialing) + len(expired_unpaid)
    operator.calls.clear()
    with pytest.raises(RuntimeError, match='blocked'):
        op.rollback(operator.journal(), operator.record())
    err = capsys.readouterr().err
    assert 'ROLLBACK_BLOCKED live_trials=' + str(live) in err and '--force-with-live-trials' in err
    assert 'ROLLBACK_FAILED' not in err
    record = operator.record()
    assert record['status'] == 'rollback_blocked' and record['rollback_blocked']['live_trials'] == live
    assert record['running'] == 'api_and_timer_running' and 'rollback_error' not in record
    assert ['systemctl', 'start', op.UNIT] in operator.calls and ['systemctl', 'start', op.TIMER] in operator.calls
    assert operator.stops() == [] and operator.revision == op.NEW_REVISION
    assert op.DROP.exists() and op.WORKER_DROP.exists()
    # Contract IDs only in a 0600 sibling file; the journal keeps counts.
    contracts = op.contracts_path(operator.journal())
    assert contracts.parent == operator.journal().parent and contracts.stat().st_mode & 0o777 == 0o600
    assert list(op.STATE.glob('C2-TRIAL-DEPLOY-*.json')) == [operator.journal()]
    assert json.loads(contracts.read_text()) == {'trialing': trialing, 'expired_unpaid': expired_unpaid}
    journal_text = operator.journal().read_text()
    assert all(contract not in journal_text for contract in trialing + expired_unpaid)
    assert record['rollback_trial_guard'] == {'trialing': len(trialing), 'expired_unpaid': len(expired_unpaid),
                                              'contracts_file': str(contracts)}
    # rollback_blocked is resumable with an explicit decision.
    op.rollback(operator.journal(), operator.record(), force_with_live_trials=True)
    record = operator.record()
    assert record['status'] == 'rolled_back' and record['rollback_live_trials'] == live
    assert operator.revision == op.OLD_REVISION and len(operator.stops()) > 0


def test_blocked_rollback_starts_nothing_without_owned_dropins(operator):
    op = operator.op
    op.apply(operator.bundle, op.digest(operator.bundle), True)
    other_process(op)
    record = operator.record()
    op.DROP.unlink()
    operator.trialing = ['c-1']
    operator.calls.clear()
    with pytest.raises(RuntimeError, match='blocked'):
        op.rollback(operator.journal(), record)
    record = operator.record()
    assert record['status'] == 'rollback_blocked' and record['running'].startswith('running_not_confirmed')
    assert not [row for row in operator.calls if row[:2] in (['systemctl', 'start'], ['systemctl', 'stop'])]


@pytest.mark.parametrize('trialing,expired_unpaid', [(['c-1'], []), ([], ['c-old'])])
def test_failed_apply_rolls_back_despite_trials_and_records_count(operator, trialing, expired_unpaid):
    op = operator.op
    operator.health_fail = True
    operator.trialing, operator.expired_unpaid = trialing, expired_unpaid
    with pytest.raises(RuntimeError, match='synthetic failed health') as raised:
        op.apply(operator.bundle, op.digest(operator.bundle), True)
    assert not getattr(raised.value, '__notes__', [])
    record = operator.record()
    assert record['status'] == 'rolled_back' and record['rollback_live_trials'] == 1
    assert operator.revision == op.OLD_REVISION and 'rollback_blocked' not in record
    assert json.loads(op.contracts_path(operator.journal()).read_text())['trialing'] == trialing


@pytest.mark.parametrize('failure', ['guard', 'pointer', 'configuration', 'foreign_dropin', 'schema'])
def test_failed_apply_rollback_precheck_error_never_strands_applying(operator, capsys, monkeypatch, failure):
    op = operator.op
    operator.health_fail = True
    original_healthy = op.healthy
    def drift_then_fail(target, enable=None):
        # The candidate failed health with the API already up; now cause the drift.
        if Path(target) == operator.previous:
            pass
        elif failure == 'pointer':
            operator.op.CURRENT.unlink(); operator.op.CURRENT.symlink_to(operator.tmp, target_is_directory=True)
        elif failure == 'configuration':
            operator.env_file.write_text(operator.env_file.read_text() + '#\n')
        elif failure == 'foreign_dropin':
            op.DROP.write_text('[Service]\n# foreign\n')
        elif failure == 'schema':
            monkeypatch.setattr(op, 'schema_revision', lambda record: (_ for _ in ()).throw(RuntimeError('Cannot query production schema')))
        else:
            operator.fail['guard'] = 1
        return original_healthy(target, enable)
    monkeypatch.setattr(op, 'healthy', drift_then_fail)
    with pytest.raises(RuntimeError, match='synthetic failed health') as raised:
        op.apply(operator.bundle, op.digest(operator.bundle), True)
    assert any('Rollback did not complete' in note for note in raised.value.__notes__)
    record = operator.record()
    assert record['status'] == 'rollback_failed' and record['rollback_error']
    assert record['recovery'].startswith('predecessor_')
    assert 'ROLLBACK_FAILED' in capsys.readouterr().err
    # Schema still 0046: recovery never started the predecessor against it.
    if failure != 'schema':
        assert record['recovery'] == 'predecessor_not_started_schema_' + op.NEW_REVISION
    # Only the candidate start from apply; recovery never started anything against 0046.
    assert operator.calls.count(['systemctl', 'start', op.UNIT]) == 1
    # Retryable: rollback_failed is an accepted rollback state.
    assert record['status'] in op.ROLLBACK_STATES


def test_rollback_at_predecessor_schema_skips_trial_guard(operator):
    op = operator.op
    op.apply(operator.bundle, op.digest(operator.bundle), True)
    other_process(op)
    record = operator.record()
    record['status'] = 'rollback_failed'
    operator.revision = op.OLD_REVISION  # an earlier attempt already downgraded
    operator.expired_unpaid = ['c-old']
    operator.calls.clear()
    op.rollback(operator.journal(), record)
    assert operator.record()['status'] == 'rolled_back' and ['guard'] not in operator.calls
    assert not op.contracts_path(operator.journal()).exists()


def test_force_flag_is_rejected_for_apply(monkeypatch, tmp_path):
    op = load_operator('trial_cli')
    monkeypatch.setattr(op.sys, 'argv', ['promote', '--apply', str(tmp_path / 'x.tar'), '--force-with-live-trials'])
    with pytest.raises(SystemExit):
        op.main()


@pytest.mark.parametrize('step,recovery', [
    ('downgrade', 'predecessor_not_started_schema_' + '0046_eduzz_trial_access'),
    ('daemon_reload', 'predecessor_started'),
])
def test_failed_rollback_records_cause_recovers_and_propagates_original(operator, capsys, step, recovery):
    op = operator.op
    operator.health_fail = True
    if step == 'downgrade':
        operator.fail['migrate ' + op.OLD_REVISION] = 1
    else:
        # First daemon-reload (apply) succeeds; the one inside rollback fails once.
        original_run = op.run
        count = {'reload': 0}
        def flaky(args):
            if args == ['systemctl', 'daemon-reload']:
                count['reload'] += 1
                if count['reload'] == 2:
                    operator.calls.append(args)
                    raise RuntimeError('synthetic daemon-reload failure')
            return original_run(args)
        op.run = flaky
    with pytest.raises(RuntimeError, match='synthetic failed health') as raised:
        op.apply(operator.bundle, op.digest(operator.bundle), True)
    assert any('Rollback did not complete' in note for note in raised.value.__notes__)
    record = operator.record()
    assert record['status'] == 'rollback_failed'
    assert ('migration failed' if step == 'downgrade' else 'daemon-reload') in record['rollback_error']
    assert record['recovery'] == recovery
    err = capsys.readouterr().err
    assert 'ROLLBACK_FAILED' in err and 'Manual runbook' in err
    starts = [row for row in operator.calls if row == ['systemctl', 'start', op.UNIT]]
    if step == 'downgrade':
        # Schema still 0046: the predecessor is not started against it.
        assert operator.revision == op.NEW_REVISION
        assert operator.calls[-1] != ['systemctl', 'start', op.UNIT]
        # A later manual rollback may retry from rollback_failed.
        other_process(op)
        op.rollback(operator.journal(), record)
        assert operator.record()['status'] == 'rolled_back' and operator.revision == op.OLD_REVISION
    else:
        assert operator.revision == op.OLD_REVISION and len(starts) == 2  # apply start + recovery start
        assert not op.DROP.exists() and not op.WORKER_DROP.exists()


@pytest.mark.parametrize('failure', ['bad_member', 'wrong_schema'])
def test_failure_before_applying_removes_orphan_target(operator, failure):
    op = operator.op
    bundle = operator.bundle
    if failure == 'bad_member':
        bundle = make_bundle(operator.tmp / 'bad.tar', [('app/product_entrypoint.py', b'#\n'), ('etc/evil', b'x')])
    else:
        operator.revision = op.NEW_REVISION
    with pytest.raises(AssertionError):
        op.apply(bundle, op.digest(bundle), True)
    record = operator.record()
    assert record['status'] == 'aborted' and record['abort_error'].startswith('AssertionError')
    assert not Path(record['target']).exists()
    assert operator.stops() == [] and not op.DROP.exists()
    # The same bundle can be retried.
    operator.revision = op.OLD_REVISION
    if failure == 'wrong_schema':
        op.apply(bundle, op.digest(bundle), True)
        assert json.loads(sorted(op.STATE.glob('C2-TRIAL-DEPLOY-*.json'))[-1].read_text())['status'] == 'published'


def test_crashed_preparing_target_is_cleared_but_published_one_is_not(operator):
    op = operator.op
    sha = op.digest(operator.bundle)
    target = op.RELEASES / ('eduzz-trial-' + sha[:16])
    target.mkdir(); (target / 'partial').write_text('x')
    stale = op.STATE / 'C2-TRIAL-DEPLOY-20261211T000000000000Z.json'
    stale.write_text(json.dumps({'status': 'preparing', 'target': str(target)}))
    op.apply(operator.bundle, sha, True)
    assert not (target / 'partial').exists() and (target / 'app/product_entrypoint.py').is_file()
    # A target referenced by a journal past 'applying' is never removed automatically.
    stale.write_text(json.dumps({'status': 'published', 'target': str(target)}))
    op.clear_orphan_target(target)
    assert target.exists()


def health_operator(tmp_path, monkeypatch, api_flag, worker_env, dropin_flag, worker_pid='0', worker_proc_flag=None):
    op = load_operator('trial_health')
    op.WORKER_DROP = tmp_path / 'worker.conf'
    op.WORKER_DROP.write_text('[Service]\nWorkingDirectory=/x\nEnvironment=CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=' + dropin_flag + '\n')
    worker_env_file = tmp_path / 'worker.env'
    worker_env_file.write_text(worker_env)
    monkeypatch.setattr(Path, 'resolve', lambda *args, **kwargs: tmp_path)
    def read(path):
        if str(path) == '/proc/7777/environ':
            return ('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=' + (worker_proc_flag or '0') + '\0').encode()
        return ('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=' + api_flag + '\0').encode()
    monkeypatch.setattr(Path, 'read_bytes', read)
    monkeypatch.setattr(op.time, 'sleep', lambda _: None)
    def run(args):
        if args[:3] == ['systemctl', 'show', '-p']:
            worker = args[-1] == op.WORKER
            return {'MainPID': worker_pid if worker else '9999',
                    'Environment': 'LANG=C.UTF-8 CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=' + dropin_flag,
                    'EnvironmentFiles': str(worker_env_file) + ' (ignore_errors=yes)',
                    'DropInPaths': str(op.WORKER_DROP)}[args[3]]
        if args[:2] == ['systemctl', 'is-active']:
            return 'active'
        return '{"status":"ready","schema_current":true}'
    monkeypatch.setattr(op, 'run', run)
    return op


def test_trial_health_requires_requested_effective_flag(tmp_path, monkeypatch):
    op = health_operator(tmp_path, monkeypatch, '0', '', '1')
    with pytest.raises(RuntimeError, match='API readiness failed'):
        op.healthy(tmp_path, True)
    op = health_operator(tmp_path, monkeypatch, '1', '', '1')
    op.healthy(tmp_path, True)


@pytest.mark.parametrize('worker_env,dropin_flag,worker_pid,worker_proc_flag,ok', [
    ('', '1', '0', None, True),
    ('CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=0\n', '1', '0', None, False),   # EnvironmentFile overrides Environment=
    ('', '0', '0', None, False),                                          # drop-in carries the wrong flag
    ('', '1', '7777', '0', False),                                        # running worker has the wrong flag
    ('', '1', '7777', '1', True),
])
def test_trial_health_checks_worker_effective_flag(tmp_path, monkeypatch, worker_env, dropin_flag, worker_pid, worker_proc_flag, ok):
    op = health_operator(tmp_path, monkeypatch, '1', worker_env, dropin_flag, worker_pid, worker_proc_flag)
    if ok:
        op.healthy(tmp_path, True)
    else:
        with pytest.raises(RuntimeError, match='API readiness failed'):
            op.healthy(tmp_path, True)


def test_worker_flag_is_not_checked_for_predecessor_health(tmp_path, monkeypatch):
    op = health_operator(tmp_path, monkeypatch, '0', 'CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=0\n', '0')
    op.healthy(tmp_path)


def test_trial_contracts_query_only_ids_through_guarded_subprocess(tmp_path, monkeypatch):
    op = load_operator('trial_count')
    env_file = tmp_path / 'api.env'
    env_file.write_text('CONECTA_DATABASE_URL=' + DATABASE_URL + '\n')
    redacted = 'postgresql+psycopg://synthetic:***@127.0.0.1/vivaion_conecta_prod'
    record = {'python': '/venv/bin/python', 'target': str(tmp_path), 'environment_files': [str(env_file)],
              'database_url_redacted_sha256': hashlib.sha256(redacted.encode()).hexdigest()}
    seen = {}
    def fake(argv, **kwargs):
        seen['argv'], seen['env'] = argv, kwargs['env']
        compile(argv[2], 'guard', 'exec')
        return SimpleNamespace(returncode=0, stdout='[["expired", "c-old"], ["trialing", "c-1"], ["trialing", "c-2"]]\n')
    monkeypatch.setattr(op.subprocess, 'run', fake)
    assert op.trial_contracts(record) == {'trialing': ['c-1', 'c-2'], 'expired_unpaid': ['c-old']}
    sql = seen['argv'][2]
    assert "s.status = 'trialing'" in sql and 'trial_started_at IS NOT NULL' in sql
    assert 'NOT EXISTS (SELECT 1 FROM commercial_payments' in sql
    assert 's.status, s.provider_subscription_id FROM' in sql
    assert "url.database == 'vivaion_conecta_prod'" in sql
    assert seen['env']['CONECTA_DATABASE_URL'] == DATABASE_URL
    monkeypatch.setattr(op.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1, stdout=''))
    with pytest.raises(RuntimeError, match='Cannot query'):
        op.trial_contracts(record)
