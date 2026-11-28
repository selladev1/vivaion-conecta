#!/usr/bin/env python3
"""Validate and provision a dedicated Eduzz HML client-credentials app."""
from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

TOKEN_URL = "https://accounts-api.eduzz.com/oauth/token"
API_BASE = "https://api.eduzz.com/myeduzz/v1"
ENV_FILE = Path("/etc/vivaion-conecta-product-hml-eduzz.env")
REQUIRED_PROBES = (
    ("subscriptions", "/subscriptions/__conecta_permission_probe__", {200, 404, 422}),
    ("products", "/products/3161694", {200}),
    ("offers", "/products/3161694/offers", {200}),
)

def _request(opener, url: str, *, token: str | None = None, body: bytes | None = None):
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
            raw = response.read(262144)
            return response.status, raw
    except HTTPError as response:
        return response.code, b""
    except Exception:
        raise RuntimeError("A validação da API Eduzz falhou; detalhes e credenciais foram ocultados") from None


def _write_credentials(client_id: str, client_secret: str) -> None:
    if not ENV_FILE.exists():
        raise RuntimeError("Arquivo de ambiente HML não existe; operação cancelada")
    st = ENV_FILE.stat()
    if st.st_uid != 0 or stat.S_IMODE(st.st_mode) & 0o077:
        raise RuntimeError("Arquivo de ambiente HML não é root-only; operação cancelada")
    updates = {
        "CONECTA_EDUZZ_OAUTH_CLIENT_ID": client_id,
        "CONECTA_EDUZZ_OAUTH_CLIENT_SECRET": client_secret,
    }
    removed = {"CONECTA_EDUZZ_ACCESS_TOKEN", "CONECTA_EDUZZ_TOKEN_EXPIRES_AT"}
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    seen: set[str] = set()
    output: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in removed:
            continue
        if key in updates:
            if key not in seen:
                output.append(f"{key}={updates[key]}")
                seen.add(key)
        else:
            output.append(line)
    for key, value in updates.items():
        if key not in seen:
            output.append(f"{key}={value}")
    fd, temporary = tempfile.mkstemp(prefix=".conecta-eduzz-app-", dir=ENV_FILE.parent, text=True)
    try:
        os.fchmod(fd, 0o600)
        os.fchown(fd, 0, 0)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(output).rstrip("\n") + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, ENV_FILE)
        os.chmod(ENV_FILE, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def main() -> int:
    client_id = getpass.getpass("Client ID do aplicativo Eduzz HML: ").strip()
    client_secret = getpass.getpass("Client secret do aplicativo Eduzz HML: ").strip()
    if not client_id or len(client_id) > 256 or not client_secret or len(client_secret) > 4096:
        raise RuntimeError("Credenciais inválidas")
    opener = build_opener(ProxyHandler({}), HTTPSHandler())
    token_body = json.dumps({
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }).encode("utf-8")
    status, raw = _request(opener, TOKEN_URL, body=token_body)
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise RuntimeError("A Eduzz não retornou uma resposta OAuth válida") from None
    token = payload.get("access_token") if isinstance(payload, dict) else None
    token_type = payload.get("token_type") if isinstance(payload, dict) else None
    if status != 200 or not isinstance(token, str) or not token.strip() or len(token) > 8192:
        raise RuntimeError("A Eduzz não autorizou o aplicativo")
    if token_type and str(token_type).lower() != "bearer":
        raise RuntimeError("A Eduzz retornou um tipo de token incompatível")
    probe_results = {}
    for label, path, accepted in REQUIRED_PROBES:
        probe_status, probe_raw = _request(opener, API_BASE + path, token=token)
        if probe_status not in accepted:
            raise RuntimeError(f"Aplicativo sem acesso de leitura necessário: escopo {label} não validado (HTTP {probe_status})")
        if label == "products":
            try:
                product = json.loads(probe_raw)
            except (ValueError, UnicodeDecodeError):
                raise RuntimeError("Resposta de produto Eduzz inválida; credenciais não foram salvas") from None
            if not isinstance(product, dict) or str(product.get("id")) != "3161694":
                raise RuntimeError("A Eduzz não confirmou o produto Conecta 3161694; credenciais não foram salvas")
        if label == "offers":
            try:
                offers = json.loads(probe_raw)
            except (ValueError, UnicodeDecodeError):
                raise RuntimeError("Resposta de ofertas Eduzz inválida; credenciais não foram salvas") from None
            if isinstance(offers, dict) and isinstance(offers.get("data"), list):
                offers = offers["data"]
            elif isinstance(offers, dict) and isinstance(offers.get("items"), list):
                offers = offers["items"]
            if not isinstance(offers, list) or len(offers) > 1000:
                raise RuntimeError("A Eduzz não retornou a lista de ofertas esperada")
        probe_results[label] = probe_status

    _write_credentials(client_id, client_secret)
    restart = subprocess.run(["systemctl", "restart", "vivaion-conecta-product-hml-api.service"], check=False, capture_output=True)
    if restart.returncode != 0:
        raise RuntimeError("Credenciais salvas no arquivo root-only, mas a API HML não reiniciou")
    ready = False
    for _ in range(20):
        active = subprocess.run(["systemctl", "is-active", "--quiet", "vivaion-conecta-product-hml-api.service"], check=False)
        readiness = subprocess.run(["curl", "--max-time", "3", "-fsS", "http://127.0.0.1:8089/api/v1/readyz"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if active.returncode == 0 and readiness.returncode == 0:
            ready = True
            break
        time.sleep(1)
    if not ready:
        raise RuntimeError("Credenciais salvas, mas a API HML não passou no readiness check")
    print("Aplicativo Eduzz HML validado e credenciais instaladas em arquivo root-only.")
    print("Leituras testadas sem exibir dados: subscriptions=" + str(probe_results["subscriptions"]) + ", product_3161694=" + str(probe_results["products"]) + ", offers=" + str(probe_results["offers"]) + ".")
    print("API Conecta HML reiniciada e saudável; nenhuma cobrança foi realizada.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
