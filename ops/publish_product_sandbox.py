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
WEB_SERVICE = "conecta-product-web-hml-local.service"
SERVICE_FILE = Path("/etc/systemd/system") / SERVICE
WEB_SERVICE_FILE = Path("/etc/systemd/system") / WEB_SERVICE
POSTGRES_SERVICE = "areadoaluno-conecta-sandbox-db.service"
PG_SERVICE_FILE = Path("/etc/systemd/system") / POSTGRES_SERVICE
DB_NAME = "conecta_integration_r82"
DB_HOST = "127.0.0.1"
DB_PORT = 55432
API_HOST = "127.0.0.1"
API_PORT = 19527
WEB_PORT = 19526
PROXY_PORT = 19525
LOCAL_ORIGIN = f"https://127.0.0.1:{PROXY_PORT}"
LEGACY_ACTIVE_COMMIT = "5e4d9461da03c2e4139d229ca52cd9d25491c559"
LEGACY_ACTIVE_ORIGIN = "https://conecta-hml.vivaion.com.br"
PUBLIC_HML_PORTS = {19637, 19635, 8089, 8087}
EXPECTED_SCHEMA_HEAD = "0044_cpf_match_fingerprint"
COMMIT = re.compile(r"^[0-9a-f]{40}$")
TRANSACTION_ACTIONS_ENABLED = False
DISABLED_ACTION_REASON = (
    "C09 host transaction recovery is not yet proven: the exact effective systemd "
    "unit definitions, service enable/activity states, release venv ownership, and "
    "atomic restoration behavior must be confirmed on the isolated host"
)
EXPECTED_SCHEMA_REVISION = "0044_cpf_match_fingerprint"
API_DROPIN = "90-c09-hml-local-release.conf"
WEB_DROPIN = "90-c09-hml-local-release.conf"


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


def _dropin_path(unit_file: Path, unit_name: str, expected_name: str) -> Path:
    directory = unit_file.parent / f"{unit_name}.d"
    try:
        files = sorted(path.name for path in directory.glob("*.conf"))
        path = directory / expected_name
        if files != [expected_name] or not path.is_file():
            raise Refusal(f"{unit_name} must have only the pinned {expected_name} drop-in")
        return path
    except OSError as exc:
        raise Refusal(f"{unit_name} drop-in is unavailable") from exc


def _unit_text(unit_file: Path, dropin: Path) -> str:
    try:
        return unit_file.read_text(encoding="utf-8") + "\n" + dropin.read_text(encoding="utf-8")
    except OSError as exc:
        raise Refusal("C09 systemd unit definition is unavailable") from exc


def _systemd_property(runner, unit: str, prop: str) -> str:
    result = runner(["systemctl", "show", unit, f"--property={prop}", "--value"],
                    capture_output=True, text=True, check=False)
    if result.returncode != 0 or (not result.stdout.strip() and prop not in {"Environment", "EnvironmentFiles"}):
        raise Refusal(f"could not capture effective systemd {prop} for {unit}")
    return result.stdout.strip()


def _effective_unit(runner, unit: str, unit_file: Path, dropin: Path) -> dict[str, str]:
    # `systemctl show` is authoritative for the manager's merged configuration.
    values = {key: _systemd_property(runner, unit, key) for key in
              ("FragmentPath", "DropInPaths", "ExecStart", "WorkingDirectory", "Environment", "EnvironmentFiles")}
    drop_paths = values["DropInPaths"].split()
    if Path(values["FragmentPath"]) != unit_file or drop_paths != [str(dropin)]:
        raise Refusal(f"{unit} has an unrecognized effective unit or additional drop-in")
    return values


def _exec_path(effective_exec: str) -> str:
    # systemctl show serializes ExecStart as `{ path=... ; argv[0]=... }`.
    match = re.search(r"(?:^|[;{]\s*)path=([^; }]+)", effective_exec)
    if match:
        return match.group(1)
    return effective_exec.split()[0]


