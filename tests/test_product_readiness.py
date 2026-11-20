"""Readiness uses a synthetic database and must not mutate its migration state."""
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.product_app import create_product_app
from app.services.readiness import expected_product_revisions


def test_product_readiness_distinguishes_reachable_database_from_matching_schema():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    app = create_product_app(engine=engine, allowed_origins={"http://testserver"}, environment="test")
    with TestClient(app) as client:
        assert client.get("/api/v1/healthz").status_code == 200
        missing = client.get("/api/v1/readyz")
        assert missing.status_code == 503
        assert missing.json() == {"status": "unavailable", "schema_current": False}
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            connection.execute(text("INSERT INTO alembic_version VALUES ('older_synthetic_revision')"))
        assert client.get("/api/v1/readyz").status_code == 503
        with engine.begin() as connection:
            connection.execute(text("UPDATE alembic_version SET version_num=:revision"),
                               {"revision": expected_product_revisions()[0]})
        ready = client.get("/api/v1/readyz")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "schema_current": True}
        with engine.connect() as connection:
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == expected_product_revisions()[0]
    engine.dispose()


def test_production_gate_is_preserved():
    import pytest

    with pytest.raises(RuntimeError, match="not approved for production"):
        create_product_app(environment="production", allowed_origins={"https://conecta.example.test"})
