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



def test_read_api_requires_explicitly_provisioned_owner_token(monkeypatch):
    monkeypatch.delenv("CONECTA_EDUZZ_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "unused-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "unused-client-secret")
    assert not eduzz_api.is_configured()
    with pytest.raises(eduzz_api.EduzzApiError, match="não configurada"):
        asyncio.run(eduzz_api._token())


def test_read_api_uses_only_explicitly_provisioned_token(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_ACCESS_TOKEN", "authorized-read-token")
    assert eduzz_api.is_configured()
    assert asyncio.run(eduzz_api._token()) == "authorized-read-token"


def test_read_api_rejects_malformed_explicit_token(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_ACCESS_TOKEN", "token with whitespace")
    with pytest.raises(eduzz_api.EduzzApiError, match="inválida"):
        asyncio.run(eduzz_api._token())


def test_read_api_refuses_expired_provisioned_token(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_ACCESS_TOKEN", "expired-read-token")
    monkeypatch.setenv("CONECTA_EDUZZ_TOKEN_EXPIRES_AT", "1")
    assert not eduzz_api.is_configured()
    with pytest.raises(eduzz_api.EduzzApiError, match="expirada"):
        asyncio.run(eduzz_api._token())
