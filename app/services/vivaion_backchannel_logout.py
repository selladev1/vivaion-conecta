"""Strict OIDC Back-Channel Logout token verification for Conecta."""
from __future__ import annotations

from datetime import datetime, timezone
import time

import httpx
from joserfc import jwk, jwt
from joserfc.jwt import JWTClaimsRegistry

LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"
MAX_LOGOUT_TOKEN_AGE_SECONDS = 300
_JWKS_CACHE: dict[str, tuple[float, jwk.KeySet]] = {}


class VivaionLogoutJwksUnavailable(RuntimeError):
    pass


def _key_set(issuer: str) -> jwk.KeySet:
    cached = _JWKS_CACHE.get(issuer)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    url = issuer.rstrip("/") + "/jwks.json"
    try:
        response = httpx.get(url, timeout=httpx.Timeout(3.0, connect=1.0), trust_env=False, follow_redirects=False)
        if response.status_code != 200:
            raise VivaionLogoutJwksUnavailable("LOGOUT_JWKS_UNAVAILABLE")
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list) or not payload["keys"]:
            raise VivaionLogoutJwksUnavailable("LOGOUT_JWKS_INVALID")
        key_set = jwk.KeySet.import_key_set(payload)
    except VivaionLogoutJwksUnavailable:
        raise
    except Exception:
        raise VivaionLogoutJwksUnavailable("LOGOUT_JWKS_UNAVAILABLE") from None
    _JWKS_CACHE[issuer] = (time.monotonic() + 300, key_set)
    return key_set


def verify_vivaion_logout_token(raw_token: str, *, issuer: str, client_id: str) -> dict[str, object]:
    if not issuer.startswith("https://") or not client_id:
        raise ValueError("LOGOUT_CLIENT_NOT_CONFIGURED")
    token = jwt.decode(raw_token, _key_set(issuer), algorithms=["RS256"])
    claims = token.claims
    header = token.header
    if header.get("alg") != "RS256" or header.get("typ") != "logout+jwt" or not header.get("kid"):
        raise ValueError("LOGOUT_HEADER_INVALID")
    now = int(datetime.now(timezone.utc).timestamp())
    JWTClaimsRegistry(
        now=now, leeway=10,
        iss={"essential": True, "value": issuer},
        aud={"essential": True, "value": client_id},
        iat={"essential": True}, exp={"essential": True},
    ).validate(claims)
    iat, exp = claims.get("iat"), claims.get("exp")
    events = claims.get("events")
    if (claims.get("iss") != issuer or claims.get("aud") != client_id
            or not isinstance(iat, int) or isinstance(iat, bool) or iat > now + 10
            or not isinstance(exp, int) or isinstance(exp, bool) or exp <= iat
            or exp - iat > MAX_LOGOUT_TOKEN_AGE_SECONDS
            or now - iat > MAX_LOGOUT_TOKEN_AGE_SECONDS
            or not isinstance(claims.get("jti"), str) or not claims["jti"] or len(claims["jti"]) > 128
            or not isinstance(claims.get("sub"), str) or not claims["sub"] or len(claims["sub"]) > 500
            or "nonce" in claims or "sid" in claims
            or not isinstance(events, dict) or set(events) != {LOGOUT_EVENT}
            or events[LOGOUT_EVENT] != {}):
        raise ValueError("LOGOUT_CLAIMS_INVALID")
    return dict(claims)
