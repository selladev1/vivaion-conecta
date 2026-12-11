<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { vivaionLogoutDestination, readVivaionIdentity } from '../../../lib/vivaion-session.js';
  import { onMount } from 'svelte';
  type Overview = {
    account: { email: string; status: string };
    student: { linked: boolean; benefit_status: "scheduled" | "active" | "expired" | "none"; benefit_starts_at: string | null; benefit_days_until_start: number | null; benefit_expires_at: string | null; benefit_days_remaining: number | null };
    gamification: { points_total: number; verified_referrals: number; points_history: { event_key: string; points_delta: number; title: string; created_at: string | null }[]; badges: { key: string; title: string; description: string; category: string; created_at: string | null }[] };
    student_products: { nature: string; released_at: string; benefit_months: number }[];
    paid_balance?: { remaining_seconds: number; protected_until: string | null; state: string }[];
    course_completions: { nature: string; completed_at: string }[];
  };
  let data = $state<Overview | null>(null);
  let referralUrl = $state('');
  let busy = $state(true);
  let error = $state('');
  let message = $state('');
  let loggingOut = $state(false);
  let identityStatus = $state<Awaited<ReturnType<typeof readVivaionIdentity>> | 'loading'>('loading');
  let vivaionConsent = $state(false);
  let linkingVivaion = $state(false);
  let identityError = $state('');
  function csrfToken() { const token = document.cookie.split('; ').find((part) => part.startsWith('conecta_csrf='))?.split('=').slice(1).join('='); return token ? decodeURIComponent(token) : ''; }
  function nature(value: string) { return ({ pos_graduacao: 'Pós-graduação', formacao: 'Formação', curso_livre: 'Curso livre', mentoria: 'Mentoria', evento: 'Evento', imersao: 'Imersão', seminario: 'Seminário', outro: 'Outro produto' } as Record<string, string>)[value] ?? 'Produto Vivaion'; }
  function date(value: string | null) { return value ? new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo' }).format(new Date(value)) : '—'; }
  const loginPath = () => appPath('/conta?next=/conta/painel');
  async function refreshIdentity() {
    identityStatus = 'loading';
    identityStatus = await readVivaionIdentity();
    if (identityStatus === 'signed-out') window.location.replace(loginPath());
  }
  onMount(async () => {
    try {
      const response = await fetch('/api/v1/account/overview', { credentials: 'same-origin' });
      if (response.status === 401) { window.location.replace(loginPath()); return; }
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível carregar sua conta.'));
      data = result;
      await refreshIdentity();
      if (identityStatus === 'signed-out') return;
      const referral = await fetch('/api/v1/referrals/code', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() }, body: JSON.stringify({}) });
      if (referral.ok) referralUrl = (await referral.json()).referral_url ?? '';
    } catch (cause) { error = cause instanceof Error ? cause.message : 'Serviço indisponível.'; }
    finally { busy = false; }
  });
  async function copyReferral() { try { await navigator.clipboard.writeText(referralUrl); message = 'Link de indicação copiado.'; } catch { message = 'Copie o link exibido e compartilhe.'; } }
  async function connectVivaion() {
    if (identityStatus !== 'available' || linkingVivaion || !vivaionConsent) return;
    linkingVivaion = true;
    identityError = '';
    try {
      const response = await fetch('/api/v1/auth/vivaion/link', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ consent: true }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || typeof result.authorization_url !== 'string') throw new Error(apiErrorMessage(result, 'Não foi possível iniciar a conexão Vivaion.'));
      window.location.assign(result.authorization_url);
    } catch (cause) {
      identityError = cause instanceof Error ? cause.message : 'Não foi possível iniciar a conexão Vivaion.';
      linkingVivaion = false;
    }
  }
  async function logout() {
    if (loggingOut) return;
    loggingOut = true;
    error = '';
    try {
      const response = await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() }, body: JSON.stringify({}) });
      if (!response.ok) throw new Error('Não foi possível encerrar a sessão. Tente novamente.');
      window.location.assign(await vivaionLogoutDestination(response, appPath('/')));
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Não foi possível encerrar a sessão. Tente novamente.';
    } finally { loggingOut = false; }
  }

