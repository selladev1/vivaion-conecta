import hashlib
import json
import sys
from pathlib import Path

from tools import verify_release


def _manifest(directory: Path, schema: int) -> None:
    payload = directory / "app" / "health.txt"
    payload.parent.mkdir(parents=True)
    payload.write_text("ready\n")
    record = {"path": "app/health.txt", "sha256": hashlib.sha256(payload.read_bytes()).hexdigest()}
    if schema == 2:
        record["size"] = payload.stat().st_size
    (directory / "release-manifest.json").write_text(json.dumps({"schema_version": schema, "files": [record]}))
    (directory / "vendor" / "wheels").mkdir(parents=True)


def test_verifies_current_schema_one_product_release(tmp_path, monkeypatch):
    _manifest(tmp_path, 1)
    monkeypatch.setattr(verify_release, "verify", lambda _path: None)
    monkeypatch.setattr(sys, "argv", ["verify_release", str(tmp_path)])
    assert verify_release.main() == 0


def test_verifies_schema_two_offline_release(tmp_path, monkeypatch):
    _manifest(tmp_path, 2)
    monkeypatch.setattr(verify_release, "verify", lambda _path: None)
    monkeypatch.setattr(sys, "argv", ["verify_release", str(tmp_path)])
    assert verify_release.main() == 0


def test_rejects_modified_release_member(tmp_path, monkeypatch):
    _manifest(tmp_path, 1)
    (tmp_path / "app" / "health.txt").write_text("tampered\n")
    monkeypatch.setattr(verify_release, "verify", lambda _path: None)
    monkeypatch.setattr(sys, "argv", ["verify_release", str(tmp_path)])
    assert verify_release.main() == 2


def test_ignores_runtime_python_bytecode(tmp_path, monkeypatch):
    _manifest(tmp_path, 1)
    cache = tmp_path / "app" / "__pycache__" / "generated.cpython-312.pyc"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"runtime cache")
    monkeypatch.setattr(verify_release, "verify", lambda _path: None)
    monkeypatch.setattr(sys, "argv", ["verify_release", str(tmp_path)])
    assert verify_release.main() == 0
