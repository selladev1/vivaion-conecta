#!/usr/bin/env python3
"""Loopback-only HTTPS reverse proxy for the isolated Product C09 sandbox."""
from __future__ import annotations

import argparse
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
from pathlib import Path
import ssl
import sys
from urllib.parse import urlsplit

LOOPBACK = "127.0.0.1"
PROXY_PORT = 19525
API_UPSTREAM = (LOOPBACK, 19527)
WEB_UPSTREAM = (LOOPBACK, 19526)
MAX_BODY_BYTES = 10 * 1024 * 1024
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
}


class ProxyRefusal(ValueError):
    pass


def _validate_loopback_address(address: str, label: str) -> None:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError as exc:
        raise ProxyRefusal(f"{label} must be an IP loopback address") from exc
    if not parsed.is_loopback:
        raise ProxyRefusal(f"{label} must be an IP loopback address")


def validate_configuration(bind: str = LOOPBACK, api_upstream=API_UPSTREAM,
                           web_upstream=WEB_UPSTREAM) -> None:
    if bind != LOOPBACK:
        raise ProxyRefusal("proxy bind must be exactly 127.0.0.1")
    for label, upstream in (("API upstream", api_upstream), ("Web upstream", web_upstream)):
        if (not isinstance(upstream, tuple) or len(upstream) != 2
                or not isinstance(upstream[1], int) or not 1 <= upstream[1] <= 65535):
            raise ProxyRefusal(f"{label} is invalid")
        _validate_loopback_address(upstream[0], label)


def select_upstream(path: str, api_upstream=API_UPSTREAM, web_upstream=WEB_UPSTREAM):
    validate_configuration(api_upstream=api_upstream, web_upstream=web_upstream)
    parsed = urlsplit(path)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/") or parsed.path.startswith("//"):
        raise ProxyRefusal("request target must be an absolute local path")
    if parsed.path == "/api" or parsed.path.startswith("/api/"):
        return api_upstream
    return web_upstream


def _safe_location(location: str) -> bool:
    parsed = urlsplit(location)
    if not parsed.scheme and not parsed.netloc:
        return location.startswith("/") and not location.startswith("//")
    try:
        return (parsed.scheme == "https" and parsed.hostname == LOOPBACK
                and parsed.port == PROXY_PORT and parsed.username is None and parsed.password is None)
    except ValueError:
        return False


def forward_request(method: str, path: str, headers, body: bytes, *,
                    api_upstream=API_UPSTREAM, web_upstream=WEB_UPSTREAM,
                    connection_factory=HTTPConnection):
    upstream = select_upstream(path, api_upstream, web_upstream)
    headers = list(headers)
    connection_tokens = {token.strip().lower() for name, value in headers
                         if name.lower() == "connection" for token in value.split(",") if token.strip()}
    outgoing = {}
    for name, value in headers:
        lower = name.lower()
        if (lower not in HOP_BY_HOP | connection_tokens
                and lower not in {"host", "content-length", "expect", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"}):
            outgoing[name] = value
    if body:
        outgoing["Content-Length"] = str(len(body))
    outgoing.update({"X-Forwarded-For": LOOPBACK, "X-Forwarded-Proto": "https",
                     "X-Forwarded-Host": f"127.0.0.1:{PROXY_PORT}"})
    connection = connection_factory(*upstream, timeout=10)
    try:
        connection.request(method, path, body=body if body else None, headers=outgoing)
        response = connection.getresponse()
        response_body = response.read(MAX_BODY_BYTES + 1)
        if len(response_body) > MAX_BODY_BYTES:
            raise ProxyRefusal("upstream response exceeds the local proxy size limit")
        response_headers = response.getheaders()
        for name, value in response_headers:
            if name.lower() == "location" and not _safe_location(value):
                raise ProxyRefusal("upstream redirect leaves the HTTPS loopback origin")
        filtered = [(name, value) for name, value in response_headers
                    if name.lower() not in HOP_BY_HOP | {"content-length"}]
        return response.status, filtered, response_body
    finally:
        connection.close()


class LocalProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, cert: Path, key: Path, *, bind=LOOPBACK, port=PROXY_PORT,
                 api_upstream=API_UPSTREAM, web_upstream=WEB_UPSTREAM):
        validate_configuration(bind, api_upstream, web_upstream)
        if port != PROXY_PORT:
            raise ProxyRefusal(f"proxy port must be {PROXY_PORT}")
        for label, path in (("certificate", cert), ("private key", key)):
            if not Path(path).is_file():
                raise ProxyRefusal(f"explicit TLS {label} path is not a file")
        self.api_upstream = api_upstream
        self.web_upstream = web_upstream
        super().__init__((bind, port), self._handler())
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certfile=str(cert), keyfile=str(key))
            self.socket = context.wrap_socket(self.socket, server_side=True)
        except Exception:
            self.server_close()
            raise

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _proxy(self):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length < 0 or length > MAX_BODY_BYTES or self.headers.get("Transfer-Encoding"):
                        raise ProxyRefusal("request body size or transfer encoding is unsupported")
                    body = self.rfile.read(length) if length else b""
                    status, response_headers, response_body = forward_request(
                        self.command, self.path, list(self.headers.items()), body,
                        api_upstream=server.api_upstream, web_upstream=server.web_upstream)
                except (ProxyRefusal, OSError, ValueError) as exc:
                    payload = (str(exc) + "\n").encode("utf-8")
                    self.send_response(502)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(payload)
                    self.close_connection = True
                    return
                self.send_response(status)
                for name, value in response_headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(response_body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(response_body)

            do_GET = _proxy
            do_POST = _proxy
            do_PUT = _proxy
            do_PATCH = _proxy
            do_DELETE = _proxy
            do_OPTIONS = _proxy
            do_HEAD = _proxy

            def log_message(self, fmt, *args):
                print("c09-local-proxy: " + fmt % args, file=sys.stderr)

        return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cert", required=True, type=Path, help="explicit local TLS certificate PEM")
    parser.add_argument("--key", required=True, type=Path, help="explicit local TLS private key PEM")
    args = parser.parse_args()
    try:
        server = LocalProxyServer(args.cert, args.key)
    except (OSError, ssl.SSLError, ProxyRefusal) as exc:
        print(f"C09_LOCAL_PROXY_FAILED={exc}", file=sys.stderr)
        return 2
    print(f"C09 local HTTPS proxy listening only on https://{LOOPBACK}:{PROXY_PORT}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
