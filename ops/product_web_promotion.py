"""Publish the pinned Product Web bundle with fail-closed rollback."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time

STATE = Path('/srv/vivaion-dev/state-v2/conecta-producao-20261205/direcao-20261211')
BUNDLE = Path('/nvme/vivaion-conecta-r198-candidate-20261209/qa-jornada-20261210/c2-identity-functional-build.fQdanD/C2-IDENTITY-FUNCTIONAL-WEB-20261211.tar.gz')
SHA = '254d7985884970c8b63fba7f47135510d44fe8d279dd89f0eab35da0d35e4c05'
TARGET = Path('/srv/vivaion-conecta/product-prod/releases/web-identity-delta-254d7985')
STAGING = TARGET.with_name(TARGET.name + '.preparing')
PREVIOUS = Path('/srv/vivaion-conecta/product-prod/releases/conecta-r198-ef33748/web')
CURRENT_WEB = Path('/srv/vivaion-conecta/product-prod/current/web')
UNIT = 'vivaion-conecta-product-prod-web.service'
DROP = Path('/etc/systemd/system') / (UNIT + '.d/99-c2-identity-web-delta.conf')
JOURNAL = STATE / 'C2-PROD-WEB-DELTA-TRANSACTION-20261211.json'
LOCK = Path('/run/lock/vivaion-conecta-product-prod-promotion.lock')
CONFIG = ('[Service]\nWorkingDirectory=' + str(TARGET) + '\nExecStart=\nExecStart=/usr/bin/node ' + str(TARGET) + '/build/index.js\n').encode()


def run(argv):
    return subprocess.run(argv, check=True, capture_output=True, text=True, timeout=35).stdout.strip()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tree(path):
    records = []
    for item in sorted(path.rglob('*')):
        if item.is_symlink():
            records.append([str(item.relative_to(path)), 'link', os.readlink(item)])
        elif item.is_file():
            records.append([str(item.relative_to(path)), 'file', digest(item)])
    return hashlib.sha256(json.dumps(records).encode()).hexdigest()


def persist(record):
    tmp = JOURNAL.with_suffix('.tmp')
    with tmp.open('w') as stream:
        os.chmod(tmp, 0o600)
        json.dump(record, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, JOURNAL)
    directory_fd = os.open(JOURNAL.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def get(path):
    url = 'https://conecta.vivaion.com.br' + path
    return run(['/usr/bin/curl', '-q', '--noproxy', '*', '--resolve', 'conecta.vivaion.com.br:443:127.0.0.1', '--fail', '--silent', '--max-time', '5', url])


def effective_dropins():
    raw = run(['systemctl', 'show', '-p', 'DropInPaths', '--value', UNIT])
    return raw.split()


def active_cwd():
    pid = run(['systemctl', 'show', '-p', 'MainPID', '--value', UNIT])
    if not pid.isdecimal() or int(pid) <= 1:
        raise RuntimeError('Product Web has no active main process')
    return Path('/proc/' + pid + '/cwd').resolve(strict=True)


def assert_predecessor_pointer():
    if CURRENT_WEB.resolve(strict=True) != PREVIOUS.resolve(strict=True):
        raise RuntimeError('Product Web current pointer no longer resolves to the pinned predecessor')


def assert_active():
    if run(['systemctl', 'is-active', UNIT]) != 'active':
        raise RuntimeError('Product Web unit is not active')


def healthy(target):
    for attempt in range(15):
        try:
            assert_active()
            if active_cwd() != target.resolve(strict=True):
                raise RuntimeError('Product Web process cwd differs from expected release')
            for path in ['/conta', '/conta/painel']:
                html = get(path)
                if '<html' not in html:
                    raise RuntimeError(path + ' did not return HTML')
                assets = re.findall(r'(?:href|src)="(?:\.\./|\./|/)(_app/[^"?]+)', html)
                if not assets:
                    raise RuntimeError(path + ' returned no local assets')
                for asset in assets[:3]:
                    get('/' + asset)
            status = json.loads(get('/api/v1/auth/vivaion/status'))
            if status.get('enabled') is not True or status.get('signup_available') is not False:
                raise RuntimeError('Product Identity status differs from the reviewed gate')
            return
        except Exception:
            if attempt == 14:
                raise
            time.sleep(1)


def validate_record(record):
    expected = {
        'bundle_sha256': SHA,
        'predecessor': str(PREVIOUS),
        'target': str(TARGET),
        'staging': str(STAGING),
    }
    for field, value in expected.items():
        if record.get(field) != value:
            raise RuntimeError('transaction journal ' + field + ' differs from the pinned operator')
    if tree(PREVIOUS / 'build') != record.get('predecessor_build_sha256'):
        raise RuntimeError('pinned Product Web predecessor build changed')


def path_present(path):
    return os.path.lexists(os.fspath(path))


def directory_identity(path):
    st = path.lstat()
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError('transaction staging path is not a real directory')
    return {'device': st.st_dev, 'inode': st.st_ino, 'uid': st.st_uid}


def assert_directory_identity(path, record):
    identity = record.get('staging_identity')
    if identity is None:
        if any(path.iterdir()):
            raise RuntimeError('non-empty staging directory has no recorded owner identity')
        return
    st = path.lstat()
    actual = {'device': st.st_dev, 'inode': st.st_ino, 'uid': st.st_uid}
    if actual != identity:
        raise RuntimeError('staging directory identity differs from the transaction journal')


def assert_no_mounts(root):
    for directory, children, _files in os.walk(root, followlinks=False):
        if os.path.ismount(directory):
            raise RuntimeError('transaction staging contains a mount point')
        for child in children:
            candidate = Path(directory) / child
            if not candidate.is_symlink() and os.path.ismount(candidate):
                raise RuntimeError('transaction staging contains a mount point')


def assert_preparing_runtime():
    assert_predecessor_pointer()
    assert_active()
    if effective_dropins():
        raise RuntimeError('Product Web has effective drop-ins during preparation recovery')
    if active_cwd() != PREVIOUS.resolve(strict=True):
        raise RuntimeError('Product Web process is not still on the predecessor during preparation recovery')
    if path_present(DROP):
        raise RuntimeError('Product Web drop-in exists during preparation recovery')


def rollback_preparing(record):
    validate_record(record)
    if record.get('status') not in ('preparing', 'prepared'):
        raise RuntimeError('transaction is not in a recoverable preparation phase')
    assert_preparing_runtime()

    # Validate every path before deleting any of them, so a mismatch never leaves
    # a half-compensated preparation behind.
    cleanup = []
    for path in (STAGING, TARGET):
        if not path_present(path):
            continue
        assert_directory_identity(path, record)
        assert_no_mounts(path)
        if path == TARGET:
            if record.get('staging_complete') is not True:
                raise RuntimeError('candidate target has no complete staged-tree receipt')
            build = TARGET / 'build'
            if build.is_symlink() or not build.is_dir():
                raise RuntimeError('candidate target build is not a real directory')
            if tree(build) != record.get('target_build_sha256'):
                raise RuntimeError('candidate target differs from its staged-tree receipt')
        cleanup.append(path)

    for path in cleanup:
        shutil.rmtree(path)
    record['status'] = 'aborted_preparing'
    persist(record)


def rollback(record):
    validate_record(record)
    assert_predecessor_pointer()
    assert_active()

    expected_dropins = [str(DROP)]
    if effective_dropins() != expected_dropins:
        raise RuntimeError('effective Product Web drop-ins differ from the operator-owned candidate')
    if active_cwd() != TARGET.resolve(strict=True):
        raise RuntimeError('active Product Web process is not running from the operator target')
    if not DROP.is_file() or DROP.read_bytes() != CONFIG:
        raise RuntimeError('Product Web drop-in differs from the operator-owned configuration')

    # Every candidate-state guard runs before removing the drop-in.
    DROP.unlink()
    run(['systemctl', 'daemon-reload'])

    # Recheck both paths before restarting the unit.
    assert_predecessor_pointer()
    assert_active()
    if effective_dropins():
        raise RuntimeError('unexpected Product Web drop-in appeared before rollback restart')
    if active_cwd() != TARGET.resolve(strict=True):
        raise RuntimeError('Product Web process left the operator target before rollback restart')

    run(['systemctl', 'restart', UNIT])
    healthy(PREVIOUS)
    record['status'] = 'rolled_back'
    persist(record)


def make_world_readable(root):
    """Diretor: dirs 0755 / files 0644 (exec bit kept), no symlink following."""
    for directory, children, files in os.walk(root, followlinks=False):
        os.chmod(directory, 0o755)
        for name in files:
            path = Path(directory) / name
            if path.is_symlink():
                continue
            mode = path.lstat().st_mode
            os.chmod(path, 0o755 if mode & 0o111 else 0o644)


def compensate_failed_apply(record):
    """Diretor: on apply failure the candidate may never have become active.
    Remove only the operator-owned drop-in, restart and require predecessor health."""
    validate_record(record)
    assert_predecessor_pointer()
    if path_present(DROP):
        if not DROP.is_file() or DROP.read_bytes() != CONFIG:
            raise RuntimeError('Product Web drop-in differs from the operator-owned configuration')
        DROP.unlink()
    run(['systemctl', 'daemon-reload'])
    if effective_dropins():
        raise RuntimeError('unexpected Product Web drop-in during failed-apply compensation')
    run(['systemctl', 'restart', UNIT])
    healthy(PREVIOUS)
    record['status'] = 'rolled_back'
    persist(record)


def read_journal():
    record = json.loads(JOURNAL.read_text())
    validate_record(record)
    return record


def assert_retryable_journal():
    if not JOURNAL.exists():
        return
    previous = read_journal()
    if previous.get('status') != 'aborted_preparing':
        raise RuntimeError('an unfinished Product Web transaction journal already exists')
    if path_present(TARGET) or path_present(STAGING) or path_present(DROP):
        raise RuntimeError('aborted transaction left a candidate path that needs review')


def main(mode):
    if os.geteuid() != 0:
        raise RuntimeError('Product Web operator requires root')
    with LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if mode == '--rollback':
            record = read_journal()
            if record.get('status') in ('preparing', 'prepared'):
                rollback_preparing(record)
                print('PREPARATION_CLEANED')
                return
            if record.get('status') in ('applying', 'published'):
                rollback(record)
                print('ROLLED_BACK')
                return
            raise RuntimeError('transaction journal is not rollback-eligible')

        if mode != '--apply':
            raise RuntimeError('expected --apply or --rollback')

        assert_retryable_journal()
        if path_present(TARGET) or path_present(STAGING) or path_present(DROP):
            raise RuntimeError('candidate release, staging directory, or drop-in already exists')
        assert_predecessor_pointer()
        assert_active()
        if effective_dropins():
            raise RuntimeError('Product Web currently has effective drop-ins')
        if active_cwd() != PREVIOUS.resolve(strict=True):
            raise RuntimeError('Product Web process is not running from the pinned predecessor')
        healthy(PREVIOUS)
        if digest(BUNDLE) != SHA:
            raise RuntimeError('Product Web bundle SHA-256 differs from the reviewed pin')

        record = {
            'bundle_sha256': SHA,
            'predecessor': str(PREVIOUS),
            'predecessor_build_sha256': tree(PREVIOUS / 'build'),
            'target': str(TARGET),
            'staging': str(STAGING),
            'status': 'preparing',
            'staging_identity': None,
            'staging_complete': False,
        }
        persist(record)
        try:
            STAGING.mkdir(mode=0o700)
            record['staging_identity'] = directory_identity(STAGING)
            persist(record)
            with tarfile.open(BUNDLE) as archive:
                archive.extractall(STAGING, filter='data')
            if not (STAGING / 'build').is_dir():
                raise RuntimeError('Product Web bundle has no build directory')
            record['target_build_sha256'] = tree(STAGING / 'build')
            record['staging_complete'] = True
            persist(record)
            os.replace(STAGING, TARGET)
            make_world_readable(TARGET)
            record['status'] = 'prepared'
            persist(record)
        except BaseException:
            rollback_preparing(record)
            raise

        record['status'] = 'applying'
        persist(record)
        try:
            DROP.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            with DROP.open('xb') as stream:
                stream.write(CONFIG)
                stream.flush()
                os.fsync(stream.fileno())
            run(['systemctl', 'daemon-reload'])
            run(['systemctl', 'restart', UNIT])
            assert_predecessor_pointer()
            if effective_dropins() != [str(DROP)]:
                raise RuntimeError('effective Product Web drop-ins differ after candidate restart')
            # Diretor v4: cwd do novo MainPID é verificado dentro de healthy() com retentativas
            # (logo após o fork o processo ainda está em '/').
            healthy(TARGET)
            record['status'] = 'published'
            persist(record)
        except BaseException:
            compensate_failed_apply(record)
            raise
        print('PUBLISHED', JOURNAL)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: operator.py --apply|--rollback')
    main(sys.argv[1])
