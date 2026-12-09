import assert from "node:assert/strict";
import crypto from "node:crypto";
import test from "node:test";
import { handleWebhook, verifyProviderSignature } from "./relay-server.js";

const relaySecret = "shadow-test-provider-hmac-key-only-0123456789";
const receiverSecret = "shadow-test-conecta-hmac-key-only-9876543210";
const targetUrl = "http://127.0.0.1:19637/api/v1/integrations/eduzz/webhook";
const payload = {
  id: "shadow-event-001",
  event: "myeduzz.invoice_paid",
  sentDate: "2026-12-09T00:00:00Z",
  data: {
    id: "shadow-invoice-001",
    items: [{ productId: 3161694 }],
    contract: { id: "shadow-contract-001", status: "upToDate" },
    buyer: { email: "private@example.invalid", document: "00000000000" },
  },
};
const rawBody = Buffer.from(JSON.stringify(payload));
const signature = crypto.createHmac("sha256", relaySecret).update(rawBody).digest("hex");
const request = {
  method: "POST", url: "/api/webhooks/eduzz",
  headers: { "content-type": "application/json", "x-signature": signature },
  rawBody,
};

test("validates the provider HMAC against exact body bytes", () => {
  assert.equal(verifyProviderSignature(rawBody, signature, relaySecret), true);
  assert.equal(verifyProviderSignature(Buffer.from(`${rawBody} `), signature, relaySecret), false);
  assert.equal(verifyProviderSignature(rawBody, signature, "short"), false);
});

test("rejects an invalid HMAC before forwarding", async () => {
  let calls = 0;
  const result = await handleWebhook({ ...request, headers: { ...request.headers, "x-signature": "0".repeat(64) } }, {
    relaySecret, receiverSecret, targetUrl,
    fetchImpl: async () => { calls++; throw new Error("must not forward"); },
  });
  assert.equal(result.status, 401);
  assert.equal(calls, 0);
});

test("forwards a minimized event to the candidate API loopback target", async () => {
  let outbound;
  const result = await handleWebhook(request, {
    relaySecret, receiverSecret, targetUrl,
    fetchImpl: async (url, options) => { outbound = { url, options }; return { ok: true, status: 202 }; },
  });
  assert.equal(result.status, 202);
  assert.equal(outbound.url, targetUrl);
  assert.equal(outbound.options.headers["x-signature"], crypto.createHmac("sha256", receiverSecret).update(outbound.options.body).digest("hex"));
  assert.equal(outbound.options.body.toString().includes("private@example.invalid"), false);
  assert.equal(outbound.options.body.toString().includes("00000000000"), false);
});

test("refuses a non-loopback receiver before forwarding", async () => {
  let calls = 0;
  const result = await handleWebhook(request, {
    relaySecret, receiverSecret,
    targetUrl: "https://example.invalid/api/v1/integrations/eduzz/webhook",
    fetchImpl: async () => { calls++; return { ok: true, status: 202 }; },
  });
  assert.equal(result.status, 503);
  assert.equal(calls, 0);
});

test("ignores unrelated products and unsupported event types", async () => {
  let calls = 0;
  for (const payloadToIgnore of [
    { ...payload, data: { ...payload.data, items: [{ productId: 42 }] } },
    { ...payload, event: "myeduzz.invoice_opened" },
  ]) {
    const body = Buffer.from(JSON.stringify(payloadToIgnore));
    const signed = { ...request, rawBody: body, headers: { ...request.headers, "x-signature": crypto.createHmac("sha256", relaySecret).update(body).digest("hex") } };
    const result = await handleWebhook(signed, {
      relaySecret, receiverSecret, targetUrl,
      fetchImpl: async () => { calls++; throw new Error("must not forward"); },
    });
    assert.equal(result.status, 204);
  }
  assert.equal(calls, 0);
});
