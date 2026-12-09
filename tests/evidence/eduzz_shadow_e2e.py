#!/usr/bin/env python3
"""Loopback-only Eduzz commerce exercise against disposable R195 shadow DB."""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import asyncio, hashlib, hmac, json, os, sys, time, uuid
from threading import Thread
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

ROOT = os.environ.get("CONECTA_SHADOW_SOURCE_ROOT", str(Path(__file__).resolve().parents[2]))
SHADOW_DB = os.environ.get("CONECTA_SHADOW_DATABASE_NAME", "conecta_eduzz_shadow_52954d95")
os.environ.update({
    "APP_ENV": "test", "CONECTA_DATABASE_URL": f"postgresql+psycopg:///{SHADOW_DB}?host=/var/run/postgresql&port=55432",
    "APP_ORIGINS": "http://testserver", "APP_PUBLIC_URL": "http://testserver",
    "CONECTA_ADMIN_HMAC_SECRET": "synthetic-shadow-admin-hmac-key-0000001",
    "CONECTA_EDUZZ_OAUTH_CLIENT_ID": "synthetic-shadow-client-id",
    "CONECTA_EDUZZ_OAUTH_CLIENT_SECRET": "synthetic-shadow-client-secret",
    "CONECTA_EDUZZ_WEBHOOK_SECRET": "synthetic-shadow-eduzz-webhook-secret-0000001",
    "CONECTA_EDUZZ_CHECKOUT_HOMOLOGATED": "1",
    "CONECTA_EDUZZ_CHECKOUT_URL": "https://chk.eduzz.com/shadow-offer-3161694",
    "VIVAION_OIDC_ENABLED": "0", "VIVAION_OIDC_CPF_MATCH_ENABLED": "0",
    "VIVAION_IDENTITY_CPF_MATCH_INDEX_READY": "0",
})
sys.path[:0] = [ROOT, ROOT + "/tests"]
ORIGIN = "http://testserver"
from app.db.models import Account, AuditEvent, CommercialCheckoutAttempt, CommercialEntitlement, CommercialPayment, CommercialSubscription, CommercialSubscriptionPolicy, ProfessionalProfile, ProviderEvent
from app.db.session import create_product_engine
from app.product_app import create_product_app
from app.services.auth import create_session
from app.services import eduzz_api
from app.services.eduzz_webhook import EduzzRawBodyCapture, router as eduzz_webhook_router
WRITE_HEADERS = {"Origin": ORIGIN, "X-Conecta-Request": "product"}

def admin_headers(method, path, body, permission):
    timestamp, request_id, actor = str(int(time.time())), str(uuid.uuid4()), str(uuid.UUID(int=101))
    canonical = "\n".join((timestamp, request_id, method, path, hashlib.sha256(body).hexdigest(), actor, permission))
    return {
        "Content-Type": "application/json",
        "X-Conecta-Dashboard-Timestamp": timestamp,
        "X-Conecta-Dashboard-Request-Id": request_id,
        "X-Conecta-Dashboard-Actor": actor,
        "X-Conecta-Dashboard-Permission": permission,
        "X-Conecta-Dashboard-Signature": hmac.new(os.environ["CONECTA_ADMIN_HMAC_SECRET"].encode(), canonical.encode(), hashlib.sha256).hexdigest(),
    }

PRODUCT_ID = "3161694"
PAID_AT = datetime.now(timezone.utc).replace(microsecond=0)
CONTRACT_ID, INVOICE_ID, EVENT_ID = "shadow-contract-52954d95", "shadow-invoice-52954d95", "shadow-event-52954d95"

