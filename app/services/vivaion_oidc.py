"""Configuration and OAuth client setup for the canonical Vivaion OIDC issuer."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlsplit

from authlib.integrations.starlette_client import OAuth


@dataclass(frozen=True)
class VivaionOidcSettings:
    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str
    post_logout_redirect_uri: str
    flow_secret: str
    allow_loopback_http: bool = False
    cpf_match_enabled: bool = False
    cpf_match_index_ready: bool = False
    verified_cpf_provisioning_enabled: bool = False
    auto_provision_enabled: bool = False


def _https_url(value: str, *, allow_loopback_http: bool = False) -> bool:
    try:
        parsed = urlsplit(value)
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            return False
        if parsed.scheme == "https":
            return True
        return bool(
            allow_loopback_http
            and parsed.scheme == "http"
            and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        )
    except ValueError:
        return False


def load_vivaion_oidc_settings(
    env: Mapping[str, str],
    *,
    environment: str,
    allowed_origins: set[str],
) -> VivaionOidcSettings | None:
    """Return None unless explicitly enabled; reject partial or unsafe config."""
    enabled = env.get("VIVAION_OIDC_ENABLED", "").strip() == "1"
    if not enabled:
        return None

    issuer = env.get("VIVAION_IDENTITY_ISSUER", "").strip()
    client_id = env.get("VIVAION_OIDC_CLIENT_ID", "").strip()
    client_secret = env.get("VIVAION_OIDC_CLIENT_SECRET", "")
    redirect_uri = env.get("VIVAION_OIDC_REDIRECT_URI", "").strip()
    post_logout_redirect_uri = env.get("VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI", "").strip()
    flow_secret = env.get("VIVAION_OIDC_FLOW_SECRET", "")
    cpf_match_enabled = env.get("VIVAION_OIDC_CPF_MATCH_ENABLED", "").strip() == "1"
    cpf_match_index_ready = env.get("VIVAION_IDENTITY_CPF_MATCH_INDEX_READY", "").strip() == "1"
    verified_cpf_provisioning_enabled = env.get("VIVAION_OIDC_VERIFIED_CPF_PROVISIONING_ENABLED", "").strip() == "1"
    auto_provision_enabled = env.get("VIVAION_OIDC_AUTO_PROVISION_ENABLED", "").strip() == "1"
    allow_loopback_http = environment in {"development", "test"}

    if not issuer or issuer.endswith("/") or not _https_url(issuer, allow_loopback_http=allow_loopback_http):
        raise RuntimeError("VIVAION_IDENTITY_ISSUER must be a valid HTTPS issuer")
    if not client_id or len(client_id) > 200:
        raise RuntimeError("VIVAION_OIDC_CLIENT_ID is required")
    if len(client_secret) < 32:
        raise RuntimeError("VIVAION_OIDC_CLIENT_SECRET must contain at least 32 characters")
    if len(flow_secret) < 32:
        raise RuntimeError("VIVAION_OIDC_FLOW_SECRET must contain at least 32 characters")
    if auto_provision_enabled and not (
        verified_cpf_provisioning_enabled or (cpf_match_enabled and cpf_match_index_ready)
    ):
        raise RuntimeError("VIVAION_OIDC_AUTO_PROVISION_ENABLED requires verified CPF provisioning or a ready CPF match index")
    if not redirect_uri or not _https_url(redirect_uri, allow_loopback_http=allow_loopback_http):
        raise RuntimeError("VIVAION_OIDC_REDIRECT_URI must be an exact safe callback URL")

    callback = urlsplit(redirect_uri)
    origin = f"{callback.scheme}://{callback.netloc}"
    if origin.rstrip("/") not in {value.rstrip("/") for value in allowed_origins}:
        raise RuntimeError("VIVAION_OIDC_REDIRECT_URI origin must match an allowed application origin")
    if callback.path != "/api/v1/auth/vivaion/callback" or callback.query or callback.fragment:
        raise RuntimeError("VIVAION_OIDC_REDIRECT_URI must use the registered callback path")
    if environment in {"staging", "production"} and callback.scheme != "https":
        raise RuntimeError("Secure environments require an HTTPS OIDC callback")

    logout_callback = urlsplit(post_logout_redirect_uri)
    if (not post_logout_redirect_uri
            or not _https_url(post_logout_redirect_uri, allow_loopback_http=allow_loopback_http)
            or logout_callback.scheme != callback.scheme
            or logout_callback.netloc != callback.netloc
            or logout_callback.path != "/api/v1/auth/vivaion/logout-callback"
            or logout_callback.query or logout_callback.fragment):
        raise RuntimeError("VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI must use the exact registered logout callback")
    if environment in {"staging", "production"} and logout_callback.scheme != "https":
        raise RuntimeError("Secure environments require an HTTPS OIDC logout callback")

    return VivaionOidcSettings(
        issuer=issuer,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        post_logout_redirect_uri=post_logout_redirect_uri,
        flow_secret=flow_secret,
        allow_loopback_http=allow_loopback_http,
        cpf_match_enabled=cpf_match_enabled,
        cpf_match_index_ready=cpf_match_index_ready,
        verified_cpf_provisioning_enabled=verified_cpf_provisioning_enabled,
        auto_provision_enabled=auto_provision_enabled,
    )


def register_vivaion_oidc_client(settings: VivaionOidcSettings):
    oauth = OAuth()
    oauth.register(
        name="vivaion",
        client_id=settings.client_id,
        client_secret=settings.client_secret,
        server_metadata_url=f"{settings.issuer}/.well-known/openid-configuration",
        client_kwargs={
            "scope": "openid email vivaion_cpf_match" if settings.cpf_match_enabled else "openid email",
            "code_challenge_method": "S256",
        },
    )
    return oauth.create_client("vivaion")