def _api_runtime_path(effective_exec: str, root: Path) -> str:
    pattern = re.compile(re.escape(str(root / "environments")) + r"/[0-9a-f]{40}/bin/uvicorn")
    matches = pattern.findall(effective_exec)
    if len(matches) != 1:
        raise Refusal("effective C09 API command does not contain one release-pinned uvicorn")
    return matches[0]


def _replace_exec_environment(command: str, name: str, value: str) -> str:
    pattern = re.compile(rf"(?<!\S){re.escape(name)}=[^\s;}}]+")
    if len(pattern.findall(command)) != 1:
        raise Refusal(f"C09 API command must contain exactly one {name} argument")
    return pattern.sub(f"{name}={value}", command, count=1)


def _exec_origin_pair(command: str) -> tuple[str, str]:
    values = []
    for name in ("APP_PUBLIC_URL", "APP_ORIGINS"):
        matches = re.findall(rf"(?<!\S){name}=([^\s;}}]+)", command)
        if len(matches) != 1:
            raise Refusal("C09 API command must contain one explicit application origin pair")
        values.append(matches[0])
    return values[0], values[1]


def _setup_candidate_environment(root: Path, target: Path, runner) -> Path:
    """Build the release-pinned runtime using only the verified offline wheelhouse."""
    expected = root / "environments" / target.name
    if target.parent != root / "releases" or not COMMIT.fullmatch(target.name):
        raise Refusal("candidate release path is not pinned to a full commit")
    candidate_manifest = _manifest(target)
    if candidate_manifest["source_commit"] != target.name:
        raise Refusal("candidate release payload commit does not match its pinned path")
    if expected.exists() or expected.is_symlink():
        raise Refusal("candidate release environment already exists")
    wheelhouse = target / "vendor" / "wheels"
    from tools.bootstrap_offline import OfflineBootstrapError, verify, requirements_are_hashed
    try:
        verify(wheelhouse)
    except OfflineBootstrapError as exc:
        raise Refusal(f"candidate offline wheelhouse verification failed: {exc}") from exc
    requirements = wheelhouse / "requirements-offline.txt"
    if not requirements_are_hashed(requirements):
        raise Refusal("candidate offline requirements are not fully pinned and hashed")
    expected.parent.mkdir(parents=True, exist_ok=True)
    try:
        runner(["python3.12", "-m", "venv", str(expected)], timeout=120)
        python = expected / "bin" / "python"
        runner([str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                "--no-index", "--no-deps", "--require-hashes", "--find-links", str(wheelhouse),
                "--timeout", "15", "-r", str(requirements)], timeout=300)
        uvicorn = expected / "bin" / "uvicorn"
        if not uvicorn.is_file():
            raise Refusal("candidate offline install did not create the pinned uvicorn entrypoint")
        runner([str(python), "-c", "import uvicorn"], timeout=30)
        return uvicorn
    except Exception:
        _remove_tree(expected)
        raise


def _single_directive(text: str, name: str) -> str:
    values = []
    for value in re.findall(rf"^{name}=(.*)$", text, re.MULTILINE):
        if value:
            values.append(value)
        else:
            values.clear()
    if len(values) != 1:
        raise Refusal(f"C09 unit is missing {name}")
    return values[0]


def _last_directive(text: str, name: str) -> str:
    values = re.findall(rf"^{name}=(.*)$", text, re.MULTILINE)
    values = [value for value in values if value]
    if not values:
        raise Refusal(f"C09 unit is missing {name}")
    return values[-1]


