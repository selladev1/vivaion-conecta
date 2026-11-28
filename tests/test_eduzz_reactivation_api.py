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


def test_reactivation_is_disabled_without_both_write_gate_and_token(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WRITE_ACCESS_TOKEN", "synthetic-token")
    monkeypatch.delenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", raising=False)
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
    monkeypatch.setenv("CONECTA_EDUZZ_WRITE_ACCESS_TOKEN", "synthetic-write-token")
    monkeypatch.setenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", "true")
    responses = iter([subscription("suspended"), subscription("upToDate")])

    async def fake_get(_path):
        return next(responses)

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)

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
    monkeypatch.setenv("CONECTA_EDUZZ_WRITE_ACCESS_TOKEN", "synthetic-write-token")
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

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    with pytest.raises(eduzz_api.EduzzReactivationUncertain):
        asyncio.run(eduzz_api.reactivate_subscription("subscription-123", expected_monthly_price_cents=990))

def test_reactivation_refuses_to_write_when_pending_eduzz_charges_exist(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_WRITE_ACCESS_TOKEN", "synthetic-write-token")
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

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    with pytest.raises(eduzz_api.EduzzApiError, match="cobrança pendente"):
        asyncio.run(eduzz_api.reactivate_subscription("subscription-123", expected_monthly_price_cents=990))
    assert calls == 1

