"""Fail-closed verification of Appmax HML webhooks against the authenticated API."""
from __future__ import annotations

import fcntl
import os
import uuid
from pathlib import Path
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx


class AppmaxConfigurationError(RuntimeError):
    pass


class AppmaxVerificationError(RuntimeError):
    pass


AUTH_URL = "https://auth.sandboxappmax.com.br/oauth2/token"
API_URL = "https://api.sandboxappmax.com.br"
_TIMEOUT = httpx.Timeout(1.25, connect=0.5)
_CHECKOUT_TIMEOUT = httpx.Timeout(6.0, connect=1.0)


def is_configured() -> bool:
    return all(os.getenv(key, "").strip() for key in (
        "APPMAX_SANDBOX_CLIENT_ID", "APPMAX_SANDBOX_CLIENT_SECRET",
        "APPMAX_SANDBOX_SITE_ID", "APPMAX_SANDBOX_APP_ID",
    ))


async def verify_appmax_event(event: dict[str, Any], subscription_id: str,
                              order_id: str) -> dict[str, str | int | None]:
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
            order_amount_cents: int | None = None
            if event_name in {"subscription_charge_success", "subscription_charge_failed"}:
                if not order_id:
                    raise AppmaxVerificationError("Subscription charge has no order id")
                order_response = await client.get(f"{API_URL}/v1/orders/{order_id}", headers=headers)
                order_response.raise_for_status()
                order_envelope = order_response.json()
                order = order_envelope.get("data", {}).get("order") if isinstance(order_envelope, dict) else None
                if not isinstance(order, dict) or str(order.get("id")) != order_id:
                    raise AppmaxVerificationError("Appmax order identity mismatch")
                order_status = str(order.get("status", "")).strip().lower()
                charges = subscription.get("charges", [])
                linked_charge = next((charge for charge in charges if isinstance(charge, dict)
                                      and str(charge.get("order_id")) == order_id), None)
                if linked_charge is None:
                    raise AppmaxVerificationError("Order is not linked to the Appmax subscription")
                if event_name == "subscription_charge_success":
                    if str(linked_charge.get("status", "")).lower() != "paid":
                        raise AppmaxVerificationError("Charge is not listed as paid on the subscription")
                    if order_status not in {"aprovado", "integrado"}:
                        raise AppmaxVerificationError("Appmax order is not paid")
                    try:
                        charge_value = Decimal(str(linked_charge.get("value")))
                        if not charge_value.is_finite() or charge_value <= 0:
                            raise InvalidOperation
                        order_amount_cents = int((charge_value * 100).quantize(Decimal("1")))
                    except (InvalidOperation, ValueError, TypeError):
                        raise AppmaxVerificationError("Appmax paid charge amount is invalid") from None
                elif (str(linked_charge.get("status", "")).lower() == "paid"
                      or order_status not in {"cancelado", "recusado_por_risco"}):
                    raise AppmaxVerificationError("Appmax order does not confirm a failed charge")
            next_charge_at = subscription.get("next_charge_at")
            return {
                "subscription_status": status,
                "order_status": order_status,
                "order_amount_cents": order_amount_cents,
                "next_charge_at": str(next_charge_at) if next_charge_at else None,
            }
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise AppmaxVerificationError("Appmax API verification failed") from exc


async def verify_appmax_order_event(event: dict[str, Any], order_id: str) -> dict[str, str | int | None]:
    """Authenticate order callbacks and fetch canonical order state for review."""
    client_id = os.getenv("APPMAX_SANDBOX_CLIENT_ID", "").strip()
    client_secret = os.getenv("APPMAX_SANDBOX_CLIENT_SECRET", "").strip()
    site_id = os.getenv("APPMAX_SANDBOX_SITE_ID", "").strip()
    app_id = os.getenv("APPMAX_SANDBOX_APP_ID", "").strip()
    if not all((client_id, client_secret, site_id, app_id)):
        raise AppmaxConfigurationError("Appmax sandbox settings are incomplete")
    if event.get("site_id") != site_id or event.get("app_id") != app_id:
        raise AppmaxVerificationError("Appmax webhook tenant mismatch")
    if not order_id.isdigit() or len(order_id) > 32:
        raise AppmaxVerificationError("Invalid Appmax order identifier")
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            token_response = await client.post(AUTH_URL, data={
                "grant_type": "client_credentials", "client_id": client_id,
                "client_secret": client_secret,
            }, headers={"Accept": "application/json"})
            token_response.raise_for_status()
            token = token_response.json().get("access_token")
            if not isinstance(token, str) or not token:
                raise AppmaxVerificationError("Appmax returned no access token")
            response = await client.get(f"{API_URL}/v1/orders/{order_id}", headers={
                "Authorization": f"Bearer {token}", "Accept": "application/json",
            })
            response.raise_for_status()
            envelope = response.json()
            order = envelope.get("data", {}).get("order") if isinstance(envelope, dict) else None
            if not isinstance(order, dict) or str(order.get("id")) != order_id:
                raise AppmaxVerificationError("Appmax order identity mismatch")
            total_paid = order.get("total_paid")
            amount_cents = total_paid if isinstance(total_paid, int) and total_paid >= 0 else None
            return {"order_status": str(order.get("status", "")).strip().lower(),
                    "order_amount_cents": amount_cents}
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise AppmaxVerificationError("Appmax order verification failed") from exc