</script>
<svelte:head><title>Minha conta — Vivaion Conecta</title><meta name="description" content="Benefícios Vivaion, selos e pontos da sua conta Conecta." /></svelte:head>
<div class="top-line"></div><header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40"/><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a><nav><a href={appPath('/profissional/rascunho')}>Perfil profissional</a><a href={appPath('/conta/avisos')}>Avisos</a><a href={appPath('/conta/cobranca')}>Cobrança</a><button class="logout" onclick={logout} disabled={loggingOut}>{loggingOut ? 'Saindo…' : 'Sair'}</button></nav></header>
<main><p class="eyebrow">SUA CONTA CONECTA</p><h1>Seu espaço.</h1>{#if busy}<p>Carregando sua conta…</p>{:else if error}<p class="alert" role="alert">{error}</p>{:else if data}
  <p class="lead">{data.account.email}</p>
  <section id="vivaion-identity" class="panel identity-panel">
    <h2>Identidade Vivaion</h2>
    {#if identityStatus === 'disabled'}
      <p class="muted">A conexão com a Identidade Vivaion ainda não está disponível.</p>
    {:else if identityStatus === 'linked'}
      <p class="success" role="status">Sua conta Conecta está conectada à sua identidade Vivaion.</p>
    {:else if identityStatus === 'available'}
      <p class="muted">Conecte sua conta existente usando a identidade Vivaion. O CPF é confirmado pela própria Vivaion; você não precisa digitá-lo novamente. A senha não será compartilhada.</p>
      <label class="identity-consent"><input type="checkbox" bind:checked={vivaionConsent} />Autorizo associar minha identidade Vivaion a esta conta Conecta.</label>
      <button onclick={connectVivaion} disabled={!vivaionConsent || linkingVivaion}>{linkingVivaion ? 'Conectando…' : 'Conectar identidade Vivaion'}</button>
      {#if identityError}<p class="alert" role="alert">{identityError}</p>{/if}
    {:else if identityStatus === 'unavailable'}
      <p class="alert" role="alert">Não foi possível verificar a conexão com a Identidade Vivaion.</p>
      <button onclick={refreshIdentity}>Tentar novamente</button>
    {:else if identityStatus === 'loading'}
      <p class="muted" role="status">Verificando a conexão com a Identidade Vivaion…</p>
    {/if}
  </section>
  <section class="cards"><article class="card feature"><span>BENEFÍCIO VIVAION</span><h2>{data.student.benefit_status === 'scheduled' ? `Começa em ${data.student.benefit_days_until_start} dias` : data.student.benefit_status === 'active' ? `${data.student.benefit_days_remaining ?? 0} dias` : data.student.benefit_status === 'expired' ? 'Período encerrado' : data.student.linked ? 'Sem período ativo' : 'Conta não vinculada'}</h2>{#if data.student.benefit_expires_at}{#if data.student.benefit_status === 'scheduled'}<p>Seu período gratuito começa em <strong>{date(data.student.benefit_starts_at)}</strong> e vai até <strong>{date(data.student.benefit_expires_at)}</strong>. Cursos liberados antes do lançamento começam a contar nessa data.</p>{:else}<p>Seu período gratuito vai até <strong>{date(data.student.benefit_expires_at)}</strong>. Acesso e conclusão acadêmica são exibidos separadamente.</p>{/if}{:else}<p>{data.student.linked ? 'Não há benefício de produto ativo neste momento.' : 'Vincule sua conta Vivaion pelo cadastro profissional para sincronizar produtos e benefícios.'}</p>{/if}<a href={appPath('/profissional/rascunho')}>Ver vínculo Vivaion e perfil</a></article>
  <article class="card score"><span>PONTOS</span><strong>{data.gamification.points_total}</strong><p>{data.gamification.verified_referrals} indicações verificadas</p></article></section>
  {#if data.paid_balance?.length}
    <section class="panel" aria-label="Saldo de mensalidade já paga">
      <h2>Mensalidade já paga: tempo preservado</h2>
      <p class="muted">O saldo abaixo representa somente períodos de pagamento confirmados e registrados pelo Conecta. A próxima cobrança depende de conciliação com o provedor; este quadro não comprova um agendamento da Appmax.</p>
      <ul>
        {#each data.paid_balance as credit}
          <li>
            <strong>{credit.state === 'held' ? 'Saldo guardado' : credit.state === 'consuming' ? 'Saldo em utilização' : credit.state === 'void' ? 'Saldo cancelado por ajuste financeiro' : credit.state === 'review' ? 'Saldo sob análise' : 'Saldo encerrado'}</strong>
            <span>{credit.remaining_seconds > 0 ? `${Math.ceil(credit.remaining_seconds / 86400)} dia(s) de tempo restante` : 'Sem tempo restante'} · {credit.protected_until ? `Proteção local até ${date(credit.protected_until)}` : 'Sem período adicional registrado'}</span>
          </li>
        {/each}
      </ul>
      <a href={appPath('/conta/cobranca')}>Consultar dados privados de cobrança</a>
    </section>
  {/if}
  <section class="panel"><h2>Selos conquistados</h2>{#if data.gamification.badges.length}<ul class="badges">{#each data.gamification.badges as badge}<li><span class="medal">✦</span><div><strong>{badge.title}</strong><small>{badge.description || 'Conquista Vivaion Conecta'} · {badge.category}</small></div></li>{/each}</ul>{:else}<p class="muted">Seus selos aparecerão aqui quando você conquistar um.</p>{/if}</section>
  <section class="panel"><h2>Produtos e formação</h2><p class="muted">Acesso ao produto e conclusão acadêmica são informações diferentes.</p>{#if data.student_products.length}<h3>Acessos liberados</h3><ul>{#each data.student_products as product}<li><strong>{nature(product.nature)}</strong><span>Liberado em {date(product.released_at)} · {product.benefit_months} meses de benefício</span></li>{/each}</ul>{/if}{#if data.course_completions.length}<h3>Conclusões registradas</h3><ul>{#each data.course_completions as completion}<li><strong>{nature(completion.nature)} concluído</strong><span>Concluído em {date(completion.completed_at)}</span></li>{/each}</ul>{/if}{#if !data.student_products.length && !data.course_completions.length}<p class="muted">Nenhum produto ou conclusão Vivaion foi sincronizado com esta conta.</p>{/if}</section>
  <section class="panel"><h2>Convide alguém</h2><p class="muted">A indicação conta depois que a nova pessoa cria a conta e confirma o e-mail.</p>{#if referralUrl}<label>Seu link<input readonly value={referralUrl}/></label><button onclick={copyReferral}>Copiar link</button>{/if}{#if message}<p class="success" role="status">{message}</p>{/if}</section>
  <section class="panel"><h2>Atividade de pontos</h2>{#if data.gamification.points_history.length}<ul>{#each data.gamification.points_history as item}<li><strong>{item.title}</strong><span>{item.points_delta > 0 ? '+' : ''}{item.points_delta} ponto(s) · {date(item.created_at)}</span></li>{/each}</ul>{:else}<p class="muted">Suas indicações e avaliações aprovadas poderão gerar pontos conforme as regras vigentes.</p>{/if}</section>
{/if}</main><footer>VIVAION <strong>conecta.</strong></footer>
<style>
.top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px;display:flex;align-items:center;justify-content:space-between}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}nav{display:flex;align-items:center;gap:20px}nav a,.logout{color:#31556d;text-decoration:none;font-size:13px;font-weight:650}.logout{border:0;background:none;cursor:pointer;font:inherit}main{max-width:850px;margin:44px auto 80px;padding:0 22px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(40px,8vw,64px);letter-spacing:-.06em;line-height:1;color:var(--color-vivaion-navy);margin:12px 0}.lead,.muted{color:#65747c;line-height:1.55}.cards{display:grid;grid-template-columns:2fr 1fr;gap:18px;margin:28px 0}.card,.panel{background:white;border:1px solid #e8e5dc;border-radius:14px;padding:24px;margin:18px 0}.card span{font-size:10px;font-weight:800;letter-spacing:.14em;color:#39728c}.card h2{font-size:32px;margin:12px 0;color:var(--color-vivaion-navy)}.feature{background:#fff9ef}.card p,.panel p{color:#65747c;line-height:1.55;font-size:14px}.card a{color:#0b5880;font-weight:700}.score strong{display:block;font-size:52px;color:var(--color-vivaion-navy);margin-top:16px}.panel h2{color:var(--color-vivaion-navy);margin:0 0 12px}.panel h3{font-size:14px;color:#31556d;margin-top:22px}.panel ul{list-style:none;margin:0;padding:0}.panel li{display:flex;align-items:center;justify-content:space-between;gap:15px;padding:13px 0;border-top:1px solid #edf0ed}.panel li span{font-size:12px;color:#65747c;text-align:right}.badges li{justify-content:flex-start}.badges li div{display:grid;gap:4px}.badges li small{color:#65747c}.medal{background:#fff2df;border-radius:99px;padding:10px;color:#a56c20}.panel label{display:grid;gap:8px;font-weight:700;font-size:13px;color:#334e5e}.panel input{height:46px;border:1px solid #cbd2d6;border-radius:7px;padding:0 12px;width:100%}.panel button{margin-top:12px;background:var(--color-vivaion-navy);border:0;border-radius:7px;color:white;font-weight:700;padding:12px 18px}.alert,.success{padding:12px;border-radius:8px;background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}.identity-panel .identity-consent{display:flex;align-items:flex-start;gap:10px;font-weight:500;line-height:1.5}.identity-panel .identity-consent input{flex:0 0 auto;width:18px;height:18px;margin:1px 0 0;padding:0;accent-color:var(--color-vivaion-navy)}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}@media(max-width:600px){header{padding:18px 20px;align-items:flex-start}nav{gap:10px;flex-wrap:wrap;justify-content:flex-end}nav a{font-size:11px}.cards{grid-template-columns:1fr}.panel li{align-items:flex-start;flex-direction:column}.panel li span{text-align:left}}
</style>
