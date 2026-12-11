import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.models import Account, AccountCredential, Base, ExternalIdentity
from app.services.vivaion_identity import IdentityResolutionError, resolve_vivaion_identity


ISSUER = "https://identity-hml.example.test"
AUDIENCE = "conecta-hml"


@pytest.fixture
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[Account.__table__, AccountCredential.__table__, ExternalIdentity.__table__])
    with Session(engine) as db:
        yield db
    engine.dispose()


def claims(**overrides):
    value = {
        "iss": ISSUER,
        "aud": [AUDIENCE],
        "sub": "opaque-vivaion-subject-1",
        "email": "Aluno@Example.Test",
        "email_verified": True,
        "vivaion_cpf_verified": True,
        "cpf_verification_method": "checksum",
        "vivaion_cpf_match": "a" * 64,
    }
    value.update(overrides)
    return value


def test_verified_identity_provisions_an_empty_account_without_credentials(session):
    result = resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)
    session.commit()

    assert result.created is True
    assert result.account.email_normalized == "aluno@example.test"
    assert result.account.status == "active"
    assert result.account.cpf_fingerprint is None
    assert result.account.cpf_match_fingerprint == "a" * 64
    assert session.scalar(select(AccountCredential)) is None
    assert session.scalar(select(ExternalIdentity)).subject == "opaque-vivaion-subject-1"
    assert session.scalar(select(ExternalIdentity)).provider == "vivaion_oidc"


def test_same_issuer_subject_resolves_to_the_same_account(session):
    first = resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE,
                                     auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)
    session.commit()

    second = resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE)

    assert second.created is False
    assert second.account.id == first.account.id
    assert len(session.scalars(select(Account)).all()) == 1


def test_verified_cpf_match_links_existing_account_even_when_email_changed(session):
    existing = Account(id=uuid.uuid4(), email_normalized="legacy@example.test",
                       cpf_match_fingerprint="a" * 64, status="active")
    session.add(existing)
    session.commit()

    result = resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)
    session.commit()

    assert result.created is False
    assert result.linked is True
    assert result.account.id == existing.id
    assert result.account.email_normalized == "legacy@example.test"
    assert len(session.scalars(select(Account)).all()) == 1
    assert session.scalar(select(ExternalIdentity)).account_id == existing.id


def test_verified_cpf_match_still_links_while_legacy_coverage_is_indeterminate(session):
    existing = Account(id=uuid.uuid4(), email_normalized="legacy@example.test",
                       cpf_fingerprint="b" * 64, cpf_match_fingerprint="a" * 64, status="active")
    uncovered = Account(id=uuid.uuid4(), email_normalized="other-legacy@example.test",
                        cpf_fingerprint="c" * 64, status="active")
    session.add_all([existing, uncovered])
    session.commit()

    result = resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)
    session.commit()

    assert result.account.id == existing.id
    assert result.linked is True
    assert len(session.scalars(select(Account)).all()) == 2


def test_matching_cpf_and_email_pointing_to_different_accounts_is_rejected(session):
    email_account = Account(id=uuid.uuid4(), email_normalized="aluno@example.test", status="active")
    cpf_account = Account(id=uuid.uuid4(), email_normalized="legacy@example.test",
                          cpf_match_fingerprint="a" * 64, status="active")
    session.add_all([email_account, cpf_account])
    session.commit()

    with pytest.raises(IdentityResolutionError, match="IDENTITY_ACCOUNT_AMBIGUOUS"):
        resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)
    assert session.scalar(select(ExternalIdentity)) is None


def test_existing_email_is_not_linked_automatically(session):
    existing = Account(id=uuid.uuid4(), email_normalized="aluno@example.test", status="active")
    session.add(existing)
    session.commit()

    with pytest.raises(IdentityResolutionError, match="IDENTITY_ACCOUNT_LINK_REQUIRED"):
        resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)

    assert session.scalar(select(ExternalIdentity)) is None
    assert len(session.scalars(select(Account)).all()) == 1


