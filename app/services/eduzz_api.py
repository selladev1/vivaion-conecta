"""Conecta Eduzz client with read verification and gated contract writes.

Read operations require myeduzz_subscriptions_read. Contract mutations require
myeduzz_subscriptions_write on the same OAuth application and an explicit
disabled-by-default feature flag. A single token cache is shared by reads and
writes so refreshes cannot invalidate one another inside this process.
This module never logs or returns buyer PII.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from datetime import datetime, time as datetime_time, timedelta, timezone
import os
import time
import re
import uuid
from typing import Any
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import httpx

API_BASE = "https://api.eduzz.com/myeduzz/v1"
TOKEN_URL = "https://accounts-api.eduzz.com/oauth/token"
CONECTA_PRODUCT_ID = "3161694"
REACTIVATION_VERIFICATION_ATTEMPTS = 12
REACTIVATION_VERIFICATION_INTERVAL_SECONDS = 1.5
CONTRACT_WRITE_VERIFICATION_ATTEMPTS = 12
CONTRACT_WRITE_VERIFICATION_INTERVAL_SECONDS = 1.5
_oauth_token_cache: str | None = None
_oauth_token_expires_at: float | None = None
_oauth_token_lock = asyncio.Lock()
_SUBSCRIPTION_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,96}$")
_ALLOWED_SUBSCRIPTION_STATUSES = frozenset({
    "upToDate", "awaitingPayment", "late", "canceled", "defaulter",
    "suspended", "trial", "finished", "free",
})


class EduzzApiError(RuntimeError):
    """Safe-to-display provider API error without response payload or token."""


class EduzzReactivationUncertain(EduzzApiError):
    """The write may have reached Eduzz; never retry it automatically."""


class EduzzReactivationPending(EduzzApiError):
    """Eduzz accepted reactivation, but a read has not confirmed the new state."""


class EduzzCancellationUncertain(EduzzApiError):
    """A cancellation may have reached Eduzz; never retry it blindly."""


class EduzzCancellationPending(EduzzApiError):
    """Eduzz accepted cancellation, but a read has not confirmed the new state."""


@dataclass(frozen=True)
class VerifiedSubscription:
    subscription_id: str
    product_verified: bool
    product_ids: tuple[str, ...]
    status: str
    interruption_type: str | None
    interruption_at: str | None
    remove_access_at: str | None
    next_due_at: str | None
    current_due_at: str | None
    frequency_type: str | None
    frequency_value: int | None
    paid_charges: int | None
    pending_charges: int | None
    price_currency: str | None
    price_value: Decimal | None


@dataclass(frozen=True)
class VerifiedInvoice:
    invoice_id: str
    subscription_id: str
    product_verified: bool
    product_ids: tuple[str, ...]
    status: str
    due_at: str | None
    currency: str | None
    amount: Decimal | None


def _oauth_client_credentials() -> tuple[str, str] | None:
    client_id = os.getenv("CONECTA_EDUZZ_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("CONECTA_EDUZZ_OAUTH_CLIENT_SECRET", "").strip()
    return (client_id, client_secret) if client_id and client_secret else None


def is_configured() -> bool:
    return _oauth_client_credentials() is not None


def reactivation_enabled() -> bool:
    enabled = os.getenv("CONECTA_EDUZZ_REACTIVATION_ENABLED", "").strip().lower() in {"1", "true", "yes"}
    return enabled and _oauth_client_credentials() is not None


def _cancellation_account_allowlist() -> set[uuid.UUID]:
    allowed: set[uuid.UUID] = set()
    for value in os.getenv("CONECTA_EDUZZ_CANCELLATION_ACCOUNT_ALLOWLIST", "").split(","):
        try:
            allowed.add(uuid.UUID(value.strip()))
        except (TypeError, ValueError, AttributeError):
            continue
    return allowed


def cancellation_processing_enabled() -> bool:
    """Whether the worker may scan Eduzz operations; mutations stay account-scoped."""
    enabled = os.getenv("CONECTA_EDUZZ_CANCELLATION_ENABLED", "").strip().lower() in {"1", "true", "yes"}
    if not enabled or _oauth_client_credentials() is None:
        return False
    if os.getenv("APP_ENV", "").strip().lower() != "production":
        return True
    return bool(_cancellation_account_allowlist())


def cancellation_enabled(account_id: uuid.UUID | str | None = None) -> bool:
    """Authorize cancellation only for an explicitly allowlisted production account."""
    if not cancellation_processing_enabled():
        return False
    if os.getenv("APP_ENV", "").strip().lower() != "production":
        return True
    if account_id is None:
        return False
    try:
        candidate = uuid.UUID(str(account_id))
    except (TypeError, ValueError, AttributeError):
        return False
    return candidate in _cancellation_account_allowlist()


def _identifier(value: str, label: str) -> str:
    normalized = str(value or "").strip()
    if not _SUBSCRIPTION_ID_RE.fullmatch(normalized):
        raise EduzzApiError(f"Identificador {label} inválido")
    return normalized


async def _token(*, force_refresh: bool = False, rejected_token: str | None = None) -> str:
    """Get and cache the shared read/write app token in this API process."""
    global _oauth_token_cache, _oauth_token_expires_at
    credentials = _oauth_client_credentials()
    if credentials is None:
        raise EduzzApiError("Credencial de leitura Eduzz do Conecta não configurada")

    now = time.monotonic()
    if rejected_token and _oauth_token_cache != rejected_token and _oauth_token_cache:
        return _oauth_token_cache
    if not force_refresh and _oauth_token_cache and (
        _oauth_token_expires_at is None or now < _oauth_token_expires_at
    ):
        return _oauth_token_cache

    async with _oauth_token_lock:
        now = time.monotonic()
        if rejected_token and _oauth_token_cache != rejected_token and _oauth_token_cache:
            return _oauth_token_cache
        if not force_refresh and _oauth_token_cache and (
            _oauth_token_expires_at is None or now < _oauth_token_expires_at
        ):
            return _oauth_token_cache
        client_id, client_secret = credentials
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(5.0, connect=1.0),
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = await client.post(
                    TOKEN_URL,
                    headers={"Accept": "application/json"},
                    json={"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret},
                )
            if response.status_code in {401, 403}:
                raise EduzzApiError("Aplicativo Eduzz sem autorização para emitir token")
            if response.status_code < 200 or response.status_code >= 300:
                raise EduzzApiError(f"Autenticação Eduzz falhou (HTTP {response.status_code})")
            payload = response.json()
        except EduzzApiError:
            raise
        except httpx.TimeoutException:
            raise EduzzApiError("Tempo esgotado ao autenticar na Eduzz") from None
        except (httpx.HTTPError, ValueError):
            raise EduzzApiError("Não foi possível autenticar na Eduzz") from None

        token = payload.get("access_token") if isinstance(payload, dict) else None
        token_type = payload.get("token_type") if isinstance(payload, dict) else None
        if (not isinstance(token, str) or not token.strip() or len(token) > 8192
                or (token_type is not None and str(token_type).lower() != "bearer")):
            raise EduzzApiError("A Eduzz retornou uma credencial inválida")
        try:
            ttl = max(0, int(payload.get("expires_in", 0)))
        except (TypeError, ValueError, OverflowError):
            ttl = 0
        _oauth_token_cache = token.strip()
        # The docs show expires_in=0/null for non-expiring tokens. Cache them
        # until rejected; a 401 causes exactly one coordinated refresh and retry.
        _oauth_token_expires_at = time.monotonic() + max(1, ttl - min(60, max(5, ttl * 0.1))) if ttl else None
        return _oauth_token_cache


async def _write_token(*, force_refresh: bool = False, rejected_token: str | None = None) -> str:
    """Use the same refreshed token for reads and contract writes."""
    return await _token(force_refresh=force_refresh, rejected_token=rejected_token)


async def _get_json(path: str) -> Any:
    url = f"{API_BASE}/{path.lstrip('/')}"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(4.0, connect=1.0),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            token = await _token()
            response = await client.get(
                url,
                headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            )
            if response.status_code == 401 and _oauth_client_credentials() is not None:
                token = await _token(force_refresh=True, rejected_token=token)
                response = await client.get(
                    url,
                    headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
                )
        if response.status_code in {401, 403}:
            raise EduzzApiError("Token Eduzz sem autenticação ou escopo de leitura necessário")
        if response.status_code == 404:
            raise EduzzApiError("Registro não encontrado na Eduzz")
        if response.status_code < 200 or response.status_code >= 300:
            raise EduzzApiError(f"Consulta Eduzz falhou (HTTP {response.status_code})")
        try:
            return response.json()
        except ValueError:
            raise EduzzApiError("Resposta JSON da Eduzz inválida") from None
    except EduzzApiError:
        raise
    except httpx.TimeoutException:
        raise EduzzApiError("Tempo esgotado ao consultar a Eduzz") from None
    except httpx.HTTPError:
        raise EduzzApiError("Não foi possível consultar a Eduzz") from None


async def find_subscription_by_first_invoice(invoice_id: str, created_at: str) -> str:
    """Resolve an initial invoice to one subscription using Eduzz's firstInvoiceId."""
    inv_id = _identifier(invoice_id, "da fatura")
    if not isinstance(created_at, str) or len(created_at) > 80:
        raise EduzzApiError("Data de criação da fatura inválida")
    try:
        instant = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        raise EduzzApiError("Data de criação da fatura inválida") from None
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise EduzzApiError("Data de criação da fatura sem fuso horário")
    day = instant.astimezone(timezone.utc).date()
    start = datetime.combine(day - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    end = datetime.combine(day + timedelta(days=1), datetime_time(23, 59, 59), tzinfo=timezone.utc)
    params = {
        "page": 1,
        "itemsPerPage": 100,
        "startDate": start.isoformat().replace("+00:00", "Z"),
        "endDate": end.isoformat().replace("+00:00", "Z"),
        "filterBy": "creation",
    }
    payload = await _get_json(f"subscriptions?{urlencode(params)}")
    document = payload.get("data") if isinstance(payload, dict) else None
    document = document if isinstance(document, dict) else payload
    pages = _safe_int(document.get("pages")) if isinstance(document, dict) else None
    pages = max(1, pages or 1)
    if pages > 10:
        raise EduzzApiError("A busca de assinatura retornou páginas demais para uma conferência segura")

    matches: set[str] = set()
    for page in range(1, pages + 1):
        if page > 1:
            params["page"] = page
            payload = await _get_json(f"subscriptions?{urlencode(params)}")
            document = payload.get("data") if isinstance(payload, dict) else None
            document = document if isinstance(document, dict) else payload
        rows = document.get("items") if isinstance(document, dict) else document
        if not isinstance(rows, list) or len(rows) > 1000:
            raise EduzzApiError("Formato da lista de assinaturas Eduzz inválido")
        for row in rows:
            if not isinstance(row, dict) or str(row.get("firstInvoiceId", "")).strip() != inv_id:
                continue
            candidate = row.get("id")
            if isinstance(candidate, str) and _SUBSCRIPTION_ID_RE.fullmatch(candidate.strip()):
                matches.add(candidate.strip())
    if len(matches) != 1:
        raise EduzzApiError("A fatura não identifica uma única assinatura Eduzz")
    return next(iter(matches))


def _document(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        payload = payload["data"]
    if not isinstance(payload, dict):
        raise EduzzApiError("Formato de resposta de assinatura inválido")
    return payload


def _product_ids(rows: Any) -> tuple[str, ...]:
    if not isinstance(rows, list):
        return ()
    values: set[str] = set()
    for row in rows[:100]:
        if isinstance(row, dict) and row.get("id") is not None:
            value = str(row["id"]).strip()
            if re.fullmatch(r"[0-9]{1,32}", value):
                values.add(value)
    return tuple(sorted(values))


def _safe_date(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > 80:
        return None
    return value if value.strip() else None


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if 0 <= number <= 1_000_000 else None


def _money(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount < 0 or amount > Decimal("10000000"):
        return None
    return amount.quantize(Decimal("0.01"))



async def verify_product_offer() -> dict[str, Any]:
    """Read product 3161694 and the configured checkout offer without PII."""
    product = _document(await _get_json(f"products/{CONECTA_PRODUCT_ID}"))
    if str(product.get("id", "")).strip() != CONECTA_PRODUCT_ID:
        raise EduzzApiError("A Eduzz retornou outro produto para o identificador Conecta")
    raw_offers = await _get_json(f"products/{CONECTA_PRODUCT_ID}/offers")
    if isinstance(raw_offers, dict) and isinstance(raw_offers.get("data"), list):
        offers = raw_offers["data"]
    elif isinstance(raw_offers, dict) and isinstance(raw_offers.get("items"), list):
        offers = raw_offers["items"]
    else:
        offers = raw_offers
    if not isinstance(offers, list) or len(offers) > 1000:
        raise EduzzApiError("Formato da lista de ofertas Eduzz inválido")

    payment = product.get("payment") if isinstance(product.get("payment"), dict) else {}
    product_price = payment.get("price") if isinstance(payment.get("price"), dict) else {}
    product_currency = product_price.get("currency")
    product_currency = product_currency.upper() if isinstance(product_currency, str) else None
    product_amount = _money(product_price.get("value"))
    expected_checkout = os.getenv("CONECTA_EDUZZ_CHECKOUT_URL", "").strip()
    matched_offer = None
    expected_parts = urlsplit(expected_checkout) if expected_checkout else None
    for candidate in offers:
        if not isinstance(candidate, dict):
            continue
        candidate_url = candidate.get("checkoutUrl") or candidate.get("checkout_url")
        if not isinstance(candidate_url, str):
            continue
        candidate_parts = urlsplit(candidate_url.strip())
        if expected_parts and (
            candidate_parts.scheme == expected_parts.scheme == "https"
            and candidate_parts.hostname == expected_parts.hostname == "chk.eduzz.com"
            and candidate_parts.path.rstrip("/") == expected_parts.path.rstrip("/")
            and not candidate_parts.username and not candidate_parts.password
        ):
            matched_offer = candidate
            break

    offer_price = matched_offer.get("defaultPrice") if isinstance(matched_offer, dict) else None
    if not isinstance(offer_price, dict) and isinstance(matched_offer, dict):
        offer_price = matched_offer.get("default_price")
    if not isinstance(offer_price, dict):
        offer_price = {}
    offer_currency = offer_price.get("currency")
    offer_currency = offer_currency.upper() if isinstance(offer_currency, str) else None
    offer_amount = _money(offer_price.get("value"))
    offer_recurrence = matched_offer.get("recurrence") if isinstance(matched_offer, dict) else None
    if not isinstance(offer_recurrence, dict):
        offer_recurrence = payment.get("recurrence") if isinstance(payment.get("recurrence"), dict) else {}
    frequency = offer_recurrence.get("frequency") if isinstance(offer_recurrence.get("frequency"), dict) else offer_recurrence
    frequency_type = frequency.get("type") if isinstance(frequency, dict) else None
    frequency_value = _safe_int(frequency.get("value")) if isinstance(frequency, dict) else None
    recurrence_data_available = bool(frequency_type)
    monthly_verified = frequency_type == "monthly" and frequency_value in {None, 1}
    offer_checkout = matched_offer.get("checkoutUrl") or matched_offer.get("checkout_url") if matched_offer else None
    checkout_url = None
    if isinstance(offer_checkout, str):
        checkout_parts = urlsplit(offer_checkout.strip())
        if (checkout_parts.scheme == "https" and checkout_parts.hostname == "chk.eduzz.com"
                and not checkout_parts.username and not checkout_parts.password):
            checkout_url = urlunsplit((checkout_parts.scheme, checkout_parts.netloc, checkout_parts.path, "", ""))
    catalog_details_match = bool(
        product.get("status") == "active"
        and payment.get("type") == "subscription"
        and product_currency == "BRL"
        and product_amount == Decimal("9.90")
        and matched_offer is not None
        and offer_currency == "BRL"
        and offer_amount == Decimal("9.90")
    )
    catalog_match = catalog_details_match and monthly_verified
    return {
        "product_id": CONECTA_PRODUCT_ID,
        "product_name": str(product.get("name") or "")[:160],
        "product_status": str(product.get("status") or "unknown")[:40],
        "payment_type": str(payment.get("type") or "unknown")[:40],
        "product_currency": product_currency,
        "product_price": str(product_amount) if product_amount is not None else None,
        "offer_id": str(matched_offer.get("id"))[:96] if matched_offer and matched_offer.get("id") is not None else None,
        "offer_name": str(matched_offer.get("name") or "")[:160] if matched_offer else None,
        "offer_currency": offer_currency,
        "offer_price": str(offer_amount) if offer_amount is not None else None,
        "checkout_url_matches": matched_offer is not None,
        "checkout_url": checkout_url if matched_offer is not None else None,
        "catalog_details_passed": catalog_details_match,
        "monthly_recurrence_data_available": recurrence_data_available,
        "monthly_recurrence_verified": monthly_verified,
        "catalog_validation_passed": catalog_match,
        "checkout_released": False,
    }

async def verify_subscription(subscription_id: str) -> VerifiedSubscription:
    """Read a subscription and return only the fields needed by Conecta."""
    sub_id = _identifier(subscription_id, "da assinatura")
    raw = _document(await _get_json(f"subscriptions/{quote(sub_id, safe='')}"))
    returned_id = str(raw.get("id", "")).strip()
    if returned_id != sub_id:
        raise EduzzApiError("A assinatura retornada não corresponde ao identificador consultado")
    status = raw.get("status")
    if not isinstance(status, str) or status not in _ALLOWED_SUBSCRIPTION_STATUSES:
        raise EduzzApiError("Estado de assinatura Eduzz desconhecido")

    products = _product_ids(raw.get("products"))
    recurrence = raw.get("recurrence") if isinstance(raw.get("recurrence"), dict) else {}
    interruption = raw.get("interruption") if isinstance(raw.get("interruption"), dict) else {}
    frequency = recurrence.get("frequency") if isinstance(recurrence.get("frequency"), dict) else {}
    frequency_type = frequency.get("type")
    if frequency_type not in {"daily", "weekly", "monthly", "yearly"}:
        frequency_type = None
    charges = raw.get("charges") if isinstance(raw.get("charges"), dict) else {}
    payment = raw.get("payment") if isinstance(raw.get("payment"), dict) else {}
    price = payment.get("price") if isinstance(payment.get("price"), dict) else {}

    currency = price.get("currency")
    currency = currency[:3].upper() if isinstance(currency, str) and re.fullmatch(r"[A-Za-z]{3}", currency) else None
    interruption_type = interruption.get("type")
    if interruption_type not in {"suspend", "cancel"}:
        interruption_type = None

    return VerifiedSubscription(
        subscription_id=sub_id,
        product_verified=CONECTA_PRODUCT_ID in products,
        product_ids=products,
        status=status,
        interruption_type=interruption_type,
        interruption_at=_safe_date(interruption.get("createdAt")),
        remove_access_at=_safe_date(interruption.get("removeAccessDate")),
        # The documented API uses *Date suffixes, while the live webhook/API
        # contract has also returned the webhook-shaped names without suffixes.
        # Accept both forms, but never infer a future charge from currentDue.
        next_due_at=_safe_date(recurrence.get("nextDueDate") or recurrence.get("nextDue")),
        current_due_at=_safe_date(recurrence.get("currentDueDate") or recurrence.get("currentDue")),
        frequency_type=frequency_type,
        frequency_value=_safe_int(frequency.get("value")),
        paid_charges=_safe_int(charges.get("paid")),
        pending_charges=_safe_int(charges.get("pending")),
        price_currency=currency,
        price_value=_money(price.get("value")),
    )


async def cancel_subscription(subscription_id: str, *, expected_monthly_price_cents: int,
                              account_id: uuid.UUID | str | None = None) -> VerifiedSubscription:
    """Permanently cancel one verified Conecta subscription and verify it.

    Eduzz exposes cancellation as a bulk endpoint; sending a one-item list keeps
    the operation bounded to the contract already stored by Conecta. A 202 is
    only an acknowledgement. The local worker must wait for GET to confirm the
    terminal canceled state before changing its ledger. Ambiguous writes are
    quarantined and never retried automatically.
    """
    import asyncio

    sub_id = _identifier(subscription_id, "da assinatura")
    if not cancellation_enabled(account_id):
        raise EduzzApiError("Cancelamento Eduzz desabilitado ou sem credencial OAuth de escrita")
    if (isinstance(expected_monthly_price_cents, bool)
            or not isinstance(expected_monthly_price_cents, int)
            or not 100 <= expected_monthly_price_cents <= 1_000_000):
        raise EduzzApiError("Valor mensal esperado inválido")

    before = await verify_subscription(sub_id)
    if (not before.product_verified or before.status not in {"upToDate", "awaitingPayment"}
            or before.frequency_type != "monthly" or before.frequency_value != 1
            or before.price_currency != "BRL" or before.price_value is None
            or int(before.price_value * 100) != expected_monthly_price_cents):
        raise EduzzApiError("Contrato não está ativo ou diverge do produto, preço ou recorrência aprovados")
    if before.pending_charges != 0 or not await verify_no_pending_invoices(sub_id):
        raise EduzzApiError("Contrato possui cobrança pendente ou estado financeiro não verificável")

    url = f"{API_BASE}/subscriptions/bulk-cancel"
    body = {"subscriptions": [sub_id], "cancelReason": "Benefício Vivaion Conecta"}
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(6.0, connect=1.0), trust_env=False, follow_redirects=False,
        ) as client:
            token = await _write_token()
            response = await client.post(
                url, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, json=body,
            )
            if response.status_code == 401:
                token = await _write_token(force_refresh=True, rejected_token=token)
                response = await client.post(
                    url, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, json=body,
                )
        if response.status_code in {401, 403}:
            raise EduzzApiError("Token Eduzz sem autenticação ou escopo de cancelamento necessário")
        if response.status_code == 422:
            # A contract may have changed between the preflight GET and POST.
            current = await verify_subscription(sub_id)
            if current.status == "canceled" and current.interruption_type == "cancel" and current.product_verified:
                return current
            raise EduzzApiError("Eduzz recusou o cancelamento; contrato permaneceu sem confirmação")
        if response.status_code < 200 or response.status_code >= 300:
            raise EduzzApiError(f"Solicitação de cancelamento Eduzz recusada (HTTP {response.status_code})")
    except EduzzApiError:
        raise
    except (httpx.TimeoutException, httpx.HTTPError):
        raise EduzzCancellationUncertain("Resultado do cancelamento é incerto; não repetir automaticamente") from None

    for attempt in range(CONTRACT_WRITE_VERIFICATION_ATTEMPTS):
        if attempt:
            await asyncio.sleep(CONTRACT_WRITE_VERIFICATION_INTERVAL_SECONDS)
        verified = await verify_subscription(sub_id)
        if verified.status == "canceled" and verified.interruption_type == "cancel" and verified.product_verified:
            return verified
        if verified.status not in {"upToDate", "awaitingPayment", "late", "defaulter"}:
            raise EduzzCancellationUncertain("Estado do contrato mudou sem confirmação segura do cancelamento")
    raise EduzzCancellationPending("Eduzz aceitou a solicitação, mas ainda não confirmou o cancelamento")


async def reactivate_subscription(subscription_id: str, *, expected_monthly_price_cents: int) -> VerifiedSubscription:
    """Request Eduzz reactivation only after strict local and provider checks.

    A successful POST is asynchronous. The function returns only after a GET
    confirms an active monthly Conecta subscription with a future due date.
    Any ambiguous write result raises a distinct exception so a worker will not
    submit the potentially charge-triggering request twice.
    """
    import asyncio

    sub_id = _identifier(subscription_id, "da assinatura")
    if not reactivation_enabled():
        raise EduzzApiError("Reativação Eduzz desabilitada ou sem credencial OAuth de escrita")
    if isinstance(expected_monthly_price_cents, bool) or not isinstance(expected_monthly_price_cents, int) or not 100 <= expected_monthly_price_cents <= 1_000_000:
        raise EduzzApiError("Valor mensal esperado inválido")

    before = await verify_subscription(sub_id)
    if (before.subscription_id != sub_id or not before.product_verified
            or before.status != "suspended" or before.interruption_type != "suspend"):
        raise EduzzApiError("Contrato não está suspenso pelo Conecta ou não corresponde ao produto")
    if (before.frequency_type != "monthly" or before.frequency_value != 1
            or before.price_currency != "BRL" or before.price_value is None
            or int(before.price_value * 100) != expected_monthly_price_cents):
        raise EduzzApiError("Contrato suspenso diverge do preço ou da recorrência aprovada")
    if before.pending_charges != 0:
        raise EduzzApiError("Contrato possui cobrança pendente ou estado de cobranças não verificável")

    url = f"{API_BASE}/subscriptions/{quote(sub_id, safe='')}/reactivate"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(6.0, connect=1.0),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            token = await _write_token()
            response = await client.post(
                url,
                headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            )
            if response.status_code == 401:
                token = await _write_token(force_refresh=True, rejected_token=token)
                response = await client.post(
                    url,
                    headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
                )
        if response.status_code in {401, 403}:
            raise EduzzApiError("Token Eduzz sem autenticação ou escopo de escrita necessário")
        if response.status_code < 200 or response.status_code >= 300:
            raise EduzzApiError(f"Solicitação de reativação Eduzz recusada (HTTP {response.status_code})")
    except EduzzApiError:
        raise
    except (httpx.TimeoutException, httpx.HTTPError):
        # The provider may have accepted the request before the connection failed.
        raise EduzzReactivationUncertain("Resultado da solicitação de reativação é incerto; não repetir automaticamente") from None

    for attempt in range(REACTIVATION_VERIFICATION_ATTEMPTS):
        if attempt:
            await asyncio.sleep(REACTIVATION_VERIFICATION_INTERVAL_SECONDS)
        verified = await verify_subscription(sub_id)
        if verified.status == "upToDate":
            from datetime import datetime, timezone
            due_raw = verified.next_due_at or verified.current_due_at
            try:
                due = datetime.fromisoformat((due_raw or "").replace("Z", "+00:00"))
            except ValueError:
                due = None
            if (verified.product_verified and verified.frequency_type == "monthly"
                    and verified.frequency_value == 1 and verified.price_currency == "BRL"
                    and verified.price_value is not None
                    and int(verified.price_value * 100) == expected_monthly_price_cents
                    and verified.pending_charges == 0
                    and due is not None and due.tzinfo is not None and due > datetime.now(timezone.utc)):
                return verified
            raise EduzzReactivationUncertain("Contrato reativado, mas produto, preço ou próxima cobrança diverge do ledger")
        if verified.status != "suspended":
            raise EduzzReactivationUncertain("Estado da assinatura mudou sem confirmação segura")
    raise EduzzReactivationPending("Eduzz aceitou a solicitação, mas ainda não confirmou a reativação")


async def verify_no_pending_invoices(subscription_id: str) -> bool:
    """Return true only when Eduzz lists no open or financially unresolved invoices.

    The subscription `charges.pending` counter is useful but does not identify
    which invoice is still open. The read-only invoice endpoint is checked before
    a manual pause can convert paid time into a local protected credit.
    """
    sub_id = _identifier(subscription_id, "da assinatura")
    payload = await _get_json(f"subscriptions/{quote(sub_id, safe='')}/invoices")
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        payload = payload["data"]
    rows = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or len(rows) > 1000:
        raise EduzzApiError("Formato da lista de faturas Eduzz inválido")

    known_statuses = {
        "open", "processing", "paid", "canceled", "waitingDocuments", "waitingRefund",
        "refunded", "analysing", "duplicated", "expired", "recovering", "internal",
        "trial", "deleted", "waitingPayment", "refused", "overdue", "scheduled",
        "negotiated", "partialRefund",
    }
    settled_statuses = {"paid", "canceled", "refunded", "expired", "duplicated", "internal", "trial", "deleted", "refused"}
    for invoice in rows:
        if not isinstance(invoice, dict):
            raise EduzzApiError("Formato de fatura Eduzz inválido")
        if str(invoice.get("subscriptionId", "")).strip() != sub_id:
            raise EduzzApiError("A lista contém fatura de outra assinatura")
        status = invoice.get("status")
        if not isinstance(status, str) or status not in known_statuses:
            raise EduzzApiError("Estado de fatura Eduzz desconhecido")
        # `partialRefund`, disputes, negotiated bills and all non-terminal states
        # remain for an operator to reconcile; do not infer their charge effect.
        if status not in settled_statuses:
            return False
    return True


async def verify_invoice(subscription_id: str, invoice_id: str) -> VerifiedInvoice:
    """Find one invoice in the subscription response and verify its product."""
    sub_id = _identifier(subscription_id, "da assinatura")
    inv_id = _identifier(invoice_id, "da fatura")
    payload = await _get_json(f"subscriptions/{quote(sub_id, safe='')}/invoices")
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        payload = payload["data"]
    rows = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or len(rows) > 1000:
        raise EduzzApiError("Formato da lista de faturas Eduzz inválido")
    invoice = next((
        row for row in rows[:1000]
        if isinstance(row, dict) and str(row.get("id", "")).strip() == inv_id
    ), None)
    if invoice is None:
        raise EduzzApiError("Fatura não encontrada para esta assinatura")
    if str(invoice.get("subscriptionId", "")).strip() != sub_id:
        raise EduzzApiError("A fatura retornada não pertence à assinatura consultada")

    items = invoice.get("items") if isinstance(invoice.get("items"), list) else []
    product_ids: set[str] = set()
    for item in items[:100]:
        product = item.get("product") if isinstance(item, dict) else None
        if isinstance(product, dict):
            product_ids.update(_product_ids([product]))
    payment = invoice.get("payment") if isinstance(invoice.get("payment"), dict) else {}
    amount = payment.get("amount") if isinstance(payment.get("amount"), dict) else {}
    currency = amount.get("currency")
    currency = currency[:3].upper() if isinstance(currency, str) and re.fullmatch(r"[A-Za-z]{3}", currency) else None
    status = invoice.get("status")
    if not isinstance(status, str) or len(status) > 40:
        raise EduzzApiError("Estado de fatura Eduzz inválido")

    return VerifiedInvoice(
        invoice_id=inv_id,
        subscription_id=sub_id,
        product_verified=CONECTA_PRODUCT_ID in product_ids,
        product_ids=tuple(sorted(product_ids)),
        status=status,
        due_at=_safe_date(invoice.get("dueDate")),
        currency=currency,
        amount=_money(amount.get("value")),
    )