def inspect_target(service_file: Path = SERVICE_FILE, web_file: Path = WEB_SERVICE_FILE,
                   env_reader=None, expected_root: Path = Path("/var/lib/vivaion-conecta-c09-hml")) -> tuple[Path, str]:
    api_dropin = _dropin_path(service_file, SERVICE, API_DROPIN)
    web_dropin = _dropin_path(web_file, WEB_SERVICE, WEB_DROPIN)
    api, web = _unit_text(service_file, api_dropin), _unit_text(web_file, web_dropin)
    current_values = [_last_directive(api, "WorkingDirectory")]
    api_exec = _single_directive(api, "ExecStart")
    web_working = [_last_directive(web, "WorkingDirectory")]
    web_exec = _single_directive(web, "ExecStart")
    api_hosts = re.findall(r"(?:^|\s)--host\s+([^\s]+)", api_exec)
    api_ports = re.findall(r"(?:^|\s)--port\s+([^\s]+)", api_exec)
    if api_hosts != [API_HOST] or api_ports != [str(API_PORT)] or "uvicorn app.product_entrypoint:app" not in api_exec:
        raise Refusal("Product API unit is not pinned to the C09 loopback endpoint")
    if any(f"--port {p}" in api + web for p in PUBLIC_HML_PORTS):
        raise Refusal("Product API or Web unit points at a public listener")
    if len(current_values) != 1 or len(web_working) != 1:
        raise Refusal("C09 API/Web working directories are ambiguous")
    current = Path(os.path.abspath(current_values[0]))
    web_directory = Path(os.path.abspath(web_working[0]))
    root = current.parent
    if current.name != "current" or root != expected_root:
        raise Refusal("C09 current path does not match the pinned Product root")
    if web_directory != current / "web" or web_exec != "/usr/bin/node build/index.js":
        raise Refusal("C09 Web unit does not use current/web and the pinned Node entrypoint")
    origin_pair = _exec_origin_pair(api_exec)
    if origin_pair != (LOCAL_ORIGIN, LOCAL_ORIGIN):
        # Permit only the inspected active C09 baseline as input to a
        # transaction that replaces both origins before restarting the unit.
        active = (root / "current").resolve(strict=True)
        if (active.name != LEGACY_ACTIVE_COMMIT
                or origin_pair != (LEGACY_ACTIVE_ORIGIN, LEGACY_ACTIVE_ORIGIN)):
            raise Refusal("Product API or Web unit points at an unrecognized application origin")
    api_matches = re.findall(re.escape(str(root / "environments")) + r"/[0-9a-f]{40}/bin/uvicorn", api_exec)
    if len(api_matches) != 1:
        raise Refusal("C09 API command must have one release-pinned runtime executable")
    api_executable = Path(api_matches[0])
    runtime_pattern = re.compile(r"^" + re.escape(str(root / "environments")) + r"/[0-9a-f]{40}/bin/uvicorn$")
    if not runtime_pattern.fullmatch(str(api_executable)):
        raise Refusal("C09 API runtime must use environments/<release>/bin/uvicorn")
    if not api_executable.parent.parent.is_dir():
        raise Refusal("C09 API release environment is unavailable")
    if "APP_ENV=staging" not in api_exec:
        raise Refusal("Product API unit is not the pinned local sandbox service")
    env_path = _parse_environment_file(api)
    environment = _read_environment_file(env_path) if env_reader is None else {}
    unit_flag = re.findall(r"^Environment=VIVAION_CANONICAL_HML_EVENTS_ENABLED=(\S+)$", api, re.MULTILINE)
    if environment.get("VIVAION_CANONICAL_HML_EVENTS_ENABLED", "false").casefold() == "true" or any(
        value.casefold() == "true" for value in unit_flag
    ):
        raise Refusal("canonical Student event feature flag must remain disabled during Product publishing")
    url = _validate_database_url(_database_url(env_path) if env_reader is None else env_reader(env_path))
    return root, url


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


def _atomic_current_link(root: Path, link_text: str, suffix: str) -> None:
    link = root / f"current.{suffix}"
    link.unlink(missing_ok=True)
    link.symlink_to(link_text)
    os.replace(link, root / "current")


