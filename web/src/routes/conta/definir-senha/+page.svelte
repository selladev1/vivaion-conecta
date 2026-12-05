<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { onMount } from 'svelte';

  let token = $state('');
  let password = $state('');
  let confirmation = $state('');
  let busy = $state(false);
  let done = $state(false);
  let error = $state('');

  onMount(() => {
    token = new URLSearchParams(window.location.hash.slice(1)).get('token') ?? '';
    window.history.replaceState(null, '', window.location.pathname);
    if (!token) error = 'Link inválido ou incompleto. Abra novamente a mensagem recebida.';
  });

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    error = '';
    if (password !== confirmation) { error = 'As senhas não coincidem.'; return; }
    busy = true;
    try {
      const response = await fetch('/api/v1/auth/set-password', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product' },
        body: JSON.stringify({ token, password })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível definir a senha.'));
      done = true;
      password = '';
      confirmation = '';
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.';
    } finally { busy = false; }
  }
</script>

<svelte:head><title>Definir senha — Vivaion Conecta</title><meta name="description" content="Defina a senha da sua conta Vivaion Conecta." /></svelte:head>
<div class="top-line"></div><header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a></header>
<main><section class="panel"><p class="eyebrow">CONTA VIVAION CONECTA</p><h1>{done ? 'Senha criada.' : 'Escolha sua senha.'}</h1>{#if done}<p class="success" role="status">Sua conta Conecta está pronta para entrar com e-mail e senha.</p><a class="button" href={appPath('/conta')}>Entrar <span aria-hidden="true">→</span></a>{:else}<p class="intro">Crie uma senha própria para acessar o Conecta. O link é individual e expira em 24 horas.</p><form onsubmit={submit}><label>Senha<input bind:value={password} type="password" autocomplete="new-password" minlength="12" maxlength="128" required /><small>Use pelo menos 12 caracteres.</small></label><label>Repita a senha<input bind:value={confirmation} type="password" autocomplete="new-password" minlength="12" maxlength="128" required /></label><button disabled={busy || !token}>{busy ? 'Aguarde…' : 'Definir senha'} <span aria-hidden="true">→</span></button></form>{#if error}<p class="alert" role="alert">{error}</p>{/if}{/if}</section></main><footer>VIVAION <strong>conecta.</strong></footer>
<style>
.top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}main{min-height:calc(100vh - 140px);padding:40px 20px 80px;display:grid;place-items:start center}.panel{width:min(100%,540px);padding:clamp(25px,6vw,48px);background:white;border:1px solid #e8e5dc;border-radius:16px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(32px,7vw,46px);letter-spacing:-.055em;line-height:1.02;color:var(--color-vivaion-navy);margin:15px 0}.intro{color:#536671;line-height:1.6;margin-bottom:25px}form{display:grid;gap:18px}label{display:grid;gap:8px;font-size:13px;font-weight:700;color:#334e5e}input{height:48px;border:1px solid #cbd2d6;border-radius:7px;padding:0 13px;color:#102530;background:white}label small{font-weight:400;color:#697984}form button,.button{height:48px;border:0;border-radius:7px;padding:0 16px;background:var(--color-vivaion-navy);color:white;font-weight:750;cursor:pointer;text-decoration:none;display:flex;align-items:center;justify-content:space-between}.alert,.success{padding:13px;border-radius:8px;line-height:1.5;font-size:13px}.alert{background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}
</style>
