<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { onMount } from 'svelte';

  type CheckoutConfig = {
    enabled: boolean;
    provider?: 'eduzz';
    price_cents: number | null;
    billing_interval: string;
    reason: string | null;
  };

  let config = $state<CheckoutConfig | null>(null);
  let attemptId = $state('');
  let status = $state('');
  let legacyAttempt = $state(false);
  let loading = $state(true);
  let busy = $state(false);
  let error = $state('');
  let message = $state('');
  let checkoutRequestId = '';
  const hasPendingAttempt = $derived(Boolean(attemptId) && ['initiating', 'payment_pending', 'processing', 'authorized', 'review'].includes(status));

  function rememberAttempt(value: string | null) {
    try {
      if (value) localStorage.setItem('conecta-checkout-attempt', value);
      else localStorage.removeItem('conecta-checkout-attempt');
    } catch { /* Payment state remains authoritative on the server. */ }
  }

  function savedAttemptId() {
    try { return localStorage.getItem('conecta-checkout-attempt'); }
    catch { return null; }
  }

  async function responseJson(response: Response) {
    const value = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(apiErrorMessage(value, 'Não foi possível concluir esta etapa.'));
    return value;
  }

  async function readAttempt(id: string) {
    const response = await fetch(`/api/v1/account/subscription/checkout/${encodeURIComponent(id)}`, {
      credentials: 'same-origin', cache: 'no-store'
    });
    if (response.status === 401) { window.location.replace('/conta?next=/conta/assinar'); return; }
    if (response.status === 404) { rememberAttempt(null); attemptId = ''; status = ''; legacyAttempt = false; return; }
    const result = await responseJson(response);
    attemptId = result.attempt_id;
    status = result.status;
    legacyAttempt = result.provider !== 'eduzz';
    if (status === 'active') {
      if (config) config = { ...config, enabled: false, reason: 'subscription_already_exists' };
      rememberAttempt(null);
      message = 'Assinatura ativa. Seu acesso comercial foi atualizado.';
    }
  }

  async function refreshAttempt() {
    if (!attemptId || busy) return;
    busy = true;
    error = '';
    try { await readAttempt(attemptId); }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Não foi possível atualizar o pagamento.'; }
    finally { busy = false; }
  }

  function csrfToken() {
    const value = document.cookie.split('; ').find((part) => part.startsWith('conecta_csrf='))?.split('=').slice(1).join('=');
    return value ? decodeURIComponent(value) : '';
  }

  async function loadConfig() {
    loading = true;
    error = '';
    try {
      const response = await fetch('/api/v1/account/subscription/checkout-config', {
        credentials: 'same-origin', cache: 'no-store'
      });
      if (response.status === 401) { window.location.replace('/conta?next=/conta/assinar'); return; }
      config = await responseJson(response);
      const saved = savedAttemptId();
      if (saved) await readAttempt(saved);
    } catch (cause) {
      if (cause instanceof Error && /Autenticação necessária/.test(cause.message)) {
        window.location.replace('/conta?next=/conta/assinar');
        return;
      }
      error = cause instanceof Error ? cause.message : 'Não foi possível carregar o checkout.';
    } finally { loading = false; }
  }

  async function resumeEduzzCheckout() {
    if (!attemptId || busy) return;
    busy = true;
    error = '';
    try {
      const response = await fetch(`/api/v1/account/subscription/eduzz-checkout/${encodeURIComponent(attemptId)}/continue`, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: '{}'
      });
      const result = await responseJson(response);
      window.location.assign(result.checkout_url);
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Não foi possível retomar o checkout Eduzz.';
    } finally { busy = false; }
  }

  async function startEduzzCheckout(event: SubmitEvent) {
    event.preventDefault();
    error = '';
    message = '';
    if (busy || hasPendingAttempt) return;
    busy = true;
    checkoutRequestId ||= crypto.randomUUID();
    try {
      const response = await fetch('/api/v1/account/subscription/eduzz-checkout', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ idempotency_key: checkoutRequestId })
      });
      const result = await responseJson(response);
      attemptId = result.attempt_id;
      rememberAttempt(result.attempt_id);
      checkoutRequestId = '';
      status = result.status;
      message = 'Checkout Eduzz preparado. Você será redirecionado; a conta só será ativada após a confirmação do pagamento pela integração.';
      window.location.assign(result.checkout_url);
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Não foi possível abrir o checkout Eduzz.';
    } finally { busy = false; }
  }

  function reasonText(reason: string | null | undefined) {
    const messages: Record<string, string> = {
      checkout_not_configured: 'O checkout Eduzz ainda não foi configurado.',
      receiver_not_configured: 'A equipe ainda precisa configurar o recebimento seguro dos eventos da Eduzz.',
      eduzz_offer_homologation_required: 'A equipe ainda precisa homologar a oferta e confirmar o preço e a recorrência antes de liberar a contratação.',
      commercial_policy_missing: 'A política comercial ainda não foi configurada.',
      professional_profile_required: 'Prepare seu perfil profissional antes de contratar.',
      student_benefit_active: 'Seu benefício Vivaion cobre o período atual; não é necessário iniciar uma cobrança.',
      subscription_already_exists: 'Esta conta já possui uma assinatura ativa.',
      eduzz_api_read_not_configured: 'A equipe ainda precisa configurar a leitura da assinatura na Eduzz.'
    };
    return reason ? (messages[reason] ?? 'A contratação ainda não está disponível.') : 'A contratação ainda não está disponível.';
  }

  onMount(loadConfig);
