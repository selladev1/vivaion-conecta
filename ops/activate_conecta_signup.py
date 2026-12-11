#!/usr/bin/env python3
"""Staged, reversible production configuration for Vivaion Identity signup.

This command is intentionally not run while preparing a release candidate.
The first stage keeps Product auto-provisioning disabled. A separate explicit
command enables signup only after the Identity stage has passed its checks.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import stat
import tempfile
import time
from typing import Callable
from urllib.error import URLError
from urllib.request import urlopen


IDENTITY_ENV = Path("/etc/vivaion-identity-prod/identity.env")
IDENTITY_REVIEW_ENV = Path("/etc/vivaion-identity-prod/reviewer-activation.env")
PRODUCT_ENV = Path("/etc/vivaion-conecta-product-prod-oidc.env")
JOURNAL_DIR = Path("/var/lib/vivaion-conecta-signup-activation")
IDENTITY_UNIT = "vivaion-identity-prod.service"
PRODUCT_UNIT = "vivaion-conecta-product-prod-api.service"
IDENTITY_HEALTH = "http://127.0.0.1:19632/identity/healthz"
PRODUCT_HEALTH = "http://127.0.0.1:8090/api/v1/healthz"
PRODUCT_READY = "http://127.0.0.1:8090/api/v1/readyz"
PRODUCT_STATUS = "http://127.0.0.1:8090/api/v1/auth/vivaion/status"

IDENTITY_VALUES = {
    "IDENTITY_CPF_VERIFICATION_MODE": "checksum",
    "IDENTITY_CPF_MANUAL_REVIEW_ENABLED": "0",
}
PRODUCT_PREPARED_VALUES = {
    "VIVAION_OIDC_VERIFIED_CPF_PROVISIONING_ENABLED": "1",
    "VIVAION_OIDC_CPF_MATCH_ENABLED": "0",
    "VIVAION_IDENTITY_CPF_MATCH_INDEX_READY": "0",
    "VIVAION_OIDC_AUTO_PROVISION_ENABLED": "0",
}


class OperatorError(RuntimeError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decode_env_value(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value


def _env_assignments(data: bytes, key: str) -> list[str]:
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise OperatorError("environment file is not UTF-8") from exc
    pattern = re.compile(r"^\s*(?:export\s+)?" + re.escape(key) + r"\s*=\s*(.*?)\s*$")
    return [_decode_env_value(match.group(1)) for line in lines if (match := pattern.match(line))]


def _set_env_values(data: bytes, values: dict[str, str]) -> bytes:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OperatorError("environment file is not UTF-8") from exc
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    seen: set[str] = set()
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        for key, value in values.items():
            pattern = re.compile(r"^(\s*(?:export\s+)?)" + re.escape(key) + r"(\s*=\s*).*$")
            match = pattern.match(body)
            if match:
                lines[index] = f"{match.group(1)}{key}{match.group(2)}{value}{ending}"
                seen.add(key)
                break
    missing = [f"{key}={value}" for key, value in values.items() if key not in seen]
    if missing:
        text = "".join(lines)
        if text and not text.endswith(("\n", "\r")):
            text += newline
        text += newline.join(missing) + newline
        return text.encode("utf-8")
    return "".join(lines).encode("utf-8")


def _write_atomic(path: Path, data: bytes, mode: int, uid: int, gid: int) -> None:
    if path.is_symlink() or not path.is_file():
        raise OperatorError(f"configuration path is not a regular file: {path}")
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(temporary, uid, gid)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


class ActivationOperator:
    def __init__(
        self,
        *,
        identity_env: Path = IDENTITY_ENV,
        reviewer_env: Path = IDENTITY_REVIEW_ENV,
        product_env: Path = PRODUCT_ENV,
        journal_path: Path,
        runner: Callable = subprocess.run,
        health_probe: Callable[[str], dict] | None = None,
    ) -> None:
        self.paths = {
            "identity": Path(identity_env),
            "reviewer": Path(reviewer_env),
            "product": Path(product_env),
        }
        self.journal_path = Path(journal_path)
        self.runner = runner
        self.health_probe = health_probe or self._http_json

    @staticmethod
    def _http_json(url: str) -> dict:
        with urlopen(url, timeout=3) as response:
            if response.status != 200:
                raise OperatorError("local health endpoint returned a non-200 status")
            raw = response.read(8193)
        if len(raw) > 8192:
            raise OperatorError("local health response exceeded its size limit")
        try:
            value = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OperatorError("local health endpoint returned invalid JSON") from exc
        if not isinstance(value, dict):
            raise OperatorError("local health endpoint returned an invalid document")
        return value

    def _run(self, args: list[str]) -> None:
        try:
            result = self.runner(args, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise OperatorError(f"could not execute {args[0]}") from exc
        if result.returncode != 0:
            raise OperatorError(f"command failed: {args[0]} {args[1]}")

    def _restart(self, unit: str) -> None:
        self._run(["systemctl", "restart", unit])

    def _probe(self, url: str) -> dict:
        deadline = time.monotonic() + 20
        while True:
            try:
                return self.health_probe(url)
            except (OSError, TimeoutError, URLError) as exc:
                if time.monotonic() >= deadline:
                    raise OperatorError("local health probe failed after bounded retry") from exc
                time.sleep(0.5)

    def _check_identity(self) -> None:
        body = self._probe(IDENTITY_HEALTH)
        if body.get("ok") is not True and body.get("status") not in {"ok", "healthy"}:
            raise OperatorError("Identity local health check failed")

    def _check_product(self, *, signup_available: bool) -> None:
        health = self._probe(PRODUCT_HEALTH)
        ready = self._probe(PRODUCT_READY)
        status = self._probe(PRODUCT_STATUS)
        if health.get("status") not in {"ok", "healthy"} or ready.get("status") not in {"ok", "ready", "healthy"}:
            raise OperatorError("Product local health/readiness check failed")
        if status.get("enabled") is not True or status.get("signup_available") is not signup_available:
            raise OperatorError("Product Identity signup status does not match the requested stage")

    def _snapshot(self) -> dict:
        files = {}
        for key, path in self.paths.items():
            if not path.exists() and not path.is_symlink() and key == "reviewer":
                files[key] = {"path": str(path), "exists": False, "expected_sha256": None}
                continue
            if path.is_symlink() or not path.is_file():
                raise OperatorError(f"required configuration is not a regular file: {path}")
            data = path.read_bytes()
            stat = path.stat()
            files[key] = {
                "path": str(path), "exists": True,
                "original_b64": base64.b64encode(data).decode("ascii"),
                "original_sha256": _sha(data), "expected_sha256": _sha(data),
                "mode": stat.st_mode & 0o7777, "uid": stat.st_uid, "gid": stat.st_gid,
            }
        product = self.paths["product"].read_bytes()
        for key in ("VIVAION_OIDC_AUTO_PROVISION_ENABLED", "VIVAION_OIDC_CPF_MATCH_ENABLED", "VIVAION_IDENTITY_CPF_MATCH_INDEX_READY"):
            values = _env_assignments(product, key)
            if any(value != "0" for value in values):
                raise OperatorError(f"Product precondition failed for {key}; no files changed")
        identity = self.paths["identity"].read_bytes()
        modes = _env_assignments(identity, "IDENTITY_CPF_VERIFICATION_MODE")
        if any(value not in {"legacy", "checksum", "serpro"} for value in modes):
            raise OperatorError("Identity CPF verification mode is unrecognized; no files changed")
        for key in ("IDENTITY_CPF_MANUAL_REVIEW_ENABLED",):
            if any(value not in {"0", "1"} for value in _env_assignments(identity, key)):
                raise OperatorError(f"Identity precondition failed for {key}; no files changed")
        reviewer_record = files["reviewer"]
        if reviewer_record["exists"]:
            reviewer = self.paths["reviewer"].read_bytes()
            if any(value not in {"0", "1"} for value in _env_assignments(reviewer, "IDENTITY_CPF_MANUAL_REVIEW_ENABLED")):
                raise OperatorError("reviewer env has an unrecognized manual-review flag; no files changed")
        return files

    def _save_journal(self, journal: dict) -> None:
        parent = self.journal_path.parent
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if parent.is_symlink() or not parent.is_dir():
            raise OperatorError("activation journal directory is not a real directory")
        parent_stat = parent.stat()
        if stat.S_IMODE(parent_stat.st_mode) != 0o700 or parent_stat.st_uid != os.geteuid():
            raise OperatorError("activation journal directory must have mode 0700")
        payload = json.dumps(journal, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if self.journal_path.is_symlink():
            raise OperatorError("activation journal path must not be a symlink")
        descriptor, temporary_name = tempfile.mkstemp(prefix=".activation.", dir=parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.journal_path)
            directory_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _load_journal(self) -> dict:
        if self.journal_path.is_symlink() or not self.journal_path.is_file():
            raise OperatorError("activation journal does not exist as a regular file")
        if stat.S_IMODE(self.journal_path.stat().st_mode) != 0o600:
            raise OperatorError("activation journal permissions must be 0600")
        if self.journal_path.stat().st_uid != os.geteuid():
            raise OperatorError("activation journal must be owned by the invoking account")
        try:
            journal = json.loads(self.journal_path.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OperatorError("activation journal is unreadable") from exc
        if journal.get("version") != 1 or set(journal.get("files", {})) != set(self.paths):
            raise OperatorError("activation journal version or file set is invalid")
        for key, path in self.paths.items():
            if journal["files"][key].get("path") != str(path):
                raise OperatorError("activation journal targets different configuration paths")
        return journal

    def _write_config(self, journal: dict, key: str, values: dict[str, str]) -> None:
        record = journal["files"][key]
        if not record["exists"]:
            return
        path = self.paths[key]
        if path.is_symlink() or not path.is_file():
            raise OperatorError(f"configuration path is not a regular file: {path}")
        current = path.read_bytes()
        current_stat = path.stat()
        if (stat.S_IMODE(current_stat.st_mode) != record["mode"]
                or current_stat.st_uid != record["uid"] or current_stat.st_gid != record["gid"]):
            raise OperatorError(f"configuration metadata changed outside this operator: {path}")
        if _sha(current) != record["expected_sha256"]:
            raise OperatorError(f"configuration changed outside this operator: {path}")
        updated = _set_env_values(current, values)
        if updated == current:
            return
        target_sha = _sha(updated)
        journal["pending"] = {"key": key, "target_sha256": target_sha}
        self._save_journal(journal)
        _write_atomic(path, updated, record["mode"], record["uid"], record["gid"])
        record["expected_sha256"] = target_sha
        journal["pending"] = None
        self._save_journal(journal)

    def prepare(self) -> None:
        if self.journal_path.exists() or self.journal_path.is_symlink():
            journal = self._load_journal()
            if journal.get("state") in {"prepared", "enabled"}:
                self._verify_prepared_files(journal, allow_enabled=journal["state"] == "enabled")
                self._check_identity()
                self._check_product(signup_available=journal["state"] == "enabled")
                return
            raise OperatorError("an incomplete transaction exists; run --rollback first")
        files = self._snapshot()
        journal = {
            "version": 1, "created_at": int(time.time()), "state": "preparing",
            "pending": None, "files": files,
        }
        self._save_journal(journal)
        try:
            self._write_config(journal, "identity", IDENTITY_VALUES)
            self._write_config(journal, "reviewer", {"IDENTITY_CPF_MANUAL_REVIEW_ENABLED": "0"})
            self._restart(IDENTITY_UNIT)
            self._check_identity()
            self._write_config(journal, "product", PRODUCT_PREPARED_VALUES)
            self._restart(PRODUCT_UNIT)
            self._check_product(signup_available=False)
            journal["state"] = "prepared"
            self._save_journal(journal)
        except Exception as failure:
            try:
                self.rollback()
            except Exception as rollback_failure:
                raise OperatorError(
                    "preparation failed and automatic rollback could not complete; inspect the journal before retrying"
                ) from failure
            raise

    def _verify_prepared_files(self, journal: dict, *, allow_enabled: bool) -> None:
        for key in ("identity", "reviewer"):
            record = journal["files"][key]
            if not record["exists"]:
                continue
            if self.paths[key].is_symlink() or not self.paths[key].is_file():
                raise OperatorError(f"configuration path is not a regular file: {self.paths[key]}")
            data = self.paths[key].read_bytes()
            current_stat = self.paths[key].stat()
            if (stat.S_IMODE(current_stat.st_mode) != record["mode"]
                    or current_stat.st_uid != record["uid"] or current_stat.st_gid != record["gid"]):
                raise OperatorError(f"configuration metadata changed outside this operator: {self.paths[key]}")
            if _sha(data) != record["expected_sha256"]:
                raise OperatorError(f"configuration changed outside this operator: {self.paths[key]}")
            for name, value in IDENTITY_VALUES.items():
                if _env_assignments(data, name) and any(item != value for item in _env_assignments(data, name)):
                    raise OperatorError(f"Identity prepared value drifted: {name}")
        product = self.paths["product"].read_bytes()
        record = journal["files"]["product"]
        if _sha(product) != record["expected_sha256"]:
            raise OperatorError(f"configuration changed outside this operator: {self.paths['product']}")
        expected = dict(PRODUCT_PREPARED_VALUES)
        expected["VIVAION_OIDC_AUTO_PROVISION_ENABLED"] = "1" if allow_enabled else "0"
        for name, value in expected.items():
            actual = _env_assignments(product, name)
            if not actual or any(item != value for item in actual):
                raise OperatorError(f"Product prepared value drifted: {name}")

    def enable_signup(self) -> None:
        if not self.journal_path.exists() or self.journal_path.is_symlink():
            raise OperatorError("Identity and Product must pass --apply before enabling signup")
        journal = self._load_journal()
        if journal.get("state") == "enabled":
            self._verify_prepared_files(journal, allow_enabled=True)
            self._check_product(signup_available=True)
            return
        if journal.get("state") != "prepared":
            raise OperatorError("Identity and Product must pass --apply before enabling signup")
        self._verify_prepared_files(journal, allow_enabled=False)
        try:
            self._write_config(journal, "product", {"VIVAION_OIDC_AUTO_PROVISION_ENABLED": "1"})
            self._restart(PRODUCT_UNIT)
            self._check_product(signup_available=True)
            journal["state"] = "enabled"
            self._save_journal(journal)
        except Exception as failure:
            # Keep the verified checksum mode prepared, but close new signup again.
            try:
                self._write_config(journal, "product", {"VIVAION_OIDC_AUTO_PROVISION_ENABLED": "0"})
                self._restart(PRODUCT_UNIT)
                self._check_product(signup_available=False)
                journal["state"] = "prepared"
                self._save_journal(journal)
            except Exception as compensation_failure:
                journal["state"] = "enable_compensation_failed"
                self._save_journal(journal)
                raise OperatorError(
                    "signup health check failed and automatic closure could not be confirmed; run --rollback"
                ) from failure
            raise

    def rollback(self) -> None:
        journal = self._load_journal()
        pending = journal.get("pending")
        retry_rollback = journal.get("state") in {"rolling_back", "rollback_incomplete"}
        for key, record in journal["files"].items():
            if not record["exists"]:
                if self.paths[key].exists() or self.paths[key].is_symlink():
                    raise OperatorError(f"configuration appeared outside this operator: {self.paths[key]}")
                continue
            path = self.paths[key]
            if path.is_symlink() or not path.is_file():
                raise OperatorError(f"configuration path is no longer a regular file: {path}")
            current_stat = path.stat()
            if (stat.S_IMODE(current_stat.st_mode) != record["mode"]
                    or current_stat.st_uid != record["uid"] or current_stat.st_gid != record["gid"]):
                raise OperatorError(f"refusing rollback after external metadata drift: {path}")
            accepted = {record["original_sha256"], record["expected_sha256"]}
            if pending and pending.get("key") == key:
                accepted.add(pending.get("target_sha256"))
            if _sha(path.read_bytes()) not in accepted:
                raise OperatorError(f"refusing rollback after external configuration drift: {path}")
        identity_changed = False
        product_changed = False
        journal["state"] = "rolling_back"
        self._save_journal(journal)
        for key, record in journal["files"].items():
            if not record["exists"]:
                continue
            data = base64.b64decode(record["original_b64"], validate=True)
            path = self.paths[key]
            if _sha(path.read_bytes()) != record["original_sha256"]:
                if key in {"identity", "reviewer"}:
                    identity_changed = True
                if key == "product":
                    product_changed = True
                _write_atomic(path, data, record["mode"], record["uid"], record["gid"])
            record["expected_sha256"] = record["original_sha256"]
        journal["pending"] = None
        self._save_journal(journal)
        errors = []
        if identity_changed or retry_rollback:
            try:
                self._restart(IDENTITY_UNIT)
                self._check_identity()
            except Exception:
                errors.append("Identity")
        if product_changed or retry_rollback:
            try:
                self._restart(PRODUCT_UNIT)
                self._check_product(signup_available=False)
            except Exception:
                errors.append("Product")
        if errors:
            journal["state"] = "rollback_incomplete"
            self._save_journal(journal)
            raise OperatorError("configuration restored, but rollback health failed for: " + ", ".join(errors))
        journal["state"] = "rolled_back"
        self._save_journal(journal)


def _journal_argument(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or path.parent != JOURNAL_DIR or path.name in {"", ".", ".."}:
        raise argparse.ArgumentTypeError(f"journal must be an absolute filename in {JOURNAL_DIR}")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--apply", metavar="JOURNAL", type=_journal_argument)
    group.add_argument("--enable-signup", metavar="JOURNAL", type=_journal_argument)
    group.add_argument("--rollback", metavar="JOURNAL", type=_journal_argument)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("must run as root; this program does not elevate privileges")
    operator = ActivationOperator(journal_path=args.apply or args.enable_signup or args.rollback)
    try:
        if args.apply:
            operator.prepare()
            print("prepared; signup remains disabled")
        elif args.enable_signup:
            operator.enable_signup()
            print("signup enabled after local health and status checks")
        else:
            operator.rollback()
            print("configuration restored from byte-exact predecessor snapshots")
    except OperatorError as exc:
        print(f"activation refused/failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
