#!/usr/bin/env python3
"""Validate and provision a dedicated Eduzz HML subscription-write app.

The scope probe uses a deliberately nonexistent subscription identifier and
never targets or changes a real contract. Reactivation remains disabled.
"""
from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

TOKEN_URL = "https://accounts-api.eduzz.com/oauth/token"
PROBE_URL = "https://api.eduzz.com/myeduzz/v1/subscriptions/__conecta_permission_probe__/reactivate"
ENV_FILE = Path("/etc/vivaion-conecta-product-hml-eduzz.env")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_environment() -> tuple[list[str], dict[str, str]]:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    values: dict[str, str] = {}
    for line in lines:
        if line and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"").strip("'")
    return lines, values


def _token(opener, client_id: str, client_secret: str) -> str:
    body = json.dumps({
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }).encode("utf-8")
    request = Request(TOKEN_URL, data=body, headers={
        "Accept": "application/json", "Content-Type": "application/json",
    }, method="POST")
    try:
        with opener.open(request, timeout=12) as response:
            status, raw = response.status, response.read(262144)
    except HTTPError as response:
        status, raw = response.code, b""
    except Exception:
        raise RuntimeError("A autenticação OAuth Eduzz falhou; credenciais ocultadas") from None
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        payload = {}
    token = payload.get("access_token") if isinstance(payload, dict) else None
    token_type = payload.get("token_type") if isinstance(payload, dict) else None
    if status != 200 or not isinstance(token, str) or not token.strip() or len(token) > 8192:
        raise RuntimeError("A Eduzz não autorizou o aplicativo OAuth de escrita")
    if token_type and str(token_type).lower() != "bearer":
        raise RuntimeError("A Eduzz retornou tipo de token incompatível")
    return token.strip()


def _probe_write_scope(opener, token: str) -> int:
    request = Request(PROBE_URL, data=b"{}", headers={
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }, method="POST")
    try:
        with opener.open(request, timeout=12) as response:
            status = response.status
    except HTTPError as response:
        status = response.code
    except Exception:
        raise RuntimeError("Não foi possível validar o escopo de escrita Eduzz") from None
    # The path uses a reserved, nonexistent identifier. Only resource/schema
    # rejection proves the request passed authentication; success is unexpected.
    if status not in {404, 422}:
        raise RuntimeError(f"Escopo myeduzz_subscriptions_write não validado (HTTP {status})")
    return status


def _write_credentials(client_id: str, client_secret: str) -> None:
    st = ENV_FILE.stat()
    if st.st_uid != 0 or stat.S_IMODE(st.st_mode) & 0o077:
        raise RuntimeError("Arquivo de ambiente HML não é root-only; operação cancelada")
    lines, values = _read_environment()
    if values.get("CONECTA_EDUZZ_OAUTH_CLIENT_ID") == client_id:
        raise RuntimeError("Use um aplicativo separado do app OAuth de leitura")
    updates = {
        "CONECTA_EDUZZ_WRITE_OAUTH_CLIENT_ID": client_id,
        "CONECTA_EDUZZ_WRITE_OAUTH_CLIENT_SECRET": client_secret,
        # Installing write credentials must never turn on a charge-capable flow.
        "CONECTA_EDUZZ_REACTIVATION_ENABLED": "false",
    }
    keys = set(updates)
    output: list[str] = []
    seen: set[str] = set()
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key == "CONECTA_EDUZZ_WRITE_ACCESS_TOKEN":
            continue
        if key in keys:
            if key not in seen:
                output.append(f"{key}={updates[key]}")
                seen.add(key)
        else:
            output.append(line)
    for key, value in updates.items():
        if key not in seen:
            output.append(f"{key}={value}")
    fd, temporary = tempfile.mkstemp(prefix=".conecta-eduzz-write-app-", dir=ENV_FILE.parent, text=True)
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
    if os.geteuid() != 0:
        raise RuntimeError("Execute esta ferramenta com sudo; nenhum segredo será exibido")
    if not ENV_FILE.exists():
        raise RuntimeError("Arquivo de ambiente HML não existe; operação cancelada")
    _, existing = _read_environment()
    if existing.get("CONECTA_EDUZZ_WRITE_OAUTH_CLIENT_ID") or existing.get("CONECTA_EDUZZ_WRITE_OAUTH_CLIENT_SECRET"):
        raise RuntimeError("Já há app OAuth de escrita configurado; use o procedimento de rotação")
    client_id = getpass.getpass("Client ID do aplicativo separado de escrita Eduzz HML: ").strip()
    client_secret = getpass.getpass("Client secret do aplicativo Eduzz HML: ").strip()
    if not client_id or len(client_id) > 256 or not client_secret or len(client_secret) > 4096:
        raise RuntimeError("Credenciais inválidas")
    opener = build_opener(ProxyHandler({}), HTTPSHandler(), _NoRedirect())
    token = _token(opener, client_id, client_secret)
    probe_status = _probe_write_scope(opener, token)
    _write_credentials(client_id, client_secret)
    restart = subprocess.run(["systemctl", "restart", "vivaion-conecta-product-hml-api.service"], check=False, capture_output=True)
    if restart.returncode != 0:
        raise RuntimeError("Credenciais salvas em arquivo root-only, mas a API HML não reiniciou")
    active = subprocess.run(["systemctl", "is-active", "--quiet", "vivaion-conecta-product-hml-api.service"], check=False)
    ready = subprocess.run(["curl", "--max-time", "4", "-fsS", "http://127.0.0.1:8089/api/v1/readyz"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if active.returncode != 0 or ready.returncode != 0:
        raise RuntimeError("Credenciais gravadas, mas a API HML não passou no readiness check")
    print("App OAuth Eduzz de escrita validado e instalado em arquivo root-only.")
    print(f"Escopo de escrita respondeu {probe_status} para o identificador de teste inexistente.")
    print("Reativação permanece DESLIGADA; nenhuma assinatura real foi alterada e nenhuma cobrança foi realizada.")
    print("API HML reiniciada e pronta.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=__import__("sys").stderr)
        raise SystemExit(1)
