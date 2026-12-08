from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import types
import unittest
import stat
from unittest.mock import patch

from ops import publish_product_sandbox as publisher


class FakeRunner:
    def __init__(self, *, healthy=True):
        self.commands = []
        self.healthy = healthy

    def __call__(self, command, **kwargs):
        self.commands.append((command, kwargs))
        if command[0] == "pg_dump":
            Path(command[command.index("--file") + 1]).write_bytes(b"fixture dump")
        if command[0] == "curl":
            return types.SimpleNamespace(returncode=0 if self.healthy else 22,
                                         stdout="200" if self.healthy else "000")
        if command[0] == "pg_restore" and "--list" in command:
            return types.SimpleNamespace(returncode=0)
        return types.SimpleNamespace(returncode=0)


class ProductSandboxPublisherTests(unittest.TestCase):
    def setUp(self):
        self.temp = __import__("tempfile").TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "product-hml-local"
        self.root.mkdir()
        self.releases = self.root / "releases"
        self.releases.mkdir()
        self.previous = self.releases / ("1" * 40)
        self.previous.mkdir()
        (self.root / "current").symlink_to(self.previous)
        self.service = self.base / "conecta-product-api-hml-local.service"
        self.postgres = self.base / "areadoaluno-conecta-sandbox-db.service"
        self.envfile = self.base / "product.env"
        self.envfile.write_text("CONECTA_DATABASE_URL=postgresql+psycopg://fixture:secret@127.0.0.1:55432/conecta_integration_r82\n")
        current = self.root / "current"
        self.service.write_text(
            "[Unit]\nDescription=local sandbox\n[Service]\n"
            "WorkingDirectory=" + str(current) + "\n"
            "EnvironmentFile=" + str(self.envfile) + "\n"
            "Environment=APP_ENV=staging\n"
            "ExecStart=" + str(current / "venv/bin/uvicorn") + " app.product_entrypoint:app --host 127.0.0.1 --port 19527\n"
        )
        self.postgres.write_text("[Service]\nExecStart=/usr/bin/postgres -h 127.0.0.1 -p 55432\n")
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

    def tearDown(self):
        self.temp.cleanup()

    def targets(self):
        return (self.service, self.postgres)

    def test_cli_entrypoint_imports_repository_tools_when_run_as_script(self):
        result = subprocess.run(
            [sys.executable, str(Path(publisher.__file__).resolve()), "--help"],
            cwd=self.base, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("preflight", result.stdout)

    @staticmethod
    def verify_fixture_wheelhouse(_wheelhouse):
        return []

    def test_preflight_pins_local_service_path_database_and_loopback_ports(self):
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            manifest, root, _ = publisher.preflight(
                self.release, service_file=self.service, postgres_file=self.postgres,
                env_reader=lambda _: "postgresql+psycopg://fixture:secret@127.0.0.1:55432/conecta_integration_r82",
            )
        self.assertEqual(manifest["source_commit"], self.commit)
        self.assertEqual(root, self.root)

    def test_preflight_refuses_integrated_hml_ports(self):
        self.service.write_text(self.service.read_text().replace("19527", "19637"))
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with self.assertRaises(publisher.Refusal):
                publisher.preflight(self.release, service_file=self.service, postgres_file=self.postgres,
                                    env_reader=lambda _: "postgresql://fixture:secret@127.0.0.1:55432/conecta_integration_r82")

    def test_preflight_refuses_other_database_and_non_loopback_postgres(self):
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with self.assertRaisesRegex(publisher.Refusal, "database URL"):
                publisher.preflight(self.release, service_file=self.service, postgres_file=self.postgres,
                                    env_reader=lambda _: "postgresql://fixture:secret@127.0.0.1:55432/student_integration_r82")
            self.postgres.write_text("[Service]\nExecStart=/usr/bin/postgres -h 0.0.0.0 -p 55432\n")
            with self.assertRaisesRegex(publisher.Refusal, "PostgreSQL unit"):
                publisher.preflight(self.release, service_file=self.service, postgres_file=self.postgres,
                                    env_reader=lambda _: "postgresql://fixture:secret@127.0.0.1:55432/conecta_integration_r82")

    def test_preflight_refuses_enabled_canonical_event_flag(self):
        self.service.write_text(self.service.read_text() + "Environment=VIVAION_CANONICAL_HML_EVENTS_ENABLED=true\n")
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with self.assertRaisesRegex(publisher.Refusal, "feature flag"):
                publisher.preflight(self.release, service_file=self.service, postgres_file=self.postgres,
                                    env_reader=lambda _: "postgresql://fixture:secret@127.0.0.1:55432/conecta_integration_r82")

    def test_preflight_refuses_dropins_until_they_are_part_of_the_recovery_contract(self):
        dropins = self.service.parent / f"{publisher.SERVICE}.d"
        dropins.mkdir()
        (dropins / "90-c09-hml-local-release.conf").write_text(
            "[Service]\nEnvironment=RELEASE_PIN=fixture\n"
        )
        with patch("tools.bootstrap_offline.verify", self.verify_fixture_wheelhouse):
            with self.assertRaisesRegex(publisher.Refusal, "drop-ins are not allowed"):
                publisher.preflight(
                    self.release, service_file=self.service, postgres_file=self.postgres,
                    env_reader=lambda _: "postgresql://fixture:secret@127.0.0.1:55432/conecta_integration_r82",
                )

    def test_apply_and_rollback_are_disabled_before_any_side_effect(self):
        self.assertFalse(publisher.TRANSACTION_ACTIONS_ENABLED)
        self.assertIn("API and Web unit/drop-in bytes", publisher.DISABLED_ACTION_REASON)
        self.assertIn("environments/<release>", publisher.DISABLED_ACTION_REASON)
        self.assertIn("database schema/snapshot", publisher.DISABLED_ACTION_REASON)
        runner = FakeRunner()
        env_reader = lambda _: "postgresql+psycopg://fixture:secret@127.0.0.1:55432/conecta_integration_r82"
        with self.assertRaisesRegex(publisher.Refusal, "apply is disabled"):
            publisher.apply(self.release, runner=runner, target_files=self.targets(), env_reader=env_reader)
        with self.assertRaisesRegex(publisher.Refusal, "rollback is disabled"):
            publisher.rollback(self.commit, runner=runner, target_files=self.targets(), env_reader=env_reader)
        self.assertEqual(runner.commands, [])
        self.assertEqual((self.root / "current").resolve(), self.previous)


if __name__ == "__main__":
    unittest.main()