def test_checksum_identity_provisions_basic_account_without_cross_app_match(session):
    value = claims(vivaion_cpf_match=None)
    result = resolve_vivaion_identity(
        session, value, expected_issuer=ISSUER, expected_audience=AUDIENCE,
        auto_provision_enabled=True, verified_cpf_provisioning_enabled=True,
        cpf_match_enabled=False, cpf_match_index_ready=False,
    )
    session.commit()

    assert result.created is True
    assert result.account.status == "active"
    assert result.account.cpf_fingerprint is None
    assert result.account.cpf_match_fingerprint is None
    assert result.account.email_normalized == "aluno@example.test"
    assert session.scalar(select(AccountCredential)) is None
    identity = session.scalar(select(ExternalIdentity))
    assert identity and identity.issuer == ISSUER and identity.subject == value["sub"]


def test_checksum_identity_provisioning_keeps_auto_provision_as_separate_gate(session):
    with pytest.raises(IdentityResolutionError, match="IDENTITY_AUTO_PROVISION_DISABLED"):
        resolve_vivaion_identity(
            session, claims(vivaion_cpf_match=None), expected_issuer=ISSUER,
            expected_audience=AUDIENCE, auto_provision_enabled=False,
            verified_cpf_provisioning_enabled=True,
        )
    assert session.scalar(select(Account)) is None
    assert session.scalar(select(ExternalIdentity)) is None


def test_checksum_identity_still_requires_explicit_link_for_existing_product_email(session):
    existing = Account(id=uuid.uuid4(), email_normalized="aluno@example.test", status="active")
    session.add(existing)
    session.commit()

    with pytest.raises(IdentityResolutionError, match="IDENTITY_ACCOUNT_LINK_REQUIRED"):
        resolve_vivaion_identity(
            session, claims(vivaion_cpf_match=None), expected_issuer=ISSUER,
            expected_audience=AUDIENCE, auto_provision_enabled=True,
            verified_cpf_provisioning_enabled=True,
        )
    assert session.scalar(select(ExternalIdentity)) is None
    assert len(session.scalars(select(Account)).all()) == 1


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"vivaion_cpf_verified": False, "cpf_verification_method": "serpro", "vivaion_cpf_match": None}, "IDENTITY_CPF_UNVERIFIED"),
        ({"cpf_verification_method": None, "vivaion_cpf_match": None}, "IDENTITY_CPF_VERIFICATION_METHOD_UNAVAILABLE"),
        ({"cpf_verification_method": "unknown", "vivaion_cpf_match": None}, "IDENTITY_CPF_VERIFICATION_METHOD_UNAVAILABLE"),
        ({"cpf_verification_method": ["checksum"], "vivaion_cpf_match": None}, "IDENTITY_CPF_VERIFICATION_METHOD_UNAVAILABLE"),
    ],
)
def test_checksum_provisioning_requires_signed_verified_cpf_method(session, changes, expected):
    with pytest.raises(IdentityResolutionError, match=expected):
        resolve_vivaion_identity(
            session, claims(**changes), expected_issuer=ISSUER,
            expected_audience=AUDIENCE, auto_provision_enabled=True,
            verified_cpf_provisioning_enabled=True,
        )
    assert session.scalar(select(Account)) is None
    assert session.scalar(select(ExternalIdentity)) is None


