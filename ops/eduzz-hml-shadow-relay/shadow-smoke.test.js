import assert from "node:assert/strict";
import test from "node:test";
import { runShadowRelaySmoke } from "./shadow-smoke.mjs";

test("shadow HMAC relay handles a replay through a local idempotent receiver", async () => {
  const result = await runShadowRelaySmoke();
  assert.deepEqual(result.relay_statuses, [202, 202]);
  assert.equal(result.receiver_attempts, 2);
  assert.equal(result.idempotent_applies, 1);
  assert.equal(result.receiver_hmac_verified, true);
  assert.equal(result.buyer_pii_stripped, true);
  assert.equal(result.product_api_contacted, false);
  assert.equal(result.database_contacted, false);
});
