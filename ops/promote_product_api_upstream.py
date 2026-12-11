"""Promote an explicitly checksummed API-only archive, with owned-drop-in rollback."""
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
DROP = Path('/etc/systemd/system') / (UNIT + '.d/zzzz-upstream-api.conf')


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


def healthy(cwd):
    for attempt in range(30):
        try:
            pid = run(['systemctl', 'show', '-p', 'MainPID', '--value', UNIT])
            assert pid.isdecimal() and int(pid) > 1
            assert Path(f'/proc/{pid}/cwd').resolve() == Path(cwd)
            assert run(['systemctl', 'is-active', UNIT]) == 'active'
            result = json.loads(run(['curl', '-q', '--noproxy', '*', '--fail', '--silent', '--max-time', '2',
                                     'http://127.0.0.1:8090/api/v1/readyz']))
            assert result['status'] == 'ready' and result['schema_current'] is True
            return
        except Exception:
            if attempt == 29:
                raise RuntimeError('API readiness failed') from None
            time.sleep(1)


def rollback(path, record):
    assert record['unit'] == UNIT and record['status'] in {'applying', 'published'}
    for name, expected in record['configuration'].items():
        assert digest(Path(name)) == expected, 'Predecessor configuration drift'
    if DROP.exists():
        assert digest(DROP) == record['dropin_sha256'], 'Foreign drop-in'
        run(['systemctl', 'stop', UNIT])
        DROP.unlink()
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'restart', UNIT])
    healthy(record['predecessor_cwd'])
    record['status'] = 'rolled_back'
    save(path, record)


def apply(bundle, sha):
    assert re.fullmatch('[0-9a-f]{64}', sha) and digest(bundle) == sha
    assert not DROP.exists()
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
    target = RELEASES / ('api-upstream-' + sha[:16])
    assert not target.exists()
    record = {'unit': UNIT, 'status': 'preparing', 'bundle_sha256': sha, 'predecessor_cwd': str(cwd),
              'configuration': {name: digest(Path(name)) for name in [fragment, *dropins]}, 'target': str(target)}
    journal = STATE / datetime.now(timezone.utc).strftime('C2-API-UPSTREAM-%Y%m%dT%H%M%S%fZ.json')
    assert not journal.exists()
    save(journal, record)
    target.mkdir(mode=0o755)
    with tarfile.open(bundle) as archive:
        assert all(Path(item.name).parts[0] in {'app', 'public'} and not item.issym() and not item.islnk() for item in archive.getmembers())
        archive.extractall(target, filter='data')
    for item in [target, *target.rglob('*')]:
        item.chmod(0o755 if item.is_dir() else 0o644)
    assert (target / 'app/product_entrypoint.py').is_file()
    config = '[Service]\nWorkingDirectory=' + str(target) + '\nExecStart=\nExecStart=' + ' '.join('"' + item + '"' for item in argv) + '\n'
    record.update(status='applying', dropin_sha256=hashlib.sha256(config.encode()).hexdigest())
    save(journal, record)
    try:
        with DROP.open('x') as stream:
            stream.write(config)
            stream.flush()
            os.fsync(stream.fileno())
        run(['systemctl', 'daemon-reload'])
        run(['systemctl', 'restart', UNIT])
        healthy(target)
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
    args = parser.parse_args()
    assert os.geteuid() == 0
    with open('/run/lock/vivaion-conecta-product-prod-promotion.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.apply:
            apply(args.apply, args.sha256 or '')
        else:
            assert args.rollback.parent == STATE and args.rollback.name.startswith('C2-API-UPSTREAM-')
            rollback(args.rollback, json.loads(args.rollback.read_text()))


if __name__ == '__main__':
    main()
