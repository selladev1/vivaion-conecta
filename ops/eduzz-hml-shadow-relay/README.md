# Shadow relay Eduzz HML

This isolated package is a non-deployed copy of the active HML relay contract, adjusted to target the Product API candidate at `127.0.0.1:19637` on `/api/v1/integrations/eduzz/webhook`. Its listener is pinned to loopback and defaults to port `18094`. It has no systemd unit and is not wired to the active Eduzz webhook producer.

## Findings from the active HML relay

- Unit: `vivaion-conecta-eduzz-relay-hml.service`
- Working directory: `/srv/vivaion-conecta/eduzz-relay-hml/current`
- Release directory: `/srv/vivaion-conecta/eduzz-relay-hml/releases/7e326a4b0819`
- Listener: `127.0.0.1:8094`
- Its receiver URL is hard-coded to loopback port `8089`; no listener was present on `8089` during this check.
- Product API HML candidate listener: `127.0.0.1:19637`.

No active unit, environment file, upstream webhook configuration, Apache vhost, or API service was changed. The active relay remains on 8094 and is still configured for its existing 8089 receiver. This branch does not repair that live wiring.

## Isolated tests

The tests use synthetic HMAC values, an in-memory event idempotency set, and ephemeral HTTP servers bound only to `127.0.0.1`. They never call the active API listener, PostgreSQL, Eduzz, or an external host.

```sh
cd ops/eduzz-hml-shadow-relay
npm test
npm run smoke
```

Expected smoke result: both identical webhook deliveries receive relay `202`; the local receiver sees two attempts but applies one unique event id, verifies the receiver HMAC, and confirms buyer PII was stripped.

`.env.example` contains only synthetic keys. Do not install it into a systemd unit. The shadow code accepts only `http://127.0.0.1:<port>/api/v1/integrations/eduzz/webhook` as a receiver URL.

## What is still required for composition

The API candidate port is reachable locally, but this shadow uses a synthetic receiver key and intentionally does not send there. To compose safely, the candidate API must be a disposable HML target with a matching dedicated receiver HMAC, a verified route, idempotency/replay evidence, and a rollback plan. The upstream HML webhook producer must be explicitly configured to address a shadow listener only after that gate; no provider registration or real charge is needed for this local smoke.
