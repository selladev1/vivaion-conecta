"""Verified, offline Python wheelhouse bootstrap for Vivaion Conecta."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WHEELHOUSE = ROOT / "vendor" / "wheels"
WHEEL_RE = re.compile(r"^(?P<name>.+?)-(?P<version>[^-]+)-(?P<python>[^-]+)-(?P<abi>[^-]+)-(?P<platform>.+)\.whl$")
HEX_RE = re.compile(r"^[0-9a-f]{64}$")

class OfflineBootstrapError(RuntimeError):
    pass

def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()

def load_manifest(wheelhouse: Path) -> dict:
    try:
        data = json.loads((wheelhouse / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OfflineBootstrapError("wheelhouse_manifest_invalid") from exc
    if not isinstance(data, dict) or set(data) != {"schema_version", "python", "wheels"} or data["schema_version"] != 1 or not isinstance(data["wheels"], list):
        raise OfflineBootstrapError("wheelhouse_manifest_schema")
    return data

def compatible(filename: str) -> bool:
    if not WHEEL_RE.fullmatch(filename):
        return False
    parts = filename[:-4].rsplit("-", 3)
    if len(parts) != 4:
        return False
    python_tags, abi_tags, platform_tags = parts[1:]
    python_tags = set(python_tags.split("."))
    abi_tags = set(abi_tags.split("."))
    platform_tags = set(platform_tags.split("."))
    current = f"cp{sys.version_info.major}{sys.version_info.minor}"
    machine = platform.machine().lower().replace("-", "_")
    universal = "py3" in python_tags and "none" in abi_tags and "any" in platform_tags
    current_abi = current in python_tags and (current in abi_tags or "none" in abi_tags)
    platform_ok = "any" in platform_tags or any(
        ("manylinux" in tag and machine in tag) or tag == machine
        for tag in platform_tags
    )
    abi3_minors = []
    for tag in python_tags:
        prefix = f"cp{sys.version_info.major}"
        if tag.startswith(prefix) and tag[len(prefix):].isdigit() and "abi3" in abi_tags:
            abi3_minors.append(int(tag[len(prefix):]))
    abi3_compatible = bool(abi3_minors) and min(abi3_minors) <= sys.version_info.minor
    return universal or (platform_ok and (current_abi or abi3_compatible))

def verify(wheelhouse: Path) -> list[dict]:
    manifest = load_manifest(wheelhouse)
    runtime = {"implementation": "CPython", "major": sys.version_info.major, "minor": sys.version_info.minor, "machine": platform.machine()}
    if manifest["python"] != runtime:
        raise OfflineBootstrapError("wheelhouse_runtime_incompatible")
    records = manifest["wheels"]
    if not records:
        raise OfflineBootstrapError("wheelhouse_empty")
    expected: set[str] = set()
    for item in records:
        if not isinstance(item, dict) or set(item) != {"filename", "name", "version", "size", "sha256"}:
            raise OfflineBootstrapError("wheelhouse_record_schema")
        filename = item["filename"]
        if not isinstance(filename, str) or "/" in filename or "\\" in filename or filename in expected:
            raise OfflineBootstrapError("wheelhouse_filename_invalid")
        if not isinstance(item["size"], int) or item["size"] <= 0 or not isinstance(item["sha256"], str) or not HEX_RE.fullmatch(item["sha256"]):
            raise OfflineBootstrapError("wheelhouse_record_invalid")
        wheel = wheelhouse / filename
        if not wheel.is_file() or wheel.is_symlink():
            raise OfflineBootstrapError("wheelhouse_missing_wheel")
        if wheel.stat().st_size != item["size"] or digest(wheel) != item["sha256"]:
            raise OfflineBootstrapError("wheelhouse_hash_mismatch")
        if not compatible(filename):
            raise OfflineBootstrapError("wheelhouse_wheel_incompatible")
        expected.add(filename)
    actual = {item.name for item in wheelhouse.iterdir() if item.is_file() and item.name not in {"manifest.json", "requirements-offline.txt"}}
    if actual != expected:
        raise OfflineBootstrapError("wheelhouse_unexpected_file")
    return records

def requirements_are_hashed(requirements: Path) -> bool:
    try:
        entries = [line.strip() for line in requirements.read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")]
    except OSError:
        return False
    return bool(entries) and all("==" in line and "--hash=sha256:" in line for line in entries)

def create_environment(target: Path) -> Path:
    if target.is_absolute() or ".." in target.parts:
        raise OfflineBootstrapError("target_must_be_relative")
    target = (ROOT / target).resolve()
    if ROOT not in target.parents:
        raise OfflineBootstrapError("target_outside_project")
    venv.EnvBuilder(with_pip=True, clear=True).create(target)
    python = target / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if subprocess.run([str(python), "-m", "pip", "--version"], check=False, capture_output=True).returncode:
        raise OfflineBootstrapError("pip_unavailable")
    return python

def install(wheelhouse: Path, target: Path) -> Path:
    verify(wheelhouse)
    requirements = wheelhouse / "requirements-offline.txt"
    if not requirements_are_hashed(requirements):
        raise OfflineBootstrapError("wheelhouse_requirements_invalid")
    python = create_environment(target)
    result = subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", "--require-hashes", "--find-links", str(wheelhouse), "-r", str(requirements)], check=False)
    if result.returncode:
        raise OfflineBootstrapError("offline_install_failed")
    return python

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheelhouse", type=Path, default=DEFAULT_WHEELHOUSE)
    parser.add_argument("--target", default=".wheel-env")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    arguments = parser.parse_args()
    try:
        if arguments.verify_only:
            verify(arguments.wheelhouse)
            return 0
        python = install(arguments.wheelhouse, Path(arguments.target))
        command = arguments.command[1:] if arguments.command[:1] == ["--"] else arguments.command
        return subprocess.run([str(python), *command], check=False).returncode if command else 0
    except OfflineBootstrapError as exc:
        print(f"OFFLINE_BOOTSTRAP_FAILED={exc}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