def test_new_account_is_suspended_until_active_legacy_coverage_is_resolved(session):
    legacy = Account(id=uuid.uuid4(), email_normalized="old-email@example.test",
                     cpf_fingerprint="b" * 64, status="active")
    session.add(legacy)
    session.commit()

    with pytest.raises(IdentityResolutionError, match="IDENTITY_CPF_COVERAGE_INDETERMINATE"):
        resolve_vivaion_identity(
            session, claims(email="changed-email@example.test"), expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True,
        )
    assert len(session.scalars(select(Account)).all()) == 1
    assert session.scalar(select(ExternalIdentity)) is None

    # Coverage is read from current rows on each attempt, not cached as a flag.
    legacy.cpf_match_fingerprint = "d" * 64
    session.commit()
    result = resolve_vivaion_identity(
        session, claims(email="changed-email@example.test"), expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True,
    )
    session.commit()

    assert result.created is True
    assert result.account.email_normalized == "changed-email@example.test"
    assert len(session.scalars(select(Account)).all()) == 2


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"iss": "https://attacker.example"}, "IDENTITY_ISSUER_INVALID"),
        ({"sub": ""}, "IDENTITY_SUBJECT_INVALID"),
        ({"email_verified": False}, "IDENTITY_EMAIL_UNVERIFIED"),
        ({"vivaion_cpf_verified": False}, "IDENTITY_CPF_UNVERIFIED"),
        ({"vivaion_cpf_match": "raw-cpf"}, "IDENTITY_CPF_MATCH_UNAVAILABLE"),
        ({"email": "not-an-email"}, "IDENTITY_EMAIL_INVALID"),
    ],
)
def test_untrusted_or_incomplete_claims_fail_closed(session, changes, expected):
    with pytest.raises(IdentityResolutionError, match=expected):
        resolve_vivaion_identity(session, claims(**changes), expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)

    assert session.scalar(select(Account)) is None
    assert session.scalar(select(ExternalIdentity)) is None


def test_explicit_link_attaches_verified_subject_to_authenticated_target(session):
    account = Account(id=uuid.uuid4(), email_normalized="legacy@example.test", status="active")
    session.add(account)
    session.commit()

    from app.services.vivaion_identity import link_vivaion_identity

    result = link_vivaion_identity(
        session, claims(email="different-verified@example.test"),
        expected_issuer=ISSUER, expected_audience=AUDIENCE, cpf_match_enabled=True, cpf_match_index_ready=True, target_account_id=str(account.id),
    )
    session.commit()

    identity = session.scalar(select(ExternalIdentity))
    assert result.account.id == account.id
    assert result.created is False
    assert result.linked is True
    assert identity.account_id == account.id
    assert identity.subject == "opaque-vivaion-subject-1"
    assert account.cpf_match_fingerprint == "a" * 64


def test_explicit_link_rejects_cpf_conflict_with_target_account(session):
    from app.services.vivaion_identity import link_vivaion_identity

    account = Account(id=uuid.uuid4(), email_normalized="legacy@example.test",
                      cpf_match_fingerprint="b" * 64, status="active")
    session.add(account)
    session.commit()

    with pytest.raises(IdentityResolutionError, match="IDENTITY_CPF_ACCOUNT_CONFLICT"):
        link_vivaion_identity(
            session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, cpf_match_enabled=True, cpf_match_index_ready=True, target_account_id=str(account.id),
        )
    assert session.scalar(select(ExternalIdentity)) is None
    assert account.cpf_match_fingerprint == "b" * 64


def test_explicit_link_rejects_cpf_owned_by_another_account(session):
    from app.services.vivaion_identity import link_vivaion_identity

    owner = Account(id=uuid.uuid4(), email_normalized="owner@example.test",
                    cpf_match_fingerprint="a" * 64, status="active")
    target = Account(id=uuid.uuid4(), email_normalized="target@example.test", status="active")
    session.add_all([owner, target])
    session.commit()

    with pytest.raises(IdentityResolutionError, match="IDENTITY_ACCOUNT_AMBIGUOUS"):
        link_vivaion_identity(
            session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, cpf_match_enabled=True, cpf_match_index_ready=True, target_account_id=str(target.id),
        )
    assert session.scalar(select(ExternalIdentity)) is None
    assert target.cpf_match_fingerprint is None
    assert owner.cpf_match_fingerprint == "a" * 64


def test_explicit_link_is_idempotent_for_same_account(session):
    account = Account(id=uuid.uuid4(), email_normalized="legacy@example.test",
                      cpf_match_fingerprint="a" * 64, status="active")
    session.add(account)
    session.add(ExternalIdentity(
        id=uuid.uuid4(), account_id=account.id, issuer=ISSUER,
        subject="opaque-vivaion-subject-1", provider="vivaion_oidc",
    ))
    session.commit()

    from app.services.vivaion_identity import link_vivaion_identity

    result = link_vivaion_identity(
        session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, cpf_match_enabled=True, cpf_match_index_ready=True, target_account_id=str(account.id),
    )
    assert result.linked is True
    assert result.account.id == account.id
    assert len(session.scalars(select(ExternalIdentity)).all()) == 1


