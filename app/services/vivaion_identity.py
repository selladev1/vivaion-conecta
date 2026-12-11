"""Resolve trusted Vivaion OIDC subjects to Conecta product accounts.

The caller must validate the ID token with the configured issuer, audience,
nonce, and signature before passing claims here. Email alone never links an
account; first-time provisioning can trust a verified CPF claim from the
canonical Identity issuer without a cross-app CPF matcher.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import uuid
from urllib.parse import urlsplit

from sqlalchemy import func, select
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
    linked: bool = False


def _valid_issuer(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        secure_origin = parsed.scheme == "https"
        loopback_http = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
        return (
            (secure_origin or loopback_http)
            and bool(parsed.hostname)
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and len(value) <= 500
        )
    except ValueError:
        return False


def _validate_claims(
    claims: dict[str, object], expected_issuer: str, expected_audience: str,
) -> tuple[str, str, str]:
    if not _valid_issuer(expected_issuer) or claims.get("iss") != expected_issuer:
        raise IdentityResolutionError("IDENTITY_ISSUER_INVALID")

    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 500:
        raise IdentityResolutionError("IDENTITY_SUBJECT_INVALID")
    subject = subject.strip()

    audience = claims.get("aud")
    audiences = [audience] if isinstance(audience, str) else audience
    if (not isinstance(audiences, list) or not expected_audience
            or expected_audience not in audiences):
        raise IdentityResolutionError("IDENTITY_AUDIENCE_INVALID")

    if claims.get("email_verified") is not True:
        raise IdentityResolutionError("IDENTITY_EMAIL_UNVERIFIED")
    cpf_match = claims.get("vivaion_cpf_match")
    if cpf_match is not None:
        if claims.get("vivaion_cpf_verified") is not True:
            raise IdentityResolutionError("IDENTITY_CPF_UNVERIFIED")
        if not isinstance(cpf_match, str) or not re.fullmatch(r"[a-f0-9]{64}", cpf_match):
            raise IdentityResolutionError("IDENTITY_CPF_MATCH_UNAVAILABLE")

    email = claims.get("email")
    if not isinstance(email, str):
        raise IdentityResolutionError("IDENTITY_EMAIL_INVALID")
    normalized_email = email.strip().casefold()
    if (
        len(normalized_email) > 320
        or not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", normalized_email)
    ):
        raise IdentityResolutionError("IDENTITY_EMAIL_INVALID")
    return subject, normalized_email, cpf_match if isinstance(cpf_match, str) else ""


def _lock_identity_resolution(
    session: Session, issuer: str, subject: str, cpf_match: str | None = None,
) -> None:
    """Serialize by exact subject, then optionally by verified CPF fingerprint."""
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext(
            f"conecta-vivaion-identity:{issuer}:{subject}",
        ))))
        if cpf_match:
            session.execute(select(func.pg_advisory_xact_lock(func.hashtext(
                f"conecta-vivaion-cpf-match:{issuer}:{cpf_match}",
            ))))


def _lock_provisioning_coverage(session: Session) -> None:
    """Serialize new-account decisions while checking legacy CPF coverage."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext(
            "conecta-vivaion-provisioning-coverage",
        ))))


def _find_identity(session: Session, issuer: str, subject: str) -> ExternalIdentity | None:
    return session.scalar(
        select(ExternalIdentity)
        .where(ExternalIdentity.issuer == issuer, ExternalIdentity.subject == subject)
        .with_for_update()
    )


