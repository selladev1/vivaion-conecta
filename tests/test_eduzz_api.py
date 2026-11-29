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


def test_subscription_verification_accepts_live_recurrence_date_aliases(monkeypatch):
    async def fake_get_json(_path):
        return {
            "id": "sub-123", "status": "upToDate",
            "products": [{"id": "3161694"}],
            "recurrence": {
                "startsAt": "2026-11-29T10:00:00Z",
                "nextDue": "2026-12-29T10:00:00Z",
                "currentDue": "2026-11-29T10:00:00Z",
                "frequency": {"type": "monthly", "value": 1},
            },
        }

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.verify_subscription("sub-123"))
    assert result.next_due_at == "2026-12-29T10:00:00Z"
    assert result.current_due_at == "2026-11-29T10:00:00Z"


def test_subscription_verification_does_not_infer_next_due_from_current_due(monkeypatch):
    async def fake_get_json(_path):
        return {
            "id": "sub-123", "status": "upToDate",
            "products": [{"id": "3161694"}],
            "recurrence": {
                "nextDue": None,
                "currentDue": "2026-12-01T10:00:19Z",
                "frequency": {"type": "monthly", "value": 1},
            },
        }

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.verify_subscription("sub-123"))
    assert result.next_due_at is None
    assert result.current_due_at == "2026-12-01T10:00:19Z"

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


def test_invoice_list_clear_requires_all_rows_to_be_settled(monkeypatch):
    async def fake_get_json(path):
        assert path == "subscriptions/sub-123/invoices"
        return {"items": [
            {"id": "inv-paid", "subscriptionId": "sub-123", "status": "paid"},
            {"id": "inv-canceled", "subscriptionId": "sub-123", "status": "canceled"},
        ]}

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    assert asyncio.run(eduzz_api.verify_no_pending_invoices("sub-123")) is True

    async def open_invoice(_path):
        return {"items": [{"id": "inv-open", "subscriptionId": "sub-123", "status": "open"}]}

    monkeypatch.setattr(eduzz_api, "_get_json", open_invoice)
    assert asyncio.run(eduzz_api.verify_no_pending_invoices("sub-123")) is False


@pytest.mark.parametrize("invoice", [
    {"id": "inv-1", "subscriptionId": "other-sub", "status": "paid"},
    {"id": "inv-1", "subscriptionId": "sub-123", "status": "newProviderStatus"},
])
def test_invoice_list_fails_closed_for_mismatched_or_unknown_invoice(monkeypatch, invoice):
    async def fake_get_json(_path):
        return {"items": [invoice]}

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    with pytest.raises(eduzz_api.EduzzApiError):
        asyncio.run(eduzz_api.verify_no_pending_invoices("sub-123"))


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


def test_eduzz_ignores_legacy_static_token_without_dedicated_app_credentials(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_ACCESS_TOKEN", "legacy-static-token")
    monkeypatch.delenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", raising=False)
    assert eduzz_api.is_configured() is False
    with pytest.raises(eduzz_api.EduzzApiError, match="não configurada"):
        asyncio.run(eduzz_api._token())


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


def test_product_offer_verification_matches_catalog_and_checkout(monkeypatch):
    async def fake_get_json(path):
        if path == "products/3161694":
            return {"id": "3161694", "name": "Vivaion Conecta", "status": "active",
                    "payment": {"type": "subscription", "price": {"currency": "BRL", "value": 9.9}}}
        assert path == "products/3161694/offers"
        return [{"id": "offer-1", "name": "Assinatura mensal", "checkoutUrl": "https://chk.eduzz.com/6W4GK7Z30Z?provider_key=private",
                 "defaultPrice": {"currency": "BRL", "value": 9.9}, "recurrence": {"frequency": {"type": "monthly", "value": 1}}}]

    monkeypatch.setenv("CONECTA_EDUZZ_CHECKOUT_URL", "https://chk.eduzz.com/6W4GK7Z30Z?tracking=private")
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.verify_product_offer())
    assert result["product_id"] == "3161694"
    assert result["offer_id"] == "offer-1"
    assert result["checkout_url_matches"] is True
    assert result["checkout_url"] == "https://chk.eduzz.com/6W4GK7Z30Z"
    assert "private" not in result["checkout_url"]
    assert result["catalog_validation_passed"] is True
    assert result["monthly_recurrence_verified"] is True
    assert result["checkout_released"] is False


