"""Synthetic fixtures for the offline wheelhouse integrity gate."""
from __future__ import annotations
import hashlib
import importlib.util
import json
import platform
import re
import sys
from pathlib import Path
import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "bootstrap_offline.py"
SPEC = importlib.util.spec_from_file_location("bootstrap_offline", MODULE_PATH)
bootstrap = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(bootstrap)

def fixture_wheelhouse(tmp_path: Path) -> Path:
    wheelhouse = tmp_path / "wheels"
    wheelhouse.mkdir(parents=True)
    filename = "fixture-1.0-py3-none-any.whl"
    payload = b"synthetic-wheel-fixture"
    (wheelhouse / filename).write_bytes(payload)
    manifest = {
        "schema_version": 1,
        "python": {"implementation": "CPython", "major": sys.version_info.major, "minor": sys.version_info.minor, "machine": platform.machine()},
        "wheels": [{"filename": filename, "name": "fixture", "version": "1.0", "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}],
    }
    (wheelhouse / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (wheelhouse / "requirements-offline.txt").write_text("fixture==1.0 --hash=sha256:" + manifest["wheels"][0]["sha256"] + "\n", encoding="utf-8")
    return wheelhouse

def test_verify_accepts_hashed_synthetic_fixture(tmp_path: Path) -> None:
    assert bootstrap.verify(fixture_wheelhouse(tmp_path))[0]["name"] == "fixture"

def test_verify_rejects_tampered_or_unexpected_fixture(tmp_path: Path) -> None:
    wheelhouse = fixture_wheelhouse(tmp_path)
    (wheelhouse / "fixture-1.0-py3-none-any.whl").write_bytes(b"tampered")
    with pytest.raises(bootstrap.OfflineBootstrapError, match="wheelhouse_hash_mismatch"):
        bootstrap.verify(wheelhouse)
    wheelhouse = fixture_wheelhouse(tmp_path / "second")
    (wheelhouse / "unexpected.whl").write_bytes(b"unexpected")
    with pytest.raises(bootstrap.OfflineBootstrapError, match="wheelhouse_unexpected_file"):
        bootstrap.verify(wheelhouse)

def test_requirements_must_be_pinned_and_hashed(tmp_path: Path) -> None:
    wheelhouse = fixture_wheelhouse(tmp_path)
    (wheelhouse / "requirements-offline.txt").write_text("# placeholder\n", encoding="utf-8")
    assert not bootstrap.requirements_are_hashed(wheelhouse / "requirements-offline.txt")

def test_release_wheelhouse_contains_every_locked_runtime_dependency() -> None:
    root = MODULE_PATH.parents[1]
    wheelhouse = root / "vendor" / "wheels"
    manifest = bootstrap.verify(wheelhouse)
    available = {item["name"].lower().replace("_", "-"): item["version"] for item in manifest}
    offline = {}
    for line in (wheelhouse / "requirements-offline.txt").read_text(encoding="utf-8").splitlines():
        match = re.match(r"([A-Za-z0-9_.-]+)==([^ ;]+)", line.strip())
        if match:
            offline[match.group(1).lower().replace("_", "-")] = match.group(2)
    locked = {}
    for line in (root / "requirements.lock").read_text(encoding="utf-8").splitlines():
        match = re.match(r"([A-Za-z0-9_.-]+)==([^ ;]+)", line.strip())
        if match:
            locked[match.group(1).lower().replace("_", "-")] = match.group(2)

    assert locked
    assert {name: available.get(name) for name in locked} == locked
    assert {name: offline.get(name) for name in locked} == locked