class AppmaxCheckoutError(RuntimeError):
    pass


class AppmaxAmbiguousSubscriptionState(AppmaxCheckoutError):
    """Remote status cannot prove whether our earlier mutation succeeded."""


def _external_id_path() -> Path:
    return Path(os.getenv(
        "APPMAX_SANDBOX_EXTERNAL_ID_FILE",
        "/var/lib/vivaion-conecta-product-hml/appmax_external_id",
    ))


def sandbox_external_id() -> str | None:
    try:
        value = _external_id_path().read_text(encoding="ascii").strip()
    except FileNotFoundError:
        value = os.getenv("APPMAX_SANDBOX_EXTERNAL_ID", "").strip()
    except OSError:
        return None
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        return None
    return str(parsed) if parsed.version in {1, 2, 3, 4, 5} else None


def persist_sandbox_external_id(value: str) -> None:
    parsed = uuid.UUID(value)
    if parsed.version != 4 or str(parsed) != value:
        raise ValueError("Appmax external ID must be a canonical UUID v4")
    destination = _external_id_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as output:
            output.write(value + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, destination)
        directory = os.open(destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except BaseException:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        raise


def ensure_sandbox_external_id() -> str:
    """Return one stable installation ID across repeated Appmax health checks."""
    destination = _external_id_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock_path = destination.with_name(f".{destination.name}.lock")
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            raw = destination.read_text(encoding="ascii").strip()
            parsed = uuid.UUID(raw)
            if parsed.version in {1, 2, 3, 4, 5}:
                return str(parsed)
        except (FileNotFoundError, OSError, ValueError, AttributeError):
            pass
        value = str(uuid.uuid4())
        persist_sandbox_external_id(value)
        return value
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def is_checkout_configured() -> bool:
    return is_configured() and bool(sandbox_external_id())


async def _merchant_access_token(client: httpx.AsyncClient) -> str:
    client_id = os.getenv("APPMAX_SANDBOX_CLIENT_ID", "").strip()
    client_secret = os.getenv("APPMAX_SANDBOX_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise AppmaxCheckoutError("Appmax sandbox credentials are incomplete")
    response = await client.post(AUTH_URL, data={
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }, headers={"Accept": "application/json"})
    response.raise_for_status()
    data = response.json()
    token = data.get("access_token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token:
        raise AppmaxCheckoutError("Appmax authentication returned no token")
    return token


def _appmax_data(response: httpx.Response) -> dict[str, Any]:
    response.raise_for_status()
    body = response.json()
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise AppmaxCheckoutError("Appmax returned an invalid response")
    return data


async def create_customer_and_order(*, email: str, full_name: str, phone: str,
                                   document_number: str, ip: str,
                                   amount_cents: int) -> dict[str, str]:
    """Create a customer and a single monthly digital order; never logs buyer PII."""
    if not is_checkout_configured():
        raise AppmaxConfigurationError("Appmax sandbox checkout is not configured")
    if not 100 <= amount_cents <= 1_000_000:
        raise AppmaxCheckoutError("Configured checkout price is invalid")
    names = " ".join(full_name.split()).split(" ", 1)
    first_name = names[0]
    last_name = names[1] if len(names) > 1 else names[0]
    phone_digits = "".join(ch for ch in phone if ch.isdigit())
    try:
        async with httpx.AsyncClient(timeout=_CHECKOUT_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            token = await _merchant_access_token(client)
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json"}
            customer_response = await client.post(f"{API_URL}/v1/customers", headers=headers, json={
                "first_name": first_name,
                "last_name": last_name,
                "email": email,
                "phone": phone_digits,
                "ip": ip,
                "document_number": document_number,
            })
            customer_data = _appmax_data(customer_response)
            customer = customer_data.get("customer")
            customer_id = customer.get("id") if isinstance(customer, dict) else None
            if not isinstance(customer_id, (int, str)) or not str(customer_id).isdigit():
                raise AppmaxCheckoutError("Appmax customer response has no valid identifier")
            order_response = await client.post(f"{API_URL}/v1/orders", headers=headers, json={
                "customer_id": int(customer_id),
                "products_value": amount_cents,
                "discount_value": 0,
                "shipping_value": 0,
                "products": [{
                    "sku": "VIVAION-CONECTA-MENSAL",
                    "name": "Assinatura mensal Vivaion Conecta",
                    "quantity": 1,
                    "unit_value": amount_cents,
                    "type": "digital",
                }],
            })
            order_data = _appmax_data(order_response)
            order = order_data.get("order")
            order_id = order.get("id") if isinstance(order, dict) else None
            status = order.get("status") if isinstance(order, dict) else None
            if not isinstance(order_id, (int, str)) or not str(order_id).isdigit():
                raise AppmaxCheckoutError("Appmax order response has no valid identifier")
            return {"customer_id": str(customer_id), "order_id": str(order_id),
                    "order_status": str(status or "pendente").strip().lower()}
    except AppmaxCheckoutError:
        raise
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise AppmaxCheckoutError("Appmax could not create the checkout order") from exc


async def charge_card_order(*, customer_id: str, order_id: str, token: str,
                            document_number: str, holder_name: str) -> str:
    """Submit only an Appmax JS token; raw card fields never reach the Conecta API."""
    if not is_checkout_configured():
        raise AppmaxConfigurationError("Appmax sandbox checkout is not configured")
    if not customer_id.isdigit() or not order_id.isdigit():
        raise AppmaxCheckoutError("Invalid Appmax checkout identifiers")
    try:
        async with httpx.AsyncClient(timeout=_CHECKOUT_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            token_value = await _merchant_access_token(client)
            response = await client.post(f"{API_URL}/v1/payments/credit-card", headers={
                "Authorization": f"Bearer {token_value}", "Accept": "application/json",
                "Content-Type": "application/json",
            }, json={
                "order_id": int(order_id),
                "customer_id": int(customer_id),
                "payment_data": {"credit_card": {
                    "token": token,
                    "holder_document_number": document_number,
                    "holder_name": holder_name,
                    "installments": 1,
                    "soft_descriptor": "VIVAION",
                }},
            })
            data = _appmax_data(response)
            order = data.get("order")
            if not isinstance(order, dict) or str(order.get("id")) != order_id:
                raise AppmaxCheckoutError("Appmax payment response does not match the order")
            return str(order.get("status", "")).strip().lower()
    except AppmaxCheckoutError:
        raise
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise AppmaxCheckoutError("Appmax could not process the tokenized payment") from exc


async def get_appmax_order(order_id: str) -> dict[str, Any]:
    if not is_configured() or not order_id.isdigit():
        raise AppmaxConfigurationError("Appmax order verification is not configured")
    try:
        async with httpx.AsyncClient(timeout=_CHECKOUT_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            token = await _merchant_access_token(client)
            response = await client.get(f"{API_URL}/v1/orders/{order_id}", headers={
                "Authorization": f"Bearer {token}", "Accept": "application/json",
            })
            data = _appmax_data(response)
            order = data.get("order")
            if not isinstance(order, dict) or str(order.get("id")) != order_id:
                raise AppmaxCheckoutError("Appmax order identity mismatch")
            return order
    except AppmaxCheckoutError:
        raise
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise AppmaxCheckoutError("Appmax order verification failed") from exc


async def create_subscription_from_order(order_id: str) -> dict[str, str]:
    if not is_checkout_configured() or not order_id.isdigit():
        raise AppmaxConfigurationError("Appmax sandbox checkout is not configured")
    try:
        async with httpx.AsyncClient(timeout=_CHECKOUT_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            token = await _merchant_access_token(client)
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json"}
            response = await client.get(f"{API_URL}/v1/orders/{order_id}", headers=headers)
            data = _appmax_data(response)
            order = data.get("order")
            if not isinstance(order, dict) or str(order.get("id")) != order_id:
                raise AppmaxCheckoutError("Appmax order identity mismatch")
            if str(order.get("status", "")).strip().lower() not in {"aprovado", "integrado"}:
                raise AppmaxCheckoutError("Appmax order is not approved for a subscription")
            response = await client.post(f"{API_URL}/v1/subscriptions", headers=headers, json={
                "order_id": int(order_id), "interval": "month", "interval_count": 1,
            })
            sub_data = _appmax_data(response)
            subscription_id = sub_data.get("id", sub_data.get("subscription_id"))
            status = str(sub_data.get("status", "")).strip().lower()
            if not isinstance(subscription_id, (int, str)) or not str(subscription_id).isdigit() or status != "active":
                raise AppmaxCheckoutError("Appmax subscription response is incomplete")
            next_charge = sub_data.get("next_charge_at")
            return {"subscription_id": str(subscription_id), "status": status,
                    "next_charge_at": str(next_charge) if next_charge else ""}
    except AppmaxCheckoutError:
        raise
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise AppmaxCheckoutError("Appmax subscription creation failed") from exc


async def set_subscription_benefit_pause(subscription_id: str, *, pause_until: str | None,
                                         action: str | None = None, known_owned: bool = False) -> str:
    """Apply and verify a sandbox pause or reactivation for benefit automation."""
    if not is_configured() or not subscription_id.isdigit():
        raise AppmaxConfigurationError("Appmax sandbox subscription sync is not configured")
    enabled = os.getenv("CONECTA_APPMAX_BENEFIT_SYNC_ENABLED", "").strip().lower() in {"1", "true", "yes"}
    if not enabled:
        raise AppmaxConfigurationError("Appmax benefit synchronization is disabled")
    action = action or ("pause" if pause_until else "activate")
    if action not in {"pause", "activate"}:
        raise AppmaxConfigurationError("Unsupported subscription synchronization action")
    try:
        async with httpx.AsyncClient(timeout=_CHECKOUT_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            token = await _merchant_access_token(client)
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json"}
            url = f"{API_URL}/v1/subscriptions/{subscription_id}"
            current_response = await client.get(url, headers=headers)
            current = _appmax_data(current_response)
            data = current.get("subscription", current)
            if not isinstance(data, dict):
                raise AppmaxCheckoutError("Appmax subscription response is invalid")
            returned_id = data.get("subscription_id", data.get("id"))
            if str(returned_id) != subscription_id:
                raise AppmaxCheckoutError("Appmax subscription identity mismatch")
            current_status = str(data.get("status", "")).strip().lower()
            if action == "pause" and current_status not in {"active", "paused"}:
                raise AppmaxCheckoutError("Appmax subscription is not eligible for a benefit pause")
            if action == "activate" and current_status not in {"paused", "active"}:
                raise AppmaxCheckoutError("Appmax subscription is not eligible for benefit reactivation")
            if action == "pause" and current_status == "paused" and not known_owned:
                # A lost response to a prior pause is indistinguishable from a
                # manual pause; never claim the state or retry PATCH blindly.
                raise AppmaxAmbiguousSubscriptionState("Paused provider state has no verified Conecta ownership")
            if action == "pause" and current_status == "paused" and known_owned:
                return "paused"
            if action == "pause" and current_status == "paused" and pause_until:
                if str(data.get("paused_until", ""))[:10] == pause_until:
                    return "paused"
            if action == "activate" and current_status == "active":
                # Could be a lost result of an earlier activation or a manual
                # gateway change; do not silently claim the next-billing state.
                raise AppmaxAmbiguousSubscriptionState(
                    "Active provider state has no verified Conecta activation result"
                )
            endpoint = f"{url}/{'pause' if action == 'pause' else 'activate'}"
            payload = (
                {"reason": "vivaion_conecta_student_benefit", **({"paused_until": pause_until} if pause_until else {})}
                if action == "pause" else None
            )
            changed_response = await client.patch(endpoint, headers=headers, json=payload)
            changed = _appmax_data(changed_response)
            result = changed.get("subscription", changed)
            if not isinstance(result, dict):
                raise AppmaxCheckoutError("Appmax subscription mutation response is invalid")
            changed_id = result.get("subscription_id", result.get("id"))
            status = str(result.get("status", "")).strip().lower()
            expected = "paused" if action == "pause" else "active"
            if str(changed_id) != subscription_id or status != expected:
                raise AppmaxCheckoutError("Appmax subscription mutation was not confirmed")
            return status
    except AppmaxCheckoutError:
        raise
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise AppmaxCheckoutError("Appmax subscription synchronization failed") from exc
