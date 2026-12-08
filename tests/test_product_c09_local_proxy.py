from __future__ import annotations

import unittest

from ops import run_product_c09_local_proxy as proxy


class FakeResponse:
    def __init__(self, status=202, headers=None, body=b"response-body"):
        self.status = status
        self._headers = headers or [("Set-Cookie", "session=abc; Secure; HttpOnly"),
                                    ("Content-Type", "application/octet-stream")]
        self._body = body

    def getheaders(self):
        return self._headers

    def read(self, _limit):
        return self._body


class FakeConnection:
    last = None

    def __init__(self, host, port, timeout):
        self.host, self.port, self.timeout = host, port, timeout
        self.response = FakeConnection.next_response
        FakeConnection.last = self

    def request(self, method, path, body=None, headers=None):
        self.method, self.path, self.body, self.headers = method, path, body, headers

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class ProductC09LocalProxyTests(unittest.TestCase):
    def setUp(self):
        FakeConnection.next_response = FakeResponse()

    def test_refuses_non_loopback_bind_and_upstreams(self):
        with self.assertRaisesRegex(proxy.ProxyRefusal, "exactly 127.0.0.1"):
            proxy.validate_configuration(bind="0.0.0.0")
        with self.assertRaisesRegex(proxy.ProxyRefusal, "API upstream.*loopback"):
            proxy.validate_configuration(api_upstream=("192.0.2.10", 19527))
        with self.assertRaisesRegex(proxy.ProxyRefusal, "Web upstream.*loopback"):
            proxy.validate_configuration(web_upstream=("conecta-hml.vivaion.com.br", 19526))

    def test_api_prefix_and_other_paths_use_the_fixed_loopback_upstreams(self):
        self.assertEqual(proxy.select_upstream("/api/v1/healthz"), ("127.0.0.1", 19527))
        self.assertEqual(proxy.select_upstream("/api?x=1"), ("127.0.0.1", 19527))
        self.assertEqual(proxy.select_upstream("/conta/entrar"), ("127.0.0.1", 19526))

    def test_rejects_upstream_redirect_to_production(self):
        FakeConnection.next_response = FakeResponse(
            status=302, headers=[("Location", "https://conecta-hml.vivaion.com.br/login")], body=b"")
        with self.assertRaisesRegex(proxy.ProxyRefusal, "redirect leaves"):
            proxy.forward_request("GET", "/api/login", [], b"",
                                  connection_factory=FakeConnection)
        self.assertTrue(FakeConnection.last.closed)

    def test_forwards_cookie_status_and_body_without_losing_path_or_query(self):
        result = proxy.forward_request(
            "POST", "/api/v1/session?next=%2F", [("Cookie", "csrf=token"), ("Host", "attacker.invalid")],
            b"request-body", connection_factory=FakeConnection)
        status, headers, body = result
        self.assertEqual((status, body), (202, b"response-body"))
        self.assertIn(("Set-Cookie", "session=abc; Secure; HttpOnly"), headers)
        self.assertEqual(FakeConnection.last.path, "/api/v1/session?next=%2F")
        self.assertEqual(FakeConnection.last.headers["Cookie"], "csrf=token")
        self.assertEqual(FakeConnection.last.headers["X-Forwarded-Proto"], "https")
        self.assertNotIn("Host", FakeConnection.last.headers)
        self.assertEqual(FakeConnection.last.body, b"request-body")
        self.assertTrue(FakeConnection.last.closed)


if __name__ == "__main__":
    unittest.main()