def test_identity_already_linked_to_another_account_is_never_reassigned(session):
    owner = Account(id=uuid.uuid4(), email_normalized="owner@example.test", status="active")
    target = Account(id=uuid.uuid4(), email_normalized="target@example.test", status="active")
    session.add_all([owner, target])
    session.add(ExternalIdentity(
        id=uuid.uuid4(), account_id=owner.id, issuer=ISSUER,
        subject="opaque-vivaion-subject-1", provider="vivaion_oidc",
    ))
    session.commit()

    from app.services.vivaion_identity import link_vivaion_identity

    with pytest.raises(IdentityResolutionError, match="IDENTITY_ALREADY_LINKED"):
        link_vivaion_identity(
            session, claims(vivaion_cpf_verified=False, vivaion_cpf_match=None),
            expected_issuer=ISSUER, expected_audience=AUDIENCE,
            cpf_match_enabled=False, cpf_match_index_ready=False,
            target_account_id=str(target.id),
        )
    assert session.scalar(select(ExternalIdentity)).account_id == owner.id
    assert target.cpf_match_fingerprint is None


def test_linking_requires_a_valid_active_target(session):
    from app.services.vivaion_identity import link_vivaion_identity

    with pytest.raises(IdentityResolutionError, match="IDENTITY_LINK_TARGET_INVALID"):
        link_vivaion_identity(
            session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE, target_account_id="bad-target",
        )


def test_identity_issuer_allows_http_only_for_loopback_sandbox(session):
    issuer = "http://127.0.0.1:18768"
    result = resolve_vivaion_identity(session, claims(iss=issuer), expected_issuer=issuer, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)
    assert result.created is True
    assert result.account.status == "active"

    remote_issuer = "http://identity.example.test"
    with pytest.raises(IdentityResolutionError, match="IDENTITY_ISSUER_INVALID"):
        resolve_vivaion_identity(session, claims(iss=remote_issuer), expected_issuer=remote_issuer, expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True)


def test_exact_link_without_cpf_works_with_both_provisioning_flags_off(session):
    account = Account(id=uuid.uuid4(), email_normalized="legacy@example.test", status="active")
    session.add(account)
    session.flush()
    session.add(ExternalIdentity(
        id=uuid.uuid4(), account_id=account.id, issuer=ISSUER,
        subject="opaque-vivaion-subject-1", provider="vivaion_oidc",
    ))
    session.commit()
    result = resolve_vivaion_identity(
        session, claims(vivaion_cpf_verified=False, vivaion_cpf_match=None),
        expected_issuer=ISSUER, expected_audience=AUDIENCE,
    )
    assert result.account.id == account.id and result.created is False
    assert len(session.scalars(select(Account)).all()) == 1


def test_unlinked_without_cpf_is_rejected_without_writes_even_when_auto_provision_requested(session):
    with pytest.raises(IdentityResolutionError, match="IDENTITY_CPF_MATCH_UNAVAILABLE"):
        resolve_vivaion_identity(
            session, claims(vivaion_cpf_verified=False, vivaion_cpf_match=None),
            expected_issuer=ISSUER, expected_audience=AUDIENCE,
            auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True,
        )
    assert session.scalar(select(Account)) is None
    assert session.scalar(select(ExternalIdentity)) is None


def test_first_account_creation_requires_cpf_index_readiness(session):
    with pytest.raises(IdentityResolutionError, match="IDENTITY_CPF_INDEX_NOT_READY"):
        resolve_vivaion_identity(
            session, claims(), expected_issuer=ISSUER, expected_audience=AUDIENCE,
            auto_provision_enabled=True, cpf_match_enabled=True,
            cpf_match_index_ready=False,
        )
    assert session.scalar(select(Account)) is None
    assert session.scalar(select(ExternalIdentity)) is None


