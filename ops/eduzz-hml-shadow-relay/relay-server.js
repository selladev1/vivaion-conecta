import crypto from "node:crypto";
import http from "node:http";
import { realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { forwardConectaEvent } from "./conecta-forward.js";

const BODY_LIMIT = 512 * 1024;
const WEBHOOK_PATH = "/api/webhooks/eduzz";
const RECEIVER_PATH = "/api/v1/integrations/eduzz/webhook";
const RELAY_HMAC_SECRET = process.env.CONECTA_SHADOW_RELAY_HMAC_SECRET ?? "";
const RECEIVER_SECRET = process.env.CONECTA_SHADOW_WEBHOOK_SECRET ?? "";
const TARGET_URL = process.env.CONECTA_SHADOW_API_URL ??
  `http://127.0.0.1:19637${RECEIVER_PATH}`;

function signatureFrom(headers = {}) {
  const value = headers["x-signature"] ?? headers["x-signature-eduzz"] ?? headers["x-eduzz-signature"];
  return typeof value === "string" ? value.trim().toLowerCase() : "";
}

export function verifyProviderSignature(rawBody, signature, secret) {
  if (!Buffer.isBuffer(rawBody) || typeof secret !== "string" || Buffer.byteLength(secret) < 32) return false;
  if (typeof signature !== "string" || !/^[a-f0-9]{64}$/.test(signature)) return false;
  const expected = crypto.createHmac("sha256", secret).update(rawBody).digest();
  const received = Buffer.from(signature, "hex");
  return received.length === expected.length && crypto.timingSafeEqual(received, expected);
}

export async function handleWebhook({ method, url, headers, rawBody }, {
  relaySecret = RELAY_HMAC_SECRET,
  receiverSecret = RECEIVER_SECRET,
  targetUrl = TARGET_URL,
  fetchImpl = globalThis.fetch,
} = {}) {
  if (method === "GET" && url === "/healthz") return { status: 200, body: { status: "ok" } };
  if (url !== WEBHOOK_PATH) return { status: 404, body: { error: "not_found" } };
  if (method !== "POST") return { status: 405, body: { error: "method_not_allowed" } };
  if (headers?.["content-type"]?.split(";")[0]?.trim().toLowerCase() !== "application/json") {
    return { status: 415, body: { error: "unsupported_media_type" } };
  }
  if (!verifyProviderSignature(rawBody, signatureFrom(headers), relaySecret)) {
    return { status: 401, body: { error: "invalid_signature" } };
  }
  let payload;
  try { payload = JSON.parse(rawBody.toString("utf8")); }
  catch { return { status: 400, body: { error: "invalid_json" } }; }

  const result = await forwardConectaEvent(payload, {
    url: targetUrl, secret: receiverSecret, fetchImpl,
  });
  if (!result.matched || result.ignored) return { status: 204, body: null };
  if (result.delivered) return { status: 202, body: { accepted: true } };
  return { status: 503, body: { accepted: false, retry: true } };
}

async function readRawBody(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > BODY_LIMIT) {
      const error = new Error("body_too_large");
      error.status = 413;
      throw error;
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

function send(response, result) {
  response.writeHead(result.status, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
  });
  response.end(result.body === null ? "" : JSON.stringify(result.body));
}

export function createServer(options = {}) {
  return http.createServer(async (request, response) => {
    try {
      if (request.method === "GET" && request.url === "/healthz") {
        send(response, await handleWebhook(request, options));
        return;
      }
      const contentLength = Number(request.headers["content-length"] ?? 0);
      if (Number.isFinite(contentLength) && contentLength > BODY_LIMIT) {
        send(response, { status: 413, body: { error: "body_too_large" } });
        request.resume();
        return;
      }
      const rawBody = await readRawBody(request);
      send(response, await handleWebhook({ method: request.method, url: request.url, headers: request.headers, rawBody }, options));
    } catch (error) {
      if (response.headersSent) return response.destroy();
      send(response, { status: error?.status === 413 ? 413 : 503, body: { error: "retry_later" } });
    }
  });
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  if (Buffer.byteLength(RELAY_HMAC_SECRET) < 32 || Buffer.byteLength(RECEIVER_SECRET) < 32) {
    throw new Error("Dedicated HML Eduzz relay secrets are not configured");
  }
  const port = Number(process.env.PORT ?? 18094);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error("Invalid relay port");
  createServer().listen(port, "127.0.0.1", () => {
    console.log(JSON.stringify({ component: "conecta-eduzz-hml-relay", status: "listening", port }));
  });
}
