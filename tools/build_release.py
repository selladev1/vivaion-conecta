"""Build a verified Conecta release payload with its offline wheelhouse."""
from __future__ import annotations
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
from bootstrap_offline import OfflineBootstrapError, verify

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "release-output"
LOCK = ROOT / "requirements.lock"
EXPECTED_LOCK_SHA256 = "0a8cb9eadd144a2e47abb0c3c22f5af4a6e39e2d54920f24e52ee216bd541314"
INCLUDED_DIRECTORIES = ("app", "public", "vendor")
INCLUDED_FILES = ("requirements.lock", "tools/bootstrap_offline.py", "tools/verify_release.py")

def sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()

def record_file(path: Path) -> dict[str, object]:
    return {"path": path.relative_to(OUTPUT).as_posix(), "sha256": sha256(path), "size": path.stat().st_size}

def copy_tree(name: str) -> list[dict[str, object]]:
    source, target = ROOT / name, OUTPUT / name
    if not source.is_dir():
        raise SystemExit(f"missing required release directory: {name}")
    shutil.copytree(
        source,
        target,
        symlinks=False,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    if name == "public":
        for path in target.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)
        target.chmod(0o755)
    return [
        record_file(path)
        for path in sorted(target.rglob("*"))
        if path.is_file() and path.suffix != ".pyc" and "__pycache__" not in path.parts
    ]

def copy_file(name: str) -> dict[str, object]:
    source, target = ROOT / name, OUTPUT / name
    if not source.is_file():
        raise SystemExit(f"missing required release file: {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return record_file(target)

def normalized_package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()

def pinned_requirements(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split(" --hash=", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9.+!-]+)", line)
        if not match:
            raise ValueError("requirement_not_exactly_pinned")
        name, version = match.groups()
        key = normalized_package_name(name)
        if key in entries and entries[key] != version:
            raise ValueError("duplicate_requirement_version_conflict")
        entries[key] = version
    return entries

def requirements_match_lock(lock: Path, offline: Path) -> bool:
    try:
        locked = pinned_requirements(lock)
        available = pinned_requirements(offline)
    except (OSError, ValueError):
        return False
    return bool(locked) and all(available.get(name) == version for name, version in locked.items())

def main() -> None:
    if sha256(LOCK) != EXPECTED_LOCK_SHA256:
        raise SystemExit("requirements.lock digest does not match the pinned release input")
    try:
        verify(ROOT / "vendor" / "wheels")
    except OfflineBootstrapError as exc:
        raise SystemExit(f"release wheelhouse rejected: {exc}") from exc
    if not requirements_match_lock(LOCK, ROOT / "vendor" / "wheels" / "requirements-offline.txt"):
        raise SystemExit("offline wheelhouse requirements do not cover requirements.lock")
    if OUTPUT.exists():
        shutil.rmtree(OUTPUT)
    OUTPUT.mkdir(mode=0o755)
    records = [record for name in INCLUDED_DIRECTORIES for record in copy_tree(name)]
    records.extend(copy_file(name) for name in INCLUDED_FILES)
    manifest = {"schema_version": 2,
        "source_commit": os.environ.get("VIVAION_COMMIT_SHA"),
        "runtime": {"implementation": "CPython", "major": 3, "minor": 12, "machine": "x86_64", "platform": "Linux"},
        "offline_install": {"command": "python tools/bootstrap_offline.py --wheelhouse vendor/wheels --target .wheel-env -- -m uvicorn app.main:app"},
        "files": records}
    (OUTPUT / "release-manifest.json").write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()