def test_authenticated_first_link_without_cpf_does_not_require_global_index(session):
    from app.services.vivaion_identity import link_vivaion_identity

    account = Account(id=uuid.uuid4(), email_normalized="legacy@example.test", status="active")
    session.add(account)
    session.commit()

    result = link_vivaion_identity(
        session, claims(email="changed-verified@example.test", vivaion_cpf_verified=False, vivaion_cpf_match=None),
        expected_issuer=ISSUER, expected_audience=AUDIENCE,
        cpf_match_enabled=False, cpf_match_index_ready=False,
        target_account_id=str(account.id),
    )
    session.commit()
    assert result.account.id == account.id and result.linked is True
    assert account.email_normalized == "legacy@example.test"
    assert account.cpf_match_fingerprint is None
    identity = session.scalar(select(ExternalIdentity))
    assert identity.account_id == account.id and identity.subject == "opaque-vivaion-subject-1"

    # Supplying a verified CPF HMAC still requires the explicit matcher and
    # ready index; explicit linking never bypasses a contradictory CPF claim.
    other = Account(id=uuid.uuid4(), email_normalized="another-legacy@example.test", status="active")
    session.add(other)
    session.commit()
    with pytest.raises(IdentityResolutionError, match="IDENTITY_CPF_MATCH_DISABLED"):
        link_vivaion_identity(
            session, claims(sub=str(uuid.uuid4())), expected_issuer=ISSUER, expected_audience=AUDIENCE,
            cpf_match_enabled=False, cpf_match_index_ready=True,
            target_account_id=str(other.id),
        )
    with pytest.raises(IdentityResolutionError, match="IDENTITY_CPF_INDEX_NOT_READY"):
        link_vivaion_identity(
            session, claims(sub=str(uuid.uuid4())), expected_issuer=ISSUER, expected_audience=AUDIENCE,
            cpf_match_enabled=True, cpf_match_index_ready=False,
            target_account_id=str(other.id),
        )
    assert len(session.scalars(select(ExternalIdentity)).all()) == 1
    assert other.cpf_match_fingerprint is None


def test_exact_existing_link_remains_idempotent_without_cpf_or_matcher(session):
    from app.services.vivaion_identity import link_vivaion_identity

    account = Account(id=uuid.uuid4(), email_normalized="legacy@example.test", status="active")
    session.add(account)
    session.flush()
    session.add(ExternalIdentity(
        id=uuid.uuid4(), account_id=account.id, issuer=ISSUER,
        subject="opaque-vivaion-subject-1", provider="vivaion_oidc",
    ))
    session.commit()

    result = link_vivaion_identity(
        session, claims(vivaion_cpf_verified=False, vivaion_cpf_match=None),
        expected_issuer=ISSUER, expected_audience=AUDIENCE,
        cpf_match_enabled=False, cpf_match_index_ready=False,
        target_account_id=str(account.id),
    )
    assert result.account.id == account.id and result.created is False
    assert len(session.scalars(select(Account)).all()) == 1
    assert len(session.scalars(select(ExternalIdentity)).all()) == 1


def test_wrong_audience_fails_before_lookup_or_writes(session):
    with pytest.raises(IdentityResolutionError, match="IDENTITY_AUDIENCE_INVALID"):
        resolve_vivaion_identity(
            session, claims(aud=["another-client"]), expected_issuer=ISSUER,
            expected_audience=AUDIENCE, auto_provision_enabled=True, cpf_match_enabled=True, cpf_match_index_ready=True,
        )
    assert session.scalar(select(Account)) is None
    assert session.scalar(select(ExternalIdentity)) is None


def test_checksum_claim_with_unverified_flag_provisions_basic_account(session):
    resolution = resolve_vivaion_identity(
        session, claims(vivaion_cpf_verified=False, cpf_verification_method="checksum", vivaion_cpf_match=None),
        expected_issuer=ISSUER, expected_audience=AUDIENCE, auto_provision_enabled=True,
        verified_cpf_provisioning_enabled=True,
    )
    assert resolution.created is True
    assert resolution.account.cpf_match_fingerprint is None
