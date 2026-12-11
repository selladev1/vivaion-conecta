"""Promote an checksummed trial API/worker archive with reversible migration, with owned-drop-in rollback."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

UNIT = 'vivaion-conecta-product-prod-api.service'
STATE = Path('/srv/vivaion-dev/state-v2/conecta-producao-20261205/direcao-20261211')
RELEASES = Path('/srv/vivaion-conecta/product-prod/releases')
CURRENT = RELEASES.parent / 'current'
DROP = Path('/etc/systemd/system') / (UNIT + '.d/zzzzz-eduzz-trial.conf')
WORKER = 'vivaion-conecta-product-prod-subscription-sync.service'
TIMER = 'vivaion-conecta-product-prod-subscription-sync.timer'
WORKER_DROP = Path('/etc/systemd/system') / (WORKER + '.d/zzzzz-eduzz-trial.conf')
OLD_REVISION = '0045_eduzz_default_provider'
NEW_REVISION = '0046_eduzz_trial_access'
FLAG = 'CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED'
ROLLBACK_STATES = {'applying', 'published', 'rolling_back', 'rollback_failed', 'rollback_blocked'}

# Per-execution key held only in memory. It binds the full connection URL
# (password included) within one process and is never persisted.
_RUN_KEY = secrets.token_bytes(32)
_live_url_mac = None


def run(argv):
    return subprocess.check_output(argv, text=True, stderr=subprocess.DEVNULL, timeout=35).strip()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def cause(error):
    return (type(error).__name__ + ': ' + str(error))[:300]


def save(path, record):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(record, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def flag_enabled(value):
    if isinstance(value, bytes):
        value = value.decode(errors='replace')
    return (value or '').strip().lower() in {'1', 'true', 'yes'}


def url_mac(url):
    return hmac.new(_RUN_KEY, url.encode() if isinstance(url, str) else url, hashlib.sha256).hexdigest()


def redacted_url_sha256(url):
    """sha256 of the URL rendered without its password; stable across processes."""
    from sqlalchemy.engine import make_url
    if isinstance(url, bytes):
        url = url.decode()
    return hashlib.sha256(make_url(url).render_as_string(hide_password=True).encode()).hexdigest()


def environment_file_values(filenames, keys):
    values = {}
    for filename in filenames:
        try:
            lines = Path(filename).read_text().splitlines()
        except FileNotFoundError:
            continue
        for line in lines:
            for key in keys:
                if line.startswith(key + '='):
                    values[key] = shlex.split(line)[0].split('=', 1)[1]
    return values


def environment_files(unit):
    return re.findall(r'(/[^ ;]+) \(ignore_errors=', run(['systemctl', 'show', '-p', 'EnvironmentFiles', '--value', unit]))


def worker_trial_flag():
    """The worker's effective flag: its live process if running, else the unit's
    Environment= assignments overridden by its EnvironmentFile= entries."""
    pid = run(['systemctl', 'show', '-p', 'MainPID', '--value', WORKER])
    if pid.isdecimal() and int(pid) > 1:
        try:
            raw = Path(f'/proc/{pid}/environ').read_bytes()
            environment = dict(item.split(b'=', 1) for item in raw.split(b'\0') if b'=' in item)
            return flag_enabled(environment.get(FLAG.encode(), b''))
        except OSError:
            pass  # The oneshot run ended meanwhile; fall back to the unit definition.
    assignments = {}
    for token in shlex.split(run(['systemctl', 'show', '-p', 'Environment', '--value', WORKER])):
        if '=' in token:
            key, value = token.split('=', 1)
            assignments[key] = value
    assignments.update(environment_file_values(environment_files(WORKER), [FLAG]))
    return flag_enabled(assignments.get(FLAG, ''))


def worker_flag_matches(enable_trial):
    expected = 'Environment=' + FLAG + '=' + ('1' if enable_trial else '0')
    assert expected in WORKER_DROP.read_text().splitlines(), 'Worker drop-in does not carry the requested trial flag'
    assert str(WORKER_DROP) in run(['systemctl', 'show', '-p', 'DropInPaths', '--value', WORKER]).split(), \
        'Worker drop-in is not loaded'
    assert worker_trial_flag() == enable_trial, 'Effective worker trial flag differs from requested value'


def healthy(cwd, enable_trial=None):
    for attempt in range(30):
        try:
            pid = run(['systemctl', 'show', '-p', 'MainPID', '--value', UNIT])
            assert pid.isdecimal() and int(pid) > 1
            assert Path(f'/proc/{pid}/cwd').resolve() == Path(cwd)
            assert run(['systemctl', 'is-active', UNIT]) == 'active'
            if enable_trial is not None:
                environment = dict(item.split(b'=', 1) for item in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in item)
                enabled = flag_enabled(environment.get(FLAG.encode(), b''))
                assert enabled == enable_trial, 'Effective trial flag differs from requested value'
                worker_flag_matches(enable_trial)
            result = json.loads(run(['curl', '-q', '--noproxy', '*', '--fail', '--silent', '--max-time', '2',
                                     'http://127.0.0.1:8090/api/v1/readyz']))
            assert result['status'] == 'ready' and result['schema_current'] is True
            return
        except Exception:
            if attempt == 29:
                raise RuntimeError('API readiness failed') from None
            time.sleep(1)


def database_environment(record):
    # Connection material remains in memory and never enters the journal.
    url = environment_file_values(record['environment_files'], ['CONECTA_DATABASE_URL']).get('CONECTA_DATABASE_URL', '')
    assert url, 'Database environment drift'
    if 'database_url_redacted_sha256' in record:
        assert hmac.compare_digest(redacted_url_sha256(url), record['database_url_redacted_sha256']), 'Database environment drift'
    else:
        # Journal written by the previous operator version: compare only, never re-store.
        assert hmac.compare_digest(hashlib.sha256(url.encode()).hexdigest(), record['database_url_sha256']), 'Database environment drift'
    if _live_url_mac is not None:
        # Same process as apply: the password must match the live API too.
        assert hmac.compare_digest(url_mac(url), _live_url_mac), 'Database environment drift'
    return {'PATH': '/usr/bin:/bin', 'PGOPTIONS': '-c lock_timeout=5000 -c statement_timeout=30000', 'CONECTA_DATABASE_URL': url}


DATABASE_GUARD = """from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
import os
url = make_url(os.environ['CONECTA_DATABASE_URL'])
assert url.database == 'vivaion_conecta_prod'
assert url.host in (None, 'localhost', '127.0.0.1', '/var/run/postgresql')
assert url.port in (None, 5432)
"""


def _query(record, sql, render):
    query = (DATABASE_GUARD + 'import json\nwith create_engine(url).connect() as connection:\n'
             '    result = connection.execute(text(' + repr(sql) + '))\n    print(' + render + ')\n')
    result = subprocess.run([record['python'], '-c', query], cwd=record['target'],
                            env=database_environment(record), capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise RuntimeError('Cannot query production schema')
    return result.stdout.strip()


def query_scalar(record, sql):
    return _query(record, sql, 'result.scalar_one()')


def query_rows(record, sql):
    return json.loads(_query(record, sql, 'json.dumps([[str(value) for value in row] for row in result])'))


def schema_revision(record):
    revision = query_scalar(record, 'SELECT version_num FROM alembic_version')
    if revision not in {OLD_REVISION, NEW_REVISION}:
        raise RuntimeError('Unexpected schema revision')
    return revision


TRIAL_CONTRACTS_SQL = (
    "SELECT s.status, s.provider_subscription_id FROM commercial_subscriptions s "
    "WHERE s.status = 'trialing' OR (s.status = 'expired' AND s.trial_started_at IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM commercial_payments p WHERE p.subscription_id = s.id)) "
    "ORDER BY 1, 2")


def trial_contracts(record):
    """Contract IDs only, of live trials and of trials that expired without payment:
    after a downgrade the predecessor can convert neither on payment."""
    contracts = {'trialing': [], 'expired_unpaid': []}
    for status, contract in query_rows(record, TRIAL_CONTRACTS_SQL):
        contracts['trialing' if status == 'trialing' else 'expired_unpaid'].append(contract)
    return contracts


def contracts_path(journal):
    # Must not match the journal glob C2-TRIAL-DEPLOY-*.json.
    return journal.with_name(journal.name.replace('C2-TRIAL-DEPLOY-', 'C2-TRIAL-CONTRACTS-', 1))


def migrate(record, revision):
    current = schema_revision(record)
    if current == revision:
        return
    action = 'upgrade' if revision == NEW_REVISION else 'downgrade'
    result = subprocess.run([record['python'], '-m', 'alembic', action, revision],
                            cwd=record['target'], env=database_environment(record),
                            capture_output=True, timeout=60)
    if result.returncode:
        raise RuntimeError('Trial schema migration failed; output suppressed')


def quiesce_worker(record):
    run(['systemctl', 'stop', TIMER])
    try:
        for attempt in range(60):
            state = run(['systemctl', 'show', '-p', 'ActiveState', '--value', WORKER])
            if state in {'inactive', 'failed'}:
                return
            time.sleep(1)
        raise RuntimeError('Subscription worker still busy; no provider operation interrupted')
    except BaseException:
        if record['timer_active']:
            run(['systemctl', 'start', TIMER])
        raise


def remove_owned_dropins(record):
    for name, expected in record['owned_dropins'].items():
        path = Path(name)
        if path.exists():
            assert digest(path) == expected, 'Foreign drop-in'
            path.unlink()


def recover_predecessor(record):
    """Best effort after a failed rollback: start the predecessor only when the
    schema is verifiably back at 0045. Never raises."""
    try:
        revision = schema_revision(record)
        if revision != OLD_REVISION:
            return 'predecessor_not_started_schema_' + revision
        remove_owned_dropins(record)
        run(['systemctl', 'daemon-reload'])
        run(['systemctl', 'start', UNIT])
        healthy(record['predecessor_cwd'])
        if record['timer_active']:
            run(['systemctl', 'start', TIMER])
        return 'predecessor_started'
    except Exception as error:
        return 'predecessor_start_failed: ' + cause(error)


RUNBOOK = ('Manual runbook: keep the timer stopped; check alembic_version; if 0046, run '
           '"alembic downgrade ' + OLD_REVISION + '" from the journal target with the journal python '
           'and the API environment file; remove only the owned drop-ins listed in the journal; '
           'systemctl daemon-reload; start the API; confirm /api/v1/readyz; then restart the timer.')


def keep_running(record):
    """Blocked manual rollback: nothing was stopped. Make sure the published API and
    the timer stay up; start nothing unless every owned drop-in is in place. Never raises."""
    try:
        for name, expected in record['owned_dropins'].items():
            assert Path(name).exists() and digest(Path(name)) == expected, 'Owned drop-in missing'
        run(['systemctl', 'start', UNIT])  # no-op while it runs
        healthy(record['target'], record.get('trial_enabled'))
        if record['timer_active']:
            run(['systemctl', 'start', TIMER])
        return 'api_and_timer_running'
    except Exception as error:
        return 'running_not_confirmed: ' + cause(error)


def rollback(path, record, force_with_live_trials=False, from_apply=False):
    """from_apply: the apply failed before publishing, with the API already stopped;
    trials cannot block then (at most those created during the health window)."""
    completed = blocked = False
    try:
        assert record['unit'] == UNIT and record['status'] in ROLLBACK_STATES
        assert str(CURRENT.resolve(strict=True)) == record['predecessor_pointer'], 'Release pointer drift'
        for name, expected in record['configuration'].items():
            assert digest(Path(name)) == expected, 'Predecessor configuration drift'
        for name, expected in record['owned_dropins'].items():
            if Path(name).exists():
                assert digest(Path(name)) == expected, 'Foreign drop-in'
        # Downgrading turns trialing into expired and the predecessor cannot convert
        # trial contracts on payment, so they need an explicit decision. Once the
        # schema is back at 0045 that conversion already happened.
        live = 0
        if schema_revision(record) == NEW_REVISION:
            contracts = trial_contracts(record)
            live = len(contracts['trialing']) + len(contracts['expired_unpaid'])
            record['rollback_trial_guard'] = {name: len(ids) for name, ids in contracts.items()}
            if live:
                # IDs stay out of the journal; a 0600 sibling file holds them for reconciliation.
                save(contracts_path(path), contracts)
                record['rollback_trial_guard']['contracts_file'] = str(contracts_path(path))
        if live and not (from_apply or force_with_live_trials):
            blocked = True
            record['status'] = 'rollback_blocked'
            record['rollback_blocked'] = {'live_trials': live, 'at': datetime.now(timezone.utc).isoformat()}
            record['running'] = keep_running(record)
            save(path, record)
            print('ROLLBACK_BLOCKED live_trials=' + str(live) + ' running=' + record['running']
                  + ' (rerun with --force-with-live-trials)', file=sys.stderr)
            raise RuntimeError('Rollback blocked by ' + str(live) + ' trial subscription(s)')
        record['status'] = 'rolling_back'
        record['rollback_live_trials'] = live
        save(path, record)
        quiesce_worker(record)
        run(['systemctl', 'stop', UNIT])
        # Downgrade is safe even when upgrade failed transactionally at revision 0045.
        migrate(record, OLD_REVISION)
        remove_owned_dropins(record)
        run(['systemctl', 'daemon-reload'])
        run(['systemctl', 'start', UNIT])
        healthy(record['predecessor_cwd'])
        if record['timer_active']:
            run(['systemctl', 'start', TIMER])
        record['status'] = 'rolled_back'
        save(path, record)
        completed = True
    except BaseException as error:
        if not blocked:
            record['rollback_error'] = cause(error)
        raise
    finally:
        if not completed and not blocked:
            record['status'] = 'rollback_failed'
            record.setdefault('rollback_error', 'interrupted')
            record['recovery'] = recover_predecessor(record)
            save(path, record)
            print('ROLLBACK_FAILED journal=' + str(path) + ' recovery=' + record['recovery'], file=sys.stderr)
            print(RUNBOOK, file=sys.stderr)


def clear_orphan_target(target):
    """Remove a release directory left by an earlier run that failed before 'applying'."""
    if not target.exists():
        return
    statuses = set()
    for journal in STATE.glob('C2-TRIAL-DEPLOY-*.json'):
        try:
            data = json.loads(journal.read_text())
        except (OSError, ValueError):
            continue
        if data.get('target') == str(target):
            statuses.add(data.get('status'))
    if statuses and statuses <= {'preparing', 'aborted'} and CURRENT.resolve() != target.resolve():
        shutil.rmtree(target)


def apply(bundle, sha, enable_trial=False):
    global _live_url_mac
    assert re.fullmatch('[0-9a-f]{64}', sha) and digest(bundle) == sha
    assert not DROP.exists() and not WORKER_DROP.exists()
    pid = run(['systemctl', 'show', '-p', 'MainPID', '--value', UNIT])
    cwd = Path(f'/proc/{pid}/cwd').resolve(strict=True)
    healthy(cwd)
    argv = [part.decode() for part in Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0') if part]
    assert argv[1:4] == ['-m', 'uvicorn', 'app.product_entrypoint:app']
    assert argv[0].startswith('/srv/vivaion-conecta/product-prod/') and argv[0].endswith('/venv/bin/python')
    for argument in argv:
        assert re.fullmatch('[A-Za-z0-9_./:@,=+ -]+', argument)
    dropins = run(['systemctl', 'show', '-p', 'DropInPaths', '--value', UNIT]).split()
    fragment = run(['systemctl', 'show', '-p', 'FragmentPath', '--value', UNIT])
    worker_fragment = run(['systemctl', 'show', '-p', 'FragmentPath', '--value', WORKER])
    worker_dropins = run(['systemctl', 'show', '-p', 'DropInPaths', '--value', WORKER]).split()
    target = RELEASES / ('eduzz-trial-' + sha[:16])
    clear_orphan_target(target)
    assert not target.exists()
    record = {'unit': UNIT, 'status': 'preparing', 'bundle_sha256': sha, 'predecessor_cwd': str(cwd), 'predecessor_pointer': str(CURRENT.resolve(strict=True)),
              'configuration': {name: digest(Path(name)) for name in [fragment, *dropins, worker_fragment, *worker_dropins]}, 'target': str(target)}
    journal = STATE / datetime.now(timezone.utc).strftime('C2-TRIAL-DEPLOY-%Y%m%dT%H%M%S%fZ.json')
    assert not journal.exists()
    record['environment_files'] = environment_files(UNIT)
    assert record['environment_files'], 'No protected API environment files'
    live_environment = dict(item.split(b'=', 1) for item in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in item)
    live_url = live_environment[b'CONECTA_DATABASE_URL']
    # Journal: password-free fingerprint only. Memory: keyed MAC of the full URL.
    record['database_url_redacted_sha256'] = redacted_url_sha256(live_url)
    _live_url_mac = url_mac(live_url)
    record['configuration'].update({name: digest(Path(name)) for name in record['environment_files']})
    record['configuration'].update({str(path): digest(path) for path in (cwd / 'app').rglob('*.py')})
    record['python'] = argv[0]
    # Verify fallback connection material before stopping the API.
    database_environment(record)
    record['timer_active'] = subprocess.run(['systemctl', 'is-active', '--quiet', TIMER]).returncode == 0
    save(journal, record)
    flag = '1' if enable_trial else '0'
    try:
        target.mkdir(mode=0o755)
        with tarfile.open(bundle) as archive:
            assert all(Path(item.name).parts[0] in {'app', 'public', 'tools', 'alembic', 'alembic.ini'} and not item.issym() and not item.islnk() for item in archive.getmembers())
            archive.extractall(target, filter='data')
        for item in [target, *target.rglob('*')]:
            item.chmod(0o755 if item.is_dir() else 0o644)
        assert (target / 'app/product_entrypoint.py').is_file()
        common = '[Service]\nWorkingDirectory=' + str(target) + '\nEnvironment=' + FLAG + '=' + flag + '\nExecStart=\nExecStart='
        api_config = common + ' '.join('"' + item + '"' for item in argv) + '\n'
        worker_config = common + '"' + argv[0] + '" -m tools.process_subscription_sync\n'
        configurations = {DROP: api_config, WORKER_DROP: worker_config}
        assert schema_revision(record) == OLD_REVISION, 'Expected production predecessor schema 0045'
        record.update(status='applying', trial_enabled=enable_trial, owned_dropins={str(name): hashlib.sha256(content.encode()).hexdigest() for name, content in configurations.items()})
        save(journal, record)
    except BaseException as error:
        # Nothing was stopped or migrated yet: drop the orphan release so a retry can proceed.
        if record['status'] == 'preparing':
            shutil.rmtree(target, ignore_errors=True)
            record['status'] = 'aborted'
            record['abort_error'] = cause(error)
            save(journal, record)
        raise
    try:
        quiesce_worker(record)
        run(['systemctl', 'stop', UNIT])
        migrate(record, NEW_REVISION)
        for name, content in configurations.items():
            name.parent.mkdir(exist_ok=True)
            with name.open('x') as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        run(['systemctl', 'daemon-reload'])
        run(['systemctl', 'start', UNIT])
        healthy(target, enable_trial)
        if record['timer_active']:
            run(['systemctl', 'start', TIMER])
        record['status'] = 'published'
        save(journal, record)
    except BaseException as error:
        try:
            rollback(journal, record, from_apply=True)
        except BaseException as rollback_error:
            # Keep the original failure as the propagated error; the journal has the rollback cause.
            error.add_note('Rollback did not complete (' + cause(rollback_error) + '); journal=' + str(journal))
        raise
    print('PUBLISHED journal=' + str(journal))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--apply', type=Path)
    mode.add_argument('--rollback', type=Path)
    parser.add_argument('--sha256')
    parser.add_argument('--enable-trial', action='store_true')
    parser.add_argument('--force-with-live-trials', action='store_true',
                        help='Allow a rollback that expires live trial subscriptions')
    args = parser.parse_args()
    if args.apply and args.force_with_live_trials:
        parser.error('--force-with-live-trials applies only to --rollback')
    assert os.geteuid() == 0
    with open('/run/lock/vivaion-conecta-product-prod-promotion.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.apply:
            apply(args.apply, args.sha256 or '', args.enable_trial)
        else:
            assert args.rollback.parent == STATE and args.rollback.name.startswith('C2-TRIAL-DEPLOY-')
            rollback(args.rollback, json.loads(args.rollback.read_text()), args.force_with_live_trials)


if __name__ == '__main__':
    main()
