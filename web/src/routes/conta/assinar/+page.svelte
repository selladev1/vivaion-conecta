<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { onMount, tick } from 'svelte';

  type CheckoutConfig = {
    enabled: boolean;
    provider?: 'eduzz' | 'appmax_sandbox';
    external_id?: string | null;
    script_url?: string | null;
    price_cents: number | null;
    billing_interval: string;
    reason: string | null;
  };
  type AppmaxScriptsApi = {
    init(options: {
      externalId: string;
      onIp: (value: { ip: string }) => void;
      onTokenize: (value: { token: string }) => void;
      onError: (error: { code?: string; message?: string; stage?: string }) => void;
    }): void;
  };
  function appmaxScripts() {
    return (window as Window & { AppmaxScripts?: AppmaxScriptsApi }).AppmaxScripts;
  }

  let config = $state<CheckoutConfig | null>(null);
  let cpf = $state('');
  let ip = $state('');
  let attemptId = $state('');
  let status = $state('');
  let loading = $state(true);
  let sdkReady = $state(false);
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

  async function readAttempt(id: string) {
    const response = await fetch(`/api/v1/account/subscription/checkout/${encodeURIComponent(id)}`, {
      credentials: 'same-origin', cache: 'no-store'
    });
    if (response.status === 401) { window.location.replace('/conta?next=/conta/assinar'); return; }
    if (response.status === 404) { rememberAttempt(null); attemptId = ''; status = ''; return; }
    const result = await responseJson(response);
    attemptId = result.attempt_id;
    status = result.status;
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

  async function responseJson(response: Response) {
    const value = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(apiErrorMessage(value, 'Não foi possível concluir esta etapa.'));
    return value;
  }

  async function loadSdk(url: string, externalId: string) {
    if (!appmaxScripts()) {
      await new Promise<void>((resolve, reject) => {
        const script = document.createElement('script');
        script.src = url;
        script.async = true;
        const timeout = window.setTimeout(() => {
          script.remove();
          reject(new Error('O checkout seguro demorou para responder. Recarregue a página e tente novamente.'));
        }, 15000);
        script.onload = () => { window.clearTimeout(timeout); resolve(); };
        script.onerror = () => { window.clearTimeout(timeout); script.remove(); reject(new Error('Não foi possível carregar o checkout seguro da Appmax.')); };
        document.head.appendChild(script);
      });
    }
    if (!appmaxScripts()) throw new Error('Checkout seguro indisponível. Atualize a página e tente novamente.');
    appmaxScripts()!.init({
      externalId,
      onIp: ({ ip: address }) => { ip = address; },
      onTokenize: ({ token }) => { void submitTokenizedPayment(token); },
      onError: () => { busy = false; error = 'A Appmax não conseguiu validar os dados do cartão. Confira os campos ou tente novamente.'; }
    });
    sdkReady = true;
  }

  async function loadConfig() {
    loading = true;
    error = '';
    try {
      const response = await fetch('/api/v1/account/subscription/checkout-config', {
        credentials: 'same-origin', cache: 'no-store'
      });
      if (response.status === 401) { window.location.replace('/conta?next=/conta/assinar'); return; }
      const result = await responseJson(response);
      config = result;
      const saved = savedAttemptId();
      if (saved) await readAttempt(saved);
      loading = false;
      await tick();
      if (config?.enabled && config.provider !== 'eduzz' && result.script_url && result.external_id) {
        await loadSdk(result.script_url, result.external_id);
      }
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

  async function startCheckout(event: SubmitEvent) {
    event.preventDefault();
    error = '';
    message = '';
    if (busy || hasPendingAttempt) return;
    if (!ip) { error = 'A coleta de IP segura ainda está sendo concluída. Aguarde alguns segundos.'; return; }
    busy = true;
    checkoutRequestId ||= crypto.randomUUID();
    try {
      const response = await fetch('/api/v1/account/subscription/checkout', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ idempotency_key: checkoutRequestId, ip, cpf })
      });
      const result = await responseJson(response);
      attemptId = result.attempt_id;
      rememberAttempt(result.attempt_id);
      checkoutRequestId = '';
      status = result.status;
      message = 'Pedido preparado. Agora preencha os dados do cartão para iniciar a cobrança.';
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Não foi possível preparar a cobrança.';
    } finally { busy = false; }
  }

  async function submitTokenizedPayment(token: string) {
    if (!attemptId || busy) return;
    const form = document.querySelector<HTMLFormElement>('[data-appmax-checkout]');
    const holder = form?.elements.namedItem('card-holder-name');
    const holderName = holder instanceof HTMLInputElement ? holder.value : '';
    busy = true;
    error = '';
    message = '';
    try {
      const response = await fetch(`/api/v1/account/subscription/checkout/${encodeURIComponent(attemptId)}/pay`, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ token, cpf, holder_name: holderName })
      });
      const result = await responseJson(response);
      status = result.status;
      message = result.message ?? (result.status === 'active'
        ? 'Assinatura ativa. Seu acesso comercial foi atualizado.'
        : 'Pagamento em análise. O Conecta só ativará o acesso quando a Appmax confirmar.');
      if (result.status === 'active') { rememberAttempt(null); window.location.assign('/conta/painel'); }
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Não foi possível confirmar o pagamento.';
    } finally { busy = false; }
  }

  function preventNativeSubmit(event: SubmitEvent) { event.preventDefault(); }

  async function reconcilePayment() {
    if (!attemptId || busy) return;
    busy = true;
    error = '';
    message = '';
    try {
      const response = await fetch(`/api/v1/account/subscription/checkout/${encodeURIComponent(attemptId)}/pay`, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ cpf })
      });
      const result = await responseJson(response);
      status = result.status;
      message = result.message ?? (status === 'active'
        ? 'Assinatura ativa. Seu acesso comercial foi atualizado.'
        : 'A Appmax ainda está processando o pagamento. Você pode consultar novamente em instantes.');
      if (status === 'active') { rememberAttempt(null); window.location.assign('/conta/painel'); }
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Não foi possível consultar o pagamento.';
    } finally { busy = false; }
  }

  function reasonText(reason: string | null | undefined) {
    const messages: Record<string, string> = {
      checkout_not_configured: config?.provider === 'eduzz' ? 'O checkout Eduzz ainda não foi configurado.' : 'A equipe ainda precisa concluir a configuração da Appmax sandbox.',
      eduzz_api_read_not_configured: 'A equipe ainda precisa configurar o acesso de leitura da Eduzz para conciliar a assinatura.',
      receiver_not_configured: 'A equipe ainda precisa configurar o recebimento seguro dos eventos da Eduzz.',
      eduzz_offer_homologation_required: 'A equipe ainda precisa homologar a oferta e confirmar o preço e a recorrência antes de liberar a contratação.',
      commercial_policy_missing: 'A política de assinatura ainda não foi configurada.',
      billing_identity_required: 'Cadastre seus dados privados de cobrança antes de continuar.',
      professional_profile_required: 'Salve primeiro seu rascunho profissional.',
      student_benefit_active: 'Seu benefício Vivaion está ativo. Nenhuma cobrança é necessária durante esse período.',
      subscription_already_exists: 'Esta conta já possui uma assinatura Conecta.'
    };
    return messages[reason ?? ''] ?? 'O checkout não está disponível para esta conta no momento.';
  }

  onMount(() => { void loadConfig(); });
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
    {:else if !config?.enabled}<div class="notice" role="status"><strong>Assinatura indisponível.</strong><br />{reasonText(config?.reason)}{#if config?.reason === 'billing_identity_required'} <a href={appPath('/conta/cobranca')}>Cadastrar dados privados →</a>{/if}{#if config?.reason === 'professional_profile_required'} <a href={appPath('/profissional/rascunho')}>Preparar perfil →</a>{/if}</div>
    {:else if config.provider === 'eduzz'}
      <div class="price"><span>Mensalidade profissional</span><strong>R$ {((config.price_cents ?? 0) / 100).toLocaleString('pt-BR', { minimumFractionDigits: 2 })}</strong><small>recorrência mensal · pagamento processado pela Eduzz</small></div>
      {#if status !== 'payment_pending'}
        <form class="buyer-form" onsubmit={startEduzzCheckout}>
          <button disabled={busy || hasPendingAttempt}>{hasPendingAttempt ? 'Checkout já iniciado' : busy ? 'Abrindo Eduzz…' : 'Continuar para pagamento seguro →'}</button>
        </form>
      {/if}
      <p class="notice">A Eduzz processa o pagamento em seu próprio checkout. O Conecta só ativa a condição comercial após confirmar a assinatura e o pagamento pelos canais de integração.</p>
      {#if status === 'payment_pending'}<p class="notice" role="status">Sua tentativa ainda aguarda pagamento. Se você saiu do checkout, retome por este botão; não será criada uma segunda tentativa.</p><button class="secondary" type="button" onclick={resumeEduzzCheckout} disabled={busy}>{busy ? 'Abrindo…' : 'Retomar checkout Eduzz →'}</button>{/if}
      {#if status === 'processing' || status === 'review'}<p class="notice" role="status">Estamos aguardando a conciliação da Eduzz. Não faça uma segunda compra enquanto o pedido estiver em análise.</p>{/if}
    {:else}
      <div class="price"><span>Mensalidade</span><strong>R$ {((config.price_cents ?? 0) / 100).toLocaleString('pt-BR', { minimumFractionDigits: 2 })}</strong><small>por mês · cartão de crédito</small></div>
      <form class="buyer-form" onsubmit={startCheckout}>
        <label>CPF do titular (precisa corresponder ao vínculo da conta)<input bind:value={cpf} inputmode="numeric" autocomplete="off" maxlength="20" placeholder="000.000.000-00" required /></label>
        <button disabled={busy || !sdkReady || !ip || hasPendingAttempt}>{hasPendingAttempt ? 'Pedido já preparado' : busy ? 'Preparando…' : !ip ? 'Aguardando validação segura…' : 'Preparar cobrança →'}</button>
      </form>
      <form data-appmax-checkout class:waiting={!attemptId || status !== 'payment_pending'} class:visible={status === 'payment_pending'} class="card-form" onsubmit={preventNativeSubmit} aria-hidden={status !== 'payment_pending'}>
        {#if status === 'payment_pending'}<h2>Pagamento protegido pela Appmax</h2>{/if}
        <label>Número do cartão<input type="text" name="card-number" autocomplete="cc-number" inputmode="numeric" required tabindex={status === 'payment_pending' ? 0 : -1} /></label>
        <label>Nome impresso no cartão<input type="text" name="card-holder-name" autocomplete="cc-name" required tabindex={status === 'payment_pending' ? 0 : -1} /></label>
        <div class="row"><label>Mês de validade<input type="text" name="exp-month" autocomplete="cc-exp-month" inputmode="numeric" placeholder="MM" required tabindex={status === 'payment_pending' ? 0 : -1} /></label><label>Ano de validade<input type="text" name="exp-year" autocomplete="cc-exp-year" inputmode="numeric" placeholder="AAAA" required tabindex={status === 'payment_pending' ? 0 : -1} /></label><label>CVV<input type="text" name="cvv" autocomplete="cc-csc" inputmode="numeric" required tabindex={status === 'payment_pending' ? 0 : -1} /></label></div>
        {#if status === 'payment_pending'}<button disabled={busy || !sdkReady}>{busy ? 'Processando com segurança…' : 'Pagar mensalidade →'}</button>{/if}
      </form>
      {#if status === 'processing' || status === 'review'}<p class="notice" role="status">Este pedido está em conciliação segura. Nenhuma nova cobrança será enviada enquanto a confirmação estiver pendente.</p>{/if}
      {#if status === 'payment_pending'}<p class="notice">Informe novamente o CPF do titular se retomou esta página. O pedido já está preparado; prossiga nos campos do cartão.</p>{/if}
      {#if status === 'failed'}<p class="notice" role="status">A Appmax não aprovou o pagamento. Você pode iniciar uma nova solicitação.</p>{/if}
      {#if status === 'authorized'}<button class="secondary" type="button" onclick={reconcilePayment} disabled={busy}>{busy ? 'Consultando…' : 'Consultar confirmação do pagamento'}</button>{/if}
      <p class="privacy">Os dados do cartão são tokenizados no navegador pela Appmax e não são enviados nem armazenados pelo Vivaion Conecta. O CPF é usado nesta solicitação para conferir a identidade protegida da conta e não é armazenado em texto puro.</p>
    {/if}
    {#if hasPendingAttempt}<button class="secondary" type="button" onclick={refreshAttempt} disabled={busy}>{busy ? 'Consultando…' : 'Atualizar situação do pedido'}</button><p class="privacy">Esta consulta apenas atualiza o estado do pedido e não envia uma nova cobrança.</p>{/if}
    {#if status === 'active'}<p><a href={appPath('/conta/painel')}>Acompanhar minha conta →</a></p>{/if}
    {#if error}<p class="alert" role="alert">{error}</p>{/if}
    {#if message}<p class="success" role="status">{message}</p>{/if}
  </section>
</main>
<footer>VIVAION <strong>conecta.</strong></footer>
<form data-appmax-customer hidden></form>

<style>
  .top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px;display:flex;align-items:center;justify-content:space-between}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}nav{display:flex;gap:22px}nav a{color:#31556d;text-decoration:none;font-size:14px;font-weight:650}main{min-height:calc(100vh - 150px);padding:36px 20px 80px;display:grid;place-items:start center}.panel{width:min(100%,680px);background:white;border:1px solid #e8e5dc;border-radius:16px;padding:clamp(25px,6vw,48px);box-shadow:0 12px 40px #193b5010}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(32px,7vw,47px);letter-spacing:-.055em;line-height:1.02;color:var(--color-vivaion-navy);margin:15px 0}.intro{color:#536671;line-height:1.6;margin-bottom:28px}.notice{padding:14px;background:#fff4e5;border:1px solid #f1ddc1;border-radius:8px;color:#69451f;font-size:13px;line-height:1.5}.price{display:grid;gap:4px;padding:18px;background:#f5f8f8;border-radius:9px;color:#536671}.price strong{font-size:32px;color:var(--color-vivaion-navy)}.price small{font-size:12px}.buyer-form,.card-form{display:grid;gap:16px;margin-top:22px}label{display:grid;gap:8px;font-size:13px;font-weight:700;color:#334e5e}input{height:48px;border:1px solid #cbd2d6;border-radius:7px;padding:0 13px;color:#102530;background:white}.buyer-form button,.card-form button,.secondary{min-height:48px;border:0;border-radius:7px;background:var(--color-vivaion-navy);color:white;font-weight:750;cursor:pointer}.buyer-form button:disabled,.card-form button:disabled,.secondary:disabled{opacity:.6;cursor:wait}.card-form{padding-top:22px;border-top:1px solid #edf0ed}.card-form h2{font-size:20px;color:var(--color-vivaion-navy);margin:0}.card-form.waiting{position:absolute;left:-10000px;top:auto;width:1px;height:1px;overflow:hidden}.row{display:grid;grid-template-columns:1fr 1fr .8fr;gap:12px}.secondary{margin-top:16px;padding:0 18px;background:#597b8e}.privacy{border-top:1px solid #edf0ed;margin-top:22px;padding-top:16px;color:#72808a;font-size:12px;line-height:1.55}.alert,.success{padding:13px;border-radius:8px;line-height:1.5;font-size:13px}.alert{background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}@media(max-width:560px){header{padding:18px}.row{grid-template-columns:1fr 1fr}.row label:last-child{grid-column:1/-1}}
</style>