def _write_bytes_atomically(path: Path, data: bytes, suffix: str) -> None:
    temporary = path.with_name(path.name + "." + suffix)
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _wait_for_health(runner) -> None:
    for _ in range(30):
        codes = []
        for url in (f"http://{API_HOST}:{API_PORT}/api/v1/healthz",
                    f"http://{API_HOST}:{API_PORT}/api/v1/readyz",
                    f"http://{API_HOST}:19526/"):
            result = runner(["curl", "--silent", "--show-error", "--max-time", "3", "--output", "/dev/null",
                             "--write-out", "%{http_code}", url], capture_output=True, text=True, check=False)
            codes.append(result.returncode == 0 and result.stdout == "200")
        if all(codes):
            return
        time.sleep(1)
    raise RuntimeError("C09 API health/readiness or Web root check failed")


def _c09_snapshot(root: Path, api_dropin: Path, web_dropin: Path, runner) -> dict:
    states = {}
    for unit in (SERVICE, WEB_SERVICE):
        states[unit] = {"enabled": _systemd_property(runner, unit, "UnitFileState"),
                        "active": _systemd_property(runner, unit, "ActiveState")}
    current = root / "current"
    if not current.is_symlink():
        raise Refusal("C09 current must be a symlink before a transaction")
    api_unit_file = SERVICE_FILE if api_dropin.parent.parent == SERVICE_FILE.parent else api_dropin.parent.parent / SERVICE
    api_effective = _effective_unit(runner, SERVICE, api_unit_file, api_dropin)
    web_unit_file = WEB_SERVICE_FILE if web_dropin.parent.parent == WEB_SERVICE_FILE.parent else web_dropin.parent.parent / WEB_SERVICE
    web_effective = _effective_unit(runner, WEB_SERVICE, web_unit_file, web_dropin)
    runtime_path = _api_runtime_path(api_effective["ExecStart"], root)
    api_exec = api_effective["ExecStart"]
    api_hosts = re.findall(r"--host(?:=|\s+)([^; }]+)", api_exec)
    api_ports = re.findall(r"--port(?:=|\s+)([^; }]+)", api_exec)
    if (api_hosts != [API_HOST] or api_ports != [str(API_PORT)]
            or "app.product_entrypoint:app" not in api_exec
            or Path(runtime_path).parent.parent != root / "environments" / current.resolve(strict=True).name
            or api_effective["WorkingDirectory"] != str(current)
            or _exec_path(web_effective["ExecStart"]) != "/usr/bin/node"
            or "build/index.js" not in web_effective["ExecStart"]
            or web_effective["WorkingDirectory"] != str(current / "web")):
        raise Refusal("effective C09 unit definitions contain an unrecognized command, path, or listener")
    if "product-hml" in api_effective["EnvironmentFiles"]:
        raise Refusal("effective C09 API unit references public HML configuration")
    if "conecta-hml.vivaion.com.br" in api_effective["ExecStart"]:
        legacy_pair = (f"APP_PUBLIC_URL={LEGACY_ACTIVE_ORIGIN}" in api_effective["ExecStart"]
                       and f"APP_ORIGINS={LEGACY_ACTIVE_ORIGIN}" in api_effective["ExecStart"])
        if current.resolve(strict=True).name != LEGACY_ACTIVE_COMMIT or not legacy_pair:
            raise Refusal("effective C09 API command contains an unrecognized public HML origin")
    runtime_executable = Path(runtime_path)
    try:
        runtime_stat = runtime_executable.stat()
        runtime_fingerprint = {"resolved": str(runtime_executable.resolve(strict=True)),
                               "mode": runtime_stat.st_mode & 0o777,
                               "sha256": sha256(runtime_executable)}
    except OSError as exc:
        raise Refusal("C09 active API runtime executable cannot be snapshotted") from exc
    return {
        "current_link": os.readlink(current),
        "api_runtime": runtime_path,
        "api_origins": list(_exec_origin_pair(api_effective["ExecStart"])),
        "api_runtime_fingerprint": runtime_fingerprint,
        "services": states,
        "dropins": {
            str(api_dropin): api_dropin.read_bytes().hex(),
            str(web_dropin): web_dropin.read_bytes().hex(),
        },
        "schema_revision": EXPECTED_SCHEMA_REVISION,
    }


