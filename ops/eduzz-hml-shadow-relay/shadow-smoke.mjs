import assert from "node:assert/strict";
import crypto from "node:crypto";
import http from "node:http";
import { fileURLToPath } from "node:url";
import { createServer, verifyProviderSignature } from "./relay-server.js";

const PROVIDER_TEST_KEY = "local-shadow-provider-hmac-only-0123456789";
const RECEIVER_TEST_KEY = "local-shadow-receiver-hmac-only-9876543210";
const WEBHOOK_PATH = "/api/webhooks/eduzz";
const RECEIVER_PATH = "/api/v1/integrations/eduzz/webhook";

function listenLoopback(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      server.removeListener("error", reject);
      resolve(server.address().port);
    });
  });
}

function closeServer(server) {
  return new Promise((resolve) => server.close(() => resolve()));
}

async function readBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  return Buffer.concat(chunks);
}

export async function runShadowRelaySmoke() {
  const processedIds = new Set();
  let receiverAttempts = 0;
  let receiverSignaturesValid = true;
  let piiStripped = true;
  const receiver = http.createServer(async (req, res) => {
    const body = await readBody(req);
    const signature = String(req.headers["x-signature"] ?? "");
    if (req.method !== "POST" || req.url !== RECEIVER_PATH ||
        !verifyProviderSignature(body, signature, RECEIVER_TEST_KEY)) {
      receiverSignaturesValid = false;
      res.writeHead(401).end();
      return;
    }
    receiverAttempts++;
    const event = JSON.parse(body.toString("utf8"));
    if (JSON.stringify(event).includes("private@example.invalid") || JSON.stringify(event).includes("00000000000")) {
      piiStripped = false;
    }
    const duplicate = processedIds.has(event.id);
    processedIds.add(event.id);
    res.writeHead(duplicate ? 200 : 202, { "content-type": "application/json" });
    res.end(JSON.stringify({ accepted: true, duplicate }));
  });

  const receiverPort = await listenLoopback(receiver);
  const targetUrl = `http://127.0.0.1:${receiverPort}${RECEIVER_PATH}`;
  const relay = createServer({
    relaySecret: PROVIDER_TEST_KEY,
    receiverSecret: RECEIVER_TEST_KEY,
    targetUrl,
  });
  let relayPort;
  try {
    relayPort = await listenLoopback(relay);
    const payload = {
      id: "shadow-replay-event-001",
      event: "myeduzz.invoice_paid",
      sentDate: "2026-12-09T00:00:00Z",
      data: {
        id: "shadow-invoice-001",
        items: [{ productId: "3161694" }],
        contract: { id: "shadow-contract-001", status: "upToDate" },
        buyer: { email: "private@example.invalid", document: "00000000000" },
      },
    };
    const rawBody = Buffer.from(JSON.stringify(payload));
    const signature = crypto.createHmac("sha256", PROVIDER_TEST_KEY).update(rawBody).digest("hex");
    const statuses = [];
    for (let attempt = 0; attempt < 2; attempt++) {
      const response = await fetch(`http://127.0.0.1:${relayPort}${WEBHOOK_PATH}`, {
        method: "POST",
        headers: { "content-type": "application/json", "x-signature": signature },
        body: rawBody,
      });
      statuses.push(response.status);
    }
    assert.deepEqual(statuses, [202, 202]);
    assert.equal(receiverAttempts, 2);
    assert.equal(processedIds.size, 1, "receiver idempotency fixture must apply the event once");
    assert.equal(receiverSignaturesValid, true);
    assert.equal(piiStripped, true);
    return {
      relay_statuses: statuses,
      receiver_attempts: receiverAttempts,
      idempotent_applies: processedIds.size,
      receiver_hmac_verified: receiverSignaturesValid,
      buyer_pii_stripped: piiStripped,
      listener_scope: "127.0.0.1 only",
      product_api_contacted: false,
      database_contacted: false,
    };
  } finally {
    await Promise.all([closeServer(relay), closeServer(receiver)]);
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  runShadowRelaySmoke().then((result) => process.stdout.write(`${JSON.stringify(result)}\n`)).catch((error) => {
    process.stderr.write(`${error?.name ?? "Error"}: shadow relay smoke failed\n`);
    process.exitCode = 1;
  });
}