def resolve_vivaion_identity(
    session: Session,
    claims: dict[str, object],
    *,
    expected_issuer: str,
    expected_audience: str,
    auto_provision_enabled: bool = False,
    cpf_match_enabled: bool = False,
    cpf_match_index_ready: bool = False,
    verified_cpf_provisioning_enabled: bool = False,
) -> IdentityResolution:
    """Resolve only an exact verified OIDC link; provisioning is separately gated.

    `claims` must come only from a cryptographically validated OIDC ID token.
    An exact issuer+subject link is authoritative after issuer, audience and
    verified-email validation. New-account creation additionally requires the
    explicit auto-provision flag and, depending on the selected gate, either
    a verified CPF match scope with a ready local index or a signed
    ``vivaion_cpf_verified`` claim. Email-only account linking is never done.
    """
    subject, email, cpf_match = _validate_claims(claims, expected_issuer, expected_audience)
    if verified_cpf_provisioning_enabled and not cpf_match_enabled:
        # Checksum-based launch trusts the Identity CPF-verification claim and
        # issuer+subject link; cross-app CPF fanout is deliberately optional.
        cpf_match = ""
    _lock_identity_resolution(session, expected_issuer, subject)
    linked = _find_identity(session, expected_issuer, subject)
    if linked is not None:
        account = session.scalar(
            select(Account).where(Account.id == linked.account_id).with_for_update()
        )
        if account is None or account.status != "active":
            raise IdentityResolutionError("IDENTITY_ACCOUNT_UNAVAILABLE")
        if cpf_match:
            # A verified CPF assertion cannot silently contradict an existing
            # explicit link. Unknown stored CPF state is also fail-closed.
            if account.cpf_match_fingerprint != cpf_match:
                raise IdentityResolutionError("IDENTITY_CPF_ACCOUNT_CONFLICT")
        return IdentityResolution(account=account, created=False)

    if not auto_provision_enabled:
        raise IdentityResolutionError("IDENTITY_AUTO_PROVISION_DISABLED")
    if verified_cpf_provisioning_enabled:
        method = claims.get("cpf_verification_method")
        if not isinstance(method, str) or method not in {"checksum", "serpro", "legacy", "manual"}:
            raise IdentityResolutionError("IDENTITY_CPF_VERIFICATION_METHOD_UNAVAILABLE")
        # Identity reports checksum-only CPF with vivaion_cpf_verified=false;
        # ownership-verified methods must still carry the verified claim.
        if method != "checksum" and claims.get("vivaion_cpf_verified") is not True:
            raise IdentityResolutionError("IDENTITY_CPF_UNVERIFIED")
    else:
        if not cpf_match_enabled:
            raise IdentityResolutionError("IDENTITY_CPF_MATCH_DISABLED")
        if not cpf_match:
            raise IdentityResolutionError("IDENTITY_CPF_MATCH_UNAVAILABLE")
        if not cpf_match_index_ready:
            raise IdentityResolutionError("IDENTITY_CPF_INDEX_NOT_READY")

    _lock_identity_resolution(session, expected_issuer, subject, cpf_match)
    # Recheck after acquiring both locks, protecting against a concurrent link
    # created between the first exact-subject lookup and the CPF lock.
    linked = _find_identity(session, expected_issuer, subject)
    if linked is not None:
        account = session.scalar(
            select(Account).where(Account.id == linked.account_id).with_for_update()
        )
        if account is None or account.status != "active":
            raise IdentityResolutionError("IDENTITY_ACCOUNT_UNAVAILABLE")
        if cpf_match and account.cpf_match_fingerprint != cpf_match:
            raise IdentityResolutionError("IDENTITY_CPF_ACCOUNT_CONFLICT")
        return IdentityResolution(account=account, created=False)

    # Keep decisions about new accounts consistent before reading the candidate rows.
    if not verified_cpf_provisioning_enabled:
        _lock_provisioning_coverage(session)
    existing_account = session.scalar(
        select(Account).where(Account.email_normalized == email).with_for_update()
    )
    cpf_account = None
    if cpf_match:
        cpf_account = session.scalar(
            select(Account).where(Account.cpf_match_fingerprint == cpf_match).with_for_update()
        )
    if cpf_account is not None:
        if cpf_account.status != "active":
            raise IdentityResolutionError("IDENTITY_ACCOUNT_UNAVAILABLE")
        if existing_account is not None and existing_account.id != cpf_account.id:
            raise IdentityResolutionError("IDENTITY_ACCOUNT_AMBIGUOUS")
        session.add(ExternalIdentity(
            id=uuid.uuid4(), account_id=cpf_account.id, issuer=expected_issuer,
            subject=subject, provider="vivaion_oidc",
        ))
        session.flush()
        return IdentityResolution(account=cpf_account, created=False, linked=True)
    if existing_account is not None:
        # Email match is only a conflict signal. It cannot prove account control.
        raise IdentityResolutionError("IDENTITY_ACCOUNT_LINK_REQUIRED")

    if not verified_cpf_provisioning_enabled:
        uncovered_legacy_account = session.scalar(
            select(Account.id)
            .where(
                Account.status == "active",
                Account.cpf_fingerprint.is_not(None),
                Account.cpf_match_fingerprint.is_(None),
            )
            .limit(1)
            .with_for_update()
        )
        if uncovered_legacy_account is not None:
            raise IdentityResolutionError("IDENTITY_CPF_COVERAGE_INDETERMINATE")

    account = Account(
        id=uuid.uuid4(), email_normalized=email, status="active", cpf_fingerprint=None,
        cpf_match_fingerprint=cpf_match or None,
    )
    session.add(account)
    session.flush()
    session.add(ExternalIdentity(
        id=uuid.uuid4(), account_id=account.id, issuer=expected_issuer,
        subject=subject, provider="vivaion_oidc",
    ))
    session.flush()
    return IdentityResolution(account=account, created=True)


