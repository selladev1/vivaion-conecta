"""Eduzz API normalizers fail closed and expose no client PII."""
import asyncio
from decimal import Decimal

import pytest

from app.services import eduzz_api


def test_subscription_verification_extracts_product_pause_and_due_date(monkeypatch):
    async def fake_get_json(path):
        assert path == "subscriptions/sub-123"
        return {
            "id": "sub-123",
            "status": "suspended",
            "products": [{"id": 3161694, "title": "Conecta"}],
            "interruption": {
                "type": "suspend",
                "createdAt": "2026-11-27T12:00:00Z",
                "removeAccessDate": "2026-12-05T00:00:00Z",
                "reason": "private provider detail",
                "responsible": "private staff",
            },
            "recurrence": {"nextDueDate": "2026-12-20T00:00:00Z", "frequency": {"type": "monthly", "value": 1}},
            "charges": {"paid": 2, "pending": 1},
            "payment": {"price": {"currency": "BRL", "value": 9.9}},
            "client": {"email": "private@example.test", "name": "Private Person"},
        }

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.verify_subscription("sub-123"))

    assert result.subscription_id == "sub-123"
    assert result.product_verified is True
    assert result.status == "suspended"
    assert result.interruption_type == "suspend"
    assert result.interruption_at == "2026-11-27T12:00:00Z"
    assert result.remove_access_at == "2026-12-05T00:00:00Z"
    assert result.next_due_at == "2026-12-20T00:00:00Z"
    assert result.frequency_type == "monthly"
    assert result.frequency_value == 1
    assert result.price_currency == "BRL"
    assert result.price_value == Decimal("9.90")
    assert not hasattr(result, "client_email")


def test_subscription_rejects_identifier_mismatch_and_marks_other_product(monkeypatch):
    async def wrong_id(path):
        return {"id": "other-subscription", "status": "upToDate", "products": [{"id": "3161694"}]}

    monkeypatch.setattr(eduzz_api, "_get_json", wrong_id)
    with pytest.raises(eduzz_api.EduzzApiError):
        asyncio.run(eduzz_api.verify_subscription("sub-123"))

    async def other_product(path):
        return {"id": "sub-123", "status": "upToDate", "products": [{"id": "9999999"}]}

    monkeypatch.setattr(eduzz_api, "_get_json", other_product)
    result = asyncio.run(eduzz_api.verify_subscription("sub-123"))
    assert result.product_verified is False


def test_invoice_verification_checks_invoice_subscription_and_product(monkeypatch):
    async def fake_get_json(path):
        assert path == "subscriptions/sub-123/invoices"
        return {"items": [{
            "id": "inv-1",
            "subscriptionId": "sub-123",
            "status": "open",
            "dueDate": "2026-12-01T00:00:00Z",
            "payment": {"amount": {"currency": "BRL", "value": 9.9}},
            "items": [{"product": {"id": "3161694", "title": "Conecta"}}],
            "client": {"email": "private@example.test"},
        }]}

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.verify_invoice("sub-123", "inv-1"))
    assert result.product_verified is True
    assert result.status == "open"
    assert result.due_at == "2026-12-01T00:00:00Z"
    assert result.amount == Decimal("9.90")
    assert result.currency == "BRL"

    async def foreign_invoice(path):
        return {"items": [{
            "id": "inv-1",
            "subscriptionId": "other-sub",
            "status": "paid",
            "items": [{"product": {"id": "3161694"}}],
        }]}

    monkeypatch.setattr(eduzz_api, "_get_json", foreign_invoice)
    with pytest.raises(eduzz_api.EduzzApiError):
        asyncio.run(eduzz_api.verify_invoice("sub-123", "inv-1"))


class _FakeEduzzResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


def test_oauth_client_credentials_are_cached_for_api_reads(monkeypatch):
    calls = {"tokens": 0, "reads": 0}
    monkeypatch.delenv("CONECTA_EDUZZ_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "hml-client-secret")
    monkeypatch.setattr(eduzz_api, "_oauth_token_cache", None)
    monkeypatch.setattr(eduzz_api, "_oauth_token_expires_at", None)
    monkeypatch.setattr(eduzz_api, "_oauth_token_lock", asyncio.Lock())

    class FakeAsyncClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, url, *, headers, json):
            assert url == eduzz_api.TOKEN_URL
            assert headers["Accept"] == "application/json"
            assert json == {
                "grant_type": "client_credentials",
                "client_id": "hml-client-id",
                "client_secret": "hml-client-secret",
            }
            calls["tokens"] += 1
            return _FakeEduzzResponse(200, {"access_token": "oauth-read-token", "token_type": "bearer", "expires_in": 0})
        async def get(self, url, *, headers):
            assert url.endswith("/subscriptions/sub-123")
            assert headers["Authorization"] == "Bearer oauth-read-token"
            calls["reads"] += 1
            return _FakeEduzzResponse(200, {"id": "sub-123"})

    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", FakeAsyncClient)
    assert eduzz_api.is_configured()
    assert asyncio.run(eduzz_api._get_json("subscriptions/sub-123")) == {"id": "sub-123"}
    assert asyncio.run(eduzz_api._get_json("subscriptions/sub-123")) == {"id": "sub-123"}
    assert calls == {"tokens": 1, "reads": 2}


def test_oauth_client_credentials_refresh_once_after_unauthorized_read(monkeypatch):
    calls = {"tokens": 0, "reads": 0}
    monkeypatch.delenv("CONECTA_EDUZZ_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "hml-client-secret")
    monkeypatch.setattr(eduzz_api, "_oauth_token_cache", None)
    monkeypatch.setattr(eduzz_api, "_oauth_token_expires_at", None)
    monkeypatch.setattr(eduzz_api, "_oauth_token_lock", asyncio.Lock())

    class FakeAsyncClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, _url, **_kwargs):
            calls["tokens"] += 1
            return _FakeEduzzResponse(200, {"access_token": f"oauth-token-{calls['tokens']}", "expires_in": 0})
        async def get(self, _url, *, headers):
            calls["reads"] += 1
            if headers["Authorization"] == "Bearer oauth-token-1":
                return _FakeEduzzResponse(401, {})
            return _FakeEduzzResponse(200, {"id": "sub-123"})

    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", FakeAsyncClient)
    assert asyncio.run(eduzz_api._get_json("subscriptions/sub-123")) == {"id": "sub-123"}
    assert calls == {"tokens": 2, "reads": 2}


def test_oauth_authentication_errors_never_include_client_secret(monkeypatch):
    secret = "synthetic-never-echo-this-secret"
    monkeypatch.delenv("CONECTA_EDUZZ_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", secret)
    monkeypatch.setattr(eduzz_api, "_oauth_token_cache", None)
    monkeypatch.setattr(eduzz_api, "_oauth_token_expires_at", None)
    monkeypatch.setattr(eduzz_api, "_oauth_token_lock", asyncio.Lock())

    class FakeAsyncClient:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, *_args, **_kwargs): return _FakeEduzzResponse(403, {"detail": secret})

    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", FakeAsyncClient)
    with pytest.raises(eduzz_api.EduzzApiError) as error:
        asyncio.run(eduzz_api._token())
    assert secret not in str(error.value)
