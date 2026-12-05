from pathlib import Path
import sys

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
from build_release import EXPECTED_LOCK_SHA256, requirements_match_lock
import hashlib


def test_release_wheelhouse_covers_exact_runtime_lock() -> None:
    root = Path(__file__).resolve().parents[1]
    assert hashlib.sha256((root / "requirements.lock").read_bytes()).hexdigest() == EXPECTED_LOCK_SHA256
    assert requirements_match_lock(
        root / "requirements.lock",
        root / "vendor/wheels/requirements-offline.txt",
    )


def test_release_wheelhouse_rejects_missing_or_mismatched_runtime_pins(tmp_path: Path) -> None:
    lock = tmp_path / "requirements.lock"
    offline = tmp_path / "requirements-offline.txt"
    lock.write_text("Authlib==1.9.10\ncryptography==50.0.2\n")
    offline.write_text("authlib==1.9.10 --hash=sha256:" + "a" * 64 + "\n")
    assert not requirements_match_lock(lock, offline)
    offline.write_text(
        "authlib==1.9.10 --hash=sha256:" + "a" * 64 + "\n"
        "cryptography==49.0.0 --hash=sha256:" + "b" * 64 + "\n"
    )
    assert not requirements_match_lock(lock, offline)