</script>

<svelte:head>
  <title>Assinatura — Vivaion Conecta</title>
  <meta name="description" content="Ative sua assinatura profissional do Vivaion Conecta." />
  <meta name="robots" content="noindex, nofollow" />
</svelte:head>

<div class="top-line"></div>
<header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a><nav><a href={appPath('/conta')}>Minha conta</a><a href={appPath('/profissional/rascunho')}>Meu perfil</a></nav></header>
<main>
  <section class="panel">
    <p class="eyebrow">CONTA CONECTA · ASSINATURA PROFISSIONAL</p>
    <h1>Ative sua divulgação.</h1>
    <p class="intro">A assinatura mensal libera a condição comercial do perfil. A publicação ainda depende da aprovação profissional da equipe Vivaion.</p>
    {#if loading}<p class="notice" role="status">Preparando checkout seguro…</p>
    {:else if !config?.enabled}<div class="notice" role="status"><strong>Assinatura indisponível.</strong><br />{reasonText(config?.reason)}{#if config?.reason === 'professional_profile_required'} <a href={appPath('/profissional/rascunho')}>Preparar perfil →</a>{/if}</div>
    {:else if config.provider === 'eduzz'}
      <div class="price"><span>Mensalidade profissional</span><strong>R$ {((config.price_cents ?? 0) / 100).toLocaleString('pt-BR', { minimumFractionDigits: 2 })}</strong><small>recorrência mensal · pagamento processado pela Eduzz</small></div>
      {#if status !== 'payment_pending'}
        <form class="buyer-form" onsubmit={startEduzzCheckout}>
          <button disabled={busy || hasPendingAttempt}>{hasPendingAttempt ? 'Checkout já iniciado' : busy ? 'Abrindo Eduzz…' : 'Continuar para pagamento seguro →'}</button>
        </form>
      {/if}
      <p class="notice">A Eduzz processa o pagamento em seu próprio checkout. O Conecta só ativa a condição comercial após confirmar a assinatura e o pagamento pelos canais de integração.</p>
      {#if status === 'payment_pending' && legacyAttempt}<p class="notice" role="status">Existe uma tentativa antiga de pagamento em análise. Ela não pode ser retomada por este checkout; confira a situação antes de iniciar uma nova compra.</p>
      {:else if status === 'payment_pending'}<p class="notice" role="status">Sua tentativa ainda aguarda pagamento. Se você saiu do checkout, retome por este botão; não será criada uma segunda tentativa.</p><button class="secondary" type="button" onclick={resumeEduzzCheckout} disabled={busy}>{busy ? 'Abrindo…' : 'Retomar checkout Eduzz →'}</button>{/if}
      {#if status === 'processing' || status === 'review'}<p class="notice" role="status">Estamos aguardando a conciliação da Eduzz. Não faça uma segunda compra enquanto o pedido estiver em análise.</p>{/if}
    {:else}<p class="notice" role="status">O checkout está indisponível. Fale com a equipe Vivaion.</p>{/if}
    {#if hasPendingAttempt}<button class="secondary" type="button" onclick={refreshAttempt} disabled={busy}>{busy ? 'Consultando…' : 'Atualizar situação do pedido'}</button><p class="privacy">Esta consulta apenas atualiza o estado do pedido e não envia uma nova cobrança.</p>{/if}
    {#if status === 'active'}<p><a href={appPath('/conta/painel')}>Acompanhar minha conta →</a></p>{/if}
    {#if error}<p class="alert" role="alert">{error}</p>{/if}
    {#if message}<p class="success" role="status">{message}</p>{/if}
  </section>
</main>
<footer>VIVAION <strong>conecta.</strong></footer>

<style>
  .top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px;display:flex;align-items:center;justify-content:space-between}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}nav{display:flex;gap:22px}nav a{color:#31556d;text-decoration:none;font-size:14px;font-weight:650}main{min-height:calc(100vh - 150px);padding:36px 20px 80px;display:grid;place-items:start center}.panel{width:min(100%,680px);background:white;border:1px solid #e8e5dc;border-radius:16px;padding:clamp(25px,6vw,48px);box-shadow:0 12px 40px #193b5010}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(32px,7vw,47px);letter-spacing:-.055em;line-height:1.02;color:var(--color-vivaion-navy);margin:15px 0}.intro{color:#536671;line-height:1.6;margin-bottom:28px}.notice{padding:14px;background:#fff4e5;border:1px solid #f1ddc1;border-radius:8px;color:#69451f;font-size:13px;line-height:1.5}.price{display:grid;gap:4px;padding:18px;background:#f5f8f8;border-radius:9px;color:#536671}.price strong{font-size:32px;color:var(--color-vivaion-navy)}.price small{font-size:12px}.buyer-form{display:grid;gap:16px;margin-top:22px}.buyer-form button,.secondary{min-height:48px;border:0;border-radius:7px;background:var(--color-vivaion-navy);color:white;font-weight:750;cursor:pointer}.buyer-form button:disabled,.secondary:disabled{opacity:.6;cursor:wait}.secondary{margin-top:16px;padding:0 18px;background:#597b8e}.privacy{border-top:1px solid #edf0ed;margin-top:22px;padding-top:16px;color:#72808a;font-size:12px;line-height:1.55}.alert,.success{padding:13px;border-radius:8px;line-height:1.5;font-size:13px}.alert{background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}@media(max-width:560px){header{padding:18px}}
</style>
