#!/usr/bin/env python3
"""Fail-closed checks for the disabled, non-secret R198 Area/Product overlays."""
from pathlib import Path
import argparse
import sys

ROOT = Path(__file__).resolve().parent
FORBIDDEN_HOSTS = (
    "areadoaluno.vivaion.com.br",
    "conecta.vivaion.com.br",
    "app.vivaion.com.br",
)


def parse(path: Path) -> dict[str, str]:
    values = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise SystemExit(f"invalid_environment_line:{path.name}")
        key, value = line.split("=", 1)
        if key in values:
            raise SystemExit(f"duplicate_environment_key:{path.name}:{key}")
        values[key] = value
    return values


def require(values: dict[str, str], expected: dict[str, str], name: str) -> None:
    for key, value in expected.items():
        if values.get(key) != value:
            raise SystemExit(f"candidate_overlay_mismatch:{name}:{key}")


def validate(root: Path) -> None:
    expected_files = {"area-hml.env.example", "product-hml.env.example", "validate_overlays.py"}
    actual_files = {path.name for path in root.iterdir() if path.is_file()}
    if actual_files != expected_files:
        raise SystemExit("unexpected_overlay_files_or_signup_overlay_present")
    area_path = root / "area-hml.env.example"
    product_path = root / "product-hml.env.example"
    area = parse(area_path)
    product = parse(product_path)
    for path in (area_path, product_path):
        if "signup" in path.name.lower():
            raise SystemExit(f"signup_overlay_forbidden:{path.name}")
        for key, value in parse(path).items():
            if "SECRET" in key and value:
                raise SystemExit(f"secret_value_forbidden:{path.name}:{key}")
    for path in (area_path, product_path):
        text = path.read_text(encoding="utf-8").lower()
        if any(host in text for host in FORBIDDEN_HOSTS):
            raise SystemExit(f"production_host_found:{path.name}")
        if "signup" in text:
            raise SystemExit(f"signup_overlay_forbidden:{path.name}")

    require(area, {
        "VIVAION_AREA_OIDC_ENABLED": "0",
        "VIVAION_IDENTITY_ISSUER": "https://conecta-hml.vivaion.com.br/identity",
        "VIVAION_AREA_OIDC_CLIENT_ID": "vivaion-area-hml-nocpf-r198",
        "VIVAION_AREA_OIDC_REDIRECT_URI": "https://conecta-hml.vivaion.com.br/auth/vivaion/callback",
        "VIVAION_AREA_OIDC_POST_LOGOUT_REDIRECT_URI": "https://conecta-hml.vivaion.com.br/auth/vivaion/logout-callback",
        "VIVAION_AREA_OIDC_CALLBACK_HOST": "conecta-hml.vivaion.com.br",
        "VIVAION_CONECTA_HOST": "conecta-hml.vivaion.com.br",
        "VIVAION_CONECTA_START_URL": "https://conecta-hml.vivaion.com.br/api/v1/auth/vivaion/start",
        "VIVAION_AREA_OIDC_ROLLOUT": "allowlist",
        "VIVAION_AREA_OIDC_USER_ALLOWLIST": "",
        "VIVAION_AREA_OIDC_CPF_MATCH_ENABLED": "0",
        "VIVAION_AREA_OIDC_CPF_MATCH_INDEX_READY": "0",
    }, "area")
    require(product, {
        "APP_ENV": "staging",
        "APP_ORIGINS": "https://conecta-hml.vivaion.com.br",
        "VIVAION_OIDC_ENABLED": "0",
        "VIVAION_IDENTITY_ISSUER": "https://conecta-hml.vivaion.com.br/identity",
        "VIVAION_OIDC_CLIENT_ID": "vivaion-conecta-hml-nocpf-r198",
        "VIVAION_OIDC_REDIRECT_URI": "https://conecta-hml.vivaion.com.br/api/v1/auth/vivaion/callback",
        "VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI": "https://conecta-hml.vivaion.com.br/api/v1/auth/vivaion/logout-callback",
        "VIVAION_OIDC_CPF_MATCH_ENABLED": "0",
        "VIVAION_IDENTITY_CPF_MATCH_INDEX_READY": "0",
        "VIVAION_OIDC_AUTO_PROVISION_ENABLED": "0",
    }, "product")

    for values, key, path in (
        (area, "VIVAION_AREA_OIDC_CLIENT_ID", area_path),
        (product, "VIVAION_OIDC_CLIENT_ID", product_path),
    ):
        if not values[key].endswith("-nocpf-r198"):
            raise SystemExit(f"unexpected_client_scope:{path.name}")
        content = path.read_text(encoding="utf-8")
        if ".env" not in content or "client-secrets.env" not in content:
            raise SystemExit(f"secret_file_reference_missing:{path.name}")

    print("candidate_overlays=valid; oidc_disabled; empty_area_allowlist; cpf_match_index_autoprovision_off; hml_hosts_only; signup_overlay_absent; no_secrets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    validate(args.root)
