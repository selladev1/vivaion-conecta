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
        return [{"id": "offer-1", "name": "Assinatura mensal", "checkoutUrl": "https://chk.eduzz.com/6W4GK7Z30Z",
                 "defaultPrice": {"currency": "BRL", "value": 9.9}, "recurrence": {"frequency": {"type": "monthly", "value": 1}}}]

    monkeypatch.setenv("CONECTA_EDUZZ_CHECKOUT_URL", "https://chk.eduzz.com/6W4GK7Z30Z")
    monkeypatch.setattr(eduzz_api, "_get_json", fake_get_json)
    result = asyncio.run(eduzz_api.verify_product_offer())
    assert result["product_id"] == "3161694"
    assert result["offer_id"] == "offer-1"
    assert result["checkout_url_matches"] is True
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
    assert result["catalog_validation_passed"] is False
    assert result["checkout_released"] is False


def test_webhook_setup_status_reports_missing_scope_without_provider_details(monkeypatch):
    monkeypatch.setattr(eduzz_api, "is_configured", lambda: True)

    async def token(**_kwargs):
        return "test-token"

    class Response:
        status_code = 403

    class Client:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def get(self, url, *, headers):
            assert url == "https://api.eduzz.com/webhook/v1/subscription"
            assert headers["Authorization"] == "Bearer test-token"
            return Response()

    monkeypatch.setattr(eduzz_api, "_token", token)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", Client)
    result = asyncio.run(eduzz_api.webhook_setup_status())
    assert result["status"] == "scope_missing"
    assert result["endpoint_url"] == "https://conecta-hml.vivaion.com.br/api/v1/integrations/eduzz/webhook"
    assert "webhook_read" in result["message"] and "webhook_write" in result["message"]
    assert "secret" not in str(result).lower()


def test_webhook_setup_status_only_returns_matching_hml_configuration(monkeypatch):
    monkeypatch.setattr(eduzz_api, "is_configured", lambda: True)

    async def token(**_kwargs):
        return "test-token"

    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", "synthetic-conecta-hml-signing-secret")

    class Response:
        status_code = 200
        def __init__(self, body): self.body = body
        def json(self): return self.body

    class Client:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def get(self, url, **_kwargs):
            if url.endswith("/secret"):
                return Response([{"id": "hml-secret", "secret": "synthetic-conecta-hml-signing-secret"}])
            return Response([
                {"id": "production-id", "secretId": "production-secret", "name": "Vivaion production",
                 "status": "active", "url": "https://conecta.vivaion.com.br/api/v1/integrations/eduzz/webhook",
                 "events": ["myeduzz.invoice_paid"]},
                {"id": "hml-id", "secretId": "hml-secret", "name": "Conecta HML",
                 "status": "active",
                 "url": "https://conecta-hml.vivaion.com.br/api/v1/integrations/eduzz/webhook",
                 "events": ["myeduzz.invoice_paid", {"name": "myeduzz.invoice_refunded"}]},
            ])

    monkeypatch.setattr(eduzz_api, "_token", token)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", Client)
    result = asyncio.run(eduzz_api.webhook_setup_status())
    assert result["status"] == "configured_active"
    assert result["events"] == ["myeduzz.invoice_paid", "myeduzz.invoice_refunded"]
    assert result["matching_configurations"] == 1
    assert result["signature_key_status"] == "verified"
    assert "synthetic-conecta-hml-signing-secret" not in str(result)
    assert "secretId" not in str(result)
    assert "conecta.vivaion.com.br" not in str(result)


@pytest.mark.parametrize(("provider_secret", "expected_status"), [
    ("synthetic-conecta-hml-signing-secret", "verified"),
    ("different-synthetic-secret", "mismatch"),
])
def test_webhook_signing_secret_comparison_never_returns_the_secret(monkeypatch, provider_secret, expected_status):
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", "synthetic-conecta-hml-signing-secret")

    async def token(**_kwargs):
        return "test-token"

    class Response:
        status_code = 200
        def json(self): return [{"id": "hml-secret", "secret": provider_secret}]

    class Client:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def get(self, url, **_kwargs):
            assert url == "https://api.eduzz.com/webhook/v1/secret"
            return Response()

    monkeypatch.setattr(eduzz_api, "_token", token)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", Client)
    status, message = asyncio.run(eduzz_api._verify_webhook_signing_secret("hml-secret"))
    assert status == expected_status
    assert provider_secret not in message


def test_hml_webhook_creation_requires_matching_signing_key_and_never_calls_provider(monkeypatch):
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "hml-client-secret")

    async def current():
        return {"status": "configuration_missing", "signature_key_status": "mismatch"}

    class Client:
        def __init__(self, **_kwargs): raise AssertionError("provider writes are blocked before key verification")

    monkeypatch.setattr(eduzz_api, "webhook_setup_status", current)
    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", Client)
    result = asyncio.run(eduzz_api.create_hml_webhook_configuration())
    assert result["status"] == "signing_key_not_ready"
    assert "chave padrão HMAC" in result["message"]


def test_hml_webhook_creation_is_new_only_and_activates_filtered_target(monkeypatch):
    local_secret = "synthetic-conecta-hml-signing-secret"
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "hml-client-id")
    monkeypatch.setenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "hml-client-secret")
    monkeypatch.setenv("CONECTA_EDUZZ_WEBHOOK_SECRET", local_secret)
    monkeypatch.setattr(eduzz_api, "_token", lambda **_kwargs: asyncio.sleep(0, result="test-token"))
    monkeypatch.setattr(eduzz_api, "_webhook_setup_lock", asyncio.Lock())
    statuses = [
        {"status": "configuration_missing", "signature_key_status": "verified",
         "endpoint_url": "https://conecta-hml.vivaion.com.br/api/v1/integrations/eduzz/webhook"},
        {"status": "configured_active", "signature_key_status": "verified"},
    ]

    async def current(): return statuses.pop(0)
    async def default_secret(): return "ok", "default-secret-id", local_secret
    monkeypatch.setattr(eduzz_api, "webhook_setup_status", current)
    monkeypatch.setattr(eduzz_api, "_default_webhook_secret", default_secret)
    calls = []

    class Response:
        def __init__(self, status, payload): self.status_code, self.payload = status, payload
        def json(self): return self.payload

    class Client:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, url, *, headers, json):
            calls.append((url, json))
            if url.endswith("/subscription"):
                return Response(201, {"id": "hml-config-1", "secretId": "default-secret-id",
                                      "url": "https://conecta-hml.vivaion.com.br/api/v1/integrations/eduzz/webhook",
                                      "status": "disabled"})
            return Response(201, {"status": "active"})

    monkeypatch.setattr(eduzz_api.httpx, "AsyncClient", Client)
    result = asyncio.run(eduzz_api.create_hml_webhook_configuration())
    assert result["status"] == "created_active"
    create_url, body = calls[0]
    assert create_url == "https://api.eduzz.com/webhook/v1/subscription"
    assert body["url"] == "https://conecta-hml.vivaion.com.br/api/v1/integrations/eduzz/webhook"
    assert body["filters"] == [{"metadata": "productId", "values": ["3161694"]}]
    assert {event["name"] for event in body["events"]} == {
        "myeduzz.invoice_paid", "myeduzz.invoice_refunded", "myeduzz.invoice_waiting_refund",
        "myeduzz.invoice_chargeback", "myeduzz.contract_updated",
    }
    assert calls[1][0] == "https://api.eduzz.com/webhook/v1/subscription/hml-config-1/status"
