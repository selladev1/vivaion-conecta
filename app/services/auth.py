"""Password, verification and opaque-cookie session primitives.

Callers own the SQLAlchemy transaction. Passwords and bearer tokens are never
stored in plaintext; only the injected mail adapter receives a verification
capability.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    AccountCredential,
    AccountSession,
    EmailVerificationToken,
)

PASSWORD_SCRYPT_N = 1 << 15
PASSWORD_SCRYPT_R = 8
PASSWORD_SCRYPT_P = 1
PASSWORD_SCRYPT_MAXMEM = 64 * 1024 * 1024
VERIFICATION_TTL = timedelta(hours=24)
SESSION_TTL = timedelta(hours=12)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    if len(password) < 12 or len(password) > 128 or len(password.encode("utf-8")) > 512:
        raise ValueError("Password must contain 12 to 128 characters")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt,
        n=PASSWORD_SCRYPT_N, r=PASSWORD_SCRYPT_R, p=PASSWORD_SCRYPT_P,
        dklen=64, maxmem=PASSWORD_SCRYPT_MAXMEM,
    )
    return f"scrypt${PASSWORD_SCRYPT_N}${PASSWORD_SCRYPT_R}${PASSWORD_SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, n, r, p, salt_hex, digest_hex = encoded.split("$", 5)
        if algorithm != "scrypt" or (int(n), int(r), int(p)) != (
            PASSWORD_SCRYPT_N, PASSWORD_SCRYPT_R, PASSWORD_SCRYPT_P
        ):
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
            n=int(n), r=int(r), p=int(p), dklen=len(bytes.fromhex(digest_hex)),
            maxmem=PASSWORD_SCRYPT_MAXMEM,
        )
        return hmac.compare_digest(actual.hex(), digest_hex)
    except (ValueError, TypeError, MemoryError):
        return False


def create_pending_account(session: Session, email: str, password: str,
                           *, now: datetime | None = None) -> tuple[Account, str]:
    now = now or datetime.now(timezone.utc)
    normalized = email.strip().casefold()
    password_hash = hash_password(password)
    account = Account(id=uuid.uuid4(), email_normalized=normalized,
                      status="pending_verification", created_at=now)
    session.add(account)
    session.flush()
    session.add(AccountCredential(account_id=account.id, password_hash=password_hash, changed_at=now))
    raw_token = secrets.token_urlsafe(32)
    session.add(EmailVerificationToken(
        id=uuid.uuid4(), account_id=account.id, token_hash=_sha256(raw_token),
        expires_at=now + VERIFICATION_TTL, created_at=now,
    ))
    session.flush()
    return account, raw_token


def verify_email(session: Session, raw_token: str,
                 *, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    token = session.scalar(
        select(EmailVerificationToken)
        .where(EmailVerificationToken.token_hash == _sha256(raw_token))
        .with_for_update()
    )
    expires_at = token.expires_at if token is not None else None
    if expires_at is not None and expires_at.tzinfo is None:
        # SQLite test adapter returns naive values for timezone-aware columns.
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if token is None or token.consumed_at is not None or expires_at <= now:
        return False
    account = session.scalar(
        select(Account).where(Account.id == token.account_id).with_for_update()
    )
    if account is None or account.status != "pending_verification":
        return False
    token.consumed_at = now
    account.status = "active"
    session.flush()
    return True


def authenticate(session: Session, email: str, password: str) -> Account | None:
    normalized = email.strip().casefold()
    account = session.scalar(select(Account).where(Account.email_normalized == normalized))
    credential = session.get(AccountCredential, account.id) if account else None
    # Always perform one scrypt operation to reduce address/status enumeration.
    password_valid = verify_password(
        password,
        credential.password_hash if credential is not None else _DUMMY_PASSWORD_HASH,
    )
    if account is None or credential is None or account.status != "active" or not password_valid:
        return None
    return account


def create_session(session: Session, account_id: uuid.UUID,
                   *, now: datetime | None = None) -> tuple[str, str, AccountSession]:
    now = now or datetime.now(timezone.utc)
    raw_token = secrets.token_urlsafe(32)
    raw_csrf = secrets.token_urlsafe(32)
    row = AccountSession(
        id=uuid.uuid4(), account_id=account_id,
        token_hash=_sha256(raw_token), csrf_hash=_sha256(raw_csrf),
        expires_at=now + SESSION_TTL, created_at=now,
    )
    session.add(row)
    # Bound active sessions; retain up to five newest per account.
    existing = session.scalars(
        select(AccountSession).where(
            AccountSession.account_id == account_id,
            AccountSession.revoked_at.is_(None),
            AccountSession.expires_at > now,
            AccountSession.id != row.id,
        ).order_by(AccountSession.created_at.desc(), AccountSession.id.desc()).with_for_update()
    ).all()
    for old in existing[4:]:
        old.revoked_at = now
    session.flush()
    return raw_token, raw_csrf, row


def get_session(session: Session, raw_token: str,
                *, now: datetime | None = None) -> tuple[AccountSession, Account] | None:
    now = now or datetime.now(timezone.utc)
    row = session.scalar(
        select(AccountSession).where(
            AccountSession.token_hash == _sha256(raw_token),
            AccountSession.revoked_at.is_(None),
            AccountSession.expires_at > now,
        )
    )
    if row is None:
        return None
    account = session.get(Account, row.account_id)
    if account is None or account.status != "active":
        return None
    return row, account


def check_csrf(row: AccountSession, cookie_token: str, header_token: str) -> bool:
    if not cookie_token or not header_token or not hmac.compare_digest(cookie_token, header_token):
        return False
    return hmac.compare_digest(row.csrf_hash, _sha256(cookie_token))


_DUMMY_PASSWORD_HASH = (
    "scrypt$32768$8$1$00112233445566778899aabbccddeeff$"
    "5ae0c29893028980eb9aeeb4333af096b0cbf7b11ff43b62474c64d0b4dd8658"
    "d08b8a69f84e594e0161cdaece209c66feed23e9f2fd80eed2f6b7c317e59b5f"
)
