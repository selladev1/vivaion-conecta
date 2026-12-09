"""Concurrent OIDC callback regression test for an explicitly disposable PG fixture."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from threading import Barrier
import uuid

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.models import Account, Base, CommercialSubscription, ExternalIdentity, StudentBenefitLedgerEntry
from app.services.vivaion_identity import link_vivaion_identity, resolve_vivaion_identity


DATABASE_URL = os.environ.get("VIVAION_IDENTITY_TEST_DATABASE_URL", "")
EXPECTED_DATABASE = "identity_no_cpf_r198_link_race"
EXPECTED_PORT = "55483"
EXPECTED_SOCKET = "/tmp/conecta-codex2-pg-socket"


def _validated_disposable_engine():
    if not DATABASE_URL:
        pytest.skip("set VIVAION_IDENTITY_TEST_DATABASE_URL to an explicitly disposable PostgreSQL fixture")
    url = make_url(DATABASE_URL)
    assert url.drivername == "postgresql+psycopg"
    assert url.database == EXPECTED_DATABASE
    assert url.query.get("port") == EXPECTED_PORT
    assert url.query.get("host") == EXPECTED_SOCKET

    engine = create_engine(DATABASE_URL, pool_size=4)
    try:
        with engine.connect() as connection:
            actual_database, actual_port, socket_directories, no_tcp_address = connection.execute(text(
                "select current_database(), current_setting('port'), "
                "current_setting('unix_socket_directories'), inet_server_addr() is null"
            )).one()
        assert actual_database == EXPECTED_DATABASE
        assert str(actual_port) == EXPECTED_PORT
        assert EXPECTED_SOCKET in socket_directories.split(",")
        assert no_tcp_address is True
    except Exception:
        engine.dispose()
        raise
    return engine


def test_concurrent_first_login_is_idempotent_on_disposable_postgres():
    engine = _validated_disposable_engine()
    Base.metadata.create_all(engine)
    issuer = "https://identity-hml.example.test"
    audience = "conecta-hml"
    sub = f"synthetic-race-{uuid.uuid4()}"
    email = f"race-{uuid.uuid4()}@example.test"
    match = hashlib.sha256(sub.encode()).hexdigest()
    claims = {
        "iss": issuer,
        "sub": sub,
        "aud": [audience],
        "email": email,
        "email_verified": True,
        "vivaion_cpf_verified": True,
        "vivaion_cpf_match": match,
    }

    def login():
        with Session(engine) as db, db.begin():
            result = resolve_vivaion_identity(
                db,
                claims,
                expected_issuer=issuer,
                expected_audience=audience,
                auto_provision_enabled=True,
                cpf_match_enabled=True, cpf_match_index_ready=True,
            )
            return result.account.id, result.created

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _index: login(), range(2)))
        assert results[0][0] == results[1][0]
        assert sorted(created for _account_id, created in results) == [False, True]
        with Session(engine) as db:
            assert len(db.scalars(select(Account).where(Account.email_normalized == email)).all()) == 1
            assert len(db.scalars(select(ExternalIdentity).where(
                ExternalIdentity.issuer == issuer,
                ExternalIdentity.subject == sub,
            )).all()) == 1
    finally:
        with Session(engine) as db, db.begin():
            account = db.scalar(select(Account).where(Account.email_normalized == email))
            if account is not None:
                db.query(ExternalIdentity).filter_by(issuer=issuer, subject=sub).delete()
                db.delete(account)
        engine.dispose()


def test_concurrent_authenticated_no_cpf_link_is_idempotent_on_disposable_postgres():
    """Two authenticated link callbacks attach one exact subject to one target."""
    engine = _validated_disposable_engine()
    Base.metadata.create_all(engine)
    issuer = "https://identity-hml.example.test"
    audience = "conecta-hml"
    subject = f"synthetic-no-cpf-link-{uuid.uuid4()}"
    email = f"legacy-target-{uuid.uuid4()}@example.test"
    target_id = uuid.uuid4()
    claims = {
        "iss": issuer,
        "sub": subject,
        "aud": [audience],
        # This email deliberately differs from the local account; it must not
        # participate in account selection or rewrite the target's email.
        "email": f"changed-{uuid.uuid4()}@example.test",
        "email_verified": True,
        "vivaion_cpf_verified": False,
    }
    barrier = Barrier(2)

    try:
        with Session(engine) as db, db.begin():
            db.add(Account(
                id=target_id, email_normalized=email, status="active",
                cpf_fingerprint=None, cpf_match_fingerprint=None,
            ))

        def attach():
            with Session(engine) as db, db.begin():
                barrier.wait(timeout=10)
                result = link_vivaion_identity(
                    db, claims,
                    expected_issuer=issuer,
                    expected_audience=audience,
                    cpf_match_enabled=False,
                    cpf_match_index_ready=False,
                    target_account_id=str(target_id),
                )
                return result.account.id, result.created, result.linked

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _index: attach(), range(2)))

        assert results == [(target_id, False, True), (target_id, False, True)]
        with Session(engine) as db:
            accounts = db.scalars(select(Account)).all()
            identities = db.scalars(select(ExternalIdentity).where(
                ExternalIdentity.issuer == issuer,
                ExternalIdentity.subject == subject,
            )).all()
            assert len(accounts) == 1
            assert len(identities) == 1
            assert identities[0].account_id == target_id
            assert identities[0].provider == "vivaion_oidc"
            assert accounts[0].email_normalized == email
            assert accounts[0].cpf_fingerprint is None
            assert accounts[0].cpf_match_fingerprint is None
            assert db.query(CommercialSubscription).count() == 0
            assert db.query(StudentBenefitLedgerEntry).count() == 0
    finally:
        with Session(engine) as db, db.begin():
            db.query(ExternalIdentity).filter_by(issuer=issuer, subject=subject).delete()
            db.query(Account).filter_by(id=target_id).delete()
        engine.dispose()
