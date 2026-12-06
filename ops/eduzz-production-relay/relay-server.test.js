import assert from "node:assert/strict";
import crypto from "node:crypto";
import test from "node:test";
import { createServer, handleWebhook, verifyProviderSignature } from "./relay-server.js";

const relaySecret = "synthetic-provider-webhook-secret-0123456789";
const receiverSecret = "synthetic-conecta-receiver-secret-0123456789";
const payload = {
  id: "evt-1", event: "myeduzz.invoice_paid", sentDate: "2026-11-28T10:00:00Z",
  data: {
    id: "inv-1", items: [{ productId: 3161694 }],
    contract: { id: "contract-1", status: "upToDate" },
    paidAt: "2026-11-28T09:59:00Z",
    utm: { content: "vc_0123456789abcdef0123456789abcdef" },
    buyer: { email: "private@example.test", document: "12345678900" },
  },
};
const rawBody = Buffer.from(JSON.stringify(payload));
const signature = crypto.createHmac("sha256", relaySecret).update(rawBody).digest("hex");
const request = {
  method: "POST", url: "/api/webhooks/eduzz",
  headers: { "content-type": "application/json", "x-signature": signature },
  rawBody,
};

test("validates Eduzz HMAC against the exact incoming bytes", () => {
  assert.equal(verifyProviderSignature(rawBody, signature, relaySecret), true);
  assert.equal(verifyProviderSignature(Buffer.from(rawBody.toString() + " "), signature, relaySecret), false);
  assert.equal(verifyProviderSignature(rawBody, signature, "short"), false);
});

test("rejects invalid signatures before forwarding", async () => {
  const result = await handleWebhook({ ...request, headers: { ...request.headers, "x-signature": "0".repeat(64) } }, {
    relaySecret, receiverSecret,
    fetchImpl: async () => { throw new Error("must not forward"); },
  });
  assert.equal(result.status, 401);
});

test("forwards only minimized production payload to the local product API", async () => {
  let outbound;
  const result = await handleWebhook(request, {
    relaySecret, receiverSecret,
    fetchImpl: async (url, options) => { outbound = { url, options }; return { ok: true, status: 202 }; },
  });
  assert.equal(result.status, 202);
  assert.equal(outbound.url, "http://127.0.0.1:8090/api/v1/integrations/eduzz/webhook");
  assert.equal(outbound.options.headers["x-signature"], crypto.createHmac("sha256", receiverSecret).update(outbound.options.body).digest("hex"));
  const body = outbound.options.body.toString();
  assert.equal(body.includes("private@example.test"), false);
  assert.equal(body.includes("12345678900"), false);
});

test("does not forward an oversized event ID as a valid prefix", async () => {
  const validId = "e".repeat(160);
  const forwardedIds = [];
  for (const [id, status] of [[validId + "-suffix", 204], [validId, 202]]) {
    const body = Buffer.from(JSON.stringify({ ...payload, id }));
    const result = await handleWebhook({
      ...request, rawBody: body,
      headers: { ...request.headers, "x-signature": crypto.createHmac("sha256", relaySecret).update(body).digest("hex") },
    }, {
      relaySecret, receiverSecret,
      fetchImpl: async (_url, options) => {
        forwardedIds.push(JSON.parse(options.body).id);
        return { ok: true, status: 202 };
      },
    });
    assert.equal(result.status, status);
  }
  assert.deepEqual(forwardedIds, [validId]);
});

test("ignores unrelated products and unsupported events", async () => {
  const unrelated = { ...payload, data: { ...payload.data, items: [{ productId: 42 }] } };
  const unsupported = { ...payload, event: "myeduzz.invoice_opened" };
  for (const item of [unrelated, unsupported]) {
    const body = Buffer.from(JSON.stringify(item));
    const signedRequest = { ...request, rawBody: body, headers: { ...request.headers, "x-signature": crypto.createHmac("sha256", relaySecret).update(body).digest("hex") } };
    const result = await handleWebhook(signedRequest, {
      relaySecret, receiverSecret,
      fetchImpl: async () => { throw new Error("must not forward"); },
    });
    assert.equal(result.status, 204);
  }
});

test("returns retryable response only for matching Conecta delivery failure", async () => {
  const result = await handleWebhook(request, {
    relaySecret, receiverSecret,
    fetchImpl: async () => ({ ok: false, status: 503 }),
  });
  assert.equal(result.status, 503);
});

test("HTTP server preserves request method, path, and headers when handling raw bodies", async (t) => {
  const server = createServer({
    relaySecret, receiverSecret,
    fetchImpl: async () => ({ ok: true, status: 202 }),
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const response = await fetch(`http://127.0.0.1:${server.address().port}/api/webhooks/eduzz`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-signature": signature },
    body: rawBody,
  });
  assert.equal(response.status, 202);
  assert.deepEqual(await response.json(), { accepted: true });
});

test("rejects wrong media type before processing signed payload", async () => {
  const result = await handleWebhook({ ...request, headers: { ...request.headers, "content-type": "text/plain" } }, {
    relaySecret, receiverSecret, fetchImpl: async () => { throw new Error("must not forward"); },
  });
  assert.equal(result.status, 415);
});

test("rejects the wrong route and unsupported method", async () => {
  assert.equal((await handleWebhook({ ...request, url: "/other" }, { relaySecret, receiverSecret })).status, 404);
  assert.equal((await handleWebhook({ ...request, method: "PUT" }, { relaySecret, receiverSecret })).status, 405);
});
