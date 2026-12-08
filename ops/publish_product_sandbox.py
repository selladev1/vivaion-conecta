#!/usr/bin/env python3
"""Verify and publish a schema-3 release to the isolated local Product sandbox.

The service unit is the source of the sandbox release root.  This command has
no configurable service, database, host, or port so it cannot be retargeted to
public HML or production with command-line arguments.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.verify_release import _manifest_files

SERVICE = "conecta-product-api-hml-local.service"
POSTGRES_SERVICE = "areadoaluno-conecta-sandbox-db.service"
SERVICE_FILE = Path("/etc/systemd/system") / SERVICE
PG_SERVICE_FILE = Path("/etc/systemd/system") / POSTGRES_SERVICE
DB_NAME = "conecta_integration_r82"
DB_HOST = "127.0.0.1"
DB_PORT = 55432
API_HOST = "127.0.0.1"
API_PORT = 19527
PUBLIC_HML_PORTS = {19637, 19635, 8089, 8087}
EXPECTED_SCHEMA_HEAD = "0044_cpf_match_fingerprint"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
TRANSACTION_ACTIONS_ENABLED = False
DISABLED_ACTION_REASON = (
    "C09 transaction recovery is not proven: API and Web unit/drop-in bytes, "
    "the release-pinned environments/<release> venv, and the Product database "
    "schema/snapshot must all be captured and restored together"
)


class Refusal(ValueError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest(release: Path) -> dict:
    try:
        data = json.loads((release / "release-manifest.json").read_text(encoding="utf-8"))
        if data.get("schema_version") != 3 or data.get("product") != "vivaion-conecta":
            raise Refusal("release must be a Product schema-3 artifact")
        if not isinstance(data.get("source_commit"), str) or not COMMIT.fullmatch(data["source_commit"]):
            raise Refusal("release source commit is invalid")
        if data.get("files_sha256") != "sha256":
            raise Refusal("release file digest algorithm is invalid")
        expected_files = _manifest_files(data, release)
        actual_files = set()
        for member in release.rglob("*"):
            if member.is_symlink():
                raise Refusal("release artifact contains an untrusted symlink")
            relative = member.relative_to(release)
            if (member.is_file() and member.name != "release-manifest.json"
                    and member.suffix != ".pyc" and "__pycache__" not in relative.parts):
                actual_files.add(relative.as_posix())
        if actual_files != expected_files:
            raise Refusal("release file set does not match its immutable manifest")
        listed = {record["path"] for record in data["files"]}
        required = {
            "app/product_entrypoint.py", "alembic.ini", "requirements.lock",
            "web/build/index.js", "web/build/adapter-node.js",
            "web/build/server/server.js", "vendor/wheels/manifest.json",
            "vendor/wheels/requirements-offline.txt",
            "alembic/versions/0044_vivaion_cpf_match_fingerprint.py",
        }
        if not required.issubset(listed):
            raise Refusal("release is missing required Product runtime members")
        if data.get("web_runtime", {}).get("entrypoint") != "web/build/index.js":
            raise Refusal("release frontend entrypoint is unsupported")
        if data.get("offline_install", {}).get("wheelhouse") != "vendor/wheels":
            raise Refusal("release offline wheelhouse metadata is unsupported")
        if data.get("web_runtime", {}).get("minimum") != "22.17.0":
            raise Refusal("release Node.js runtime metadata is unsupported")
        if set(data.get("runtime", {}).items()) != {
            ("implementation", "CPython"), ("major", 3), ("minor", 12),
            ("machine", "x86_64"), ("platform", "Linux"),
        }:
            raise Refusal("release Python runtime metadata is unsupported")
        revisions, parents = set(), set()
        for migration in sorted((release / "alembic" / "versions").glob("*.py")):
            tree = ast.parse(migration.read_text(encoding="utf-8"), filename=str(migration))
            values = {}
            for node in tree.body:
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    if node.targets[0].id in {"revision", "down_revision"}:
                        values[node.targets[0].id] = ast.literal_eval(node.value)
            revision = values.get("revision")
            if isinstance(revision, str):
                revisions.add(revision)
                parent = values.get("down_revision")
                parents.update(parent if isinstance(parent, tuple) else (parent,) if isinstance(parent, str) else ())
        heads = revisions - parents
        if heads != {EXPECTED_SCHEMA_HEAD}:
            raise Refusal(f"release migration head mismatch: {','.join(sorted(heads)) or 'missing'}")
        from tools.bootstrap_offline import OfflineBootstrapError, verify
        try:
            verify(release / "vendor" / "wheels")
        except OfflineBootstrapError as exc:
            raise Refusal(f"release wheelhouse verification failed: {exc}") from exc
        return data
    except (OSError, json.JSONDecodeError, KeyError, TypeError, AttributeError, ValueError) as exc:
        if isinstance(exc, Refusal):
            raise
        raise Refusal(f"release verification failed: {exc}") from exc


def _parse_environment_file(service_text: str) -> Path:
    matches = re.findall(r"^EnvironmentFile=(-?)(\S+)$", service_text, re.MULTILINE)
    if len(matches) != 1 or matches[0][0]:
        raise Refusal("sandbox API must have one required EnvironmentFile")
    return Path(matches[0][1])


def _database_url(env_file: Path) -> str:
    values = _read_environment_file(env_file)
    try:
        url = values["CONECTA_DATABASE_URL"]
    except KeyError as exc:
        raise Refusal("sandbox service database configuration is unavailable") from exc
    return _validate_database_url(url)


def _read_environment_file(env_file: Path) -> dict[str, str]:
    try:
        values = {}
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"'")
    except OSError as exc:
        raise Refusal("sandbox service environment file is unavailable") from exc
    return values


def _validate_database_url(url: str) -> str:
    parsed = urlsplit(url.replace("postgresql+psycopg://", "postgresql://", 1))
    try:
        port = parsed.port
    except ValueError as exc:
        raise Refusal("sandbox database URL has an invalid port") from exc
    if parsed.scheme != "postgresql" or parsed.hostname != DB_HOST or port != DB_PORT or parsed.path.lstrip("/") != DB_NAME:
        raise Refusal("sandbox database URL does not match the pinned loopback Product database")
    return url


def inspect_target(service_file: Path = SERVICE_FILE, postgres_file: Path = PG_SERVICE_FILE,
                   env_reader=None) -> tuple[Path, str]:
    systemd_roots = {service_file.parent, postgres_file.parent}
    if service_file.parent == Path("/etc/systemd/system"):
        systemd_roots.add(Path("/run/systemd/system"))
    for unit in (SERVICE, POSTGRES_SERVICE):
        for dropin_root in systemd_roots:
            dropins = dropin_root / f"{unit}.d"
            if dropins.exists() and any(dropins.glob("*.conf")):
                raise Refusal(f"systemd drop-ins are not allowed for pinned sandbox unit {unit}")
    try:
        service = service_file.read_text(encoding="utf-8")
        postgres = postgres_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise Refusal(f"sandbox service definition is unavailable: {exc}") from exc
    if "Environment=APP_ENV=staging" not in service:
        raise Refusal("Product API unit is not the pinned local sandbox service")
    exec_lines = re.findall(r"^ExecStart=(.*)$", service, re.MULTILINE)
    if len(exec_lines) != 1 or "uvicorn app.product_entrypoint:app" not in exec_lines[0]:
        raise Refusal("Product API unit does not start the expected Product ASGI application")
    api_hosts = re.findall(r"(?:^|\s)--host\s+([^\s]+)", exec_lines[0])
    api_ports = re.findall(r"(?:^|\s)--port\s+([^\s]+)", exec_lines[0])
    if api_hosts != [API_HOST] or api_ports != [str(API_PORT)]:
        raise Refusal("Product API unit is not pinned to the local sandbox loopback port")
    if "conecta-hml.vivaion.com.br" in service or any(f"--port {p}" in service for p in PUBLIC_HML_PORTS):
        raise Refusal("Product API unit points at public or integrated HML")
    working = re.findall(r"^WorkingDirectory=(\S+)$", service, re.MULTILINE)
    execs = re.findall(r"^ExecStart=(\S+)", service, re.MULTILINE)
    if len(working) != 1 or len(execs) != 1:
        raise Refusal("sandbox API unit has ambiguous runtime paths")
    current = Path(os.path.abspath(working[0]))
    executable = Path(os.path.abspath(execs[0]))
    if current.name != "current" or not current.is_absolute() or not executable.is_relative_to(current):
        raise Refusal("sandbox API working directory and executable do not share the current release path")
    pg_exec = re.findall(r"^ExecStart=(.+)$", postgres, re.MULTILINE)
    if len(pg_exec) != 1:
        raise Refusal("PostgreSQL sandbox unit has ambiguous startup command")
    pg_command = pg_exec[0]
    hosts = re.findall(r"(?:^|\s)(?:-h|--host)\s*(?:=\s*)?([^\s]+)", pg_command)
    ports = re.findall(r"(?:^|\s)(?:-p|--port)\s*(?:=\s*)?([^\s]+)", pg_command)
    if hosts != [DB_HOST] or ports != [str(DB_PORT)]:
        raise Refusal("PostgreSQL unit is not pinned to the local loopback sandbox port")
    env_path = _parse_environment_file(service)
    environment = _read_environment_file(env_path) if env_reader is None else {}
    unit_flag = re.findall(r"^Environment=VIVAION_CANONICAL_HML_EVENTS_ENABLED=(\S+)$", service, re.MULTILINE)
    if environment.get("VIVAION_CANONICAL_HML_EVENTS_ENABLED", "false").casefold() == "true" or any(
        value.casefold() == "true" for value in unit_flag
    ):
        raise Refusal("canonical Student event feature flag must remain disabled during Product publishing")
    url = _validate_database_url(_database_url(env_path) if env_reader is None else env_reader(env_path))
    return current.parent, url


def _run(args: list[str], *, check: bool = True, **kwargs):
    return subprocess.run(args, check=check, **kwargs)


def _immutable(path: Path) -> None:
    for member in sorted(path.rglob("*"), reverse=True):
        if member.is_symlink():
            continue
        member.chmod(0o555 if member.is_dir() else member.stat().st_mode & 0o555)
    path.chmod(0o555)


def _remove_tree(path: Path) -> None:
    if not path.exists():
        return
    for member in sorted(path.rglob("*"), reverse=True):
        if member.is_dir() and not member.is_symlink():
            member.chmod(0o755)
        elif not member.is_symlink():
            member.chmod(0o600)
    path.chmod(0o755)
    shutil.rmtree(path)


def _atomic_current(root: Path, target: Path, suffix: str) -> None:
    link = root / f"current.{suffix}"
    link.unlink(missing_ok=True)
    link.symlink_to(target)
    os.replace(link, root / "current")


def _wait_for_health(runner) -> None:
    for _ in range(30):
        result = runner(["curl", "--silent", "--show-error", "--max-time", "3", "--output", "/dev/null",
                         "--write-out", "%{http_code}", f"http://{API_HOST}:{API_PORT}/api/v1/healthz"],
                        capture_output=True, text=True, check=False)
        ready = runner(["curl", "--silent", "--show-error", "--max-time", "3", "--output", "/dev/null",
                        "--write-out", "%{http_code}", f"http://{API_HOST}:{API_PORT}/api/v1/readyz"],
                       capture_output=True, text=True, check=False)
        if result.returncode == 0 and ready.returncode == 0 and result.stdout == ready.stdout == "200":
            return
        time.sleep(1)
    raise RuntimeError("sandbox API health/readiness check failed")


def preflight(release: Path, *, service_file: Path = SERVICE_FILE,
              postgres_file: Path = PG_SERVICE_FILE, env_reader=None) -> tuple[dict, Path, str]:
    manifest = _manifest(release.resolve())
    root, database_url = inspect_target(service_file, postgres_file, env_reader)
    if "product-hml" in root.parts:
        raise Refusal("public HML release root is forbidden")
    if not root.is_absolute() or root.resolve(strict=False) != root:
        raise Refusal("sandbox release root is not canonical")
    current = root / "current"
    if not current.is_symlink():
        raise Refusal("sandbox current release path must be a symlink")
    active = current.resolve(strict=True)
    if active.parent != root / "releases" or not COMMIT.fullmatch(active.name) or not active.is_dir():
        raise Refusal("sandbox current release does not resolve inside the pinned release root")
    return manifest, root, database_url


def _pg_environment(database_url: str) -> dict[str, str]:
    parsed = urlsplit(database_url.replace("postgresql+psycopg://", "postgresql://", 1))
    env = os.environ.copy()
    if parsed.username:
        env["PGUSER"] = unquote(parsed.username)
    if parsed.password:
        env["PGPASSWORD"] = unquote(parsed.password)
    return env


def apply(release: Path, *, runner=_run, target_files=(SERVICE_FILE, PG_SERVICE_FILE), env_reader=None) -> None:
    if not TRANSACTION_ACTIONS_ENABLED:
        raise Refusal(f"Product HML apply is disabled: {DISABLED_ACTION_REASON}")
    manifest, root, database_url = preflight(release, service_file=target_files[0],
                                              postgres_file=target_files[1], env_reader=env_reader)
    commit = manifest["source_commit"]
    releases, rollback = root / "releases", root / "rollback"
    runtimes = root / "runtimes"
    current = root / "current"
    if not current.is_symlink():
        raise Refusal("sandbox current release must be an existing symlink")
    previous = current.resolve(strict=True)
    if previous.parent != releases or not COMMIT.fullmatch(previous.name) or not previous.is_dir():
        raise Refusal("sandbox current symlink does not point to a pinned release in this root")
    target = releases / commit
    backup = rollback / commit
    runtime = runtimes / commit
    if target.exists() or backup.exists() or runtime.exists():
        raise Refusal("release or rollback snapshot already exists")
    releases.mkdir(parents=True, exist_ok=True)
    rollback.mkdir(parents=True, exist_ok=True)
    runtimes.mkdir(parents=True, exist_ok=True)
    dump = backup / "database.dump"
    pg_env = _pg_environment(database_url)
    state = {"schema_version": 1, "source_commit": commit, "previous_release": str(previous),
             "database": DB_NAME, "database_host": DB_HOST, "database_port": DB_PORT}
    mutated = False
    try:
        shutil.copytree(release.resolve(), target, symlinks=False)
        runtime.mkdir(mode=0o700)
        runner(["python3", "-m", "venv", str(runtime / "venv")])
        runner([str(runtime / "venv/bin/python"), "-m", "pip", "install", "--no-index", "--no-deps",
                "--require-hashes", "--find-links", str(target / "vendor/wheels"), "-r",
                str(target / "vendor/wheels/requirements-offline.txt")])
        (target / "venv").symlink_to(runtime / "venv", target_is_directory=True)
        _immutable(target)
        backup.mkdir(mode=0o700)
        runner(["pg_dump", "--format=custom", "--host", DB_HOST, "--port", str(DB_PORT),
                "--username", pg_env.get("PGUSER", "postgres"), "--dbname", DB_NAME,
                "--file", str(dump)], env=pg_env)
        runner(["pg_restore", "--list", str(dump)], stdout=subprocess.DEVNULL)
        state["dump_sha256"] = sha256(dump)
        (backup / "rollback-manifest.json").write_text(json.dumps(state, sort_keys=True) + "\n")
        (backup / "rollback-manifest.json").chmod(0o400)
        dump.chmod(0o400)
        backup.chmod(0o500)
        mutated = True
        runner(["systemctl", "stop", SERVICE])
        env = os.environ.copy()
        env["CONECTA_DATABASE_URL"] = database_url
        runner([str(runtime / "venv/bin/alembic"), "-c", str(target / "alembic.ini"), "upgrade", "head"],
               env=env, cwd=target)
        _atomic_current(root, target, "next")
        runner(["systemctl", "start", SERVICE])
        _wait_for_health(runner)
        return
    except Exception:
        if mutated:
            _restore(root, previous, backup, database_url, runner, expected_commit=commit)
        else:
            shutil.rmtree(backup, ignore_errors=True)
        _remove_tree(target)
        shutil.rmtree(runtime, ignore_errors=True)
        raise


def _restore(root: Path, previous: Path, backup: Path, database_url: str, runner, *, expected_commit: str) -> None:
    manifest_path, dump = backup / "rollback-manifest.json", backup / "database.dump"
    meta = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (meta.get("source_commit") != expected_commit or meta.get("database") != DB_NAME or meta.get("database_host") != DB_HOST
            or meta.get("database_port") != DB_PORT or meta.get("dump_sha256") != sha256(dump)
            or not previous.is_absolute() or previous.parent != (root / "releases")
            or not COMMIT.fullmatch(previous.name) or not previous.is_dir()):
        raise Refusal("rollback snapshot validation failed")
    runner(["systemctl", "stop", SERVICE])
    pg_env = _pg_environment(database_url)
    runner(["pg_restore", "--clean", "--if-exists", "--exit-on-error", "--host", DB_HOST,
            "--port", str(DB_PORT), "--username", pg_env.get("PGUSER", "postgres"),
            "--dbname", DB_NAME, str(dump)], env=pg_env)
    _atomic_current(root, previous, "rollback")
    runner(["systemctl", "start", SERVICE])
    _wait_for_health(runner)


def rollback(release_id: str, *, runner=_run, target_files=(SERVICE_FILE, PG_SERVICE_FILE), env_reader=None) -> None:
    if not TRANSACTION_ACTIONS_ENABLED:
        raise Refusal(f"Product HML rollback is disabled: {DISABLED_ACTION_REASON}")
    if not COMMIT.fullmatch(release_id):
        raise Refusal("rollback requires the full 40-character release commit")
    root, database_url = inspect_target(target_files[0], target_files[1], env_reader)
    if "product-hml" in root.parts:
        raise Refusal("public HML release root is forbidden")
    backup = root / "rollback" / release_id
    manifest = json.loads((backup / "rollback-manifest.json").read_text(encoding="utf-8"))
    previous = Path(manifest.get("previous_release", ""))
    if manifest.get("source_commit") != release_id:
        raise Refusal("rollback snapshot release identity mismatch")
    current = root / "current"
    if not current.is_symlink() or current.resolve(strict=True) != root / "releases" / release_id:
        raise Refusal("rollback snapshot does not match the currently active sandbox release")
    _restore(root, previous, backup, database_url, runner, expected_commit=release_id)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("preflight", help="verify artifact and fixed local sandbox target")
    check.add_argument("release", type=Path)
    publish = commands.add_parser("apply", help="publish into the fixed local sandbox")
    publish.add_argument("release", type=Path)
    undo = commands.add_parser("rollback", help="restore a sandbox release snapshot")
    undo.add_argument("release_commit")
    args = parser.parse_args()
    try:
        if args.command in {"apply", "rollback"} and os.geteuid() != 0:
            raise Refusal("apply and rollback must run as root on the isolated sandbox host")
        if args.command == "preflight":
            manifest, root, _ = preflight(args.release)
            print(f"sandbox preflight passed: service={SERVICE} root={root} database={DB_NAME}@{DB_HOST}:{DB_PORT} release={manifest['source_commit']}")
        elif args.command == "apply":
            if not TRANSACTION_ACTIONS_ENABLED:
                raise Refusal(f"Product HML apply is disabled: {DISABLED_ACTION_REASON}")
            apply(args.release)
            print(f"sandbox release active: {args.release}")
        else:
            if not TRANSACTION_ACTIONS_ENABLED:
                raise Refusal(f"Product HML rollback is disabled: {DISABLED_ACTION_REASON}")
            rollback(args.release_commit)
            print(f"sandbox rollback complete: {args.release_commit}")
        return 0
    except (Refusal, OSError, RuntimeError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"PRODUCT_SANDBOX_PUBLISH_FAILED={exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
