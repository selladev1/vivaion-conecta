#!/usr/bin/env python3
"""Maintain a per-service IP allowlist for Eduzz HTTPS API endpoints."""
from __future__ import annotations

import ipaddress
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

HOSTS = ("api.eduzz.com", "accounts-api.eduzz.com")
PRODUCTION_HOSTS = (*HOSTS, "smtp.hostinger.com")
DROPIN = Path("/etc/systemd/system/vivaion-conecta-product-hml-api.service.d/eduzz-api-egress.conf")
UNIT = "vivaion-conecta-product-hml-api.service"
HEALTH_URL = "http://127.0.0.1:8089/api/v1/healthz"


def resolve_addresses() -> list[str]:
    addresses: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    for hostname in HOSTS:
        rows = socket.getaddrinfo(hostname, 443, socket.AF_UNSPEC, socket.SOCK_STREAM)
        host_addresses = set()
        for row in rows:
            address = ipaddress.ip_address(row[4][0].split("%", 1)[0])
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            if not address.is_global:
                raise RuntimeError("DNS do endpoint Eduzz retornou endereço não público; atualização cancelada")
            addresses.add(address)
            host_addresses.add(address)
        if not host_addresses or len(host_addresses) > 16:
            raise RuntimeError("DNS do endpoint Eduzz retornou quantidade de endereços fora do limite")
    return [str(address) for address in sorted(addresses, key=lambda item: (item.version, int(item)))]


def render(addresses: list[str]) -> str:
    allow = " ".join(["localhost", "127.0.0.0/8", "::1/128", *addresses])
    return "[Service]\nIPAddressAllow=\nIPAddressAllow=" + allow + "\n"


def write_atomically(content: str) -> None:
    DROPIN.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".eduzz-egress-", dir=DROPIN.parent, text=True)
    try:
        os.fchmod(fd, 0o644)
        os.fchown(fd, 0, 0)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, DROPIN)
        os.chown(DROPIN, 0, 0)
        os.chmod(DROPIN, 0o644)
    except Exception:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass
        raise


def main(*, production=False) -> int:
    global UNIT, DROPIN, HEALTH_URL, HOSTS
    if production:
        HOSTS = PRODUCTION_HOSTS
        UNIT = "vivaion-conecta-product-prod-api.service"
        DROPIN = Path("/etc/systemd/system") / (UNIT + ".d/eduzz-api-egress.conf")
        HEALTH_URL = "http://127.0.0.1:8090/api/v1/healthz"
    addresses = resolve_addresses()
    desired = render(addresses)
    if DROPIN.exists() and DROPIN.read_text(encoding="utf-8") == desired:
        print(f"Eduzz egress allowlist atual: {len(addresses)} IP(s); sem alteração.")
        return 0
    previous = DROPIN.read_text(encoding="utf-8") if DROPIN.exists() else None
    write_atomically(desired)
    reload_result = subprocess.run(["systemctl", "daemon-reload"], check=False, capture_output=True)
    restart_result = subprocess.run(["systemctl", "restart", UNIT], check=False, capture_output=True) if reload_result.returncode == 0 else reload_result
    healthy = False
    if reload_result.returncode == 0 and restart_result.returncode == 0:
        for _ in range(15):
            result = subprocess.run(["curl", "--max-time", "2", "-fsS", HEALTH_URL], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if result.returncode == 0:
                healthy = True
                break
            time.sleep(1)
    if not healthy:
        if previous is None:
            DROPIN.unlink(missing_ok=True)
        else:
            write_atomically(previous)
        subprocess.run(["systemctl", "daemon-reload"], check=False, capture_output=True)
        subprocess.run(["systemctl", "restart", UNIT], check=False, capture_output=True)
        raise RuntimeError("API HML não passou health check; allowlist anterior restaurada")
    print(f"Eduzz egress allowlist atualizada para {len(addresses)} IP(s); API HML ativa.")
    return 0


if __name__ == "__main__":
    try:
        import argparse
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--production", action="store_true")
        args = parser.parse_args()
        raise SystemExit(main(production=args.production))
    except Exception as exc:
        print(str(exc), file=__import__("sys").stderr)
        raise SystemExit(1)
