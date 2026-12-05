<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { onMount } from 'svelte';

  type Review = {
    professional_id: string;
    version_id: string;
    version_number: number;
    profession_code: string;
    submitted_at: string | null;
    public_profile: {
      display_name?: string; headline?: string; city?: string; state?: string; about?: string;
      education?: string; experience?: string; modes?: string[]; audiences?: string[]; topics?: string[];
      accepting?: boolean; public_contact_whatsapp?: string; public_contact_consent?: boolean;
      public_photo_consent?: boolean; registry_name?: string; registry_number?: string; registry_state?: string;
      specialty_registration?: string;
    };
    documents: { count: number; scan_statuses: string[]; items: { document_id: string; scan_status: string; document_type?: string }[] };
  };
  let reviews = $state<Review[]>([]);
  let reasons = $state<Record<string, string>>({});
  let busy = $state('');
  let loading = $state(true);
  let error = $state('');
  let notice = $state('');
  let currentPage = $state(1);
  let totalPages = $state(1);
  let fieldLabels = $state<Record<string, string>>({ online: 'Online', presencial: 'Presencial', hibrido: 'Híbrido' });
  const documentLabels: Record<string, string> = { professional_registration: 'Registro profissional', diploma: 'Diploma ou formação', specialty_certificate: 'Título ou habilitação', profile_photo: 'Foto profissional', other: 'Outro documento' };

  function labels(values?: string[]) { return values?.map(value => fieldLabels[value] ?? value).join(', ') || 'Não informado'; }

  async function changePage(targetPage: number) {
    if (loading || busy) return;
    loading = true;
    try { await loadQueue(targetPage); }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Não foi possível atualizar a fila.'; }
    finally { loading = false; }
  }

  function csrfToken() {
    const token = document.cookie.split('; ').find((part) => part.startsWith('conecta_csrf='))?.split('=').slice(1).join('=');
    return token ? decodeURIComponent(token) : '';
  }

  async function loadQueue(targetPage = currentPage) {
    error = '';
    const response = await fetch(`/api/v1/admin/reviews?page=${targetPage}`, { credentials: 'same-origin', cache: 'no-store' });
    if (response.status === 401) { window.location.replace('/conta?next=/admin/avaliacoes'); return; }
    if (response.status === 403) { error = 'Sua conta não tem permissão de avaliador.'; return; }
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível carregar a fila.'));
    totalPages = Math.max(1, result.pages ?? 1);
    if (targetPage > totalPages) { await loadQueue(totalPages); return; }
    currentPage = targetPage;
    reviews = result.items ?? [];
  }

  onMount(async () => {
    try {
      const catalog = await fetch('/api/v1/public/catalog').then(response => response.ok ? response.json() : null).catch(() => null);
      if (catalog) fieldLabels = { ...fieldLabels, ...catalog.audiences, ...catalog.topics };
      await loadQueue();
    }
    catch (cause) { error = cause instanceof Error ? cause.message : 'Serviço indisponível.'; }
    finally { loading = false; }
  });

  async function decide(item: Review, decision: 'approved' | 'rejected' | 'changes_requested') {
    if (busy) return;
    const reason = (reasons[item.version_id] ?? '').trim();
    if (reason.length < 5) { error = 'Escreva uma justificativa com pelo menos cinco caracteres.'; return; }
    busy = item.version_id; error = ''; notice = '';
    try {
      const response = await fetch('/api/v1/admin/reviews/decision', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({
          professional_id: item.professional_id, version_id: item.version_id,
          decision, reason
        })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível registrar a decisão.'));
      notice = decision === 'approved' ? 'Perfil aprovado. A publicação ainda depende da situação comercial.' :
        decision === 'rejected' ? 'Perfil reprovado e decisão registrada.' : 'Alterações solicitadas e decisão registrada.';
      await loadQueue();
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível.';
    } finally { busy = ''; }
  }
</script>

<svelte:head><title>Avaliações — Vivaion Conecta</title><meta name="robots" content="noindex, nofollow, noarchive" /></svelte:head>
<div class="top-line"></div>
<header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a><nav><a href={appPath('/profissional/rascunho')}>Meu perfil</a><a href={appPath('/')}>Busca</a></nav></header>
<main>
  <p class="eyebrow">ACESSO RESTRITO · EQUIPE VIVAION</p>
  <h1>Avaliações profissionais</h1>
  <p class="intro">Confira cada versão e os documentos verificados. A decisão fica registrada com a justificativa da pessoa avaliadora.</p>
  {#if error}<p class="alert" role="alert">{error}</p>{/if}
  {#if notice}<p class="success" role="status">{notice}</p>{/if}
  {#if loading}<p class="state">Carregando a fila…</p>
  {:else if reviews.length === 0 && !error}<p class="state">Não há perfis aguardando avaliação.</p>
  {:else}
    <section class="queue" aria-label="Perfis aguardando avaliação">
      {#each reviews as item}
        <article>
          <div class="card-head"><div><p class="eyebrow">{item.profession_code} · VERSÃO {item.version_number}</p><h2>{item.public_profile.display_name ?? 'Perfil profissional'}</h2></div><span class="pending">Em análise</span></div>
          <p class="headline">{item.public_profile.headline}</p>
          <p>{item.public_profile.city}, {item.public_profile.state}</p>
          <p class="about">{item.public_profile.about}</p>
          <dl class="profile-details">
            <div><dt>Formação acadêmica</dt><dd>{item.public_profile.education || 'Não informada'}</dd></div>
            <div><dt>Experiência profissional</dt><dd>{item.public_profile.experience || 'Não informada'}</dd></div>
            <div><dt>Modalidades</dt><dd>{labels(item.public_profile.modes)}</dd></div>
            <div><dt>Públicos atendidos</dt><dd>{labels(item.public_profile.audiences)}</dd></div>
            <div><dt>Temas de atuação</dt><dd>{labels(item.public_profile.topics)}</dd></div>
            <div><dt>Recebendo solicitações</dt><dd>{item.public_profile.accepting ? 'Sim' : 'Não'}</dd></div>
            <div><dt>Registro informado para conferência</dt><dd>{[item.public_profile.registry_name, item.public_profile.registry_number, item.public_profile.registry_state].filter(Boolean).join(' · ') || 'Não informado'}</dd></div>
            {#if item.public_profile.specialty_registration}<div><dt>Qualificação ou título adicional</dt><dd>{item.public_profile.specialty_registration}</dd></div>{/if}
            <div><dt>WhatsApp público</dt><dd>{item.public_profile.public_contact_consent ? item.public_profile.public_contact_whatsapp || 'Não informado' : 'Publicação não autorizada'}</dd></div>
            <div><dt>Foto pública</dt><dd>{item.public_profile.public_photo_consent ? 'Publicação autorizada após aprovação e verificação' : 'Publicação não autorizada'}</dd></div>
          </dl>
          <div class="docs">
            <strong>Documentos: {item.documents.count}</strong>
            <span>Verificação: {item.documents.scan_statuses.join(', ') || 'nenhum'}</span>
            {#if item.documents.scan_statuses.length && item.documents.scan_statuses.every((status) => status === 'clean')}
              <ul>{#each item.documents.items as document, index}
                <li><a href={'/api/v1/admin/documents/' + document.document_id} target="_blank" rel="noopener">{documentLabels[document.document_type ?? ''] ?? 'Documento'} {index + 1}</a></li>
              {/each}</ul>
            {/if}
          </div>
          <label>Justificativa<textarea bind:value={reasons[item.version_id]} minlength="5" maxlength="2000" rows="3" placeholder="Registre o motivo da decisão ou as alterações necessárias."></textarea></label>
          <div class="actions">
            <button class="approve" disabled={Boolean(busy) || !item.documents.count || item.documents.scan_statuses.some(status => status !== 'clean')} onclick={() => decide(item, 'approved')}>Aprovar</button>
            <button class="changes" disabled={Boolean(busy)} onclick={() => decide(item, 'changes_requested')}>Solicitar alterações</button>
            <button class="reject" disabled={Boolean(busy)} onclick={() => decide(item, 'rejected')}>Reprovar</button>
          </div>
        </article>
      {/each}
    </section>
    {#if totalPages > 1}<nav class="pagination" aria-label="Páginas de avaliação"><button disabled={Boolean(busy) || currentPage <= 1} onclick={() => changePage(currentPage - 1)}>← Anterior</button><span>Página {currentPage} de {totalPages}</span><button disabled={Boolean(busy) || currentPage >= totalPages} onclick={() => changePage(currentPage + 1)}>Próxima →</button></nav>{/if}
  {/if}
</main>
<footer>VIVAION <strong>conecta.</strong></footer>
<style>
  .profile-details{display:grid;gap:12px;padding:16px;background:#f6f8f8;border-radius:8px}.profile-details div{display:grid;gap:4px}.profile-details dt{font-weight:700;font-size:12px;color:#31556d}.profile-details dd{margin:0;font-size:14px;white-space:pre-line;overflow-wrap:anywhere}.pagination{display:flex;align-items:center;justify-content:center;gap:16px;margin-top:20px}.pagination button{padding:10px 14px;border:1px solid #cbd2d6;border-radius:7px;background:white;color:#174f82}button:disabled{opacity:.6;cursor:default}
  .top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px;display:flex;align-items:center;justify-content:space-between}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}nav{display:flex;gap:20px}nav a{color:#31556d;text-decoration:none;font-size:14px;font-weight:650}main{max-width:900px;margin:42px auto 80px;padding:0 22px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(38px,8vw,58px);letter-spacing:-.06em;line-height:1;color:var(--color-vivaion-navy);margin:14px 0}.intro{color:#536671;line-height:1.6;margin-bottom:28px}.queue{display:grid;gap:18px}article{background:white;border:1px solid #e8e5dc;border-radius:14px;padding:clamp(20px,4vw,32px)}.card-head{display:flex;align-items:center;justify-content:space-between;gap:14px}.card-head .eyebrow{margin:0 0 8px}.card-head h2{margin:0;color:var(--color-vivaion-navy);font-size:24px}.pending{background:#fff2df;color:#77552a;padding:7px 10px;border-radius:20px;font-size:11px;font-weight:750}.headline{font-weight:700;color:#334e5e}.about{line-height:1.6;color:#536671}.docs{display:grid;gap:6px;padding:14px;background:#f5f7f5;border-radius:8px;font-size:12px}.docs ul{margin:4px 0 0;padding-left:18px}.docs a{color:#0b5880}label{display:grid;gap:8px;margin:18px 0;font-size:13px;font-weight:700;color:#334e5e}textarea{width:100%;border:1px solid #cbd2d6;border-radius:7px;padding:12px;font:inherit;line-height:1.5;resize:vertical}.actions{display:flex;flex-wrap:wrap;gap:9px}button{min-height:42px;border:0;border-radius:7px;padding:0 15px;color:white;font-weight:750;cursor:pointer}.approve{background:#276744}.changes{background:#49647a}.reject{background:#8f4029}button:disabled{opacity:.6}.alert,.success,.state{padding:13px;border-radius:8px;font-size:13px;line-height:1.5}.alert{background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}.state{background:white;color:#536671}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}
</style>
