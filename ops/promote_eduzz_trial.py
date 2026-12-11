"""Promote an checksummed trial API/worker archive with reversible migration, with owned-drop-in rollback."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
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


def run(argv):
    return subprocess.check_output(argv, text=True, stderr=subprocess.DEVNULL, timeout=35).strip()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, record):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(record, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def healthy(cwd, enable_trial=None):
    for attempt in range(30):
        try:
            pid = run(['systemctl', 'show', '-p', 'MainPID', '--value', UNIT])
            assert pid.isdecimal() and int(pid) > 1
            assert Path(f'/proc/{pid}/cwd').resolve() == Path(cwd)
            assert run(['systemctl', 'is-active', UNIT]) == 'active'
            if enable_trial is not None:
                environment = dict(item.split(b'=', 1) for item in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in item)
                enabled = environment.get(b'CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED', b'').strip().lower() in {b'1', b'true', b'yes'}
                assert enabled == enable_trial, 'Effective trial flag differs from requested value'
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
    import shlex
    values = {}
    for filename in record['environment_files']:
        for line in Path(filename).read_text().splitlines():
            if line.startswith('CONECTA_DATABASE_URL='):
                field = shlex.split(line)[0]
                values['CONECTA_DATABASE_URL'] = field.split('=', 1)[1]
    url = values.get('CONECTA_DATABASE_URL', '')
    assert hashlib.sha256(url.encode()).hexdigest() == record['database_url_sha256'], 'Database environment drift'
    return {'PATH': '/usr/bin:/bin', 'PGOPTIONS': '-c lock_timeout=5000 -c statement_timeout=30000', **values}


def schema_revision(record):
    query = """from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
import os
url = make_url(os.environ['CONECTA_DATABASE_URL'])
assert url.database == 'vivaion_conecta_prod'
assert url.host in (None, 'localhost', '127.0.0.1', '/var/run/postgresql')
assert url.port in (None, 5432)
with create_engine(url).connect() as connection:
    print(connection.execute(text('SELECT version_num FROM alembic_version')).scalar_one())
"""
    result = subprocess.run([record['python'], '-c', query], cwd=record['target'],
                            env=database_environment(record), capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise RuntimeError('Cannot verify predecessor schema')
    revision = result.stdout.strip()
    if revision not in {OLD_REVISION, NEW_REVISION}:
        raise RuntimeError('Unexpected schema revision')
    return revision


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


def rollback(path, record):
    assert record['unit'] == UNIT and record['status'] in {'applying', 'published'}
    assert str(CURRENT.resolve(strict=True)) == record['predecessor_pointer'], 'Release pointer drift'
    for name, expected in record['configuration'].items():
        assert digest(Path(name)) == expected, 'Predecessor configuration drift'
    for name, expected in record['owned_dropins'].items():
        if Path(name).exists():
            assert digest(Path(name)) == expected, 'Foreign drop-in'
    quiesce_worker(record)
    run(['systemctl', 'stop', UNIT])
    # Downgrade is safe even when upgrade failed transactionally at revision 0045.
    migrate(record, OLD_REVISION)
    for name in record['owned_dropins']:
        Path(name).unlink(missing_ok=True)
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'start', UNIT])
    healthy(record['predecessor_cwd'])
    if record['timer_active']:
        run(['systemctl', 'start', TIMER])
    record['status'] = 'rolled_back'
    save(path, record)


def apply(bundle, sha, enable_trial=False):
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
    assert not target.exists()
    record = {'unit': UNIT, 'status': 'preparing', 'bundle_sha256': sha, 'predecessor_cwd': str(cwd), 'predecessor_pointer': str(CURRENT.resolve(strict=True)),
              'configuration': {name: digest(Path(name)) for name in [fragment, *dropins, worker_fragment, *worker_dropins]}, 'target': str(target)}
    journal = STATE / datetime.now(timezone.utc).strftime('C2-TRIAL-DEPLOY-%Y%m%dT%H%M%S%fZ.json')
    assert not journal.exists()
    environment_files = run(['systemctl', 'show', '-p', 'EnvironmentFiles', '--value', UNIT])
    record['environment_files'] = re.findall(r'(/[^ ;]+) \(ignore_errors=', environment_files)
    assert record['environment_files'], 'No protected API environment files'
    live_environment = dict(item.split(b'=', 1) for item in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in item)
    record['database_url_sha256'] = hashlib.sha256(live_environment[b'CONECTA_DATABASE_URL']).hexdigest()
    record['configuration'].update({name: digest(Path(name)) for name in record['environment_files']})
    record['configuration'].update({str(path): digest(path) for path in (cwd / 'app').rglob('*.py')})
    record['python'] = argv[0]
    # Verify fallback connection material before stopping the API.
    database_environment(record)
    record['timer_active'] = subprocess.run(['systemctl', 'is-active', '--quiet', TIMER]).returncode == 0
    save(journal, record)
    target.mkdir(mode=0o755)
    with tarfile.open(bundle) as archive:
        assert all(Path(item.name).parts[0] in {'app', 'public', 'tools', 'alembic', 'alembic.ini'} and not item.issym() and not item.islnk() for item in archive.getmembers())
        archive.extractall(target, filter='data')
    for item in [target, *target.rglob('*')]:
        item.chmod(0o755 if item.is_dir() else 0o644)
    assert (target / 'app/product_entrypoint.py').is_file()
    flag = '1' if enable_trial else '0'
    common = '[Service]\nWorkingDirectory=' + str(target) + '\nEnvironment=CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=' + flag + '\nExecStart=\nExecStart='
    api_config = common + ' '.join('"' + item + '"' for item in argv) + '\n'
    worker_config = common + '"' + argv[0] + '" -m tools.process_subscription_sync\n'
    configurations = {DROP: api_config, WORKER_DROP: worker_config}
    assert schema_revision(record) == OLD_REVISION, 'Expected production predecessor schema 0045'
    record.update(status='applying', trial_enabled=enable_trial, owned_dropins={str(name): hashlib.sha256(content.encode()).hexdigest() for name, content in configurations.items()})
    save(journal, record)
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
    except BaseException:
        rollback(journal, record)
        raise
    print('PUBLISHED journal=' + str(journal))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--apply', type=Path)
    mode.add_argument('--rollback', type=Path)
    parser.add_argument('--sha256')
    parser.add_argument('--enable-trial', action='store_true')
    args = parser.parse_args()
    assert os.geteuid() == 0
    with open('/run/lock/vivaion-conecta-product-prod-promotion.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.apply:
            apply(args.apply, args.sha256 or '', args.enable_trial)
        else:
            assert args.rollback.parent == STATE and args.rollback.name.startswith('C2-TRIAL-DEPLOY-')
            rollback(args.rollback, json.loads(args.rollback.read_text()))


if __name__ == '__main__':
    main()
