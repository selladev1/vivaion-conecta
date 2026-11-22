"""Appmax install health-check contracts with synthetic sandbox requests only."""
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.db.models import Base
from app.product_app import create_product_app


def test_install_healthcheck_persists_and_rotates_a_new_external_id(monkeypatch, tmp_path):
    destination = tmp_path / "appmax_external_id"
    monkeypatch.setenv("APPMAX_SANDBOX_EXTERNAL_ID_FILE", str(destination))
    monkeypatch.setenv("APPMAX_SANDBOX_NUMERIC_APP_ID", "7391")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={"http://testserver"}, environment="test")
    try:
        with TestClient(app, base_url="http://testserver") as client:
            first = client.post("/api/v1/integrations/appmax/validate", json={"app_id": 7391})
            assert first.status_code == 200
            first_id = first.json()["external_id"]
            assert str(uuid.UUID(first_id)) == first_id
            assert destination.read_text().strip() == first_id

            second = client.post("/api/v1/integrations/appmax/validate", json={"app_id": 7391})
            assert second.status_code == 200
            second_id = second.json()["external_id"]
            assert str(uuid.UUID(second_id)) == second_id
            assert second_id != first_id
            assert destination.read_text().strip() == second_id
    finally:
        engine.dispose()


def test_install_healthcheck_rejects_other_app_without_rotating_id(monkeypatch, tmp_path):
    destination = tmp_path / "appmax_external_id"
    destination.write_text("79a2c583-9b69-4a02-bbf3-06461feae197\n")
    monkeypatch.setenv("APPMAX_SANDBOX_EXTERNAL_ID_FILE", str(destination))
    monkeypatch.setenv("APPMAX_SANDBOX_NUMERIC_APP_ID", "7391")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={"http://testserver"}, environment="test")
    try:
        with TestClient(app, base_url="http://testserver") as client:
            response = client.post("/api/v1/integrations/appmax/validate", json={"app_id": 9999})
        assert response.status_code == 403
        assert destination.read_text().strip() == "79a2c583-9b69-4a02-bbf3-06461feae197"
    finally:
        engine.dispose()
