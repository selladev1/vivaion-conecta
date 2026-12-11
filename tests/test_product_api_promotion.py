import importlib.util
import io
import json
from pathlib import Path
import tarfile
import pytest


def load_operator():
    spec = importlib.util.spec_from_file_location('api_promotion', Path(__file__).parents[1] / 'ops/promote_product_api_upstream.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('fail_health', [False, True])
def test_api_promotion_and_compensation_use_only_api_unit(tmp_path, monkeypatch, fail_health):
    op = load_operator()
    op.STATE = tmp_path / 'state'
    op.STATE.mkdir()
    op.RELEASES = tmp_path / 'releases'
    op.RELEASES.mkdir()
    op.DROP = tmp_path / 'unit.d/upstream.conf'
    op.DROP.parent.mkdir()
    fragment = tmp_path / 'unit.service'
    fragment.write_text('[Service]\n')
    previous = tmp_path / 'previous'
    previous.mkdir()
    bundle = tmp_path / 'candidate.tar'
    with tarfile.open(bundle, 'w') as archive:
        data = b'# synthetic application\n'
        member = tarfile.TarInfo('app/product_entrypoint.py')
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    original_resolve = Path.resolve
    original_read = Path.read_bytes
    monkeypatch.setattr(Path, 'resolve', lambda self, *a, **kw: previous if str(self) == '/proc/9999/cwd' else original_resolve(self, *a, **kw))
    monkeypatch.setattr(Path, 'read_bytes', lambda self: b'/srv/vivaion-conecta/product-prod/previous/venv/bin/python\0-m\0uvicorn\0app.product_entrypoint:app\0' if str(self) == '/proc/9999/cmdline' else original_read(self))
    calls = []
    def run(argv):
        calls.append(argv)
        if argv[:3] == ['systemctl', 'show', '-p']:
            return {'MainPID': '9999', 'DropInPaths': '', 'FragmentPath': str(fragment)}[argv[3]]
        return ''
    monkeypatch.setattr(op, 'run', run)
    def health(target):
        if Path(target) != previous and fail_health:
            raise RuntimeError('synthetic health failure')
    monkeypatch.setattr(op, 'healthy', health)
    if fail_health:
        with pytest.raises(RuntimeError, match='synthetic health failure'):
            op.apply(bundle, op.digest(bundle))
    else:
        op.apply(bundle, op.digest(bundle))
    journal = next(op.STATE.glob('C2-API-UPSTREAM-*.json'))
    record = json.loads(journal.read_text())
    if not fail_health:
        assert record['status'] == 'published'
        assert (Path(record['target']) / 'app/product_entrypoint.py').stat().st_mode & 0o777 == 0o644
        op.rollback(journal, record)
    assert json.loads(journal.read_text())['status'] == 'rolled_back'
    assert not op.DROP.exists()
    assert all(command[-1] == op.UNIT for command in calls if command[:2] in [['systemctl', 'restart'], ['systemctl', 'stop']])


def test_api_health_retries_initial_process_cwd_race(tmp_path, monkeypatch):
    op = load_operator()
    attempts = []
    original_resolve = Path.resolve
    def resolve(path, *args, **kwargs):
        if str(path) == '/proc/9999/cwd':
            attempts.append(True)
            return Path('/') if len(attempts) == 1 else tmp_path
        return original_resolve(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'resolve', resolve)
    monkeypatch.setattr(op.time, 'sleep', lambda _: None)
    monkeypatch.setattr(op, 'run', lambda args: '9999' if 'MainPID' in args else 'active' if args[:2] == ['systemctl', 'is-active'] else '{"status":"ready","schema_current":true}')
    op.healthy(tmp_path)
    assert len(attempts) == 2