def _restore_service_states(states: dict, runner) -> None:
    for unit, state in states.items():
        enabled = state["enabled"]
        if enabled not in {"enabled", "enabled-runtime", "disabled", "static", "indirect", "masked", "masked-runtime", "alias", "linked", "linked-runtime", "generated", "transient"}:
            raise Refusal(f"unsupported saved enable state for {unit}")
        if state["active"] == "active":
            runner(["systemctl", "restart", unit])
        elif state["active"] in {"inactive", "failed"}:
            runner(["systemctl", "stop", unit], check=False)
        else:
            raise Refusal(f"unsupported saved activity state for {unit}")


def _apply_c09_transaction(root: Path, target: Path, backup: Path, state: dict, runner,
                           api_dropin: Path, web_dropin: Path) -> None:
    """Fakeable C09 transaction engine; public actions stay gated pending host proof."""
    if backup.exists():
        raise Refusal("C09 rollback snapshot already exists")
    if not state.get("current_link") or set(state.get("services", {})) != {SERVICE, WEB_SERVICE}:
        raise Refusal("C09 rollback snapshot is incomplete")
    if set(state.get("dropins", {})) != {str(api_dropin), str(web_dropin)}:
        raise Refusal("C09 rollback snapshot lacks exact protected drop-in bytes")
    if state.get("schema_revision") != EXPECTED_SCHEMA_REVISION:
        raise Refusal("C09 schema snapshot is not the exact 0044 revision")
    if any(state["services"][unit]["active"] != "active" for unit in (SERVICE, WEB_SERVICE)):
        raise Refusal("C09 transaction requires both pinned services active in the rollback snapshot")
    current = root / "current"
    previous_id = current.resolve(strict=True).name
    api_unit = api_dropin.parent.parent / SERVICE
    api_command = _single_directive(_unit_text(api_unit, api_dropin), "ExecStart")
    old_runtime = f"{root}/environments/{previous_id}/bin/uvicorn"
    new_runtime = f"{root}/environments/{target.name}/bin/uvicorn"
    if old_runtime not in api_command:
        raise Refusal("C09 active API runtime is not pinned to the current release")
    updated_command = api_command.replace(old_runtime, new_runtime, 1)
    updated_command = _replace_exec_environment(updated_command, "APP_PUBLIC_URL", LOCAL_ORIGIN)
    updated_command = _replace_exec_environment(updated_command, "APP_ORIGINS", LOCAL_ORIGIN)
    original_dropin = bytes.fromhex(state["dropins"][str(api_dropin)])
    dropin_lines = [line for line in original_dropin.decode("utf-8").splitlines()
                    if not line.startswith("ExecStart=")]
    if not dropin_lines or not any(line.strip() == "[Service]" for line in dropin_lines):
        raise Refusal("C09 API drop-in has unsupported structure")
    _setup_candidate_environment(root, target, runner)
    new_dropin = ("\n".join(dropin_lines).rstrip() +
                  f"\nEnvironment=\nEnvironment=APP_ENV=staging"
                  f"\nEnvironment=VIVAION_CANONICAL_HML_EVENTS_ENABLED=false"
                  f"\nEnvironment=APP_PUBLIC_URL={LOCAL_ORIGIN}\nEnvironment=APP_ORIGINS={LOCAL_ORIGIN}"
                  "\nExecStart=\nExecStart=" + updated_command + "\n").encode()
    backup.mkdir(parents=True, mode=0o700)
    snapshot_file = backup / "rollback-state.json"
    snapshot_file.write_text(json.dumps(state, sort_keys=True) + "\n")
    snapshot_file.chmod(0o600)
    snapshot_ready = True
    try:
        # Product schema is already 0044. Any attempted schema mutation is a refusal.
        runner(["systemctl", "stop", SERVICE])
        runner(["systemctl", "stop", WEB_SERVICE])
        _write_bytes_atomically(api_dropin, new_dropin, "next")
        _atomic_current(root, target, "next")
        runner(["systemctl", "daemon-reload"])
        runner(["systemctl", "restart", SERVICE])
        runner(["systemctl", "restart", WEB_SERVICE])
        _wait_for_health(runner)
        effective_api = _effective_unit(runner, SERVICE, api_unit, api_dropin)
        origins = effective_api["Environment"]
        if (new_runtime not in effective_api["ExecStart"]
                or f"APP_PUBLIC_URL={LOCAL_ORIGIN}" not in origins
                or f"APP_ORIGINS={LOCAL_ORIGIN}" not in origins
                or f"APP_PUBLIC_URL={LOCAL_ORIGIN}" not in effective_api["ExecStart"]
                or f"APP_ORIGINS={LOCAL_ORIGIN}" not in effective_api["ExecStart"]
                or "conecta-hml.vivaion.com.br" in effective_api["ExecStart"]
                or "conecta-hml.vivaion.com.br" in origins
                or web_dropin.read_bytes().hex() != state["dropins"][str(web_dropin)]):
            raise Refusal("C09 API runtime switch or protected Web drop-in validation failed")
        database_url = _database_url(_parse_environment_file(_unit_text(api_unit, api_dropin)))
        if _read_schema_revision_from_runner(runner, database_url) != EXPECTED_SCHEMA_REVISION:
            raise Refusal("Product schema changed during C09 publish")
    except Exception:
        snapshot_file = backup / "rollback-state.json"
        if not snapshot_ready or not snapshot_file.is_file():
            raise Refusal("C09 rollback snapshot is unavailable")
        saved = json.loads(snapshot_file.read_text(encoding="utf-8"))
        if saved != state:
            raise Refusal("C09 rollback snapshot does not match captured state")
        _atomic_current_link(root, state["current_link"], "rollback")
        _write_bytes_atomically(api_dropin, original_dropin, "rollback")
        runner(["systemctl", "daemon-reload"])
        runtime_path = Path(state["api_runtime"])
        runtime_stat = runtime_path.stat()
        if (str(runtime_path.resolve(strict=True)) != state["api_runtime_fingerprint"]["resolved"]
                or runtime_stat.st_mode & 0o777 != state["api_runtime_fingerprint"]["mode"]
                or sha256(runtime_path) != state["api_runtime_fingerprint"]["sha256"]):
            raise RuntimeError("C09 API runtime venv restoration verification failed")
        _restore_service_states(state["services"], runner)
        if current.resolve(strict=True) != (root / state["current_link"]).resolve(strict=True):
            raise RuntimeError("C09 current pointer restoration failed")
        if api_dropin.read_bytes().hex() != state["dropins"][str(api_dropin)] or web_dropin.read_bytes().hex() != state["dropins"][str(web_dropin)]:
            raise RuntimeError("C09 protected drop-in restoration verification failed")
        restored_api = _effective_unit(runner, SERVICE, api_unit, api_dropin)
        if (state["api_runtime"] not in restored_api["ExecStart"]
                or list(_exec_origin_pair(restored_api["ExecStart"])) != state["api_origins"]):
            raise RuntimeError("C09 effective API runtime or origins did not return to the saved release")
        database_url = _database_url(_parse_environment_file(_unit_text(api_unit, api_dropin)))
        if _read_schema_revision_from_runner(runner, database_url) != EXPECTED_SCHEMA_REVISION:
            raise RuntimeError("C09 Product schema changed during automatic rollback")
        _wait_for_health(runner)
        raise