def test_product_offer_validation_does_not_pass_without_monthly_recurrence(monkeypatch):
    async def fake_get_json(path):
        if path == "products/3161694":
            return {"id": "3161694", "status": "active",
                    "payment": {"type": "subscription", "price": {"currency": "BRL", "value": 9.9}}}
        return [{"id": "offer-1", "name": "Oferta sem recorrência confirmada",
                 "checkoutUrl": "https://chk.eduzz.com/6W4GK7Z30Z",
                 "defaultPrice": {"currency": "BRL", "value": 9.9}}]

    monkeypatch.setenv("CONECTA_EDUZZ_CHECKOUT_URL", "https://chk.eduzz.com/6W4GK7Z30Z")
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.verify_product_offer())
    assert result["monthly_recurrence_data_available"] is False
    assert result["catalog_details_passed"] is True
    assert result["monthly_recurrence_verified"] is False
    assert result["catalog_validation_passed"] is False
    assert result["checkout_released"] is False


def test_product_offer_verification_fails_closed_on_wrong_checkout_or_price(monkeypatch):
    async def fake_get_json(path):
        if path == "products/3161694":
            return {"id": "3161694", "status": "active", "payment": {"type": "subscription", "price": {"currency": "BRL", "value": 9.9}}}
        return [{"id": "other", "checkoutUrl": "https://chk.eduzz.com/other", "defaultPrice": {"currency": "BRL", "value": 19.9}}]

    monkeypatch.setenv("CONECTA_EDUZZ_CHECKOUT_URL", "https://chk.eduzz.com/6W4GK7Z30Z")
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.verify_product_offer())
    assert result["checkout_url_matches"] is False
    assert result["checkout_url"] is None
    assert result["catalog_validation_passed"] is False
    assert result["checkout_released"] is False


def test_resolves_initial_invoice_using_first_invoice_id_and_bounded_date_query(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    calls = []
    async def fake_get_json(path):
        calls.append(path)
        parsed = urlsplit(path)
        query = parse_qs(parsed.query)
        assert parsed.path == "subscriptions"
        assert query["filterBy"] == ["creation"]
        assert query["itemsPerPage"] == ["100"]
        assert query["page"] == ["1"]
        assert query["startDate"][0].endswith("Z")
        assert query["endDate"][0].endswith("Z")
        assert query["endDate"][0].endswith("T23:59:59Z")
        return {"pages": 1, "items": [
            {"id": "synthetic-subscription", "firstInvoiceId": "synthetic-invoice"},
            {"id": "unrelated-subscription", "firstInvoiceId": "other-invoice"},
        ]}

    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.find_subscription_by_first_invoice(
        "synthetic-invoice", "2026-11-29T13:00:19.000Z"))
    assert result == "synthetic-subscription"
    assert len(calls) == 1


def test_first_invoice_lookup_fails_closed_for_ambiguous_or_unbounded_results(monkeypatch):
    async def ambiguous(_path):
        return {"pages": 1, "items": [
            {"id": "subscription-a", "firstInvoiceId": "same-invoice"},
            {"id": "subscription-b", "firstInvoiceId": "same-invoice"},
        ]}

    monkeypatch.setattr(eduzz_api, "_get_json", ambiguous)
    with pytest.raises(eduzz_api.EduzzApiError, match="única assinatura"):
        asyncio.run(eduzz_api.find_subscription_by_first_invoice(
            "same-invoice", "2026-11-29T13:00:19.000Z"))

    async def many_pages(_path):
        return {"pages": 11, "items": []}

    monkeypatch.setattr(eduzz_api, "_get_json", many_pages)
    with pytest.raises(eduzz_api.EduzzApiError, match="páginas demais"):
        asyncio.run(eduzz_api.find_subscription_by_first_invoice(
            "missing-invoice", "2026-11-29T13:00:19.000Z"))
