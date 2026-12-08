from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from ops import publish_product_sandbox as publisher


class FakeRunner:
    def __init__(self, *, fail_once=None, healthy=True):
        self.commands = []
        self.fail_once = fail_once
        self.healthy = healthy
        self.enable = {publisher.SERVICE: "enabled", publisher.WEB_SERVICE: "enabled"}
        self.active = {publisher.SERVICE: "active", publisher.WEB_SERVICE: "active"}

    def __call__(self, command, **kwargs):
        command = list(command)
        self.commands.append((command, kwargs))
        if self.fail_once == command:
            self.fail_once = None
            raise RuntimeError("injected fixture failure")
        if command[:2] == ["systemctl", "show"] and "UnitFileState" in command[3]:
            return types.SimpleNamespace(returncode=0, stdout=self.enable[command[2]] + "\n")
        if command[:2] == ["systemctl", "show"] and "ActiveState" in command[3]:
            return types.SimpleNamespace(returncode=0, stdout=self.active[command[2]] + "\n")
        if command[:2] in (["systemctl", "stop"], ["systemctl", "start"], ["systemctl", "restart"]):
            verb = command[1]
            for unit in command[2:]:
                if unit in self.active:
                    self.active[unit] = "inactive" if verb == "stop" else "active"
        if command[0] == "curl":
            return types.SimpleNamespace(returncode=0 if self.healthy else 22,
                                         stdout="200" if self.healthy else "000")
        if command[0] == "psql":
            return types.SimpleNamespace(returncode=0, stdout=publisher.EXPECTED_SCHEMA_REVISION + "\n")
        return types.SimpleNamespace(returncode=0, stdout="")


class ProductSandboxPublisherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "var/lib/vivaion-conecta-c09-hml"
        self.releases = self.root / "releases"
        self.releases.mkdir(parents=True)
        self.previous = self.releases / ("1" * 40)
        (self.previous / "web").mkdir(parents=True)
        self.current = self.root / "current"
        self.current.symlink_to(os.path.relpath(self.previous, self.root))
        self.environment = self.root / "environments" / self.previous.name
        (self.environment / "bin").mkdir(parents=True)
        (self.environment / "bin/uvicorn").write_text("fixture")
        self.api = self.base / publisher.SERVICE
        self.web = self.base / publisher.WEB_SERVICE
        self.envfile = self.base / "product.env"
        self.envfile.write_text("CONECTA_DATABASE_URL=postgresql+psycopg://fixture:fixture-only@127.0.0.1:55432/conecta_integration_r82\n")
        self.api_dropin = self.base / f"{publisher.SERVICE}.d" / publisher.API_DROPIN
        self.web_dropin = self.base / f"{publisher.WEB_SERVICE}.d" / publisher.WEB_DROPIN
        self.api_dropin.parent.mkdir()
        self.web_dropin.parent.mkdir()
        self.api_dropin.write_bytes(b"[Service]\n# fixture protected API drop-in\n")
        self.web_dropin.write_bytes(b"[Service]\n# fixture protected Web drop-in\n")
        self.api.write_text(
            "[Unit]\nDescription=fixture API\n[Service]\nWorkingDirectory=" + str(self.current) + "\n"
            "EnvironmentFile=" + str(self.envfile) + "\nEnvironment=APP_ENV=staging\n"
            "ExecStart=" + str(self.environment / "bin/uvicorn") +
            " app.product_entrypoint:app --host 127.0.0.1 --port 19527\n")
        self.web.write_text(
            "[Unit]\nDescription=fixture Web\n[Service]\nWorkingDirectory=" + str(self.current / "web") + "\n"
            "ExecStart=/usr/bin/node build/index.js\n")
        self.release = self.base / "release"
        self.release.mkdir()
        members = {
            "app/product_entrypoint.py": b"app = None\n",
            "alembic.ini": b"[alembic]\n",
            "alembic/versions/0044_vivaion_cpf_match_fingerprint.py": b"revision = '0044_cpf_match_fingerprint'\ndown_revision = '0043_vivaion_backchannel_logout'\n",
            "requirements.lock": b"lock\n",
            "web/build/index.js": b"entry\n",
            "web/build/adapter-node.js": b"adapter\n",
            "web/build/server/server.js": b"server\n",
            "vendor/wheels/manifest.json": b'{"schema_version":1}\n',
            "vendor/wheels/requirements-offline.txt": b"package==1 --hash=sha256:" + b"a" * 64 + b"\n",
        }
        files = []
        for name, data in members.items():
            path = self.release / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            files.append({"path": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
        self.commit = "a" * 40
        manifest = {
            "schema_version": 3, "product": "vivaion-conecta", "source_commit": self.commit,
            "files_sha256": "sha256", "runtime": {"implementation": "CPython", "major": 3,
            "minor": 12, "machine": "x86_64", "platform": "Linux"},
            "web_runtime": {"entrypoint": "web/build/index.js", "minimum": "22.17.0"},
            "offline_install": {"wheelhouse": "vendor/wheels"}, "files": files,
        }
        (self.release / "release-manifest.json").write_text(json.dumps(manifest))
        self.target = self.releases / self.commit
        self.target.mkdir()
        self.target_environment = self.root / "environments" / self.commit
        (self.target_environment / "bin").mkdir(parents=True)
        (self.target_environment / "bin/uvicorn").write_text("fixture")
        self.state_runner = FakeRunner()

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def verify_fixture_wheelhouse(_wheelhouse):
        return []

    def kwargs(self):
        return dict(service_file=self.api, web_file=self.web,
                    env_reader=lambda _: "postgresql+psycopg://fixture:fixture-only@127.0.0.1:55432/conecta_integration_r82",
                    schema_reader=lambda _: publisher.EXPECTED_SCHEMA_REVISION,
                    expected_root=self.root, state_runner=self.state_runner)

    def test_cli_entrypoint_imports_repository_tools_when_run_as_script(self):
        result = subprocess.run([sys.executable, str(Path(publisher.__file__).resolve()), "--help"],
                                cwd=self.base, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("preflight", result.stdout)

    def test_preflight_accepts_exact_c09_units_dropins_venv_db_and_schema(self):
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            manifest, root, _, state = publisher.preflight(self.release, **self.kwargs())
        self.assertEqual(manifest["source_commit"], self.commit)
        self.assertEqual(root, self.root)
        self.assertEqual(state["services"][publisher.SERVICE], {"enabled": "enabled", "active": "active"})
        self.assertEqual(state["dropins"][str(self.api_dropin)], self.api_dropin.read_bytes().hex())

    def test_preflight_rejects_wrong_dropin_or_web_port_or_schema(self):
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            self.api_dropin.rename(self.api_dropin.with_name("20-other.conf"))
            with self.assertRaisesRegex(publisher.Refusal, "only the pinned"):
                publisher.preflight(self.release, **self.kwargs())
            self.api_dropin.with_name("20-other.conf").rename(self.api_dropin)
            self.web.write_text(self.web.read_text().replace("build/index.js", "build/other.js"))
            with self.assertRaisesRegex(publisher.Refusal, "Web unit"):
                publisher.preflight(self.release, **self.kwargs())
            self.web.write_text(self.web.read_text().replace("build/other.js", "build/index.js"))
            args = self.kwargs()
            args["schema_reader"] = lambda _: "0043_vivaion_backchannel_logout"
            with self.assertRaisesRegex(publisher.Refusal, "exactly the expected 0044"):
                publisher.preflight(self.release, **args)

    def test_preflight_rejects_other_database_and_enabled_canonical_event_flag(self):
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            args = self.kwargs()
            args["env_reader"] = lambda _: "postgresql://fixture@127.0.0.1:55432/student_integration_r82"
            with self.assertRaisesRegex(publisher.Refusal, "database URL"):
                publisher.preflight(self.release, **args)
            self.api.write_text(self.api.read_text() + "Environment=VIVAION_CANONICAL_HML_EVENTS_ENABLED=true\n")
            args = self.kwargs()
            with self.assertRaisesRegex(publisher.Refusal, "feature flag"):
                publisher.preflight(self.release, **args)

    def snapshot(self, runner):
        return publisher._c09_snapshot(self.root, self.api_dropin, self.web_dropin, runner)

    def test_transaction_success_restarts_both_services_checks_all_health_and_never_migrates(self):
        runner = FakeRunner()
        state = self.snapshot(runner)
        backup = self.root / "rollback" / self.commit
        publisher._apply_c09_transaction(self.root, self.target, backup, state, runner,
                                          self.api_dropin, self.web_dropin)
        self.assertEqual(self.current.resolve(), self.target)
        self.assertIn(f"/environments/{self.commit}/bin/uvicorn", self.api_dropin.read_text())
        self.assertEqual(self.web_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.web_dropin)]))
        self.assertEqual([c[0][2] for c in runner.commands if c[0][:2] == ["systemctl", "restart"]],
                         [publisher.SERVICE, publisher.WEB_SERVICE])
        urls = [c[0][-1] for c in runner.commands if c[0][0] == "curl"]
        self.assertEqual(urls, ["http://127.0.0.1:19527/api/v1/healthz",
                                "http://127.0.0.1:19527/api/v1/readyz", "http://127.0.0.1:19526/"])
        self.assertFalse(any(c[0][0] == "alembic" for c in runner.commands))
        self.assertEqual((backup / "rollback-state.json").exists(), True)

    def test_missing_rollback_snapshot_refuses_before_mutation(self):
        runner = FakeRunner()
        state = self.snapshot(runner)
        state["dropins"].pop(str(self.api_dropin))
        with self.assertRaisesRegex(publisher.Refusal, "lacks exact"):
            publisher._apply_c09_transaction(self.root, self.target, self.root / "rollback" / self.commit,
                                              state, runner, self.api_dropin, self.web_dropin)
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertFalse(any(c[0][:2] == ["systemctl", "stop"] for c in runner.commands))

    def test_failure_before_current_swap_restores_exact_service_activity_and_pointer(self):
        runner = FakeRunner(fail_once=["systemctl", "stop", publisher.WEB_SERVICE])
        state = self.snapshot(runner)
        with self.assertRaisesRegex(RuntimeError, "injected"):
            publisher._apply_c09_transaction(self.root, self.target, self.root / "rollback" / self.commit,
                                              state, runner, self.api_dropin, self.web_dropin)
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertEqual(runner.active, {publisher.SERVICE: "active", publisher.WEB_SERVICE: "active"})
        self.assertEqual(self.api_dropin.read_bytes().hex(), state["dropins"][str(self.api_dropin)])

    def test_api_and_web_restart_failures_after_swap_restore_pointer_and_service_state(self):
        for failed_unit in (publisher.SERVICE, publisher.WEB_SERVICE):
            with self.subTest(unit=failed_unit):
                self.current.unlink()
                self.current.symlink_to(os.path.relpath(self.previous, self.root))
                runner = FakeRunner(fail_once=["systemctl", "restart", failed_unit])
                state = self.snapshot(runner)
                with self.assertRaisesRegex(RuntimeError, "injected"):
                    publisher._apply_c09_transaction(self.root, self.target, self.root / "rollback" / (self.commit + ("1" if failed_unit == publisher.WEB_SERVICE else "0")),
                                                      state, runner, self.api_dropin, self.web_dropin)
                self.assertEqual(self.current.resolve(), self.previous)
                self.assertEqual(os.readlink(self.current), state["current_link"])
                self.assertEqual(runner.active, {publisher.SERVICE: "active", publisher.WEB_SERVICE: "active"})
                self.assertEqual(self.api_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.api_dropin)]))

    def test_rollback_requires_snapshot_then_restores_current_and_service_states(self):
        runner = FakeRunner()
        with self.assertRaisesRegex(publisher.Refusal, "snapshot is unavailable"):
            publisher._rollback_c09_transaction(self.root, self.root / "missing", runner,
                                               self.api_dropin, self.web_dropin)
        state = self.snapshot(runner)
        backup = self.root / "rollback" / self.commit
        backup.mkdir(parents=True)
        (backup / "rollback-state.json").write_text(json.dumps(state))
        self.current.unlink()
        self.current.symlink_to(self.target)
        self.api_dropin.write_text("[Service]\nExecStart=\nExecStart=" +
                                   str(self.target_environment / "bin/uvicorn") +
                                   " app.product_entrypoint:app --host 127.0.0.1 --port 19527\n")
        publisher._rollback_c09_transaction(self.root, backup, runner, self.api_dropin, self.web_dropin)
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertEqual(os.readlink(self.current), state["current_link"])
        self.assertEqual(runner.active, {publisher.SERVICE: "active", publisher.WEB_SERVICE: "active"})
        self.assertEqual(self.api_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.api_dropin)]))

    def test_public_apply_and_rollback_remain_disabled_without_host_recovery_proof(self):
        self.assertFalse(publisher.TRANSACTION_ACTIONS_ENABLED)
        self.assertIn("exact effective systemd", publisher.DISABLED_ACTION_REASON)
        runner = FakeRunner()
        with self.assertRaisesRegex(publisher.Refusal, "apply is disabled"):
            publisher.apply(self.release, runner=runner)
        with self.assertRaisesRegex(publisher.Refusal, "rollback is disabled"):
            publisher.rollback(self.commit, runner=runner)
        self.assertEqual(runner.commands, [])
        self.assertEqual(self.current.resolve(), self.previous)


if __name__ == "__main__":
    unittest.main()