def _rollback_c09_transaction(root: Path, backup: Path, runner,
                              api_dropin: Path, web_dropin: Path) -> None:
    snapshot_file = backup / "rollback-state.json"
    if not snapshot_file.is_file():
        raise Refusal("C09 rollback snapshot is unavailable")
    state = json.loads(snapshot_file.read_text(encoding="utf-8"))
    if set(state.get("dropins", {})) != {str(api_dropin), str(web_dropin)} or set(state.get("services", {})) != {SERVICE, WEB_SERVICE}:
        raise Refusal("C09 rollback snapshot is incomplete")
    if web_dropin.read_bytes().hex() != state["dropins"][str(web_dropin)]:
        raise Refusal("C09 protected Web drop-in bytes differ from rollback snapshot")
    current = root / "current"
    if not current.is_symlink():
        raise Refusal("C09 current is not a symlink during rollback")
    active_id = current.resolve(strict=True).name
    api_unit = api_dropin.parent.parent / SERVICE
    active_command = _effective_unit(runner, SERVICE, api_unit, api_dropin)["ExecStart"]
    if f"{root}/environments/{active_id}/bin/uvicorn" not in active_command:
        raise Refusal("C09 API runtime does not match the active release during rollback")
    previous = (root / state["current_link"]).resolve(strict=True)
    if previous.parent != root / "releases" or not COMMIT.fullmatch(previous.name):
        raise Refusal("C09 saved current target is outside the pinned releases")
    _atomic_current_link(root, state["current_link"], "rollback")
    _write_bytes_atomically(api_dropin, bytes.fromhex(state["dropins"][str(api_dropin)]), "rollback")
    runner(["systemctl", "daemon-reload"])
    runtime_path = Path(state["api_runtime"])
    runtime_stat = runtime_path.stat()
    if (str(runtime_path.resolve(strict=True)) != state["api_runtime_fingerprint"]["resolved"]
            or runtime_stat.st_mode & 0o777 != state["api_runtime_fingerprint"]["mode"]
            or sha256(runtime_path) != state["api_runtime_fingerprint"]["sha256"]):
        raise Refusal("C09 saved API runtime venv no longer matches the rollback snapshot")
    _restore_service_states(state["services"], runner)
    if (root / "current").resolve(strict=True) != previous:
        raise RuntimeError("C09 current pointer restoration failed")
    if (api_dropin.read_bytes().hex() != state["dropins"][str(api_dropin)]
            or web_dropin.read_bytes().hex() != state["dropins"][str(web_dropin)]):
        raise RuntimeError("C09 protected drop-in restoration verification failed")
    restored_api = _effective_unit(runner, SERVICE, api_unit, api_dropin)
    if (state["api_runtime"] not in restored_api["ExecStart"]
            or list(_exec_origin_pair(restored_api["ExecStart"])) != state["api_origins"]):
        raise RuntimeError("C09 effective API runtime or origins did not return to the saved release")
    database_url = _database_url(_parse_environment_file(_unit_text(api_unit, api_dropin)))
    if _read_schema_revision_from_runner(runner, database_url) != EXPECTED_SCHEMA_REVISION:
        raise Refusal("Product schema changed during C09 rollback")
    _wait_for_health(runner)


