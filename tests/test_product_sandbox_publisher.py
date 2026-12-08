from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import shutil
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
        self.unit_files = {}

    def __call__(self, command, **kwargs):
        command = list(command)
        self.commands.append((command, kwargs))
        if self.fail_once == command:
            self.fail_once = None
            raise RuntimeError("injected fixture failure")
        if command[:2] == ["systemctl", "show"]:
            unit, prop = command[2], command[3].split("=", 1)[1]
            if prop == "UnitFileState":
                value = self.enable[unit]
            elif prop == "ActiveState":
                value = self.active[unit]
            else:
                unit_file, dropin = self.unit_files[unit]
                text = unit_file.read_text() + "\n" + dropin.read_text()
                if prop == "FragmentPath": value = str(unit_file)
                elif prop == "DropInPaths": value = str(dropin)
                elif prop == "ExecStart":
                    execs = []
                    for line in text.splitlines():
                        if line == "ExecStart=": execs.clear()
                        elif line.startswith("ExecStart="): execs.append(line.split("=", 1)[1])
                    value = "{ path=" + execs[-1] + " ; }"
                elif prop == "WorkingDirectory": value = next(x.split("=", 1)[1] for x in text.splitlines() if x.startswith("WorkingDirectory="))
                elif prop == "Environment":
                    envs = []
                    for line in text.splitlines():
                        if line == "Environment=": envs.clear()
                        elif line.startswith("Environment="): envs.append(line.split("=", 1)[1])
                    value = " ".join(envs)
                elif prop == "EnvironmentFiles": value = " ".join(x.split("=", 1)[1] for x in text.splitlines() if x.startswith("EnvironmentFile="))
                else: value = ""
            return types.SimpleNamespace(returncode=0, stdout=value + "\n")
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
        if command[:3] == ["python3.12", "-m", "venv"]:
            path = Path(command[3]); (path / "bin").mkdir(parents=True, exist_ok=True)
            (path / "bin/python").write_text("fixture")
            (path / "bin/uvicorn").write_text("fixture")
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
            "ExecStart=/usr/bin/env APP_ENV=staging SMTP_PASSWORD=fixture-secret APP_PUBLIC_URL=https://127.0.0.1:19525 APP_ORIGINS=https://127.0.0.1:19525 " + str(self.environment / "bin/uvicorn") +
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
        shutil.copytree(self.release, self.target, dirs_exist_ok=True)
        self.target_environment = self.root / "environments" / self.commit
        self.state_runner = FakeRunner()
        self.state_runner.unit_files = {publisher.SERVICE: (self.api, self.api_dropin),
                                        publisher.WEB_SERVICE: (self.web, self.web_dropin)}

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

    def test_preflight_rejects_api_venv_not_matching_current_release(self):
        original = self.api.read_text()
        self.api.write_text(original.replace(self.previous.name, "2" * 40))
        wrong_environment = self.root / "environments" / ("2" * 40)
        (wrong_environment / "bin").mkdir(parents=True)
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with self.assertRaisesRegex(publisher.Refusal, "venv does not match"):
                publisher.preflight(self.release, **self.kwargs())

    def test_preflight_only_allows_the_inspected_legacy_hml_origin_on_exact_active_release(self):
        legacy = self.releases / publisher.LEGACY_ACTIVE_COMMIT
        (legacy / "web").mkdir(parents=True)
        runtime = self.root / "environments" / publisher.LEGACY_ACTIVE_COMMIT / "bin"
        runtime.mkdir(parents=True)
        (runtime / "uvicorn").write_text("fixture")
        self.current.unlink()
        self.current.symlink_to(os.path.relpath(legacy, self.root))
        command = self.api.read_text().replace(self.previous.name, publisher.LEGACY_ACTIVE_COMMIT)
        command = command.replace(publisher.LOCAL_ORIGIN, publisher.LEGACY_ACTIVE_ORIGIN)
        self.api.write_text(command)
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            manifest, _, _, _ = publisher.preflight(self.release, **self.kwargs())
        self.assertEqual(manifest["source_commit"], self.commit)
        self.api.write_text(self.api.read_text().replace(publisher.LEGACY_ACTIVE_ORIGIN, "https://attacker.invalid"))
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with self.assertRaisesRegex(publisher.Refusal, "unrecognized application origin"):
                publisher.preflight(self.release, **self.kwargs())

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
        runner.unit_files = {publisher.SERVICE: (self.api, self.api_dropin),
                             publisher.WEB_SERVICE: (self.web, self.web_dropin)}
        return publisher._c09_snapshot(self.root, self.api_dropin, self.web_dropin, runner)

    def test_rollback_snapshot_does_not_persist_effective_exec_environment(self):
        state = self.snapshot(self.state_runner)
        self.assertNotIn("effective_units", state)
        self.assertNotIn("fixture-secret", json.dumps(state))

    def test_transaction_success_restarts_both_services_checks_all_health_and_never_migrates(self):
        from unittest.mock import patch
        runner = FakeRunner()
        state = self.snapshot(runner)
        backup = self.root / "rollback" / self.commit
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            publisher._apply_c09_transaction(self.root, self.target, backup, state, runner,
                                              self.api_dropin, self.web_dropin)
        self.assertEqual(self.current.resolve(), self.target)
        self.assertIn(f"/environments/{self.commit}/bin/uvicorn", self.api_dropin.read_text())
        self.assertEqual(self.web_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.web_dropin)]))
        self.assertIn(f"APP_PUBLIC_URL={publisher.LOCAL_ORIGIN}", self.api_dropin.read_text())
        self.assertIn(f"APP_ORIGINS={publisher.LOCAL_ORIGIN}", self.api_dropin.read_text())
        effective_exec = publisher._systemd_property(runner, publisher.SERVICE, "ExecStart")
        self.assertNotIn("conecta-hml.vivaion.com.br", effective_exec)
        self.assertIn(f"APP_PUBLIC_URL={publisher.LOCAL_ORIGIN}", effective_exec)
        psql = next(kwargs for command, kwargs in runner.commands if command[0] == "psql")
        self.assertEqual(psql["env"]["PGUSER"], "fixture")
        self.assertEqual(psql["env"]["PGPASSWORD"], "fixture-only")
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
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                publisher._apply_c09_transaction(self.root, self.target, self.root / "rollback" / self.commit,
                                                  state, runner, self.api_dropin, self.web_dropin)
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertEqual(runner.active, {publisher.SERVICE: "active", publisher.WEB_SERVICE: "active"})
        self.assertEqual(self.api_dropin.read_bytes().hex(), state["dropins"][str(self.api_dropin)])

    def test_current_swap_failure_restores_exact_current_and_origin_bytes(self):
        runner = FakeRunner()
        state = self.snapshot(runner)
        original_swap = publisher._atomic_current
        calls = 0

        def fail_candidate_swap(root, target, suffix):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("injected current swap failure")
            return original_swap(root, target, suffix)

        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with patch.object(publisher, "_atomic_current", side_effect=fail_candidate_swap):
                with self.assertRaisesRegex(RuntimeError, "current swap failure"):
                    publisher._apply_c09_transaction(self.root, self.target, self.root / "rollback" / self.commit,
                                                      state, runner, self.api_dropin, self.web_dropin)
        self.assertEqual(os.readlink(self.current), state["current_link"])
        self.assertEqual(self.api_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.api_dropin)]))
        self.assertEqual(self.web_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.web_dropin)]))
        self.assertEqual(runner.active, {publisher.SERVICE: "active", publisher.WEB_SERVICE: "active"})

    def test_api_and_web_restart_failures_after_swap_restore_pointer_and_service_state(self):
        for failed_unit in (publisher.SERVICE, publisher.WEB_SERVICE):
            with self.subTest(unit=failed_unit):
                self.current.unlink()
                self.current.symlink_to(os.path.relpath(self.previous, self.root))
                if self.target_environment.exists():
                    publisher._remove_tree(self.target_environment)
                runner = FakeRunner(fail_once=["systemctl", "restart", failed_unit])
                state = self.snapshot(runner)
                with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
                    with self.assertRaisesRegex(RuntimeError, "injected"):
                        publisher._apply_c09_transaction(self.root, self.target, self.root / "rollback" / (self.commit + ("1" if failed_unit == publisher.WEB_SERVICE else "0")),
                                                          state, runner, self.api_dropin, self.web_dropin)
                self.assertEqual(self.current.resolve(), self.previous)
                self.assertEqual(os.readlink(self.current), state["current_link"])
                self.assertEqual(runner.active, {publisher.SERVICE: "active", publisher.WEB_SERVICE: "active"})
                self.assertEqual(self.api_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.api_dropin)]))
                restored = [c[0][2] for c in runner.commands if c[0][:2] == ["systemctl", "restart"]]
                self.assertEqual(restored[-2:], [publisher.SERVICE, publisher.WEB_SERVICE])

    def test_candidate_venv_setup_failure_happens_before_mutation(self):
        runner = FakeRunner(fail_once=["python3.12", "-m", "venv", str(self.target_environment)])
        state = self.snapshot(runner)
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                publisher._apply_c09_transaction(self.root, self.target, self.root / "rollback" / self.commit,
                                                  state, runner, self.api_dropin, self.web_dropin)
        self.assertEqual(self.current.resolve(), self.previous)
        self.assertEqual(self.api_dropin.read_bytes().hex(), state["dropins"][str(self.api_dropin)])
        self.assertFalse((self.root / "rollback" / self.commit).exists())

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

    def test_explicit_rollback_after_success_restores_exact_origins_and_dropins(self):
        runner = FakeRunner()
        state = self.snapshot(runner)
        backup = self.root / "rollback" / self.commit
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            publisher._apply_c09_transaction(self.root, self.target, backup, state, runner,
                                              self.api_dropin, self.web_dropin)
        self.assertIn(f"APP_ORIGINS={publisher.LOCAL_ORIGIN}", self.api_dropin.read_text())
        publisher._rollback_c09_transaction(self.root, backup, runner, self.api_dropin, self.web_dropin)
        self.assertEqual(os.readlink(self.current), state["current_link"])
        self.assertEqual(self.api_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.api_dropin)]))
        self.assertEqual(self.web_dropin.read_bytes(), bytes.fromhex(state["dropins"][str(self.web_dropin)]))
        self.assertEqual(runner.active, {publisher.SERVICE: "active", publisher.WEB_SERVICE: "active"})
        restarted = [c[0][2] for c in runner.commands if c[0][:2] == ["systemctl", "restart"]]
        self.assertEqual(restarted[-2:], [publisher.SERVICE, publisher.WEB_SERVICE])

    def test_local_c09_transaction_actions_are_enabled_for_the_pinned_target(self):
        self.assertTrue(publisher.TRANSACTION_ACTIONS_ENABLED)
        self.assertEqual(publisher.EXPECTED_SCHEMA_REVISION, "0044_cpf_match_fingerprint")
        self.assertEqual(publisher.DB_HOST, "127.0.0.1")
        self.assertEqual(publisher.DB_PORT, 55432)
        self.assertEqual(publisher.API_PORT, 19527)
        self.assertEqual(publisher.WEB_PORT, 19526)

    def test_product_startup_and_readiness_sources_are_read_only(self):
        repository = Path(__file__).resolve().parents[1]
        product_app = (repository / "app/product_app.py").read_text()
        entrypoint = (repository / "app/product_entrypoint.py").read_text()
        readiness = (repository / "app/services/readiness.py").read_text()
        self.assertIn("migrations are operator-run and tables are never auto-created", product_app)
        self.assertNotIn("@app.on_event", product_app)
        self.assertNotIn("lifespan=", product_app)
        self.assertNotIn("@application.on_event", entrypoint)
        self.assertNotIn("lifespan=", entrypoint)
        self.assertIn('connection.execute(text("SELECT 1"))', product_app)
        self.assertIn("database_schema_ready(product_engine, expected_revisions)", product_app)
        self.assertIn('connection.execute(text("SELECT version_num FROM alembic_version"))', readiness)
        self.assertNotIn("command.upgrade", readiness)


if __name__ == "__main__":
    unittest.main()
