"""Build a verified Conecta release payload with its offline wheelhouse."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

try:
    from .bootstrap_offline import OfflineBootstrapError, verify
except ImportError:  # Script execution from the tools directory.
    from bootstrap_offline import OfflineBootstrapError, verify

ROOT = Path(__file__).resolve().parents[1]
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


def record_file(path: Path, output: Path) -> dict[str, object]:
    return {"path": path.relative_to(output).as_posix(), "sha256": sha256(path), "size": path.stat().st_size}


def copy_tree(name: str, output: Path, wheelhouse: Path) -> list[dict[str, object]]:
    source, target = ROOT / name, output / name
    if not source.is_dir():
        raise SystemExit(f"missing required release directory: {name}")
    ignored = ["__pycache__", "*.pyc"]
    if name == "vendor":
        ignored.append("wheels")
    shutil.copytree(source, target, symlinks=False, ignore=shutil.ignore_patterns(*ignored))
    if name == "vendor":
        shutil.copytree(wheelhouse, target / "wheels", symlinks=False)
    if name == "public":
        for path in target.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)
        target.chmod(0o755)
    return [record_file(path, output) for path in sorted(target.rglob("*")) if path.is_file()]


def copy_file(name: str, output: Path) -> dict[str, object]:
    source, target = ROOT / name, output / name
    if not source.is_file():
        raise SystemExit(f"missing required release file: {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return record_file(target, output)


def build(output: Path, wheelhouse: Path) -> Path:
    output = output.resolve()
    wheelhouse = wheelhouse.resolve()
    if output.exists():
        raise SystemExit(f"release output already exists: {output}")
    if sha256(LOCK) != EXPECTED_LOCK_SHA256:
        raise SystemExit("requirements.lock digest does not match the pinned release input")
    try:
        verify(wheelhouse)
    except OfflineBootstrapError as exc:
        raise SystemExit(f"release wheelhouse rejected: {exc}") from exc
    output.mkdir(mode=0o755, parents=True)
    records = [record for name in INCLUDED_DIRECTORIES for record in copy_tree(name, output, wheelhouse)]
    records.extend(copy_file(name, output) for name in INCLUDED_FILES)
    manifest = {"schema_version": 2,
        "source_commit": os.environ.get("VIVAION_COMMIT_SHA"),
        "runtime": {"implementation": "CPython", "major": 3, "minor": 12, "machine": "x86_64", "platform": "Linux"},
        "offline_install": {"command": "python tools/bootstrap_offline.py --wheelhouse vendor/wheels --target .wheel-env -- -m uvicorn app.main:app"},
        "files": records}
    (output / "release-manifest.json").write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new directory for the release payload")
    parser.add_argument("--wheelhouse", type=Path, required=True, help="verified complete offline wheelhouse")
    arguments = parser.parse_args()
    build(arguments.output, arguments.wheelhouse)


if __name__ == "__main__":
    main()