def link_vivaion_identity(
    session: Session,
    claims: dict[str, object],
    *,
    expected_issuer: str,
    expected_audience: str,
    cpf_match_enabled: bool = False,
    cpf_match_index_ready: bool = False,
    target_account_id: str,
) -> IdentityResolution:
    """Attach an OIDC subject only to an already authenticated target account."""
    subject, _email, cpf_match = _validate_claims(claims, expected_issuer, expected_audience)
    try:
        account_uuid = uuid.UUID(target_account_id)
    except (TypeError, ValueError, AttributeError):
        raise IdentityResolutionError("IDENTITY_LINK_TARGET_INVALID") from None

    _lock_identity_resolution(session, expected_issuer, subject, cpf_match or None)
    account = session.scalar(
        select(Account).where(Account.id == account_uuid).with_for_update()
    )
    if account is None or account.status != "active":
        raise IdentityResolutionError("IDENTITY_ACCOUNT_UNAVAILABLE")

    existing = _find_identity(session, expected_issuer, subject)
    if existing is not None and existing.account_id != account.id:
        raise IdentityResolutionError("IDENTITY_ALREADY_LINKED")

    if existing is not None:
        if cpf_match and account.cpf_match_fingerprint not in (None, cpf_match):
            raise IdentityResolutionError("IDENTITY_CPF_ACCOUNT_CONFLICT")
        if cpf_match and cpf_match_enabled and cpf_match_index_ready:
            cpf_owner = session.scalar(
                select(Account).where(Account.cpf_match_fingerprint == cpf_match).with_for_update()
            )
            if cpf_owner is not None and cpf_owner.id != account.id:
                raise IdentityResolutionError("IDENTITY_ACCOUNT_AMBIGUOUS")
            account.cpf_match_fingerprint = cpf_match
        return IdentityResolution(account=account, created=False, linked=True)

    # This branch is reachable only when the caller already authenticated the
    # target account locally and recorded explicit link consent. Bind that
    # account to the exact issuer+subject without consulting email or requiring
    # the global CPF matcher. If a CPF HMAC is present, retain all matcher,
    # readiness, ownership, and conflict checks before persisting it.
    if cpf_match:
        if not cpf_match_enabled:
            raise IdentityResolutionError("IDENTITY_CPF_MATCH_DISABLED")
        if not cpf_match_index_ready:
            raise IdentityResolutionError("IDENTITY_CPF_INDEX_NOT_READY")
        if account.cpf_match_fingerprint not in (None, cpf_match):
            raise IdentityResolutionError("IDENTITY_CPF_ACCOUNT_CONFLICT")
        cpf_owner = session.scalar(
            select(Account).where(Account.cpf_match_fingerprint == cpf_match).with_for_update()
        )
        if cpf_owner is not None and cpf_owner.id != account.id:
            raise IdentityResolutionError("IDENTITY_ACCOUNT_AMBIGUOUS")

    # For no-CPF linking, persist only the explicit issuer+subject relation.
    # When the verified HMAC was supplied and checked above, persist only that
    # pairwise fingerprint; raw CPF never crosses this boundary.
    if cpf_match and cpf_match_enabled:
        account.cpf_match_fingerprint = cpf_match

    if existing is not None:
        return IdentityResolution(account=account, created=False, linked=True)

    session.add(ExternalIdentity(
        id=uuid.uuid4(), account_id=account.id, issuer=expected_issuer,
        subject=subject, provider="vivaion_oidc",
    ))
    session.flush()
    return IdentityResolution(account=account, created=False, linked=True)
