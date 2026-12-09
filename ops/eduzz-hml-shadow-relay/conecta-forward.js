import crypto from "node:crypto";

const PRODUCT_ID = "3161694";
const ALLOWED_EVENTS = new Set([
  "myeduzz.invoice_paid",
  "myeduzz.invoice_refunded",
  "myeduzz.invoice_waiting_refund",
  "myeduzz.invoice_chargeback",
  "myeduzz.contract_created",
  "myeduzz.contract_updated",
]);
const RECEIVER_PATH = "/api/v1/integrations/eduzz/webhook";
const DEFAULT_TARGET_URL = process.env.CONECTA_SHADOW_API_URL ??
  `http://127.0.0.1:19637${RECEIVER_PATH}`;

function isLoopbackReceiverUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "http:" && url.hostname === "127.0.0.1" &&
      url.port !== "" && url.pathname === RECEIVER_PATH &&
      !url.username && !url.password && !url.search && !url.hash;
  } catch {
    return false;
  }
}

function text(value, max = 160) {
  if (typeof value !== "string" && typeof value !== "number") return null;
  const result = String(value).trim();
  return result ? result.slice(0, max) : null;
}

function productIds(data) {
  const ids = new Set();
  const rows = [data];
  if (data?.invoice && typeof data.invoice === "object" && !Array.isArray(data.invoice)) rows.push(data.invoice);
  for (const parent of [...rows]) {
    for (const key of ["contract", "contractNullable"]) {
      if (parent?.[key] && typeof parent[key] === "object" && !Array.isArray(parent[key])) rows.push(parent[key]);
    }
  }
  for (const row of rows) {
    if (row.productId != null) ids.add(String(row.productId));
    for (const [key, idKey] of [["items", "productId"], ["products", "id"]]) {
      if (Array.isArray(row[key])) {
        for (const item of row[key].slice(0, 100)) {
          if (item && typeof item === "object" && item[idKey] != null) ids.add(String(item[idKey]));
        }
      }
    }
  }
  return ids;
}

function isConectaProduct(payload) {
  const data = payload?.data;
  return Boolean(data && typeof data === "object" && !Array.isArray(data) && productIds(data).has(PRODUCT_ID));
}

export function buildConectaPayload(payload) {
  const event = text(payload?.event, 100);
  const eventId = text(payload?.id, 160);
  const root = payload?.data;
  if (!eventId || !event || !ALLOWED_EVENTS.has(event) || !root || typeof root !== "object" || Array.isArray(root)) return null;
  const ids = productIds(root);
  if (ids.size !== 1 || !ids.has(PRODUCT_ID)) return null;

  const isInvoice = event.startsWith("myeduzz.invoice_");
  const data = isInvoice && root.invoice && typeof root.invoice === "object" && !Array.isArray(root.invoice)
    ? root.invoice : root;
  const contract = data.contract && typeof data.contract === "object"
    ? data.contract
    : data.contractNullable && typeof data.contractNullable === "object"
      ? data.contractNullable
      : root.contract && typeof root.contract === "object"
        ? root.contract : root.contractNullable && typeof root.contractNullable === "object"
          ? root.contractNullable : {};
  const contractEvent = event.startsWith("myeduzz.contract_");
  const contractId = text(contract.id ?? (contractEvent ? data.id ?? root.id : null), 96);
  const entityId = text(data.id ?? root.id ?? (contractEvent ? contractId : null), 96);
  const utm = data.utm && typeof data.utm === "object" ? data.utm
    : data.utmNullable && typeof data.utmNullable === "object" ? data.utmNullable
      : root.utm && typeof root.utm === "object" ? root.utm
        : root.utmNullable && typeof root.utmNullable === "object" ? root.utmNullable : {};
  const content = text(utm.content, 48);
  const checkoutReference = content && /^vc_[0-9a-f]{32}$/.test(content) ? content : null;
  if (!entityId || (!contractId && !(isInvoice && checkoutReference))) return null;

  const minimized = { id: entityId };
  if (isInvoice) minimized.items = [{ productId: PRODUCT_ID }];
  else minimized.products = [{ id: PRODUCT_ID }];
  if (contractId) {
    minimized.contract = { id: contractId };
    const status = text(contract.status ?? data.status ?? root.status, 80);
    if (status) minimized.contract.status = status;
  }
  const paidAt = text(data.paidAt ?? data.paidAtNullable ?? root.paidAt ?? root.paidAtNullable, 80);
  if (paidAt) minimized.paidAt = paidAt;
  const createdAt = text(data.createdAt ?? data.createdAtNullable ?? root.createdAt ?? root.createdAtNullable, 80);
  if (createdAt) minimized.createdAt = createdAt;
  if (checkoutReference) minimized.utm = { content: checkoutReference };

  return { id: eventId, event, sentDate: text(payload.sentDate, 80), data: minimized };
}

