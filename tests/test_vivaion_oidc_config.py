import pytest

from app.services.vivaion_oidc import load_vivaion_oidc_settings, register_vivaion_oidc_client


BASE = {
    "VIVAION_OIDC_ENABLED": "1",
    "VIVAION_IDENTITY_ISSUER": "https://identity-hml.example.test",
    "VIVAION_OIDC_CLIENT_ID": "conecta-hml",
    "VIVAION_OIDC_CLIENT_SECRET": "x" * 40,
    "VIVAION_OIDC_REDIRECT_URI": "https://conecta-hml.example.test/api/v1/auth/vivaion/callback",
    "VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI": "https://conecta-hml.example.test/api/v1/auth/vivaion/logout-callback",
    "VIVAION_OIDC_FLOW_SECRET": "y" * 40,
    "VIVAION_OIDC_CPF_MATCH_ENABLED": "0",
    "VIVAION_IDENTITY_CPF_MATCH_INDEX_READY": "0",
}
ORIGINS = {"https://conecta-hml.example.test"}


def test_oidc_is_disabled_unless_explicitly_enabled():
    assert load_vivaion_oidc_settings({}, environment="production", allowed_origins=ORIGINS) is None


def test_complete_configuration_is_accepted():
    config = load_vivaion_oidc_settings(BASE, environment="staging", allowed_origins=ORIGINS)
    assert config is not None
    assert config.issuer == BASE["VIVAION_IDENTITY_ISSUER"]
    assert config.redirect_uri == BASE["VIVAION_OIDC_REDIRECT_URI"]
    assert config.post_logout_redirect_uri == BASE["VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI"]
    assert config.cpf_match_enabled is False
    client = register_vivaion_oidc_client(config)
    assert client.client_kwargs["scope"] == "openid email"
    assert client.client_kwargs["code_challenge_method"] == "S256"


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("VIVAION_IDENTITY_ISSUER", "http://identity.example.test", "issuer"),
        ("VIVAION_IDENTITY_ISSUER", "https://identity.example.test/", "issuer"),
        ("VIVAION_OIDC_CLIENT_SECRET", "short", "CLIENT_SECRET"),
        ("VIVAION_OIDC_FLOW_SECRET", "short", "FLOW_SECRET"),
        ("VIVAION_OIDC_REDIRECT_URI", "https://other.example.test/api/v1/auth/vivaion/callback", "allowed application origin"),
        ("VIVAION_OIDC_REDIRECT_URI", "https://conecta-hml.example.test/api/v1/auth/vivaion/callback?next=https://evil.test", "exact safe callback"),
        ("VIVAION_OIDC_REDIRECT_URI", "https://conecta-hml.example.test/callback", "registered callback path"),
        ("VIVAION_OIDC_REDIRECT_URI", "https://conecta-hml.example.test/auth/vivaion/callback", "registered callback path"),
        ("VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI", "https://evil.example/api/v1/auth/vivaion/logout-callback", "exact registered logout callback"),
        ("VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI", "https://conecta-hml.example.test/logout", "exact registered logout callback"),
        ("VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI", "https://conecta-hml.example.test/api/v1/auth/vivaion/logout-callback?next=https://evil.example", "exact registered logout callback"),
    ],
)
def test_unsafe_or_partial_configuration_fails_closed(key, value, message):
    config = dict(BASE)
    config[key] = value
    with pytest.raises(RuntimeError, match=message):
        load_vivaion_oidc_settings(config, environment="staging", allowed_origins=ORIGINS)


def test_auto_provision_requires_explicit_cpf_match_flag():
    config = dict(BASE)
    config["VIVAION_OIDC_AUTO_PROVISION_ENABLED"] = "1"
    with pytest.raises(RuntimeError, match="requires verified CPF provisioning or a ready CPF match index"):
        load_vivaion_oidc_settings(config, environment="staging", allowed_origins=ORIGINS)


def test_auto_provision_defaults_off_and_requires_verified_cpf_scope_when_enabled():
    config = load_vivaion_oidc_settings(BASE, environment="staging", allowed_origins=ORIGINS)
    assert config is not None and config.auto_provision_enabled is False
    enabled = dict(BASE, VIVAION_OIDC_CPF_MATCH_ENABLED="1", VIVAION_OIDC_AUTO_PROVISION_ENABLED="1")
    with pytest.raises(RuntimeError, match="requires verified CPF provisioning or a ready CPF match index"):
        load_vivaion_oidc_settings(enabled, environment="staging", allowed_origins=ORIGINS)
    enabled["VIVAION_IDENTITY_CPF_MATCH_INDEX_READY"] = "1"
    config = load_vivaion_oidc_settings(enabled, environment="staging", allowed_origins=ORIGINS)
    assert config is not None and config.auto_provision_enabled is True and config.cpf_match_enabled is True
    assert config.cpf_match_index_ready is True
    assert register_vivaion_oidc_client(config).client_kwargs["scope"] == "openid email vivaion_cpf_match"


def test_canonical_path_identity_issuer_is_accepted():
    config = dict(BASE)
    config["VIVAION_IDENTITY_ISSUER"] = "https://conecta-hml.example.test/identity"
    settings = load_vivaion_oidc_settings(config, environment="staging", allowed_origins=ORIGINS)
    assert settings is not None
    assert settings.issuer == "https://conecta-hml.example.test/identity"


def test_loopback_http_is_allowed_only_for_local_development():
    config = dict(BASE)
    config["VIVAION_IDENTITY_ISSUER"] = "http://127.0.0.1:9010"
    config["VIVAION_OIDC_REDIRECT_URI"] = "http://127.0.0.1:8000/api/v1/auth/vivaion/callback"
    config["VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI"] = "http://127.0.0.1:8000/api/v1/auth/vivaion/logout-callback"
    assert load_vivaion_oidc_settings(
        config, environment="test", allowed_origins={"http://127.0.0.1:8000"},
    ) is not None
    with pytest.raises(RuntimeError):
        load_vivaion_oidc_settings(
            config, environment="production", allowed_origins={"http://127.0.0.1:8000"},
        )


def test_auto_provision_accepts_verified_cpf_provisioning_without_matcher():
    config = dict(BASE)
    config["VIVAION_OIDC_AUTO_PROVISION_ENABLED"] = "1"
    config["VIVAION_OIDC_VERIFIED_CPF_PROVISIONING_ENABLED"] = "1"
    settings = load_vivaion_oidc_settings(config, environment="staging", allowed_origins=ORIGINS)
    assert settings is not None
    assert settings.auto_provision_enabled is True
    assert settings.verified_cpf_provisioning_enabled is True
    assert settings.cpf_match_enabled is False
