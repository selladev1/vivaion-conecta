"""Isolated Eduzz HML event inbox for Vivaion Conecta.

This receiver verifies the original-body HMAC and durably stores only a
PII-minimized event envelope. Paid access requires administrative reconciliation. Optional trial access
requires the explicit feature gate, a signed checkout reference and provider
read verification before the dedicated reconciler grants a bounded entitlement.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models import CommercialCheckoutAttempt, CommercialSubscription, ProviderEvent
from app.services.eduzz_trial import reconcile_trial_event, trial_access_enabled

async def apply_verified_trial(factory, event_id):
    try:
        return await reconcile_trial_event(factory, event_id)
    except Exception:
        raise HTTPException(status_code=503, detail="Verificação do trial Eduzz temporariamente indisponível") from None


router = APIRouter()
EDUZZ_CONECTA_PRODUCT_ID = "3161694"
EDUZZ_WEBHOOK_PATH = "/api/v1/integrations/eduzz/webhook"
MAX_EDUZZ_BODY_BYTES = 65_536
_SIGNATURE_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_CHECKOUT_REFERENCE_RE = re.compile(r"^vc_[0-9a-f]{32}$")


class EduzzRawBodyCapture:
    """Capture/replay only the dedicated webhook body for raw HMAC validation."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not (
            scope.get("type") == "http"
            and scope.get("method") == "POST"
            and scope.get("path") == EDUZZ_WEBHOOK_PATH
        ):
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                return
            if message.get("type") != "http.request":
                continue
            chunk = message.get("body", b"")
            total += len(chunk)
            if total > MAX_EDUZZ_BODY_BYTES:
                body = b'{"detail":"Corpo muito grande"}'
                await send({
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"cache-control", b"no-store")],
                })
                await send({"type": "http.response.body", "body": body})
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break

        raw_body = b"".join(chunks)
        scope.setdefault("state", {})["conecta_eduzz_raw_body"] = raw_body
        replayed = False

        async def replay_receive():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": raw_body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        await self.app(scope, replay_receive, send)


