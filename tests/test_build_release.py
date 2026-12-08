from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tools import build_release, verify_release


def _mini_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "project"
    for directory in (*build_release.INCLUDED_DIRECTORIES, "vendor/wheels", "tools", "web"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / "app" / "main.py").write_text("app = None\n", encoding="utf-8")
    (root / "app" / "__pycache__").mkdir()
    (root / "app" / "__pycache__" / "main.cpython-312.pyc").write_bytes(b"runtime cache")
    (root / "public" / "index.html").write_text("ok\n", encoding="utf-8")
    (root / "alembic" / "versions").mkdir(parents=True)
    (root / "alembic" / "versions" / "0001_initial.py").write_text("revision = '0001'\n", encoding="utf-8")
    (root / "ops" / "deploy-product-hml.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    for name in ("bootstrap_offline.py", "verify_release.py", "stamp_frontend_build.py", "process_email_outbox.py"):
        (root / "tools" / name).write_text("source\n", encoding="utf-8")
    web_build = root / "web" / "build"
    (web_build / "server").mkdir(parents=True)
    (web_build / "index.js").write_text("entry\n", encoding="utf-8")
    (web_build / "adapter-node.js").write_text("adapter\n", encoding="utf-8")
    (web_build / "server" / "server.js").write_text("server\n", encoding="utf-8")
    (web_build / "deployment-stamp.json").write_text(json.dumps({
        "source_commit": "a" * 40,
        "entry_sha256": hashlib.sha256((web_build / "index.js").read_bytes()).hexdigest(),
    }), encoding="utf-8")
    (root / "vendor" / "wheels" / "partial.whl").write_bytes(b"partial")
    for name in build_release.INCLUDED_FILES:
        (root / name).write_text("source\n", encoding="utf-8")
    lock = root / "requirements.lock"
    lock.write_text("demo==1.0\n", encoding="utf-8")
    monkeypatch.setattr(build_release, "ROOT", root)
    monkeypatch.setattr(build_release, "LOCK", lock)
    monkeypatch.setattr(build_release, "EXPECTED_LOCK_SHA256", hashlib.sha256(lock.read_bytes()).hexdigest())
    monkeypatch.setattr(build_release, "source_revision", lambda: "a" * 40)
    return root


def test_builder_lock_pin_matches_current_product_lock():
    assert build_release.sha256(build_release.LOCK) == build_release.EXPECTED_LOCK_SHA256


def test_builder_rejects_lock_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _mini_project(tmp_path, monkeypatch)
    build_release.LOCK.write_text("demo==2.0\n", encoding="utf-8")
    output = tmp_path / "release"
    with pytest.raises(SystemExit, match="requirements.lock digest"):
        build_release.build(output, tmp_path / "unused-wheelhouse")
    assert not output.exists()


def test_builder_verifies_and_copies_explicit_wheelhouse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _mini_project(tmp_path, monkeypatch)
    wheelhouse = tmp_path / "complete-wheelhouse"
    wheelhouse.mkdir()
    (wheelhouse / "manifest.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(build_release, "verify", lambda candidate: candidate == wheelhouse)

    output = build_release.build(tmp_path / "release", wheelhouse)

    assert (output / "vendor/wheels/manifest.json").read_text(encoding="utf-8") == "{}"
    assert not (output / "vendor/wheels/partial.whl").exists()
    assert not (output / "app/__pycache__").exists()
    manifest = json.loads((output / "release-manifest.json").read_text(encoding="utf-8"))
    paths = {record["path"] for record in manifest["files"]}
    assert "vendor/wheels/manifest.json" in paths
    assert "alembic/versions" not in paths
    assert "web/build/index.js" in paths
    assert "ops/deploy-product-hml.sh" in paths
    assert "tools/process_email_outbox.py" in paths
    assert manifest["source_commit"] == "a" * 40
    assert manifest["schema_version"] == 3


def test_builder_does_not_overwrite_existing_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _mini_project(tmp_path, monkeypatch)
    output = tmp_path / "existing"
    output.mkdir()
    sentinel = output / "keep.txt"
    sentinel.write_text("keep", encoding="utf-8")
    with pytest.raises(SystemExit, match="already exists"):
        build_release.build(output, tmp_path / "unused-wheelhouse")
    assert sentinel.read_text(encoding="utf-8") == "keep"


def test_build_manifest_passes_release_verifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _mini_project(tmp_path, monkeypatch)
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    (wheelhouse / "manifest.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(build_release, "verify", lambda _path: None)
    monkeypatch.setattr(verify_release, "verify", lambda _path: None)
    output = build_release.build(tmp_path / "release", wheelhouse)
    monkeypatch.setattr("sys.argv", ["verify_release", str(output)])
    assert verify_release.main() == 0
