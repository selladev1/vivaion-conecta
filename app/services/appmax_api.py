"""Fail-closed verification of Appmax HML webhooks against the authenticated API."""
from __future__ import annotations

import os
from typing import Any

import httpx


class AppmaxConfigurationError(RuntimeError):
    pass


class AppmaxVerificationError(RuntimeError):
    pass


AUTH_URL = "https://auth.sandboxappmax.com.br/oauth2/token"
API_URL = "https://api.sandboxappmax.com.br"
_TIMEOUT = httpx.Timeout(1.25, connect=0.5)


def is_configured() -> bool:
    return all(os.getenv(key, "").strip() for key in (
        "APPMAX_SANDBOX_CLIENT_ID", "APPMAX_SANDBOX_CLIENT_SECRET",
        "APPMAX_SANDBOX_SITE_ID", "APPMAX_SANDBOX_APP_ID",
    ))


async def verify_appmax_event(event: dict[str, Any], subscription_id: str,
                              order_id: str) -> dict[str, str | None]:
    """Confirm tenant and live status; webhook content alone is never trusted."""
    client_id = os.getenv("APPMAX_SANDBOX_CLIENT_ID", "").strip()
    client_secret = os.getenv("APPMAX_SANDBOX_CLIENT_SECRET", "").strip()
    site_id = os.getenv("APPMAX_SANDBOX_SITE_ID", "").strip()
    app_id = os.getenv("APPMAX_SANDBOX_APP_ID", "").strip()
    if not all((client_id, client_secret, site_id, app_id)):
        raise AppmaxConfigurationError("Appmax sandbox settings are incomplete")
    if event.get("site_id") != site_id or event.get("app_id") != app_id:
        raise AppmaxVerificationError("Appmax webhook tenant mismatch")

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            token_response = await client.post(AUTH_URL, data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            }, headers={"Accept": "application/json"})
            token_response.raise_for_status()
            access_token = token_response.json().get("access_token")
            if not isinstance(access_token, str) or not access_token:
                raise AppmaxVerificationError("Appmax returned no access token")
            headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
            response = await client.get(f"{API_URL}/v1/subscriptions/{subscription_id}", headers=headers)
            response.raise_for_status()
            envelope = response.json()
            subscription = envelope.get("data") if isinstance(envelope, dict) else None
            if not isinstance(subscription, dict):
                raise AppmaxVerificationError("Appmax subscription response is invalid")
            returned_id = subscription.get("subscription_id", subscription.get("id"))
            if str(returned_id) != subscription_id:
                raise AppmaxVerificationError("Appmax subscription identity mismatch")
            status = str(subscription.get("status", "")).strip().lower()
            event_name = event.get("event")
            expected_status = {
                "subscription_created": {"active"},
                "subscription_cancelation": {"cancelled", "canceled"},
                "subscription_paused": {"paused"},
                "subscription_resumed": {"active"},
            }.get(event_name)
            if expected_status is not None and status not in expected_status:
                raise AppmaxVerificationError("Appmax subscription state does not match event")

            order_status: str | None = None
            if event_name == "subscription_charge_success":
                if not order_id:
                    raise AppmaxVerificationError("Successful charge has no order id")
                charges = subscription.get("charges", [])
                linked_charge = next((charge for charge in charges if isinstance(charge, dict)
                                      and str(charge.get("order_id")) == order_id), None)
                if linked_charge is None or str(linked_charge.get("status", "")).lower() != "paid":
                    raise AppmaxVerificationError("Charge is not listed as paid on the subscription")
                order_response = await client.get(f"{API_URL}/v1/orders/{order_id}", headers=headers)
                order_response.raise_for_status()
                order_envelope = order_response.json()
                order = order_envelope.get("data", {}).get("order") if isinstance(order_envelope, dict) else None
                if not isinstance(order, dict) or str(order.get("id")) != order_id:
                    raise AppmaxVerificationError("Appmax order identity mismatch")
                order_status = str(order.get("status", "")).strip().lower()
                if order_status not in {"aprovado", "integrado"}:
                    raise AppmaxVerificationError("Appmax order is not paid")
            return {"subscription_status": status, "order_status": order_status}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise AppmaxVerificationError("Appmax API verification failed") from exc
