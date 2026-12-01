import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.models import Account, AccountCredential, Base, ExternalIdentity
from app.services.vivaion_identity import IdentityResolutionError, resolve_vivaion_identity


ISSUER = "https://identity-hml.example.test"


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
        "sub": "opaque-vivaion-subject-1",
        "email": "Aluno@Example.Test",
        "email_verified": True,
        "vivaion_cpf_verified": True,
    }
    value.update(overrides)
    return value


def test_verified_identity_provisions_an_empty_account_without_credentials(session):
    result = resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER)
    session.commit()

    assert result.created is True
    assert result.account.email_normalized == "aluno@example.test"
    assert result.account.status == "active"
    assert result.account.cpf_fingerprint is None
    assert session.scalar(select(AccountCredential)) is None
    assert session.scalar(select(ExternalIdentity)).subject == "opaque-vivaion-subject-1"
    assert session.scalar(select(ExternalIdentity)).provider == "vivaion_oidc"


def test_same_issuer_subject_resolves_to_the_same_account(session):
    first = resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER)
    session.commit()

    second = resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER)

    assert second.created is False
    assert second.account.id == first.account.id
    assert len(session.scalars(select(Account)).all()) == 1


def test_existing_email_is_not_linked_automatically(session):
    existing = Account(id=uuid.uuid4(), email_normalized="aluno@example.test", status="active")
    session.add(existing)
    session.commit()

    with pytest.raises(IdentityResolutionError, match="IDENTITY_ACCOUNT_LINK_REQUIRED"):
        resolve_vivaion_identity(session, claims(), expected_issuer=ISSUER)

    assert session.scalar(select(ExternalIdentity)) is None
    assert len(session.scalars(select(Account)).all()) == 1


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"iss": "https://attacker.example"}, "IDENTITY_ISSUER_INVALID"),
        ({"sub": ""}, "IDENTITY_SUBJECT_INVALID"),
        ({"email_verified": False}, "IDENTITY_EMAIL_UNVERIFIED"),
        ({"vivaion_cpf_verified": False}, "IDENTITY_CPF_UNVERIFIED"),
        ({"email": "not-an-email"}, "IDENTITY_EMAIL_INVALID"),
    ],
)
def test_untrusted_or_incomplete_claims_fail_closed(session, changes, expected):
    with pytest.raises(IdentityResolutionError, match=expected):
        resolve_vivaion_identity(session, claims(**changes), expected_issuer=ISSUER)

    assert session.scalar(select(Account)) is None
    assert session.scalar(select(ExternalIdentity)) is None
