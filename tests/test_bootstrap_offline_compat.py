import platform
import sys

from tools.bootstrap_offline import compatible


def test_accepts_universal_authlib_wheel():
    assert compatible("authlib-1.9.10-py2.py3-none-any.whl")


def test_accepts_current_python_linux_wheel():
    machine = platform.machine().lower().replace("-", "_")
    assert compatible(f"cryptography-50.0.2-cp{sys.version_info.major}{sys.version_info.minor}-abi3-manylinux_2_34_{machine}.whl")


def test_accepts_earlier_cp_abi3_wheel_on_current_python():
    if sys.version_info.major != 3 or sys.version_info.minor < 11 or platform.system() != "Linux":
        return
    machine = platform.machine().lower().replace("-", "_")
    assert compatible(f"cryptography-50.0.2-cp311-abi3-manylinux_2_34_{machine}.whl")


def test_rejects_future_python_and_wrong_arch_abi3_wheels():
    machine = platform.machine().lower().replace("-", "_")
    assert not compatible(f"cryptography-50.0.2-cp999-abi3-manylinux_2_34_{machine}.whl")
    assert not compatible("cryptography-50.0.2-cp311-abi3-manylinux_2_34_aarch64.whl")
