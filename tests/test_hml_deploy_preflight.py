import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "ops" / "check-product-hml-target.sh"
DEPLOY = ROOT / "ops" / "deploy-product-hml.sh"
DOMAIN = "conecta-hml.vivaion.com.br"
ORIGIN = f"https://{DOMAIN}/"


class ProductHmlPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bin = Path(self.temp.name) / "bin"
        self.bin.mkdir()
        fake_curl = self.bin / "curl"
        fake_curl.write_text(
            "#!/bin/sh\n"
            "for url do :; done\n"
            "case \"$url\" in\n"
            "  https://conecta-hml.vivaion.com.br/)\n"
            "    status=\"${FAKE_ROOT_STATUS:-200}\"; effective=\"${FAKE_ROOT_EFFECTIVE:-https://conecta-hml.vivaion.com.br/}\"; redirect=\"${FAKE_ROOT_REDIRECT:-}\" ;;\n"
            "  */Login) status=\"${FAKE_LOGIN_STATUS:-200}\"; effective=\"$url\"; redirect=\"${FAKE_LOGIN_REDIRECT:-}\" ;;\n"
            "  */conecta/) status=\"${FAKE_CONECTA_STATUS:-200}\"; effective=\"$url\"; redirect=\"${FAKE_CONECTA_REDIRECT:-}\" ;;\n"
            "  */api/v1/healthz) status=\"${FAKE_API_HEALTH_STATUS:-200}\"; effective=\"$url\"; redirect=\"${FAKE_API_HEALTH_REDIRECT:-}\" ;;\n"
            "  */api/v1/readyz) status=\"${FAKE_API_READY_STATUS:-200}\"; effective=\"$url\"; redirect=\"${FAKE_API_READY_REDIRECT:-}\" ;;\n"
            "  *) status=404; effective=\"$url\"; redirect=\"\" ;;\n"
            "esac\n"
            "printf '%s|%s|%s' \"$status\" \"$effective\" \"$redirect\"\n"
            "exit \"${FAKE_CURL_EXIT:-0}\"\n"
        )
        fake_curl.chmod(0o755)
        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.bin}:{self.env['PATH']}"

    def tearDown(self):
        self.temp.cleanup()

    def run_helper(self, **values):
        env = self.env.copy()
        env.update(values)
        return subprocess.run([str(HELPER)], env=env, text=True, capture_output=True)

    def test_accepts_healthy_hml_with_internal_area_login_redirect(self):
        result = self.run_helper(
            FAKE_ROOT_STATUS="302",
            FAKE_ROOT_REDIRECT=f"{ORIGIN}Login",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("preflight passed", result.stdout)
        self.assertIn("same-host login redirect", result.stdout)
        self.assertIn("--resolve", HELPER.read_text())
        self.assertIn('--resolve "${DOMAIN}:443:127.0.0.1"', HELPER.read_text())

    def test_accepts_healthy_hml_origin_without_root_redirect(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("preflight passed", result.stdout)

    def test_rejects_redirect_to_production_before_deploy_mutations(self):
        result = self.run_helper(
            FAKE_ROOT_STATUS="308",
            FAKE_ROOT_REDIRECT="https://conecta.vivaion.com.br/",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("https://conecta.vivaion.com.br/", result.stderr)

    def test_rejects_unexpected_same_host_redirect(self):
        result = self.run_helper(
            FAKE_ROOT_STATUS="302",
            FAKE_ROOT_REDIRECT=f"{ORIGIN}register",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("/register", result.stderr)

    def test_rejects_unhealthy_conecta_route(self):
        result = self.run_helper(FAKE_CONECTA_STATUS="503")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("/conecta/", result.stderr)

    def test_rejects_unready_api(self):
        result = self.run_helper(FAKE_API_READY_STATUS="503")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("/api/v1/readyz", result.stderr)

    def test_rejects_invalid_tls_or_unreachable_vhost(self):
        result = self.run_helper(FAKE_CURL_EXIT="60")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("TLS check failed", result.stderr)

    def test_deploy_runs_preflight_before_any_mutating_step(self):
        source = DEPLOY.read_text()
        preflight = source.index('"$SOURCE_DIR/ops/check-product-hml-target.sh"')
        for marker in (
            "npm run check",
            "sudo -u vscdev ln -s",
            'mkdir -m 0755 "$STAGING"',
            "pg_dump --format=custom --create --dbname=vivaion_conecta_hml",
            "alembic -c alembic.ini upgrade head",
        ):
            self.assertLess(preflight, source.index(marker), marker)

    def test_database_backup_is_verified_before_migration_and_rollback_is_automatic(self):
        source = DEPLOY.read_text()
        self.assertLess(source.index("pg_dump --format=custom --create --dbname=vivaion_conecta_hml"), source.index("alembic -c alembic.ini upgrade head"))
        self.assertLess(source.index('pg_restore --list "$BACKUP_DIR/database.dump"'), source.index("alembic -c alembic.ini upgrade head"))
        self.assertIn('"$SOURCE_DIR/ops/rollback-product-hml.sh" "$FULL_SHA"', source)
        self.assertIn("CONECTA_DATABASE_URL='postgresql+psycopg:///vivaion_conecta_hml?host=/var/run/postgresql'", source)

    def test_hml_publisher_never_activates_external_side_effect_timers(self):
        source = DEPLOY.read_text()
        self.assertNotIn("systemctl enable --now vivaion-conecta-product-hml-eduzz-egress.timer", source)
        self.assertNotIn("systemctl enable --now conecta-product-hml-email-outbox.timer", source)
        self.assertNotIn("systemctl start conecta-product-hml-email-outbox.service", source)
        self.assertIn("do not enable email, benefit, subscription or provider-egress jobs", source)
        self.assertIn("conecta-product-hml-benefit-reminders.timer", source)
        self.assertIn("conecta-product-hml-subscription-sync.timer", source)

    def test_rollback_restores_hml_database_before_atomic_release_swap(self):
        rollback = (ROOT / "ops" / "rollback-product-hml.sh").read_text()
        self.assertIn("pg_restore --clean --if-exists --create --exit-on-error --dbname=postgres", rollback)
        self.assertLess(rollback.index("pg_restore --clean"), rollback.index('mv -Tf "$REPO/current.rollback" "$CURRENT"'))
        self.assertIn("dump_sha256", rollback)
        self.assertIn("api_was_active", rollback)
        self.assertIn("web_was_active", rollback)
        self.assertIn("vivaion_conecta_hml", rollback)


if __name__ == "__main__":
    unittest.main()
