#!/usr/bin/env python3
"""Validate the existing Eduzz HML application's read and write scopes.

This check reads the root-only service environment, obtains a short-lived
token, performs read-only catalog probes and validates the write endpoint with
an empty batch. It never submits a contract ID, changes a contract, changes the
environment file, or restarts a service. It never prints credentials or
provider response bodies.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

TOKEN_URL = "https://accounts-api.eduzz.com/oauth/token"
API_BASE = "https://api.eduzz.com/myeduzz/v1"
ENV_FILE = Path("/etc/vivaion-conecta-product-hml-eduzz.env")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_environment() -> dict[str, str]:
    metadata = ENV_FILE.stat()
    if metadata.st_uid != 0 or stat.S_IMODE(metadata.st_mode) & 0o077:
        raise RuntimeError("O arquivo de ambiente HML não está protegido como root-only")
    values: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if not line or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def _request(opener, url: str, *, body: bytes | None = None, token: str | None = None) -> tuple[int, bytes]:
    headers = {"Accept": "application/json"}
    method = "GET"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        method = "POST"
        headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with opener.open(request, timeout=12) as response:
            return response.status, response.read(262144)
    except HTTPError as response:
        return response.code, b""
    except Exception:
        raise RuntimeError("A validação Eduzz falhou; detalhes e credenciais foram ocultados") from None


def main() -> int:
    if os.geteuid() != 0:
        raise RuntimeError("Execute com sudo; nenhum segredo será exibido")
    values = _read_environment()
    client_id = values.get("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "").strip()
    client_secret = values.get("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError("O aplicativo Eduzz compartilhado não está configurado no HML")

    opener = build_opener(ProxyHandler({}), HTTPSHandler(), _NoRedirect())
    token_body = json.dumps({
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }).encode("utf-8")
    token_status, raw = _request(opener, TOKEN_URL, body=token_body)
    try:
        token_payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        token_payload = {}
    token = token_payload.get("access_token") if isinstance(token_payload, dict) else None
    if token_status != 200 or not isinstance(token, str) or not token.strip() or len(token) > 8192:
        raise RuntimeError(f"OAuth Eduzz não emitiu token válido (HTTP {token_status})")

    product_status, _ = _request(opener, f"{API_BASE}/products/3161694", token=token)
    subscription_params = urlencode({
        "page": 1,
        "startDate": "2026-11-28T00:00:00Z",
        "endDate": "2026-11-30T23:59:59Z",
        "filterBy": "creation",
    })
    subscription_status, _ = _request(
        opener, f"{API_BASE}/subscriptions?{subscription_params}", token=token,
    )
    if product_status != 200 or subscription_status != 200:
        raise RuntimeError(
            f"Escopos de leitura não confirmados (produto HTTP {product_status}; assinatura HTTP {subscription_status})"
        )

    cancel_body = json.dumps({
        "subscriptions": [],
        "cancelReason": "Conecta HML permission probe; lote vazio",
    }).encode("utf-8")
    write_status, _ = _request(
        opener, f"{API_BASE}/subscriptions/bulk-cancel", body=cancel_body, token=token,
    )
    if write_status not in {202, 422}:
        raise RuntimeError(f"Escopo myeduzz_subscriptions_write não confirmado (HTTP {write_status})")

    print("Aplicativo Eduzz HML: OAuth válido; leitura e escrita autorizadas.")
    print(f"Leitura do produto: HTTP {product_status}; consulta de assinaturas: HTTP {subscription_status}.")
    print(f"Endpoint de escrita respondeu HTTP {write_status} para lote vazio; nenhum contrato foi enviado.")
    print("Arquivo de ambiente e serviços em execução não foram modificados.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as error:
        print(str(error), file=__import__("sys").stderr)
        raise SystemExit(1)
