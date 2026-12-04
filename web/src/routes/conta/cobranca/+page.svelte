<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { onMount } from 'svelte';

  type BillingIdentity = { configured: boolean; full_name: string; phone: string; cpf_configured: boolean };
  let identity = $state<BillingIdentity>({ configured: false, full_name: '', phone: '', cpf_configured: false });
  let fullName = $state('');
  let phone = $state('+55 ');
  let cpf = $state('');
  let consent = $state(false);
  let loading = $state(true);
  let busy = $state(false);
  let error = $state('');
  let message = $state('');

  function csrfToken() {
    const token = document.cookie.split('; ').find((part) => part.startsWith('conecta_csrf='))?.split('=').slice(1).join('=');
    return token ? decodeURIComponent(token) : '';
  }

  async function loadIdentity() {
    loading = true;
    error = '';
    try {
      const response = await fetch('/api/v1/account/billing-identity', { credentials: 'same-origin', cache: 'no-store' });
      if (response.status === 401) { window.location.replace('/conta?next=/conta/cobranca'); return; }
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível carregar os dados.'));
      identity = result;
      fullName = result.full_name ?? '';
      phone = result.phone ?? '+55 ';
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.';
    } finally { loading = false; }
  }

  async function save(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    error = '';
    message = '';
    try {
      const response = await fetch('/api/v1/account/billing-identity', {
        method: 'PUT', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ full_name: fullName, phone, cpf, consent })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível salvar agora.'));
      cpf = '';
      identity = { ...identity, configured: true, cpf_configured: true, full_name: fullName.trim(), phone };
      message = result.message ?? 'Dados privados de cobrança salvos.';
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.';
    } finally { busy = false; }
  }

  onMount(() => { void loadIdentity(); });
</script>

<svelte:head>
  <title>Dados de cobrança — Vivaion Conecta</title>
  <meta name="description" content="Gerencie seus dados privados para pagamento do Vivaion Conecta." />
  <meta name="robots" content="noindex, nofollow" />
</svelte:head>

<div class="top-line"></div>
<header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a><nav><a href={appPath('/profissional/rascunho')}>Meu perfil</a><a href={appPath('/conta/avisos')}>Avisos</a></nav></header>
<main>
  <section class="panel">
    <p class="eyebrow">CONTA CONECTA · DADOS PRIVADOS</p>
    <h1>Dados de cobrança.</h1>
    <p class="intro">Estes dados serão usados para identificar sua conta em uma futura cobrança do Conecta. Eles não aparecem no seu perfil público.</p>
    {#if loading}<p class="notice" role="status">Carregando…</p>{:else}
      {#if identity.configured}<p class="notice">Há dados de cobrança protegidos cadastrados. O CPF informado precisa corresponder ao vínculo já associado a esta conta. <a href={appPath('/conta/assinar')}>Iniciar assinatura do Conecta →</a></p>{/if}
      <form onsubmit={save}>
        <label>Nome completo para pagamento<input bind:value={fullName} autocomplete="name" maxlength="120" required /></label>
        <label>Telefone<input bind:value={phone} type="tel" autocomplete="tel" placeholder="+55 11 99999-9999" maxlength="24" required /></label>
        <label>CPF<input bind:value={cpf} inputmode="numeric" autocomplete="off" placeholder={identity.cpf_configured ? 'CPF já protegido; informe novamente para confirmar' : '000.000.000-00'} maxlength="20" required /></label>
        <label class="consent"><input type="checkbox" bind:checked={consent} required />Confirmo que estes dados poderão ser enviados à plataforma de pagamento para processar uma assinatura do Vivaion Conecta.</label>
        <p class="privacy">O Conecta guarda nome e telefone para cobrança. O CPF é validado e armazenado somente como impressão HMAC; o número não fica salvo no banco. Esta tela não inicia uma cobrança.</p>
        <button disabled={busy}>{busy ? 'Salvando…' : 'Salvar dados privados'} <span aria-hidden="true">→</span></button>
      </form>
      {#if error}<p class="alert" role="alert">{error}</p>{/if}
      {#if message}<p class="success" role="status">{message}</p>{/if}
    {/if}
  </section>
</main>
<footer>VIVAION <strong>conecta.</strong></footer>

<style>
  .top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px;display:flex;align-items:center;justify-content:space-between}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}nav{display:flex;gap:22px}nav a{color:#31556d;text-decoration:none;font-size:14px;font-weight:650}main{min-height:calc(100vh - 150px);padding:36px 20px 80px;display:grid;place-items:start center}.panel{width:min(100%,680px);background:white;border:1px solid #e8e5dc;border-radius:16px;padding:clamp(25px,6vw,48px);box-shadow:0 12px 40px #193b5010}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(32px,7vw,47px);letter-spacing:-.055em;line-height:1.02;color:var(--color-vivaion-navy);margin:15px 0}.intro{color:#536671;line-height:1.6;margin-bottom:28px}.notice{padding:14px;background:#fff4e5;border:1px solid #f1ddc1;border-radius:8px;color:#69451f;font-size:13px;line-height:1.5}form{display:grid;gap:17px;margin-top:22px}label{display:grid;gap:8px;font-size:13px;font-weight:700;color:#334e5e}input:not([type=checkbox]){height:48px;border:1px solid #cbd2d6;border-radius:7px;padding:0 13px;color:#102530;background:white}.consent{grid-template-columns:20px 1fr;align-items:start;gap:10px;line-height:1.5;font-weight:500}.consent input{margin-top:3px}.privacy{border-top:1px solid #edf0ed;padding-top:16px;color:#72808a;font-size:12px;line-height:1.55}form button{height:48px;border:0;border-radius:7px;background:var(--color-vivaion-navy);color:white;font-weight:750;cursor:pointer}form button:disabled{opacity:.65}.alert,.success{padding:13px;border-radius:8px;line-height:1.5;font-size:13px}.alert{background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}
</style>
