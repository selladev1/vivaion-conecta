"""Resolve trusted Vivaion OIDC subjects to Conecta product accounts.

The caller must validate the ID token with the configured issuer, audience,
nonce, and signature before passing claims here. This service intentionally
never links an existing account by matching email or CPF.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import uuid
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, ExternalIdentity


class IdentityResolutionError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class IdentityResolution:
    account: Account
    created: bool


def _valid_issuer(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and len(value) <= 500
        )
    except ValueError:
        return False


def resolve_vivaion_identity(
    session: Session,
    claims: dict[str, object],
    *,
    expected_issuer: str,
) -> IdentityResolution:
    """Return an existing linked account or provision a new empty Conecta account.

    `claims` must come only from a cryptographically validated OIDC ID token.
    `vivaion_cpf_verified` is an issuer assertion, not a CPF value; Conecta
    receives no CPF and stores no CPF fingerprint as a side effect of SSO.
    """
    if not _valid_issuer(expected_issuer) or claims.get("iss") != expected_issuer:
        raise IdentityResolutionError("IDENTITY_ISSUER_INVALID")

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 500:
        raise IdentityResolutionError("IDENTITY_SUBJECT_INVALID")
    subject = subject.strip()

    if claims.get("email_verified") is not True:
        raise IdentityResolutionError("IDENTITY_EMAIL_UNVERIFIED")
    if claims.get("vivaion_cpf_verified") is not True:
        raise IdentityResolutionError("IDENTITY_CPF_UNVERIFIED")

    email = claims.get("email")
    if not isinstance(email, str):
        raise IdentityResolutionError("IDENTITY_EMAIL_INVALID")
    normalized_email = email.strip().casefold()
    if (
        len(normalized_email) > 320
        or not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", normalized_email)
    ):
        raise IdentityResolutionError("IDENTITY_EMAIL_INVALID")

    linked = session.scalar(
        select(ExternalIdentity)
        .where(
            ExternalIdentity.issuer == expected_issuer,
            ExternalIdentity.subject == subject,
        )
        .with_for_update()
    )
    if linked is not None:
        account = session.scalar(
            select(Account).where(Account.id == linked.account_id).with_for_update()
        )
        if account is None or account.status != "active":
            raise IdentityResolutionError("IDENTITY_ACCOUNT_UNAVAILABLE")
        return IdentityResolution(account=account, created=False)

    existing_account = session.scalar(
        select(Account)
        .where(Account.email_normalized == normalized_email)
        .with_for_update()
    )
    if existing_account is not None:
        # Email match is only a conflict signal. It cannot prove account control.
        raise IdentityResolutionError("IDENTITY_ACCOUNT_LINK_REQUIRED")

    account = Account(
        id=uuid.uuid4(),
        email_normalized=normalized_email,
        status="active",
        cpf_fingerprint=None,
    )
    session.add(account)
    session.flush()
    session.add(ExternalIdentity(
        id=uuid.uuid4(),
        account_id=account.id,
        issuer=expected_issuer,
        subject=subject,
        provider="vivaion_oidc",
    ))
    session.flush()
    return IdentityResolution(account=account, created=True)