class SyntheticEduzz(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    calls = []
    def log_message(self, *_args): pass
    def send_json(self, status, body):
        data = json.dumps(body, separators=(",", ":")).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        if self.path != "/oauth/token": return self.send_json(404, {"error":"not_found"})
        assert body == {"grant_type":"client_credentials", "client_id":"synthetic-shadow-client-id", "client_secret":"synthetic-shadow-client-secret"}
        self.calls.append("POST /oauth/token")
        self.send_json(200, {"access_token":"synthetic-loopback-token", "token_type":"bearer", "expires_in":300})
    def do_GET(self):
        assert self.headers.get("Authorization") == "Bearer synthetic-loopback-token"
        self.calls.append("GET " + self.path)
        if self.path == "/myeduzz/v1/products/3161694":
            return self.send_json(200, {"id":PRODUCT_ID,"name":"Vivaion Conecta synthetic","status":"active","payment":{"type":"subscription","price":{"currency":"BRL","value":"9.90"}}})
        if self.path == "/myeduzz/v1/products/3161694/offers":
            return self.send_json(200, [{"id":"shadow-offer-3161694","name":"Oferta sintética mensal","checkoutUrl":"https://chk.eduzz.com/shadow-offer-3161694","defaultPrice":{"currency":"BRL","value":"9.90"},"recurrence":{"frequency":{"type":"monthly","value":1}}}])
        if self.path == f"/myeduzz/v1/subscriptions/{CONTRACT_ID}":
            next_due = (PAID_AT + timedelta(days=30)).isoformat().replace("+00:00", "Z")
            return self.send_json(200, {"id":CONTRACT_ID,"status":"upToDate","products":[{"id":PRODUCT_ID}],"recurrence":{"frequency":{"type":"monthly","value":1},"currentDueDate":PAID_AT.isoformat().replace("+00:00","Z"),"nextDueDate":next_due},"charges":{"paid":1,"pending":0},"payment":{"price":{"currency":"BRL","value":"9.90"}}})
        if self.path == f"/myeduzz/v1/subscriptions/{CONTRACT_ID}/invoices":
            return self.send_json(200, {"items":[{"id":INVOICE_ID,"subscriptionId":CONTRACT_ID,"status":"paid","dueDate":PAID_AT.isoformat().replace("+00:00","Z"),"items":[{"product":{"id":PRODUCT_ID}}],"payment":{"amount":{"currency":"BRL","value":"9.90"}}}]})
        self.send_json(404, {"error":"not_found"})

def check(ok, label):
    if not ok: raise AssertionError(label)
    print("PASS", label)

def main():
    mock = ThreadingHTTPServer(("127.0.0.1", 0), SyntheticEduzz)
    thread = Thread(target=mock.serve_forever, daemon=True); thread.start()
    port = mock.server_address[1]
    eduzz_api.TOKEN_URL = f"http://127.0.0.1:{port}/oauth/token"
    eduzz_api.API_BASE = f"http://127.0.0.1:{port}/myeduzz/v1"
    eduzz_api._oauth_token_cache = None; eduzz_api._oauth_token_expires_at = None
    try:
        catalog = asyncio.run(eduzz_api.verify_product_offer())
        check(catalog["catalog_validation_passed"] and catalog["checkout_url"] == os.environ["CONECTA_EDUZZ_CHECKOUT_URL"], "loopback OAuth + synthetic product 3161694 / offer BRL 9.90 monthly")
        engine = create_product_engine(os.environ["CONECTA_DATABASE_URL"])
        account_id, profile_id = uuid.uuid4(), uuid.uuid4()
        with Session(engine) as db, db.begin():
            db.add(Account(id=account_id,email_normalized=f"shadow-{account_id.hex}@example.test",status="active"))
            db.add(ProfessionalProfile(id=profile_id,account_id=account_id,profession_code="psi",professional_status="pending",suspended=False))
            db.add(CommercialSubscriptionPolicy(id=uuid.uuid4(),version=9001,monthly_price_cents=990,grace_days=60,pause_during_student_benefit=True,active=True,changed_by="synthetic-shadow-test"))
            session_cookie, csrf, _ = create_session(db, account_id)
        app=create_product_app(engine=engine,allowed_origins={ORIGIN},environment="test")
        app.include_router(eduzz_webhook_router); app.add_middleware(EduzzRawBodyCapture)
        with TestClient(app,base_url=ORIGIN) as client:
            anon=client.get("/api/v1/account/subscription/checkout-config")
            check(anon.status_code==401,"anonymous checkout config requires login")
            client.cookies.set("conecta_session",session_cookie); client.cookies.set("conecta_csrf",csrf)
            config=client.get("/api/v1/account/subscription/checkout-config")
            check(config.status_code==200 and config.json()["enabled"] is True and config.json()["provider"]=="eduzz" and config.json()["price_cents"]==990,"authenticated checkout config selects Eduzz at R$9.90/month")
            headers={**WRITE_HEADERS,"Origin":ORIGIN,"X-CSRF-Token":csrf}; idem=str(uuid.uuid4())
            start=client.post("/api/v1/account/subscription/eduzz-checkout",json={"idempotency_key":idem},headers=headers)
            replay=client.post("/api/v1/account/subscription/eduzz-checkout",json={"idempotency_key":idem},headers=headers)
            check(start.status_code==201 and replay.status_code==201 and start.json()["attempt_id"]==replay.json()["attempt_id"],"checkout attempt is idempotent")
            checkout=urlsplit(start.json()["checkout_url"]); attempt_id=uuid.UUID(start.json()["attempt_id"])
            check(checkout.hostname=="chk.eduzz.com" and checkout.path=="/shadow-offer-3161694","checkout URL returned but not opened; no charge initiated")
            reference=parse_qs(checkout.query)["utm_content"][0]
            webhook={"id":EVENT_ID,"event":"myeduzz.invoice_paid","sentDate":PAID_AT.isoformat().replace("+00:00","Z"),"data":{"id":INVOICE_ID,"items":[{"productId":PRODUCT_ID}],"contract":{"id":CONTRACT_ID,"status":"upToDate"},"paidAt":PAID_AT.isoformat().replace("+00:00","Z"),"utm":{"content":reference},"buyer":{"email":"synthetic-only@example.test","document":"00000000000"}}}
            body=json.dumps(webhook,separators=(",",":")).encode(); sig=hmac.new(os.environ["CONECTA_EDUZZ_WEBHOOK_SECRET"].encode(),body,hashlib.sha256).hexdigest()
            wh={"Content-Type":"application/json","X-Signature":sig}
            first=client.post("/api/v1/integrations/eduzz/webhook",content=body,headers=wh)
            dup=client.post("/api/v1/integrations/eduzz/webhook",content=body,headers=wh)
            check(first.status_code==202 and first.json()["entitlement_applied"] is False,"signed paid webhook stored without immediate benefit")
            check(dup.status_code==200 and dup.json()["duplicate"] is True,"signed webhook duplicate is idempotent")
            with Session(engine) as db:
                check(db.scalar(select(CommercialEntitlement.id).where(CommercialEntitlement.professional_id==profile_id)) is None,"no entitlement before provider reconciliation")
                attempt=db.get(CommercialCheckoutAttempt,attempt_id); event=db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id==EVENT_ID))
                check(attempt.status=="review" and event.processing_status=="received","paid event correlated to attempt for review")
            path="/api/v1/admin/subscriptions/eduzz-events/reconcile"
            rb=json.dumps({"event_id":EVENT_ID,"reason":"Confirmação sintética no banco descartável."},separators=(",",":")).encode()
            admin=admin_headers("POST",path,rb,"conecta:subscriptions:write")
            reconciled=client.post(path,content=rb,headers=admin)
            check(reconciled.status_code==200 and reconciled.json()["status"]=="processed" and reconciled.json()["access_changed"] is True,"signed reconciliation verifies mock contract/invoice and grants paid-period access")
            with Session(engine) as db:
                sub=db.scalar(select(CommercialSubscription).where(CommercialSubscription.provider_subscription_id==CONTRACT_ID))
                payment=db.scalar(select(CommercialPayment).where(CommercialPayment.provider_order_id==INVOICE_ID))
                ent=db.scalar(select(CommercialEntitlement).where(CommercialEntitlement.professional_id==profile_id))
                event=db.scalar(select(ProviderEvent).where(ProviderEvent.provider_event_id==EVENT_ID))
                sub_id=sub.id
                check(sub.status=="active" and payment.status=="paid" and payment.amount_cents==990,"verified subscription and paid ledger persisted")
                check(ent.status=="subscription_active" and event.processing_status=="processed","benefit granted only after exact reconciliation")
                check(db.scalar(select(AuditEvent.id).where(AuditEvent.action=="eduzz.invoice_reconciled")) is not None,"audit record persisted")
            check(client.post(path,content=rb,headers=admin).status_code==409,"reconciliation replay rejected")
            refund={"id":EVENT_ID+"-refund","event":"myeduzz.invoice_refunded","data":{"id":INVOICE_ID,"items":[{"productId":PRODUCT_ID}],"contract":{"id":CONTRACT_ID,"status":"upToDate"},"paidAt":PAID_AT.isoformat().replace("+00:00","Z"),"utm":{"content":reference}}}
            refund_body=json.dumps(refund,separators=(",",":")).encode(); refund_sig=hmac.new(os.environ["CONECTA_EDUZZ_WEBHOOK_SECRET"].encode(),refund_body,hashlib.sha256).hexdigest()
            refund_response=client.post("/api/v1/integrations/eduzz/webhook",content=refund_body,headers={"Content-Type":"application/json","X-Signature":refund_sig})
            refund_rb=json.dumps({"event_id":refund["id"],"reason":"Sondagem de reembolso sintético."},separators=(",",":")).encode()
            refund_reconcile=client.post(path,content=refund_rb,headers=admin_headers("POST",path,refund_rb,"conecta:subscriptions:write"))
            check(refund_response.status_code==202 and refund_reconcile.status_code==409,"refund event stored, reconciliation fails closed (refund/revocation unsupported)")
            with Session(engine) as db:
                check(db.get(CommercialSubscription,sub_id).status=="active","refund event does not silently revoke access")
        check(all(call.startswith(("POST /oauth/token","GET /myeduzz/v1/")) for call in SyntheticEduzz.calls),"provider requests stayed on loopback mock")
        print("MOCK_CALLS",json.dumps(SyntheticEduzz.calls))
        print("SHADOW_DB", SHADOW_DB, "SCHEMA 0045_eduzz_default_provider")
        print("NO_REAL_EDUZZ_REQUESTS_OR_CHARGES")
        engine.dispose()
    finally:
        mock.shutdown(); mock.server_close(); thread.join(timeout=2)

if __name__ == "__main__": main()
