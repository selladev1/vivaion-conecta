"""Concurrent OIDC callback regression test for an explicitly disposable PG fixture."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.models import Account, Base, ExternalIdentity
from app.services.vivaion_identity import resolve_vivaion_identity


DATABASE_URL = os.environ.get("VIVAION_IDENTITY_TEST_DATABASE_URL", "")
EXPECTED_DATABASE = os.environ.get("VIVAION_IDENTITY_TEST_DATABASE_NAME", "identity_no_cpf_r195_fixture")
EXPECTED_PORT = os.environ.get("VIVAION_IDENTITY_TEST_DATABASE_PORT", "55477")
EXPECTED_SOCKET = os.environ.get("VIVAION_IDENTITY_TEST_DATABASE_SOCKET", "/var/run/postgresql")


def test_concurrent_first_login_is_idempotent_on_disposable_postgres():
    if not DATABASE_URL:
        pytest.skip("set VIVAION_IDENTITY_TEST_DATABASE_URL to an explicitly disposable PostgreSQL fixture")
    url = make_url(DATABASE_URL)
    assert url.drivername == "postgresql+psycopg"
    assert url.database == EXPECTED_DATABASE
    assert url.query.get("port") == EXPECTED_PORT
    assert url.query.get("host") == EXPECTED_SOCKET

    engine = create_engine(DATABASE_URL, pool_size=4)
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
