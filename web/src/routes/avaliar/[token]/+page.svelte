<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { page } from '$app/state';

  type PublicInvite = { professional: { display_name: string; profession_code: string; city?: string | null; state?: string | null }; privacy: string };
  const token = $derived(String(page.params.token ?? ''));
  let invite = $state<PublicInvite | null>(null);
  let loading = $state(true);
  let signedIn = $state(false);
  let fullName = $state('');
  let email = $state('');
  let phone = $state('');
  let cpf = $state('');
  let password = $state('');
  let stars = $state(0);
  let consent = $state(false);
  let confirmServiceReceived = $state(false);
  let sending = $state(false);
  let error = $state('');
  let notice = $state('');
  let submitted = $state(false);

  function csrfToken() {
    const token = document.cookie.split('; ').find((part) => part.startsWith('conecta_csrf='))?.split('=').slice(1).join('=');
    return token ? decodeURIComponent(token) : '';
  }

  $effect(() => {
    const currentToken = token;
    const controller = new AbortController();
    void loadInvitation(currentToken, controller.signal);
    return () => controller.abort();
  });

  async function loadInvitation(currentToken: string, signal: AbortSignal) {
    invite = null;
    loading = true;
    error = '';
    notice = '';
    submitted = false;
    stars = 0;
    consent = false;
    try {
      const [inviteResponse, sessionResponse] = await Promise.all([
        fetch(`/api/v1/public/service-reviews/${encodeURIComponent(currentToken)}`, { cache: 'no-store', signal }),
        fetch('/api/v1/auth/me', { credentials: 'same-origin', signal })
      ]);
      if (signal.aborted) return;
      if (inviteResponse.status === 404 || inviteResponse.status === 410) throw new Error('Este convite é inválido, expirou ou já foi usado. Peça um novo link ao profissional.');
      if (!inviteResponse.ok) throw new Error('Não foi possível carregar o convite. Tente novamente em instantes.');
      invite = await inviteResponse.json();
      signedIn = sessionResponse.ok;
      if (signedIn) {
        const account = await sessionResponse.json();
        email = account.email ?? '';
      }
    } catch (cause) {
      if (!signal.aborted) error = cause instanceof Error ? cause.message : 'Não foi possível abrir o convite.';
    } finally { if (!signal.aborted) loading = false; }
  }

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    if (sending || submitted) return;
    error = ''; notice = '';
    if (stars < 1 || stars > 5) { error = 'Escolha uma nota de 1 a 5 estrelas.'; return; }
    sending = true;
    try {
      const response = await fetch('/api/v1/public/service-reviews', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', ...(signedIn ? { 'X-CSRF-Token': csrfToken() } : {}) },
        body: JSON.stringify({ token, stars, full_name: fullName, email, phone, cpf, password: signedIn ? null : password, privacy_consent: consent, confirm_service_received: confirmServiceReceived })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível enviar. Confira os dados e tente novamente.'));
      if (result.status === 'email_verification_required') {
        submitted = true;
        notice = 'Avaliação recebida. Confirme o e-mail enviado para concluir o cadastro; depois disso ela seguirá para moderação. A nota e sua identidade não serão publicadas.';
      } else if (result.status === 'check_email_or_sign_in') {
        notice = 'Este e-mail ou CPF pode já ter uma conta. Entre na sua conta e abra novamente este convite para concluir a avaliação.';
      } else {
        submitted = true;
        notice = 'Obrigado pela avaliação. Ela foi enviada para moderação e continua privada.';
      }
    } catch (cause) { error = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.'; }
    finally { sending = false; }
  }
</script>

<svelte:head><title>Avaliar atendimento — Vivaion Conecta</title><meta name="description" content="Avalie de forma privada um atendimento Vivaion Conecta." /></svelte:head>
<div class="top-line"></div>
<header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a><a href={appPath('/conta') + `?next=${encodeURIComponent(`/avaliar/${token}`)}`}>{signedIn ? 'Conta conectada' : 'Já tenho conta'}</a></header>
<main>
  <p class="eyebrow">AVALIAÇÃO PRIVADA</p>
  <h1>Como foi o atendimento?</h1>
  {#if loading}<p class="status">Validando convite…</p>
  {:else if error && !invite}<p class="alert" role="alert">{error}</p>
  {:else if invite}
    <section class="professional"><span>Profissional</span><strong>{invite.professional.display_name}</strong><small>{invite.professional.profession_code}{invite.professional.city ? ` · ${invite.professional.city}${invite.professional.state ? ` / ${invite.professional.state}` : ''}` : ''}</small></section>
    {#if submitted}<p class="success" role="status">{notice}</p><a href={appPath('/conta/painel')}>Acessar minha conta →</a>{:else}
    <form onsubmit={submit}>
      <fieldset><legend>Sua nota</legend><div class="stars" role="radiogroup" aria-label="Escolha de uma a cinco estrelas">{#each [1,2,3,4,5] as value}<button class:chosen={stars >= value} type="button" role="radio" aria-checked={stars === value} aria-label={`${value} estrela${value > 1 ? 's' : ''}`} onclick={() => stars = value}>★</button>{/each}</div><small>{stars ? `${stars} de 5 estrelas` : 'Selecione uma nota'}</small></fieldset>
      <label>Nome completo<input bind:value={fullName} required minlength="2" maxlength="120" autocomplete="name" /></label>
      <label>E-mail<input bind:value={email} required type="email" maxlength="320" autocomplete="email" /></label>
      <label>Telefone com DDD<input bind:value={phone} required type="tel" minlength="10" maxlength="24" autocomplete="tel" /></label>
      <label>CPF<input bind:value={cpf} required inputmode="numeric" minlength="11" maxlength="20" autocomplete="off" /></label>
      {#if !signedIn}<label>Crie uma senha<input bind:value={password} required type="password" minlength="12" maxlength="128" autocomplete="new-password" /><small>Use ao menos 12 caracteres. Você poderá entrar no Conecta com esta conta.</small></label>{/if}
      <label class="consent"><input bind:checked={confirmServiceReceived} type="checkbox" required /><span>Confirmo que recebi e concluí o atendimento com este profissional. Não inclua informações clínicas ou detalhes confidenciais.</span></label>
      <label class="consent"><input bind:checked={consent} type="checkbox" required /><span>Li o aviso de privacidade. Usaremos estes dados para criar/acessar minha conta, validar e moderar esta avaliação. Minha identidade e nota não serão exibidas publicamente.</span></label>
      {#if error}<p class="alert" role="alert">{error}</p>{/if}{#if notice}<p class="success" role="status">{notice}</p>{/if}
      <button class="submit" type="submit" disabled={sending}>{sending ? 'Enviando…' : 'Enviar avaliação privada'}</button>
    </form>
    {/if}
    <p class="privacy">{invite.privacy}</p>
  {/if}
</main>
<footer>VIVAION <strong>conecta.</strong></footer>

<style>
  :global(body){margin:0;background:#fffaf1;color:#17354b;font-family:Arial,sans-serif}.top-line{height:18px;background:#063653}header{max-width:900px;margin:auto;padding:24px;display:flex;align-items:center;justify-content:space-between}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:#063653}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:#f4a866}header>a:last-child{color:#31556d;text-decoration:none;font-weight:700}main{max-width:600px;margin:38px auto 80px;padding:0 22px}.eyebrow{font-size:11px;font-weight:800;letter-spacing:.17em;color:#39728c}h1{font-size:clamp(34px,8vw,54px);letter-spacing:-.06em;line-height:1.02;margin:12px 0 25px;color:#063653}.professional{display:grid;gap:6px;background:#fff2df;border:1px solid #f4dfc3;border-radius:12px;padding:18px;margin-bottom:18px}.professional span,.professional small{font-size:12px;color:#64747d}.professional strong{font-size:18px}form{display:grid;gap:18px;background:white;border:1px solid #e8e5dc;border-radius:14px;padding:clamp(20px,5vw,34px)}label{display:grid;gap:8px;font-size:13px;font-weight:700;color:#334e5e}input:not([type=checkbox]){height:46px;border:1px solid #cbd2d6;border-radius:7px;padding:0 12px;font:inherit;color:#102530}fieldset{border:0;padding:0;margin:0;display:grid;gap:8px}legend{font-size:13px;font-weight:700;color:#334e5e}.stars{display:flex;gap:7px}.stars button{border:0;background:transparent;padding:0;color:#c8cdd0;font-size:36px;cursor:pointer}.stars button.chosen{color:#e39a4f}.stars+small, label small{font-size:12px;color:#6c7d85}.consent{display:grid;grid-template-columns:20px 1fr;align-items:start;font-weight:400;line-height:1.5}.consent input{margin-top:3px}.submit{height:49px;border:0;border-radius:7px;background:#063653;color:white;font-weight:750;font-size:15px;cursor:pointer}.submit:disabled{opacity:.6}.privacy,.status{font-size:13px;color:#637681;line-height:1.55}.alert,.success{padding:13px;border-radius:8px;font-size:13px;line-height:1.5}.alert{background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}footer{max-width:900px;margin:auto;padding:20px 24px;color:#61717b;font-size:12px}footer strong{color:#063653}@media(max-width:540px){header{padding:18px 20px}main{margin-top:22px}}
</style>