export async function forwardConectaEvent(payload, {
  url = DEFAULT_TARGET_URL,
  secret = process.env.CONECTA_SHADOW_WEBHOOK_SECRET,
  fetchImpl = globalThis.fetch,
} = {}) {
  const matched = isConectaProduct(payload);
  if (!matched) return { matched: false, delivered: false };
  const envelope = buildConectaPayload(payload);
  if (!envelope) return { matched: true, delivered: false, ignored: true, reason: "unsupported_or_mixed_event" };
  if (!isLoopbackReceiverUrl(url) || typeof secret !== "string" || Buffer.byteLength(secret) < 32) {
    return { matched: true, delivered: false, reason: "shadow_receiver_not_configured" };
  }
  if (typeof fetchImpl !== "function") {
    return { matched: true, delivered: false, reason: "fetch_unavailable" };
  }
  const body = Buffer.from(JSON.stringify(envelope));
  const signature = crypto.createHmac("sha256", secret).update(body).digest("hex");
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetchImpl(url, {
      method: "POST",
      headers: { "content-type": "application/json", "x-signature": signature },
      body, signal: controller.signal, redirect: "error",
    });
    if (!response.ok) return { matched: true, delivered: false, reason: `http_${response.status}` };
    return { matched: true, delivered: true };
  } catch {
    return { matched: true, delivered: false, reason: "transport_error" };
  } finally {
    clearTimeout(timeout);
  }
}
const RELAY_URL = "http://127.0.0.1:8094/api/webhooks/eduzz";

export async function forwardConectaEventToRelay(payload, {
  url = RELAY_URL,
  secret = process.env.CONECTA_EDUZZ_RELAY_HMAC_SECRET,
  fetchImpl = globalThis.fetch,
} = {}) {
  const matched = isConectaProduct(payload);
  if (!matched) return { matched: false, delivered: false };
  const envelope = buildConectaPayload(payload);
  if (!envelope) return { matched: true, delivered: false, ignored: true };
  if (url !== RELAY_URL || typeof secret !== "string" || Buffer.byteLength(secret) < 32) {
    return { matched: true, delivered: false, reason: "conecta_hml_relay_not_configured" };
  }
  if (typeof fetchImpl !== "function") return { matched: true, delivered: false, reason: "fetch_unavailable" };

  const body = Buffer.from(JSON.stringify(envelope));
  const signature = crypto.createHmac("sha256", secret).update(body).digest("hex");
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetchImpl(RELAY_URL, {
      method: "POST",
      headers: { "content-type": "application/json", "x-signature": signature },
      body, signal: controller.signal, redirect: "error",
    });
    if (!response.ok) return { matched: true, delivered: false, reason: `http_${response.status}` };
    return { matched: true, delivered: true };
  } catch {
    return { matched: true, delivered: false, reason: "transport_error" };
  } finally {
    clearTimeout(timeout);
  }
}