def _read_schema_revision_from_runner(runner, database_url: str) -> str:
    parsed = urlsplit(database_url.replace("postgresql+psycopg://", "postgresql://", 1))
    env = os.environ.copy()
    if parsed.username:
        env["PGUSER"] = unquote(parsed.username)
    if parsed.password:
        env["PGPASSWORD"] = unquote(parsed.password)
    result = runner(["psql", "--host", DB_HOST, "--port", str(DB_PORT), "--dbname", DB_NAME,
                     "--no-psqlrc", "--tuples-only", "--no-align", "--command",
                     "SELECT version_num FROM alembic_version"], capture_output=True, text=True,
                    check=False, env=env)
    if result.returncode != 0:
        raise Refusal("could not verify Product schema revision")
    return result.stdout.strip()


def _read_schema_revision(database_url: str, runner=_run) -> str:
    parsed = urlsplit(database_url.replace("postgresql+psycopg://", "postgresql://", 1))
    env = os.environ.copy()
    if parsed.username:
        env["PGUSER"] = unquote(parsed.username)
    if parsed.password:
        env["PGPASSWORD"] = unquote(parsed.password)
    result = runner(["psql", "--host", DB_HOST, "--port", str(DB_PORT), "--dbname", DB_NAME,
                     "--no-psqlrc", "--tuples-only", "--no-align", "--command",
                     "SELECT version_num FROM alembic_version"], capture_output=True, text=True,
                    check=False, env=env)
    revision = result.stdout.strip()
    if result.returncode != 0 or revision != EXPECTED_SCHEMA_REVISION:
        raise Refusal("Product database revision is not exactly the expected 0044 schema")
    return revision


