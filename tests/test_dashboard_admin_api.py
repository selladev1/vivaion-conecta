import hashlib
import hmac
import json
import time
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.db.models import Base
from app.product_app import create_product_app

ORIGIN = "http://testserver"
SECRET = "unit-test-dashboard-hmac-secret-32-bytes-minimum"


def sign(method, path, body, permission, actor, request_id):
    timestamp = str(int(time.time()))
    digest = hashlib.sha256(body).hexdigest()
    canonical = "\n".join((timestamp, request_id, method, path, digest, actor, permission))
    signature = hmac.new(SECRET.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Conecta-Dashboard-Timestamp": timestamp,
        "X-Conecta-Dashboard-Request-Id": request_id,
        "X-Conecta-Dashboard-Actor": actor,
        "X-Conecta-Dashboard-Permission": permission,
        "X-Conecta-Dashboard-Signature": signature,
    }


def test_dashboard_bff_can_read_and_publish_immutable_rule_versions(monkeypatch):
    monkeypatch.setenv("CONECTA_ADMIN_HMAC_SECRET", SECRET)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    app = create_product_app(engine=engine, allowed_origins={ORIGIN}, environment="test")
    actor = str(uuid.uuid4())
    with TestClient(app, base_url=ORIGIN) as client:
        summary = client.get("/api/v1/admin/dashboard", headers=sign(
            "GET", "/api/v1/admin/dashboard", b"", "conecta:admin:read", actor, str(uuid.uuid4())
        ))
        assert summary.status_code == 200
        assert summary.json()["environment"] == "test"

        path = "/api/v1/admin/gamification/rules"
        body = json.dumps({
            "config_type": "rule", "config_key": "referral.verified", "title": "Indicação válida",
            "payload": {"event_key": "referral.verified", "recipient": "actor", "points": 1},
        }, separators=(",", ":")).encode()
        request_id = str(uuid.uuid4())
        created = client.post(path, content=body, headers=sign(
            "POST", path, body, "conecta:gamification:write", actor, request_id
        ))
        assert created.status_code == 201
        assert created.json()["status"] == "draft"

        duplicate = client.post(path, content=body, headers=sign(
            "POST", path, body, "conecta:gamification:write", actor, request_id
        ))
        assert duplicate.status_code == 409

        publish_path = "/api/v1/admin/gamification/publish"
        publish_body = json.dumps({"config_id": created.json()["id"]}, separators=(",", ":")).encode()
        published = client.post(publish_path, content=publish_body, headers=sign(
            "POST", publish_path, publish_body, "conecta:gamification:publish", actor, str(uuid.uuid4())
        ))
        assert published.status_code == 200
        assert published.json()["status"] == "published"

        loaded = client.get("/api/v1/admin/gamification", headers=sign(
            "GET", "/api/v1/admin/gamification", b"", "conecta:gamification:read", actor, str(uuid.uuid4())
        ))
        assert loaded.status_code == 200
        rule = next(row for row in loaded.json()["configs"] if row["id"] == created.json()["id"])
        assert rule["status"] == "published"
        assert rule["payload"]["points"] == 1
    engine.dispose()
