#!/usr/bin/env python3
"""Provision Eduzz read OAuth token into the isolated HML root-only env file."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

TOKEN_URL = "https://accounts-api.eduzz.com/oauth/token"
AUTH_URL = "https://accounts.eduzz.com/oauth/authorize"
PENDING = Path("/run/vivaion-conecta-eduzz-oauth-pending.json")
ENV_FILE = Path("/etc/vivaion-conecta-product-hml-eduzz.env")
REQUIRED_SCOPE = "myeduzz_subscriptions_read"
FORBIDDEN_SCOPE = "myeduzz_subscriptions_write"


def _validate_redirect(uri: str) -> str:
    parsed = urlparse(uri)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("A URL de retorno precisa ser HTTPS, registrada no app Eduzz e sem credenciais ou fragmento")
    return uri


def _start(args: argparse.Namespace) -> int:
    redirect_uri = _validate_redirect(args.redirect_uri)
    if not args.client_id.strip() or len(args.client_id) > 256:
        raise ValueError("Client ID inválido")
    state = secrets.token_urlsafe(32)
    pending = {"client_id": args.client_id.strip(), "redirect_uri": redirect_uri, "state": state, "created_at": int(time.time())}
    fd = os.open(PENDING, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(pending, stream)
        stream.write("\n")
    os.chmod(PENDING, 0o600)
    query = urlencode({"client_id": pending["client_id"], "response_type": "code", "redirectTo": redirect_uri, "state": state})
    print("Abra esta URL, entre na conta titular da Eduzz e autorize somente o escopo myeduzz_subscriptions_read:")
    print(f"{AUTH_URL}?{query}")
    print("Depois, execute a etapa complete e informe state e code no prompt oculto. Não envie esses valores pelo chat.")
    return 0


def _write_env(token: str, expires_in: int | None) -> None:
    if not ENV_FILE.exists():
        raise RuntimeError("Arquivo de ambiente HML não existe; não foi criado um arquivo concorrente")
    st = ENV_FILE.stat()
    if st.st_uid != 0 or stat.S_IMODE(st.st_mode) & 0o077:
        raise RuntimeError("Arquivo de ambiente HML não é root-only; operação cancelada")
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    updates = {"CONECTA_EDUZZ_ACCESS_TOKEN": token}
    if expires_in and expires_in > 0:
        updates["CONECTA_EDUZZ_TOKEN_EXPIRES_AT"] = str(int(time.time()) + expires_in)
    else:
        updates["CONECTA_EDUZZ_TOKEN_EXPIRES_AT"] = ""
    seen: set[str] = set()
    output: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in updates:
            if key not in seen and updates[key]:
                output.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            output.append(line)
    for key, value in updates.items():
        if key not in seen and value:
            output.append(f"{key}={value}")
    parent = ENV_FILE.parent
    fd, temporary = tempfile.mkstemp(prefix=".conecta-eduzz-", dir=parent, text=True)
    try:
        os.fchmod(fd, 0o600)
        os.fchown(fd, 0, 0)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(output).rstrip("\n") + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, ENV_FILE)
        os.chmod(ENV_FILE, 0o600)
        dir_fd = os.open(parent, os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _complete() -> int:
    if not PENDING.exists():
        raise RuntimeError("Nenhuma autorização Eduzz pendente; execute primeiro a etapa start")
    pending = json.loads(PENDING.read_text(encoding="utf-8"))
    if int(time.time()) - int(pending.get("created_at", 0)) > 900:
        PENDING.unlink(missing_ok=True)
        raise RuntimeError("A autorização expirou; execute novamente a etapa start")
    state = getpass.getpass("State exibido na URL de retorno: ").strip()
    if not secrets.compare_digest(state, str(pending["state"])):
        raise RuntimeError("State OAuth não corresponde; autorização recusada")
    code = getpass.getpass("Código OAuth da URL de retorno: ").strip()
    client_secret = getpass.getpass("Client secret do aplicativo Eduzz HML: ").strip()
    if not code or len(code) > 4096 or not client_secret or len(client_secret) > 4096:
        raise RuntimeError("Código ou client secret inválido")
    body = json.dumps({
        "grant_type": "authorization_code",
        "client_id": pending["client_id"],
        "client_secret": client_secret,
        "code": code,
        "redirect_uri": pending["redirect_uri"],
    }).encode("utf-8")
    request = Request(TOKEN_URL, data=body, headers={"Accept": "application/json", "Content-Type": "application/json"}, method="POST")
    opener = build_opener(ProxyHandler({}), HTTPSHandler())
    try:
        with opener.open(request, timeout=15) as response:
            payload = json.loads(response.read(65536))
    except Exception:
        raise RuntimeError("A troca OAuth falhou; nenhum segredo ou resposta do provedor foi exibido") from None
    token = payload.get("access_token") if isinstance(payload, dict) else None
    scope_value = payload.get("scope") if isinstance(payload, dict) else None
    scopes = set(scope_value.split()) if isinstance(scope_value, str) else set(scope_value or []) if isinstance(scope_value, list) else set()
    if not isinstance(token, str) or not token.strip() or len(token) > 8192:
        raise RuntimeError("A Eduzz não retornou token válido")
    if REQUIRED_SCOPE not in scopes or FORBIDDEN_SCOPE in scopes:
        raise RuntimeError("O token não tem somente a permissão de leitura exigida; nada foi salvo")
    expires = payload.get("expires_in")
    try:
        expires_in = max(0, int(expires)) if expires is not None else 0
    except (TypeError, ValueError, OverflowError):
        expires_in = 0
    _write_env(token.strip(), expires_in)
    PENDING.unlink(missing_ok=True)
    result = subprocess.run(["systemctl", "restart", "vivaion-conecta-product-hml-api.service"], check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError("Token gravado com segurança, mas o serviço HML não reiniciou; verifique systemctl status")
    active = subprocess.run(["systemctl", "is-active", "--quiet", "vivaion-conecta-product-hml-api.service"], check=False)
    if active.returncode != 0:
        raise RuntimeError("Token gravado, mas a API HML não ficou ativa; verifique o status antes de continuar")
    print("Autorização Eduzz somente leitura instalada no ambiente root-only; API Conecta HML reiniciada e ativa.")
    if expires_in > 0:
        print(f"A Eduzz informou validade de {expires_in} segundos; o token precisará de nova autorização após expirar.")
    else:
        print("A resposta não informou expiração positiva; qualquer HTTP 401 exigirá nova autorização manual.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    start = subparsers.add_parser("start")
    start.add_argument("--client-id", required=True)
    start.add_argument("--redirect-uri", required=True)
    subparsers.add_parser("complete")
    args = parser.parse_args()
    try:
        return _start(args) if args.action == "start" else _complete()
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
