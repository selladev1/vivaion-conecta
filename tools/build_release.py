"""Build a verified Conecta release payload with its offline wheelhouse."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
import shutil
import subprocess

try:
    from .bootstrap_offline import OfflineBootstrapError, verify
except ImportError:  # Script execution from the tools directory.
    from bootstrap_offline import OfflineBootstrapError, verify

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements.lock"
EXPECTED_LOCK_SHA256 = "0a8cb9eadd144a2e47abb0c3c22f5af4a6e39e2d54920f24e52ee216bd541314"
INCLUDED_DIRECTORIES = ("app", "alembic", "ops", "public", "tools", "web/build")
INCLUDED_FILES = ("alembic.ini", "requirements.lock", "web/package.json", "web/package-lock.json")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


def sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def record_file(path: Path, output: Path) -> dict[str, object]:
    return {"path": path.relative_to(output).as_posix(), "sha256": sha256(path), "size": path.stat().st_size}


def copy_tree(name: str, output: Path) -> list[dict[str, object]]:
    source, target = ROOT / name, output / name
    if not source.is_dir():
        raise SystemExit(f"missing required release directory: {name}")
    ignored = ["__pycache__", "*.pyc"]
    shutil.copytree(source, target, symlinks=False, ignore=shutil.ignore_patterns(*ignored))
    if name == "public":
        for path in target.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)
        target.chmod(0o755)
    return [record_file(path, output) for path in sorted(target.rglob("*")) if path.is_file()]


def source_revision() -> str:
    commit = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    if not COMMIT_RE.fullmatch(commit):
        raise SystemExit("source HEAD is not a full Git commit SHA")
    if subprocess.check_output(
        ["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=all"], text=True
    ).strip():
        raise SystemExit("source worktree must be clean before release build")
    return commit


def validate_frontend(commit: str) -> None:
    build = ROOT / "web" / "build"
    required = (build / "index.js", build / "adapter-node.js", build / "server" / "server.js")
    if any(not path.is_file() or path.stat().st_size == 0 for path in required):
        raise SystemExit("missing completed SvelteKit adapter-node build; run npm run build first")
    try:
        stamp = json.loads((build / "deployment-stamp.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit("frontend build has no valid deployment stamp") from exc
    if stamp.get("source_commit") != commit or stamp.get("entry_sha256") != sha256(build / "index.js"):
        raise SystemExit("frontend build stamp does not match source commit and entrypoint")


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
    commit = source_revision()
    if output.exists():
        raise SystemExit(f"release output already exists: {output}")
    if sha256(LOCK) != EXPECTED_LOCK_SHA256:
        raise SystemExit("requirements.lock digest does not match the pinned release input")
    try:
        verify(wheelhouse)
    except OfflineBootstrapError as exc:
        raise SystemExit(f"release wheelhouse rejected: {exc}") from exc
    validate_frontend(commit)
    output.mkdir(mode=0o755, parents=True)
    records = [record for name in INCLUDED_DIRECTORIES for record in copy_tree(name, output)]
    wheel_target = output / "vendor" / "wheels"
    wheel_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(wheelhouse, wheel_target, symlinks=False)
    records.extend(record_file(path, output) for path in sorted(wheel_target.rglob("*")) if path.is_file())
    records.extend(copy_file(name, output) for name in INCLUDED_FILES)
    manifest = {"schema_version": 3,
        "product": "vivaion-conecta",
        "source_commit": commit,
        "runtime": {"implementation": "CPython", "major": 3, "minor": 12, "machine": "x86_64", "platform": "Linux"},
        "web_runtime": {"implementation": "Node.js", "minimum": "22.17.0", "entrypoint": "web/build/index.js"},
        "offline_install": {
            "command": "python3 -m venv <runtime-venv> && <runtime-venv>/bin/pip install --no-index --no-deps --require-hashes --find-links <release>/vendor/wheels -r <release>/vendor/wheels/requirements-offline.txt",
            "requirements": "vendor/wheels/requirements-offline.txt",
            "wheelhouse": "vendor/wheels",
        },
        "files_sha256": "sha256",
        "files": records}
    (output / "release-manifest.json").write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    for path in sorted(output.rglob("*"), reverse=True):
        if path.is_dir():
            path.chmod(0o555)
        elif path.is_file():
            path.chmod(path.stat().st_mode & 0o555)
    output.chmod(0o555)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new directory for the release payload")
    parser.add_argument("--wheelhouse", type=Path, required=True, help="verified complete offline wheelhouse")
    arguments = parser.parse_args()
    build(arguments.output, arguments.wheelhouse)


if __name__ == "__main__":
    main()