def _bounded_text(value: Any, *, limit: int = 160) -> str | None:
    if not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def _product_ids(data: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    direct = data.get("productId")
    if direct is not None:
        value = _bounded_text(direct, limit=64)
        if value:
            found.add(value)
    for key, id_key in (("items", "productId"), ("products", "id")):
        rows = data.get(key)
        if isinstance(rows, list):
            for row in rows[:100]:
                if isinstance(row, dict):
                    value = _bounded_text(row.get(id_key), limit=64)
                    if value:
                        found.add(value)
    return found


def _checkout_reference(data: dict[str, Any]) -> str | None:
    utm = data.get("utm")
    if not isinstance(utm, dict):
        utm = data.get("utmNullable")
    if not isinstance(utm, dict):
        return None
    value = _bounded_text(utm.get("content"), limit=48)
    return value if value and _CHECKOUT_REFERENCE_RE.fullmatch(value) else None


def _normalized_envelope(payload: dict[str, Any], data: dict[str, Any],
                         product_ids: set[str]) -> dict[str, Any]:
    contract = data.get("contract")
    if not isinstance(contract, dict):
        contract = data.get("contractNullable")
    if not isinstance(contract, dict):
        contract = {}
    event_name = str(payload.get("event", ""))
    invoice_id = data.get("id") if event_name.startswith("myeduzz.invoice_") else None
    contract_id = contract.get("id")
    if contract_id is None and event_name.startswith("myeduzz.contract_"):
        contract_id = data.get("id")
    return {
        "event": _bounded_text(payload.get("event"), limit=100),
        "product_id": EDUZZ_CONECTA_PRODUCT_ID,
        "provider_product_ids": [EDUZZ_CONECTA_PRODUCT_ID],
        "invoice_id": _bounded_text(invoice_id, limit=96),
        "contract_id": _bounded_text(contract_id, limit=96),
        "checkout_reference": _checkout_reference(data),
        "status": _bounded_text(contract.get("status") or data.get("status"), limit=80),
        "reason": _bounded_text(data.get("reason"), limit=80),
        "sent_date": _bounded_text(payload.get("sentDate"), limit=80),
        "paid_at": _bounded_text(data.get("paidAt") or data.get("paidAtNullable"), limit=80),
        "created_at": _bounded_text(data.get("createdAt") or data.get("createdAtNullable"), limit=80),
        "entitlement_applied": False,
    }


@router.post(EDUZZ_WEBHOOK_PATH)
async def receive_eduzz_event(request: Request):
    secret = os.getenv("CONECTA_EDUZZ_WEBHOOK_SECRET", "").strip()
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Webhook Eduzz do Conecta não configurado")

    raw_body = request.scope.get("state", {}).get("conecta_eduzz_raw_body")
    if not isinstance(raw_body, bytes) or not raw_body:
        raise HTTPException(status_code=400, detail="Corpo original do webhook indisponível")

    supplied = request.headers.get("x-signature", "").strip()
    if not _SIGNATURE_RE.fullmatch(supplied):
        raise HTTPException(status_code=401, detail="Assinatura do webhook inválida")

    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied.lower()):
        raise HTTPException(status_code=401, detail="Assinatura do webhook inválida")

    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="JSON do webhook inválido") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Envelope do webhook inválido")

    raw_event_id = payload.get("id")
    event_id = str(raw_event_id).strip() if isinstance(raw_event_id, (str, int)) else ""
    if not event_id or len(event_id) > 160:
        raise HTTPException(status_code=422, detail="ID de evento Eduzz inválido")

    event_name = _bounded_text(payload.get("event"), limit=100)
    data = payload.get("data")
    if not event_name or not isinstance(data, dict):
        raise HTTPException(status_code=422, detail="Evento Eduzz incompleto")

    supported_events = {
        "myeduzz.invoice_paid",
        "myeduzz.invoice_refunded",
        "myeduzz.invoice_waiting_refund",
        "myeduzz.invoice_chargeback",
        "myeduzz.contract_created",
        "myeduzz.contract_updated",
    }
    if event_name not in supported_events:
        return JSONResponse({"ok": True, "ignored": True}, status_code=200)

    product_ids = _product_ids(data)
    if product_ids != {EDUZZ_CONECTA_PRODUCT_ID}:
        # A shared/ambiguous payload must never enter the Conecta database.
        return JSONResponse({"ok": True, "ignored": True}, status_code=200)

    envelope = _normalized_envelope(payload, data, product_ids)
    event_hash = hashlib.sha256(raw_body).hexdigest()
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise HTTPException(status_code=503, detail="Banco do Conecta indisponível")

    try:
        with session_factory() as session:
            existing = session.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "eduzz",
                ProviderEvent.provider_event_id == event_id,
            ))
            if existing is not None:
                if not hmac.compare_digest(existing.payload_sha256, event_hash):
                    raise HTTPException(status_code=409, detail="ID de evento Eduzz reutilizado")
                await apply_verified_trial(session_factory, event_id)
                return JSONResponse({"ok": True, "duplicate": True}, status_code=200)

            contract_id = envelope.get("contract_id")
            reference = envelope.get("checkout_reference")
            attempt = None
            if reference:
                attempt_id = uuid.UUID(hex=reference[3:])
                attempt = session.scalar(select(CommercialCheckoutAttempt).where(
                    CommercialCheckoutAttempt.id == attempt_id,
                    CommercialCheckoutAttempt.provider == "eduzz",
                ).with_for_update())
                if attempt is None:
                    envelope["checkout_reference_status"] = "unknown_reference"
                else:
                    if (contract_id is None and event_name.startswith("myeduzz.invoice_")
                            and attempt.provider_subscription_id):
                        contract_id = attempt.provider_subscription_id
                        envelope["contract_id"] = contract_id
                        envelope["contract_link_source"] = "previous_verified_checkout_event"
                    if attempt.status not in {"initiating", "payment_pending", "authorized", "review"}:
                        envelope["checkout_reference_status"] = "attempt_not_open"
                    elif contract_id and attempt.provider_subscription_id not in {None, contract_id}:
                        envelope["checkout_reference_status"] = "contract_conflict"
                    else:
                        conflict = session.scalar(select(CommercialCheckoutAttempt.id).where(
                            CommercialCheckoutAttempt.provider == "eduzz",
                            CommercialCheckoutAttempt.provider_subscription_id == contract_id,
                            CommercialCheckoutAttempt.id != attempt.id,
                        ).limit(1)) if contract_id else None
                        if conflict is None and contract_id and trial_access_enabled():
                            conflict = session.scalar(select(CommercialSubscription.id).where(
                                CommercialSubscription.provider == "eduzz",
                                CommercialSubscription.provider_subscription_id == contract_id,
                                CommercialSubscription.account_id != attempt.account_id,
                            ).limit(1))
                        if conflict is not None:
                            envelope["checkout_reference_status"] = "contract_conflict"
                        else:
                            if trial_access_enabled() and attempt.status == "payment_pending" and event_name in {"myeduzz.contract_created", "myeduzz.contract_updated"}:
                                envelope["trial_checkout_eligible"] = True
                            if contract_id:
                                attempt.provider_subscription_id = contract_id
                            if attempt.status in {"initiating", "payment_pending", "authorized"}:
                                attempt.status = "review"
                            envelope["checkout_reference_status"] = "matched_api_verification_required"
                            if event_name.startswith("myeduzz.contract_") and contract_id:
                                prior_events = session.scalars(select(ProviderEvent).where(
                                    ProviderEvent.provider == "eduzz",
                                    ProviderEvent.processing_status == "received",
                                    ProviderEvent.normalized_data["checkout_reference"].as_string() == reference,
                                ).with_for_update()).all()
                                for prior in prior_events:
                                    prior_data = dict(prior.normalized_data or {})
                                    if (prior_data.get("event", "").startswith("myeduzz.invoice_")
                                            and not prior_data.get("contract_id")):
                                        prior_data["contract_id"] = contract_id
                                        prior_data["contract_link_source"] = "checkout_reference"
                                        prior_data["checkout_reference_status"] = "matched_api_verification_required"
                                        prior.normalized_data = prior_data
            elif contract_id:
                attempt = session.scalar(select(CommercialCheckoutAttempt).where(
                    CommercialCheckoutAttempt.provider == "eduzz",
                    CommercialCheckoutAttempt.provider_subscription_id == contract_id,
                ).with_for_update())
                if attempt is not None:
                    envelope["checkout_reference_status"] = "matched_by_contract_api_verification_required"

            session.add(ProviderEvent(
                id=uuid.uuid4(),
                provider="eduzz",
                provider_event_id=event_id,
                payload_sha256=event_hash,
                normalized_data=envelope,
                processing_status="received",
            ))
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = session.scalar(select(ProviderEvent).where(
                    ProviderEvent.provider == "eduzz",
                    ProviderEvent.provider_event_id == event_id,
                ))
                if existing is None:
                    # A concurrent checkout binding can fail before this event is stored.
                    raise
                if hmac.compare_digest(existing.payload_sha256, event_hash):
                    await apply_verified_trial(session_factory, event_id)
                    return JSONResponse({"ok": True, "duplicate": True}, status_code=200)
                raise HTTPException(status_code=409, detail="Evento Eduzz em conflito") from None
    except HTTPException:
        raise
    except Exception:
        # Do not log provider payloads or buyer data. A 503 lets Eduzz retry.
        raise HTTPException(status_code=503, detail="Não foi possível registrar o evento Eduzz") from None

    applied = await apply_verified_trial(session_factory, event_id)
    return JSONResponse({"ok": True, "status": "received", "entitlement_applied": applied}, status_code=202)
