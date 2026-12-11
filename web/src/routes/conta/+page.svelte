<script lang="ts">
  import { appPath } from '../../lib/app-path.js';
  import { apiErrorMessage } from '../../lib/api-error.js';
  import { onMount } from 'svelte';
  import { safeNextPath } from '../../lib/navigation.js';

  let mode: 'login' | 'register' = $state('login');
  let email = $state('');
  let password = $state('');
  let busy = $state(false);
  let message = $state('');
  let error = $state('');
  let referralCode = $state('');
  let vivaionOidcEnabled = $state(false);
  let vivaionSignupAvailable = $state(false);
  let vivaionStatusResolved = $state(false);
  let authNotice = $state('');
  let nextPath = '/conta/painel';

  function requestHeaders() {
    return { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product' };
  }

  onMount(async () => {
    const params = new URLSearchParams(window.location.search);
    nextPath = safeNextPath(params.get('next'));
    if (params.get('mode') === 'register') mode = 'register';
    referralCode = params.get('ref') ?? '';
    if (params.get('auth') === 'account_link_required') {
      authNotice = 'Se você já usa o Conecta, entre abaixo e escolha Conectar identidade Vivaion em Minha conta. Se ainda não tem uma conta, fale com o suporte Vivaion para concluir a conexão.';
    } else if (params.get('auth') === 'unavailable') {
      authNotice = 'Não foi possível concluir a conexão agora. Tente novamente mais tarde.';
    }
    try {
      const [statusResponse, accountResponse] = await Promise.all([
        fetch('/api/v1/auth/vivaion/status'),
        fetch('/api/v1/auth/me', { credentials: 'same-origin' }),
      ]);
      const status = await statusResponse.json().catch(() => ({}));
      vivaionOidcEnabled = statusResponse.ok && status.enabled === true;
      vivaionSignupAvailable = statusResponse.ok && status.signup_available === true;
      vivaionStatusResolved = true;
      if (accountResponse.ok) window.location.replace(nextPath);
    } catch {
      // Keep sign-in available, but fail closed for registration if identity status is unavailable.
      vivaionStatusResolved = true;
    }
  });

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    error = '';
    message = '';
    try {
      const response = await fetch(`/api/v1/auth/${mode === 'register' ? 'register' : 'login'}`, {
        method: 'POST',
        headers: requestHeaders(),
        credentials: 'same-origin',
        body: JSON.stringify({ email, password, ...(mode === 'register' && referralCode ? { referral_code: referralCode } : {}) })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível concluir agora. Tente novamente.'));
      if (mode === 'register') {
        message = 'Se o endereço puder ser cadastrado, enviaremos instruções para confirmar o e-mail. Depois, entre para continuar.';
        password = '';
      } else {
        window.location.assign(nextPath);
      }
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.';
    } finally {
      busy = false;
    }
  }
</script>

<svelte:head>
  <title>{mode === 'login' ? 'Entrar' : 'Criar conta'} — Vivaion Conecta</title>
  <meta name="description" content="Acesse sua conta Vivaion Conecta." />
</svelte:head>

<div class="top-line"></div>
<header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a><a href={appPath('/')}>Voltar à busca</a></header>
<main>
  <section class="panel">
    <p class="eyebrow">SUA CONTA CONECTA</p>
    <h1>{mode === 'login' ? 'Que bom ter você de volta.' : 'Comece seu cadastro.'}</h1>
    <p class="intro">{mode === 'login' ? 'Entre para acompanhar sua conta, benefícios e avaliações.' : 'Crie uma conta para preparar seu perfil profissional.'}</p>
    {#if authNotice}<p class="alert" role="status">{authNotice}</p>{/if}
    {#if mode === 'register'}
      {#if !vivaionStatusResolved}
        <p class="privacy" role="status">Verificando disponibilidade do cadastro Vivaion…</p>
      {:else if vivaionOidcEnabled && vivaionSignupAvailable}
        <a class="vivaion-login" href="/api/v1/auth/vivaion/start">Criar com a identidade Vivaion <span aria-hidden="true">→</span></a>
        <p class="privacy">Sua identidade verificada será usada para entrar no Conecta. Se ainda não houver uma conta Conecta vinculada, criaremos uma conta básica e vazia. A senha não é compartilhada.</p>
      {:else if vivaionOidcEnabled}
        <p class="alert" role="alert">O cadastro com a identidade Vivaion está temporariamente indisponível. Nenhuma conta será criada agora.</p>
      {:else if vivaionSignupAvailable}
        <form onsubmit={submit}>
          <label>E-mail<input bind:value={email} type="email" autocomplete="email" required maxlength="320" /></label>
          <label>Senha<input bind:value={password} type="password" autocomplete="new-password" required minlength="12" maxlength="128" /><small>Use pelo menos 12 caracteres.</small></label>
          <button disabled={busy}>{busy ? 'Aguarde…' : 'Criar conta'} <span aria-hidden="true">→</span></button>
        </form>
      {:else}
        <p class="alert" role="alert">O cadastro depende da identidade Vivaion e está temporariamente indisponível. Nenhuma conta separada será criada.</p>
      {/if}
    {:else}
      {#if vivaionOidcEnabled}<a class="vivaion-login" href="/api/v1/auth/vivaion/start">Continuar com a identidade Vivaion <span aria-hidden="true">→</span></a><p class="privacy">A senha da sua conta não é compartilhada com o Conecta.</p><div class="divider"><span>ou entre com sua conta Conecta</span></div>{/if}
      <form onsubmit={submit}>
        <label>E-mail<input bind:value={email} type="email" autocomplete="email" required maxlength="320" /></label>
        <label>Senha<input bind:value={password} type="password" autocomplete="current-password" required minlength="12" maxlength="128" /><small>Use pelo menos 12 caracteres.</small></label>
        <button disabled={busy}>{busy ? 'Aguarde…' : 'Entrar'} <span aria-hidden="true">→</span></button>
      </form>
    {/if}
    {#if error}<p class="alert" role="alert">{error}</p>{/if}
    {#if message}<p class="success" role="status">{message}</p>{/if}
    {#if mode === 'login'}<p class="switch"><a href={appPath('/conta/recuperar-senha')}>Esqueci minha senha</a></p>{/if}
    <p class="switch">{mode === 'login' ? 'Ainda não tem conta?' : 'Já tem conta?'} <button class="text-button" type="button" disabled={busy} onclick={() => { mode = mode === 'login' ? 'register' : 'login'; message = ''; error = ''; }}> {mode === 'login' ? 'Criar cadastro' : 'Entrar'}</button></p>
    <p class="privacy">Seu perfil permanece privado enquanto estiver em rascunho. A publicação depende de análise humana e das condições comerciais aplicáveis.</p>
  </section>
</main>
<footer>VIVAION <strong>conecta.</strong></footer>

<style>
  .vivaion-login{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:48px;padding:0 16px;border:1px solid #b8cbd3;border-radius:7px;background:#eef5f6;color:var(--color-vivaion-navy);font-weight:750;text-decoration:none}.vivaion-login:hover,.vivaion-login:focus-visible{background:#e2eef0;outline:3px solid #9db6c1;outline-offset:2px}.divider{display:flex;align-items:center;gap:12px;margin:20px 0;color:#74828a;font-size:12px}.divider:before,.divider:after{content:"";height:1px;background:#e5e9e8;flex:1}
  .top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px;display:flex;align-items:center;justify-content:space-between}header>a:last-child{color:#31556d;text-decoration:none;font-size:14px;font-weight:650}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}main{min-height:calc(100vh - 150px);padding:40px 20px 80px;display:grid;place-items:start center}.panel{width:min(100%,540px);background:white;border:1px solid #e8e5dc;border-radius:16px;padding:clamp(25px,6vw,48px);box-shadow:0 12px 40px #193b5010}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(32px,7vw,47px);letter-spacing:-.055em;line-height:1.02;color:var(--color-vivaion-navy);margin:15px 0}.intro{color:#536671;line-height:1.6;margin-bottom:28px}form{display:grid;gap:18px}label{display:grid;gap:8px;font-size:13px;font-weight:700;color:#334e5e}input{height:48px;border:1px solid #cbd2d6;border-radius:7px;padding:0 13px;color:#102530;background:white}label small{font-weight:400;color:#697984}form button{height:48px;border:0;border-radius:7px;background:var(--color-vivaion-navy);color:white;font-weight:750;cursor:pointer}form button:disabled{opacity:.65}.alert,.success{padding:13px;border-radius:8px;line-height:1.5;font-size:13px}.alert{background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}.switch{margin:24px 0;color:#536671;font-size:13px}.switch a{color:#0b5880;font-weight:700}.text-button{border:0;padding:0;background:none;color:#0b5880;text-decoration:underline;font:inherit;font-weight:700;cursor:pointer}.privacy{border-top:1px solid #edf0ed;padding-top:18px;color:#72808a;font-size:12px;line-height:1.55}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}
</style>
