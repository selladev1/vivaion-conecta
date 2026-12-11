import json
from pathlib import Path
import stat

import pytest

from ops.activate_conecta_signup import (
    ActivationOperator,
    IDENTITY_HEALTH,
    PRODUCT_HEALTH,
    PRODUCT_READY,
    PRODUCT_STATUS,
    OperatorError,
)


def _fixture_files(tmp_path: Path):
    identity = tmp_path / "identity.env"
    reviewer = tmp_path / "reviewer.env"
    product = tmp_path / "product.env"
    identity.write_bytes(b"IDENTITY_CPF_MANUAL_REVIEW_ENABLED=1\nSMTP_PASSWORD=synthetic-only\n")
    reviewer.write_bytes(b"IDENTITY_CPF_MANUAL_REVIEW_ENABLED=1\nREVIEWER_TOKEN=synthetic-only\n")
    product.write_bytes(
        b"VIVAION_OIDC_AUTO_PROVISION_ENABLED=0\n"
        b"VIVAION_OIDC_CPF_MATCH_ENABLED=0\n"
        b"VIVAION_IDENTITY_CPF_MATCH_INDEX_READY=0\n"
        b"VIVAION_OIDC_CLIENT_SECRET=synthetic-only\n"
    )
    for path in (identity, reviewer, product):
        path.chmod(0o600)
    return identity, reviewer, product


class FakeRuntime:
    def __init__(self):
        self.commands = []
        self.fail_product_ready = False
        self.signup_available = False
        self.product_path = None

    def run(self, args, **_kwargs):
        self.commands.append(tuple(args))
        if args[:2] == ["systemctl", "restart"] and args[2].endswith("product-prod-api.service"):
            self.signup_available = "VIVAION_OIDC_AUTO_PROVISION_ENABLED=1" in self.product_path.read_text()
        return type("Result", (), {"returncode": 0})()

    def health(self, url):
        if url == IDENTITY_HEALTH:
            return {"ok": True}
        if url == PRODUCT_HEALTH:
            return {"status": "ok"}
        if url == PRODUCT_READY:
            if self.fail_product_ready:
                self.fail_product_ready = False
                raise OperatorError("synthetic readiness failure")
            return {"status": "ready", "schema_current": True}
        if url == PRODUCT_STATUS:
            return {"enabled": True, "signup_available": self.signup_available}
        raise AssertionError(url)


def _operator(tmp_path, runtime):
    identity, reviewer, product = _fixture_files(tmp_path)
    runtime.product_path = product
    operator = ActivationOperator(
        identity_env=identity,
        reviewer_env=reviewer,
        product_env=product,
        journal_path=tmp_path / "journal" / "activation.json",
        runner=runtime.run,
        health_probe=runtime.health,
    )
    return operator, (identity, reviewer, product)


def test_prepare_enable_and_rollback_restore_predecessor_bytes_and_modes(tmp_path):
    runtime = FakeRuntime()
    operator, files = _operator(tmp_path, runtime)
    before = [(path.read_bytes(), stat.S_IMODE(path.stat().st_mode)) for path in files]

    operator.prepare()
    assert b"IDENTITY_CPF_VERIFICATION_MODE=checksum" in files[0].read_bytes()
    assert b"IDENTITY_CPF_MANUAL_REVIEW_ENABLED=0" in files[0].read_bytes()
    assert b"IDENTITY_CPF_MANUAL_REVIEW_ENABLED=0" in files[1].read_bytes()
    product_prepared = files[2].read_text()
    assert "VIVAION_OIDC_VERIFIED_CPF_PROVISIONING_ENABLED=1" in product_prepared
    assert "VIVAION_OIDC_AUTO_PROVISION_ENABLED=0" in product_prepared

    journal = json.loads((tmp_path / "journal" / "activation.json").read_text())
    assert journal["state"] == "prepared"
    assert (tmp_path / "journal" / "activation.json").stat().st_mode & 0o077 == 0

    runtime.signup_available = True
    operator.enable_signup()
    assert "VIVAION_OIDC_AUTO_PROVISION_ENABLED=1" in files[2].read_text()
    journal = json.loads((tmp_path / "journal" / "activation.json").read_text())
    assert journal["state"] == "enabled"

    operator.rollback()
    for path, (contents, mode) in zip(files, before):
        assert path.read_bytes() == contents
        assert stat.S_IMODE(path.stat().st_mode) == mode
    assert json.loads((tmp_path / "journal" / "activation.json").read_text())["state"] == "rolled_back"


def test_reapplying_prepared_stage_is_idempotent_without_restarts(tmp_path):
    runtime = FakeRuntime()
    operator, _files = _operator(tmp_path, runtime)
    operator.prepare()
    initial_commands = list(runtime.commands)

    operator.prepare()

    assert runtime.commands == initial_commands


def test_prepared_signup_enable_is_separate_from_apply(tmp_path):
    runtime = FakeRuntime()
    operator, files = _operator(tmp_path, runtime)

    with pytest.raises(OperatorError, match="must pass --apply"):
        operator.enable_signup()
    assert all(b"AUTO_PROVISION_ENABLED=1" not in path.read_bytes() for path in files)


def test_product_health_failure_compensates_all_predecessor_files(tmp_path):
    runtime = FakeRuntime()
    operator, files = _operator(tmp_path, runtime)
    before = [path.read_bytes() for path in files]
    runtime.fail_product_ready = True

    with pytest.raises(OperatorError, match="synthetic readiness failure"):
        operator.prepare()

    assert [path.read_bytes() for path in files] == before
    assert json.loads((tmp_path / "journal" / "activation.json").read_text())["state"] == "rolled_back"


def test_rollback_refuses_external_drift_before_restoring_any_file(tmp_path):
    runtime = FakeRuntime()
    operator, files = _operator(tmp_path, runtime)
    operator.prepare()
    files[2].write_bytes(files[2].read_bytes() + b"EXTERNAL_CHANGE=1\n")
    identity_after_drift = files[0].read_bytes()

    with pytest.raises(OperatorError, match="external configuration drift"):
        operator.rollback()

    assert files[0].read_bytes() == identity_after_drift
    assert b"EXTERNAL_CHANGE=1" in files[2].read_bytes()


def test_apply_refuses_nonzero_legacy_gates_without_writing(tmp_path):
    runtime = FakeRuntime()
    operator, files = _operator(tmp_path, runtime)
    files[2].write_bytes(files[2].read_bytes().replace(
        b"VIVAION_OIDC_CPF_MATCH_ENABLED=0", b"VIVAION_OIDC_CPF_MATCH_ENABLED=1",
    ))
    before = [path.read_bytes() for path in files]

    with pytest.raises(OperatorError, match="precondition failed"):
        operator.prepare()

    assert [path.read_bytes() for path in files] == before
    assert not operator.journal_path.exists()


def test_env_rewrite_updates_duplicate_assignments_and_preserves_other_values():
    from ops.activate_conecta_signup import _set_env_values

    updated = _set_env_values(
        b"# keep\nIDENTITY_CPF_MANUAL_REVIEW_ENABLED=1\nIDENTITY_CPF_MANUAL_REVIEW_ENABLED=0\nSECRET=do-not-log\n",
        {"IDENTITY_CPF_MANUAL_REVIEW_ENABLED": "0"},
    )
    assert updated.count(b"IDENTITY_CPF_MANUAL_REVIEW_ENABLED=0") == 2
    assert b"# keep\n" in updated and b"SECRET=do-not-log\n" in updated
