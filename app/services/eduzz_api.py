"""Read-only Eduzz MyEduzz API client for Conecta HML reconciliation.

Requires a Conecta-specific OAuth user token with myeduzz_subscriptions_read.
This module never changes a contract and never logs or returns buyer PII.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import os
import re
from typing import Any
from urllib.parse import quote

import httpx

API_BASE = "https://api.eduzz.com/myeduzz/v1"
CONECTA_PRODUCT_ID = "3161694"
_SUBSCRIPTION_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,96}$")
_ALLOWED_SUBSCRIPTION_STATUSES = frozenset({
    "upToDate", "awaitingPayment", "late", "canceled", "defaulter",
    "suspended", "trial", "finished", "free",
})


class EduzzApiError(RuntimeError):
    """Safe-to-display provider API error without response payload or token."""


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


def is_configured() -> bool:
    return bool(os.getenv("CONECTA_EDUZZ_ACCESS_TOKEN", "").strip())


def _identifier(value: str, label: str) -> str:
    normalized = str(value or "").strip()
    if not _SUBSCRIPTION_ID_RE.fullmatch(normalized):
        raise EduzzApiError(f"Identificador {label} inválido")
    return normalized


def _token() -> str:
    value = os.getenv("CONECTA_EDUZZ_ACCESS_TOKEN", "").strip()
    if not value:
        raise EduzzApiError("Credencial de leitura Eduzz do Conecta não configurada")
    return value


async def _get_json(path: str) -> Any:
    token = [REDACTED]
    url = f"{API_BASE}/{path.lstrip('/')}"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(4.0, connect=1.0),
            trust_env=False,
            follow_redirects=False,
        ) as client:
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
        next_due_at=_safe_date(recurrence.get("nextDueDate")),
        current_due_at=_safe_date(recurrence.get("currentDueDate")),
        frequency_type=frequency_type,
        frequency_value=_safe_int(frequency.get("value")),
        paid_charges=_safe_int(charges.get("paid")),
        pending_charges=_safe_int(charges.get("pending")),
        price_currency=currency,
        price_value=_money(price.get("value")),
    )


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
