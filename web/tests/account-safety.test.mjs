import { readFile } from 'node:fs/promises';
import test from 'node:test';
import assert from 'node:assert/strict';
import { apiErrorMessage } from '../src/lib/api-error.js';
import { safeNextPath } from '../src/lib/navigation.js';

test('login returns to a local account or invitation page', () => {
  assert.equal(safeNextPath(null), '/conta/painel');
  assert.equal(safeNextPath('/avaliar/example?step=1#form'), '/avaliar/example?step=1#form');
  assert.equal(safeNextPath('/conta'), '/conta/painel');
  assert.equal(safeNextPath('/conta?next=/conta'), '/conta/painel');
});

test('login rejects external URLs, control characters and slash normalization attacks', () => {
  for (const path of ['https://example.com', '//example.com', '/\\example.com', '/\t/example.com', '/\r\n/example.com', ' /path', 'javascript:alert(1)']) {
    assert.equal(safeNextPath(path), '/conta/painel', JSON.stringify(path));
  }
});

test('API validation messages explain fields without reflecting private input', () => {
  const text = apiErrorMessage({detail: [
    {loc:['body','cpf'],type:'value_error',msg:'Value error, secret-CPF',input:'secret-CPF',ctx:{error:'secret'}},
    {loc:['body','password'],type:'string_too_short',input:'private-password'},
    {loc:['body','modes',0],type:'value_error',input:'unknown-mode'},
  ]}, 'Falha ao salvar.');
  assert.match(text, /CPF/);
  assert.match(text, /Senha: o texto está muito curto/);
  assert.match(text, /Modalidades/);
  assert.doesNotMatch(text, /secret|private-password|unknown-mode|\[object Object\]/);
});

test('API error fallback handles HTML, malformed detail, empty errors, and repeated messages', () => {
  assert.equal(apiErrorMessage(null,'Tente novamente.'), 'Tente novamente.');
  assert.equal(apiErrorMessage({detail:{html:'proxy'}},'Tente novamente.'), 'Tente novamente.');
  assert.equal(apiErrorMessage({detail:[]},'Tente novamente.'), 'Tente novamente.');
  assert.equal(apiErrorMessage({detail:'O documento está em quarentena.'},'Falhou.'),'O documento está em quarentena.');
  assert.equal(apiErrorMessage({detail:[{loc:['body','email'],type:'missing'},{loc:['body','email'],type:'missing'}]},'Falhou.'), 'E-mail: preencha este campo.');
});


test('profile connects through the Vivaion identity panel without a manual CPF field', async () => {
  const profile = await readFile(new URL('../src/routes/profissional/rascunho/+page.svelte', import.meta.url), 'utf8');
  const accountPanel = await readFile(new URL('../src/routes/conta/painel/+page.svelte', import.meta.url), 'utf8');
  assert.doesNotMatch(profile, /cpfInput|linkStudentIdentity|api\/v1\/account\/student-link|Registrar vínculo Vivaion/);
  assert.match(profile, /conta\/painel#vivaion-identity/);
  assert.match(accountPanel, /id="vivaion-identity"/);
  assert.match(accountPanel, /conexão com a Identidade Vivaion ainda não está disponível/);
});
