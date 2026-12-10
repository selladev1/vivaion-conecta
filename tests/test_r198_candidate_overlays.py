from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
OVERLAYS = ROOT / "ops" / "r198-candidate-overlays"
VALIDATOR = OVERLAYS / "validate_overlays.py"


def copied_overlays(tmp_path: Path) -> Path:
    target = tmp_path / "candidate-overlays"
    shutil.copytree(OVERLAYS, target)
    return target


def run_validator(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(VALIDATOR), "--root", str(root)],
        text=True,
        capture_output=True,
        check=False,
    )


def test_r198_candidate_overlays_are_disabled_and_hml_only():
    result = run_validator(OVERLAYS)
    assert result.returncode == 0, result.stderr
    assert "oidc_disabled" in result.stdout
    assert "empty_area_allowlist" in result.stdout


def test_validator_rejects_production_callback(tmp_path: Path):
    root = copied_overlays(tmp_path)
    area = root / "area-hml.env.example"
    content = area.read_text()
    content = content.replace(
        "https://conecta-hml.vivaion.com.br/auth/vivaion/callback",
        "https://areadoaluno.vivaion.com.br/auth/vivaion/callback",
    )
    area.write_text(content)
    result = run_validator(root)
    assert result.returncode != 0
    assert "production_host_found" in result.stderr


def test_validator_rejects_any_additional_signup_overlay(tmp_path: Path):
    root = copied_overlays(tmp_path)
    (root / "signup.env.example").write_text("VIVAION_OIDC_ENABLED=1\n")
    result = run_validator(root)
    assert result.returncode != 0
    assert "unexpected_overlay_files_or_signup_overlay_present" in result.stderr
