import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
from types import SimpleNamespace
import pytest


@pytest.mark.parametrize('fail_health', [False, True])
@pytest.mark.parametrize('enable_trial', [False, True])
def test_trial_operator_migration_health_and_rollback(tmp_path,monkeypatch,fail_health,enable_trial):
    spec=importlib.util.spec_from_file_location('trial_deploy',Path(__file__).parents[1]/'ops/promote_eduzz_trial.py')
    op=importlib.util.module_from_spec(spec);spec.loader.exec_module(op)
    op.STATE=tmp_path/'state';op.STATE.mkdir()
    op.RELEASES=tmp_path/'releases';op.RELEASES.mkdir()
    op.DROP=tmp_path/'api.d/trial.conf';op.DROP.parent.mkdir()
    op.WORKER_DROP=tmp_path/'worker.d/trial.conf';op.WORKER_DROP.parent.mkdir()
    fragment=tmp_path/'api.service';fragment.write_text('[Service]\n')
    worker_fragment=tmp_path/'worker.service';worker_fragment.write_text('[Service]\n')
    previous=tmp_path/'previous';previous.mkdir()
    op.CURRENT=tmp_path/'current';op.CURRENT.symlink_to(previous,target_is_directory=True)
    database_url='postgresql+psycopg://synthetic@127.0.0.1/vivaion_conecta_prod'
    env_file=tmp_path/'api.env';env_file.write_text('CONECTA_DATABASE_URL='+database_url+'\n')
    bundle=tmp_path/'trial.tar'
    with tarfile.open(bundle,'w') as archive:
        member=tarfile.TarInfo('app/product_entrypoint.py');data=b'# synthetic app\n';member.size=len(data);archive.addfile(member,io.BytesIO(data))
    original_resolve=Path.resolve;original_read=Path.read_bytes
    monkeypatch.setattr(Path,'resolve',lambda self,*a,**kw:previous if str(self)=='/proc/9999/cwd' else original_resolve(self,*a,**kw))
    def read(path):
        if str(path)=='/proc/9999/cmdline':return b'/srv/vivaion-conecta/product-prod/previous/venv/bin/python\0-m\0uvicorn\0app.product_entrypoint:app\0'
        if str(path)=='/proc/9999/environ':return ('CONECTA_DATABASE_URL='+database_url+'\0').encode()
        return original_read(path)
    monkeypatch.setattr(Path,'read_bytes',read)
    calls=[];schema={'revision':op.OLD_REVISION}
    def run(args):
        calls.append(args)
        if args[:3]==['systemctl','show','-p']:
            return {'ActiveState':'inactive','MainPID':'9999','DropInPaths':'','FragmentPath':str(worker_fragment if args[-1]==op.WORKER else fragment),'EnvironmentFiles':str(env_file)+' (ignore_errors=no)'}[args[3]]
        return ''
    monkeypatch.setattr(op,'run',run)
    monkeypatch.setattr(op.subprocess,'run',lambda *a,**kw:SimpleNamespace(returncode=0))
    monkeypatch.setattr(op,'schema_revision',lambda record:schema['revision'])
    def migrate(record,revision):schema['revision']=revision;calls.append(['migrate',revision])
    monkeypatch.setattr(op,'migrate',migrate)
    def healthy(target, enable=None):
        if Path(target)!=previous and fail_health:raise RuntimeError('synthetic failed health')
    monkeypatch.setattr(op,'healthy',healthy)
    if fail_health:
        with pytest.raises(RuntimeError,match='synthetic failed health'):op.apply(bundle,op.digest(bundle),enable_trial)
    else:
        op.apply(bundle,op.digest(bundle),enable_trial)
    journal=next(op.STATE.glob('C2-TRIAL-DEPLOY-*.json'));record=json.loads(journal.read_text())
    if not fail_health:
        assert schema['revision']==op.NEW_REVISION and record['status']=='published'
        for drop in [op.DROP,op.WORKER_DROP]:assert 'CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED='+('1' if enable_trial else '0') in drop.read_text()
        op.rollback(journal,record)
    assert schema['revision']==op.OLD_REVISION
    assert json.loads(journal.read_text())['status']=='rolled_back'
    assert not op.DROP.exists() and not op.WORKER_DROP.exists()
    assert [row[1] for row in calls if row[0]=='migrate']==[op.NEW_REVISION,op.OLD_REVISION]
    assert all(row[-1] in {op.UNIT,op.WORKER,op.TIMER} for row in calls if row[:2] in [['systemctl','stop'],['systemctl','start']])


def test_trial_health_requires_requested_effective_flag(tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location('trial_health',Path(__file__).parents[1]/'ops/promote_eduzz_trial.py')
    op=importlib.util.module_from_spec(spec);spec.loader.exec_module(op)
    monkeypatch.setattr(Path,'resolve',lambda *args,**kwargs:tmp_path)
    monkeypatch.setattr(Path,'read_bytes',lambda _:b'CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=0\0')
    monkeypatch.setattr(op.time,'sleep',lambda _:None)
    monkeypatch.setattr(op,'run',lambda args:'9999' if 'MainPID' in args else 'active' if args[:2]==['systemctl','is-active'] else '{"status":"ready","schema_current":true}')
    with pytest.raises(RuntimeError,match='API readiness failed'):
        op.healthy(tmp_path,True)
    monkeypatch.setattr(Path,'read_bytes',lambda _:b'CONECTA_EDUZZ_TRIAL_ACCESS_ENABLED=1\0')
    op.healthy(tmp_path,True)
