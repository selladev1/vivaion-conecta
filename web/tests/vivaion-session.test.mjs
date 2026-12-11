import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const panelPath = new URL('../src/routes/conta/painel/+page.svelte', import.meta.url);
const draftPath = new URL('../src/routes/profissional/rascunho/+page.svelte', import.meta.url);

const accountResponse = (enabled, linked) => Response.json({ vivaion_identity: { enabled, linked } });

test('the account panel gates consent and link confirmation on the authenticated response', async () => {
  const panel = await readFile(panelPath, 'utf8');
  assert.match(panel, /identityStatus = await readVivaionIdentity\(\)/);
  assert.match(panel, /\{#if identityStatus === 'disabled'\}[\s\S]+\{:else if identityStatus === 'linked'\}[\s\S]+\{:else if identityStatus === 'available'\}[\s\S]+bind:checked=\{vivaionConsent\}/);
  assert.doesNotMatch(panel, /params\.get\('auth'\) === 'linked'/);
});

test('the account and draft exit buttons follow the issuer handoff', async () => {
  for (const route of [panelPath, draftPath]) {
    const component = await readFile(route, 'utf8');
    assert.match(component, /location\.assign\(await vivaionLogoutDestination\(response, appPath\('\/'\)\)\)/);
  }
});

test('reports disabled, ready to connect, and linked from the authenticated API', async () => {
  const { readVivaionIdentity } = await import('../src/lib/vivaion-session.js');
  assert.equal(await readVivaionIdentity(async () => accountResponse(false, false)), 'disabled');
  assert.equal(await readVivaionIdentity(async () => accountResponse(true, false)), 'available');
  assert.equal(await readVivaionIdentity(async () => accountResponse(true, true)), 'linked');
});

test('distinguishes expired sessions and failed or incompatible identity responses', async () => {
  const { readVivaionIdentity } = await import('../src/lib/vivaion-session.js');
  assert.equal(await readVivaionIdentity(async () => new Response(null, { status: 401 })), 'signed-out');
  for (const response of [
    new Response(null, { status: 503 }),
    new Response('<html></html>'),
    Response.json(null),
    Response.json({}),
    accountResponse('false', false),
    accountResponse(true, undefined),
  ]) {
    assert.equal(await readVivaionIdentity(async () => response), 'unavailable');
  }
  assert.equal(await readVivaionIdentity(async () => { throw new TypeError('connection failed'); }), 'unavailable');
});

test('retains the federated logout destination and state for root and mounted issuers', async () => {
  const { vivaionLogoutDestination } = await import('../src/lib/vivaion-session.js');
  for (const issuer of ['https://identity.example', 'https://hml.example/identity', 'http://127.0.0.1:8080/identity']) {
    const destination = `${issuer}/logout?client_id=conecta&post_logout_redirect_uri=https%3A%2F%2Fconecta.example%2Fcallback&state=synthetic`;
    assert.equal(await vivaionLogoutDestination(Response.json({ ok: true, logout_url: destination }), '/conecta/'), destination);
  }
});

test('falls back to local exit for local sessions or unusable logout URLs', async () => {
  const { vivaionLogoutDestination } = await import('../src/lib/vivaion-session.js');
  assert.equal(await vivaionLogoutDestination(Response.json({ ok: true }), '/conecta/'), '/conecta/');
  assert.equal(await vivaionLogoutDestination(new Response(null, { status: 204 }), '/conecta/'), '/conecta/');
  for (const logout_url of [
    'javascript:alert(1)',
    '//identity.example/logout',
    'http://identity.example/logout',
    'https://user@identity.example/logout',
    'https://identity.example/login',
  ]) {
    assert.equal(await vivaionLogoutDestination(Response.json({ ok: true, logout_url }), '/conecta/'), '/conecta/');
  }
});