def preflight(release: Path, *, service_file: Path = SERVICE_FILE,
              web_file: Path = WEB_SERVICE_FILE, env_reader=None, schema_reader=None,
              expected_root: Path = Path("/var/lib/vivaion-conecta-c09-hml"), state_runner=_run) -> tuple[dict, Path, str, dict]:
    manifest = _manifest(release.resolve())
    root, database_url = inspect_target(service_file, web_file, env_reader, expected_root)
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
    api_exec = _single_directive(_unit_text(service_file, _dropin_path(service_file, SERVICE, API_DROPIN)), "ExecStart")
    expected_runtime = root / "environments" / active.name / "bin" / "uvicorn"
    if Path(_api_runtime_path(api_exec, root)) != expected_runtime:
        raise Refusal("C09 API venv does not match the active current release")
    revision = _read_schema_revision(database_url) if schema_reader is None else schema_reader(database_url)
    if revision != EXPECTED_SCHEMA_REVISION:
        raise Refusal("Product database revision is not exactly the expected 0044 schema")
    state = _c09_snapshot(root, _dropin_path(service_file, SERVICE, API_DROPIN),
                          _dropin_path(web_file, WEB_SERVICE, WEB_DROPIN), state_runner)
    if state["schema_revision"] != revision or state["current_link"] != os.readlink(current):
        raise Refusal("C09 rollback snapshot does not match the validated target state")
    return manifest, root, database_url, state


def apply(release: Path, *, runner=_run, target_files=(SERVICE_FILE, WEB_SERVICE_FILE), env_reader=None) -> None:
    if not TRANSACTION_ACTIONS_ENABLED:
        raise Refusal(f"Product C09 apply is disabled: {DISABLED_ACTION_REASON}")
    manifest, root, _, state = preflight(release, service_file=target_files[0], web_file=target_files[1],
                                         env_reader=env_reader, state_runner=runner)
    commit = manifest["source_commit"]
    target, backup = root / "releases" / commit, root / "rollback" / commit
    if target.exists() or target.is_symlink():
        raise Refusal("C09 target release already exists")
    shutil.copytree(release.resolve(), target, symlinks=False)
    _apply_c09_transaction(root, target, backup, state, runner,
                           _dropin_path(target_files[0], SERVICE, API_DROPIN),
                           _dropin_path(target_files[1], WEB_SERVICE, WEB_DROPIN))


def rollback(release_id: str, *, runner=_run, target_files=(SERVICE_FILE, WEB_SERVICE_FILE), env_reader=None) -> None:
    if not TRANSACTION_ACTIONS_ENABLED:
        raise Refusal(f"Product C09 rollback is disabled: {DISABLED_ACTION_REASON}")
    if not COMMIT.fullmatch(release_id):
        raise Refusal("rollback requires the full 40-character release commit")
    root, _ = inspect_target(target_files[0], target_files[1], env_reader)
    _rollback_c09_transaction(root, root / "rollback" / release_id, runner,
                              _dropin_path(target_files[0], SERVICE, API_DROPIN),
                              _dropin_path(target_files[1], WEB_SERVICE, WEB_DROPIN))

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
            manifest, root, _, _ = preflight(args.release)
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
