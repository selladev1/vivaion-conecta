from __future__ import annotations

from datetime import datetime, timedelta, timezone
import asyncio

import httpx
import pytest

from app.services import eduzz_api


def subscription(status: str) -> dict:
    due = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat().replace("+00:00", "Z")
    return {
        "id": "subscription-123",
        "status": status,
        "products": [{"id": "3161694"}],
        "interruption": {"type": "suspend", "createdAt": "2026-11-27T12:00:00Z"} if status == "suspended" else {},
        "recurrence": {"nextDueDate": due, "frequency": {"type": "monthly", "value": 1}},
        "payment": {"price": {"currency": "BRL", "value": "9.90"}},
        "charges": {"paid": 1, "pending": 0},
    }


def test_reactivation_is_disabled_without_oauth_app_and_feature_gate(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WRITE_ACCESS_TOKEN", "legacy-static-token-is-ignored")
    monkeypatch.delenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", "true")
    called = False

    async def forbidden_get(_path):
        nonlocal called
        called = True
        raise AssertionError("disabled reactivation must not call Eduzz")

    monkeypatch.setattr(eduzz_api, "_get_json", forbidden_get)
    with pytest.raises(eduzz_api.EduzzApiError, match="desabilitada"):
        asyncio.run(eduzz_api.reactivate_subscription("subscription-123", expected_monthly_price_cents=990))
    assert called is False


def test_reactivation_post_must_be_followed_by_verified_active_contract(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", "true")
    responses = iter([subscription("suspended"), subscription("upToDate")])

    async def fake_get(_path):
        return next(responses)

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)

    async def synthetic_write_token(**_kwargs):
        return "synthetic-write-token"

    monkeypatch.setattr(eduzz_api, "_write_token", synthetic_write_token)

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url, *, headers):
            assert url.endswith("/subscriptions/subscription-123/reactivate")
            assert headers["Authorization"] == "Bearer synthetic-write-token"
            return httpx.Response(200, json={"message": "accepted"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    result = asyncio.run(eduzz_api.reactivate_subscription("subscription-123", expected_monthly_price_cents=990))
    assert result.status == "upToDate"
    assert result.product_verified is True


def test_uncertain_post_is_never_treated_as_completed_or_retried(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", "1")

    async def fake_get(_path):
        return subscription("suspended")

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url, *, headers):
            raise httpx.ReadTimeout("synthetic timeout", request=httpx.Request("POST", url))

    async def synthetic_write_token(**_kwargs):
        return "synthetic-write-token"

    monkeypatch.setattr(eduzz_api, "_write_token", synthetic_write_token)
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    with pytest.raises(eduzz_api.EduzzReactivationUncertain):
        asyncio.run(eduzz_api.reactivate_subscription("subscription-123", expected_monthly_price_cents=990))

def test_reactivation_refuses_to_write_when_pending_eduzz_charges_exist(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", "true")
    payload = subscription("suspended")
    payload["charges"]["pending"] = 1
    calls = 0

    async def fake_get(_path):
        nonlocal calls
        calls += 1
        return payload

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, *_args, **_kwargs):
            raise AssertionError("reactivation must not proceed with pending charges")

    async def synthetic_write_token(**_kwargs):
        return "synthetic-write-token"

    monkeypatch.setattr(eduzz_api, "_write_token", synthetic_write_token)
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    with pytest.raises(eduzz_api.EduzzApiError, match="cobrança pendente"):
        asyncio.run(eduzz_api.reactivate_subscription("subscription-123", expected_monthly_price_cents=990))
    assert calls == 1

def test_read_and_write_share_one_oauth_token_cache(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "shared-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "shared-client-secret")
    monkeypatch.setattr(eduzz_api, "_oauth_token_cache", None)
    monkeypatch.setattr(eduzz_api, "_oauth_token_expires_at", None)
    minted = []

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, url, *, headers, json):
            assert url == eduzz_api.TOKEN_URL
            assert headers["Accept"] == "application/json"
            assert json == {"grant_type": "client_credentials", "client_id": "shared-client-id", "client_secret": "shared-client-secret"}
            minted.append(len(minted) + 1)
            return httpx.Response(200, json={"access_token": f"shared-token-{len(minted)}", "token_type": "Bearer", "expires_in": 3600}, request=httpx.Request("POST", url))

    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    first = asyncio.run(eduzz_api._token())
    cached_read = asyncio.run(eduzz_api._write_token())
    cached_write = asyncio.run(eduzz_api._token())
    refreshed = asyncio.run(eduzz_api._write_token(force_refresh=True, rejected_token=first))
    assert first == cached_read == cached_write == "shared-token-1"
    assert refreshed == "shared-token-2"
    assert len(minted) == 2


def test_cancellation_is_disabled_without_shared_app_and_gate(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.delenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("CONECTA_EDUZZ_CANCELLATION_ENABLED", "true")
    called = False

    async def forbidden_get(_path):
        nonlocal called
        called = True
        raise AssertionError("disabled cancellation must not call Eduzz")

    monkeypatch.setattr(eduzz_api, "_get_json", forbidden_get)
    with pytest.raises(eduzz_api.EduzzApiError, match="desabilitado"):
        asyncio.run(eduzz_api.cancel_subscription("subscription-123", expected_monthly_price_cents=990))
    assert called is False



def test_production_cancellation_requires_explicit_account_allowlist(monkeypatch):
    allowed_account = "972e2d32-1da3-4f58-8faa-1eeab478bb02"
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_CANCELLATION_ENABLED", "true")
    monkeypatch.setenv("CONECTA_EDUZZ_CANCELLATION_ACCOUNT_ALLOWLIST", f"invalid,{allowed_account}")

    assert eduzz_api.cancellation_processing_enabled() is True
    assert eduzz_api.cancellation_enabled(allowed_account) is True
    assert eduzz_api.cancellation_enabled("d984fc3c-21d5-42db-9968-82663c8aefad") is False
    assert eduzz_api.cancellation_enabled() is False
    assert eduzz_api.cancellation_enabled("not-a-uuid") is False

    monkeypatch.delenv("CONECTA_EDUZZ_CANCELLATION_ACCOUNT_ALLOWLIST")
    assert eduzz_api.cancellation_processing_enabled() is False
    assert eduzz_api.cancellation_enabled(allowed_account) is False

def test_cancellation_posts_one_verified_contract_and_waits_for_terminal_status(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_CANCELLATION_ENABLED", "true")
    canceled = subscription("canceled")
    canceled["interruption"] = {"type": "cancel", "createdAt": "2026-11-29T12:00:00Z"}
    responses = iter([subscription("upToDate"), {"items": [{"subscriptionId": "subscription-123", "status": "paid"}]}, canceled])

    async def fake_get(_path):
        return next(responses)

    async def synthetic_write_token(**_kwargs):
        return "synthetic-write-token"

    monkeypatch.setattr(eduzz_api, "_write_token", synthetic_write_token)
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get)

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, url, *, headers, json):
            assert url.endswith("/subscriptions/bulk-cancel")
            assert headers["Authorization"] == "Bearer synthetic-write-token"
            assert json == {"subscriptions": ["subscription-123"], "cancelReason": "Benefício Vivaion Conecta"}
            return httpx.Response(202, json={"message": "accepted"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    result = asyncio.run(eduzz_api.cancel_subscription("subscription-123", expected_monthly_price_cents=990))
    assert result.status == "canceled"
    assert result.interruption_type == "cancel"


def test_cancellation_refuses_pending_charges_before_mutation(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_CANCELLATION_ENABLED", "true")
    payload = subscription("upToDate")
    payload["charges"]["pending"] = 1
    calls = 0

    async def fake_get(_path):
        nonlocal calls
        calls += 1
        return payload

    async def synthetic_write_token(**_kwargs): return "synthetic-write-token"
    monkeypatch.setattr(eduzz_api, "_write_token", synthetic_write_token)
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get)

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, *_args, **_kwargs): raise AssertionError("pending charges must block cancellation")

    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    with pytest.raises(eduzz_api.EduzzApiError, match="cobrança pendente"):
        asyncio.run(eduzz_api.cancel_subscription("subscription-123", expected_monthly_price_cents=990))
    assert calls == 1


def test_reactivation_retries_once_after_rejected_oauth_token(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "synthetic-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", "true")
    responses = iter([subscription("suspended"), subscription("upToDate")])
    issued = iter(["expired-token", "refreshed-token"])
    refresh_calls = []

    async def fake_get(_path): return next(responses)
    async def fake_write_token(*, force_refresh=False, rejected_token=None):
        refresh_calls.append((force_refresh, rejected_token))
        return next(issued)
    async def no_wait(_seconds): return None
    monkeypatch.setattr(asyncio, "sleep", no_wait)
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get)
    monkeypatch.setattr(eduzz_api, "_write_token", fake_write_token)

    class FakeClient:
        def __init__(self): self.posts = 0
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, url, *, headers):
            self.posts += 1
            token = headers["Authorization"]
            assert url.endswith("/subscriptions/subscription-123/reactivate")
            if self.posts == 1:
                assert token == "Bearer expired-token"
                return httpx.Response(401, request=httpx.Request("POST", url))
            assert token == "Bearer refreshed-token"
            return httpx.Response(200, json={"message": "accepted"}, request=httpx.Request("POST", url))

    client = FakeClient()
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: client)
    result = asyncio.run(eduzz_api.reactivate_subscription("subscription-123", expected_monthly_price_cents=990))
    assert result.status == "upToDate"
    assert client.posts == 2
    assert refresh_calls == [(False, None), (True, "expired-token")]

