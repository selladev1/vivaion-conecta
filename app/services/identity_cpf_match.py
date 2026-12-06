"""Signed, read-only CPF match endpoint for the Vivaion Identity provider."""
from __future__ import annotations

import hashlib
import hmac
import re
import time
import uuid

from sqlalchemy import select
from app.db.models import Account, ExternalIdentity


def verify_match_request(raw_body: bytes, timestamp: str, signature: str, secret: str, *, now: int | None = None) -> bool:
    """Verify a bounded, short-lived HMAC request without accepting stale signatures."""
    if (len(raw_body) > 4096 or not re.fullmatch(r"[0-9]{10,13}", timestamp or "")
            or not re.fullmatch(r"[a-fA-F0-9]{64}", signature or "")
            or not re.fullmatch(r"[a-fA-F0-9]{64,}", secret or "")):
        return False
    try:
        stamp = int(timestamp)
    except ValueError:
        return False
    seconds = stamp // 1000 if stamp > 10_000_000_000 else stamp
    if abs((int(time.time()) if now is None else now) - seconds) > 60:
        return False
    expected = hmac.new(secret.encode("ascii"), timestamp.encode("ascii") + b"." + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.lower())


def match_account(session: Session, payload: object, *, expected_issuer: str) -> str:
    """Return a bounded match state; never creates a link or mutates an account."""
    if not isinstance(payload, dict) or set(payload) != {"cpf_fingerprint", "issuer", "phase", "request_id", "subject"}:
        return "conflict"
    fingerprint, issuer, subject = payload.get("cpf_fingerprint"), payload.get("issuer"), payload.get("subject")
    if payload.get("phase") not in {"check", "link"}:
        return "conflict"
    try:
        uuid.UUID(str(payload.get("request_id")))
    except (TypeError, ValueError):
        return "conflict"
    if (not expected_issuer or issuer != expected_issuer or not isinstance(subject, str)
            or not subject.strip() or len(subject) > 500 or not isinstance(fingerprint, str)
            or not re.fullmatch(r"[a-f0-9]{64}", fingerprint)):
        return "conflict"

    existing = session.scalar(select(ExternalIdentity).where(
        ExternalIdentity.issuer == issuer, ExternalIdentity.subject == subject,
    ).with_for_update())
    if existing is not None:
        account = session.get(Account, existing.account_id)
        if account is None or account.status != "active" or account.cpf_match_fingerprint != fingerprint:
            return "conflict"
        return "already_linked"

    matches = session.scalars(select(Account).where(Account.cpf_match_fingerprint == fingerprint).limit(2)).all()
    if len(matches) > 1:
        return "ambiguous"
    if not matches:
        return "no_match"
    if matches[0].status != "active":
        return "conflict"
    # A CPF match does not prove control of an existing Conecta account.
    # The user must authenticate locally and explicitly approve linking.
    return "requires_auth"
