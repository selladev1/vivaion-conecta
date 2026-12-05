<script lang="ts">
  import { appPath } from '../lib/app-path.js';
  import { onMount, onDestroy } from 'svelte';

  type Catalog = {
    professions: Record<string, string>;
    audiences: Record<string, string>;
    cities: string[];
    has_public_professionals: boolean;
  };
  type Profile = {
    id: string;
    name: string;
    profession: string;
    headline: string;
    city: string;
    state: string;
    modes: string[];
    audiences: string[];
    topics: string[];
    badges: string[];
    badges_details?: { title: string; description: string; category: string; icon: string; kind: string }[];
    gamification_points: number;
    is_vivaion_student: boolean;
  };
  type SearchResult = { items: Profile[]; total: number; interpretation: { message?: string } };
  const badgeCategoryLabels: Record<string, string> = {
    vivaion_course_access: 'Acesso ou matrícula Vivaion',
    vivaion_course_completion: 'Conclusão ou certificação Vivaion',
    referrals: 'Indicações', reviews: 'Avaliações', contribution: 'Participação', custom: 'Conquista',
  };
  const badgeKindLabels: Record<string, string> = {
    course_access: 'Acesso ativo', course_completion: 'Curso concluído',
  };
  const badgeIconFallback: Record<string, string> = {
    award: '🏅', star: '⭐', graduation: '🎓', heart: '💚', handshake: '🤝', sparkles: '✨',
  };

  let catalog: Catalog | null = $state(null);
  let items: Profile[] = $state([]);
  let query = $state('');
  let profession = $state('');
  let city = $state('');
  let loading = $state(false);
  let error = $state('');
  let total = $state(0);
  let currentPage = $state(1);
  const pageSize = 12;
  let appliedFilters = $state({ query: '', profession: '', city: '' });
  let catalogError = $state('');
  let interpretation = $state('');
  const totalPages = $derived(Math.max(1, Math.ceil(total / pageSize)));
  let activeRequest: AbortController | undefined;
  let requestNumber = 0;

  async function loadCatalog() {
    catalogError = '';
    try {
      const response = await fetch('/api/v1/public/catalog');
      if (!response.ok) throw new Error();
      catalog = await response.json();
    } catch {
      catalogError = 'Não foi possível carregar os filtros. Você ainda pode buscar por texto ou tentar novamente.';
    }
  }

  async function search(event?: SubmitEvent) {
    event?.preventDefault();
    await loadPage(1, { query, profession, city });
  }

  async function loadPage(targetPage: number, filters = appliedFilters) {
    const requestId = ++requestNumber;
    activeRequest?.abort();
    const controller = new AbortController();
    activeRequest = controller;
    loading = true;
    error = '';
    try {
      const response = await fetch('/api/v1/public/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product' },
        body: JSON.stringify({ ...filters, page: targetPage, page_size: pageSize }),
        signal: controller.signal
      });
      if (!response.ok) throw new Error();
      const result: SearchResult = await response.json();
      if (controller.signal.aborted || requestId !== requestNumber) return;
      items = result.items;
      total = result.total;
      currentPage = targetPage;
      appliedFilters = { ...filters };
      interpretation = result.interpretation?.message ?? '';
    } catch {
      if (!controller.signal.aborted && requestId === requestNumber) {
        error = 'Não foi possível fazer a busca agora. Tente novamente.';
      }
    } finally {
      if (requestId === requestNumber && !controller.signal.aborted) loading = false;
    }
  }

  onMount(() => { void loadCatalog(); void search(); });
  onDestroy(() => { activeRequest?.abort(); });
</script>

<svelte:head>
  <title>Vivaion Conecta | Encontre profissionais</title>
  <meta name="description" content="Encontre profissionais qualificados no Vivaion Conecta." />
  <meta name="robots" content="noindex, nofollow" />
</svelte:head>

<div class="top-line"></div>
<header class="site-header">
  <a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início">
    <img src={appPath('/vivaion-mark.svg')} width="42" height="42" alt="" />
    <span class="brand-copy"><span class="brand-name">VIVAION</span><span class="brand-product">conecta<span class="brand-dot">.</span></span></span>
  </a>
  <nav aria-label="Navegação principal">
    <a href="#busca">Encontrar profissionais</a>
    <a href={appPath('/conta')}>Entrar</a><a class="nav-cta" href={appPath('/conta?mode=register')}>Cadastro profissional <span aria-hidden="true">↗</span></a>
  </nav>
</header>

<main>
  <section class="hero" id="sobre">
    <p class="eyebrow"><span></span> CONEXÕES QUE FAZEM BEM</p>
    <h1>Encontre cuidado<br />com <em>confiança.</em></h1>
    <p class="hero-copy">Um espaço para aproximar pessoas e profissionais qualificados.</p>
    </section>

  <section class="directory" id="busca" aria-labelledby="directory-title">
    <div class="section-heading">
      <div><p class="eyebrow">BUSCA</p><h2 id="directory-title">Como podemos ajudar?</h2></div>
      <span class="result-count" role="status">{loading ? 'Buscando…' : `${total} profissionais`}</span>
    </div>
    <form class="search-panel" onsubmit={search}>
      <label class="query-field"><span>O que você procura?</span><input bind:value={query} maxlength="600" placeholder="Ex.: meu filho fala poucas palavras" autocomplete="off" /></label>
      <label><span>Profissão</span><select bind:value={profession}><option value="">Todas</option>{#if catalog}{#each Object.entries(catalog.professions) as [code, label]}<option value={code}>{label}</option>{/each}{/if}</select></label>
      <label><span>Cidade</span><select bind:value={city}><option value="">Todas</option>{#if catalog}{#each catalog.cities as place}<option value={place}>{place}</option>{/each}{/if}</select></label>
      <button class="search-button" type="submit" disabled={loading}>{loading ? 'Buscando…' : 'Buscar'} <span aria-hidden="true">→</span></button>
    </form>

    {#if catalogError}<p class="notice" role="alert">{catalogError} <button class="retry" type="button" onclick={loadCatalog}>Recarregar filtros</button></p>{/if}
    {#if error}<p class="notice" role="alert">{error}{#if items.length} Os resultados abaixo são da última busca concluída.{/if}</p>{/if}
    {#if interpretation && !loading && !error}<p class="interpretation">{interpretation}</p>{/if}
    {#if items.length}
      <div class="cards">
        {#each items as profile (profile.id)}
          <article class="profile-card">
            <div class="card-top"><span class="avatar" aria-hidden="true">{profile.name.split(' ').slice(0, 2).map((name) => name[0]).join('')}</span>{#if profile.is_vivaion_student}<span class="student-badge">ALUNO VIVAION</span>{:else}<span class="verified-badge">VERIFICADO</span>{/if}</div>
            <h3>{profile.name}</h3>
            <p class="profession">{catalog?.professions[profile.profession] ?? profile.profession}</p>
            <p class="headline">{profile.headline}</p>
            <p class="meta">{profile.city} / {profile.state}</p>
            <div class="tags">{#each profile.audiences.slice(0, 2) as audience}<span>{catalog?.audiences[audience] ?? audience}</span>{/each}</div>
            {#if profile.badges_details?.length}
              <div class="professional-badges" aria-label="Selos do profissional">
                {#each profile.badges_details.slice(0, 3) as badge}
                  <span class="professional-badge" title={badge.description || badgeCategoryLabels[badge.category] || 'Conquista verificada'}>
                    <span aria-hidden="true">{badgeIconFallback[badge.icon] ?? '🏅'}</span>
                    <strong>{badge.title}</strong>
                    <small>{badgeKindLabels[badge.kind] ?? badgeCategoryLabels[badge.category] ?? 'Conquista verificada'}</small>
                  </span>
                {/each}
              </div>
            {:else if profile.badges?.length}
              <div class="professional-badges" aria-label="Selos do profissional">{#each profile.badges.slice(0, 3) as badge}<span class="professional-badge"><span aria-hidden="true">🏅</span><strong>{badge}</strong><small>Conquista verificada</small></span>{/each}</div>
            {/if}
            {#if profile.gamification_points > 0}<p class="points-score">{profile.gamification_points} pontos Vivaion Conecta</p>{/if}
            <a class="profile-link" href={appPath(`/profissional/${encodeURIComponent(profile.id)}`)}>Ver perfil e contato <span aria-hidden="true">→</span></a>
          </article>
        {/each}
      </div>
    {:else if !loading && !error}
      {#if catalog && !catalog.has_public_professionals}
        <div class="empty empty-state" aria-live="polite">
          <strong>Ainda não há profissionais com perfil liberado para exibição.</strong>
          <p>Cada perfil passa por avaliação profissional e precisa estar com a conta regular antes de aparecer na busca.</p>
          <a class="empty-link" href={appPath('/conta?mode=register')}>É profissional? Crie sua conta para começar.</a>
        </div>
      {:else}
        <p class="empty" aria-live="polite">Nenhum profissional aprovado e disponível corresponde a essa busca. Tente mudar o tema, a profissão ou a cidade.</p>
      {/if}
    {/if}
    {#if items.length && totalPages > 1}
      <nav class="pagination" aria-label="Páginas de profissionais">
        <button type="button" disabled={loading || currentPage <= 1} onclick={() => loadPage(currentPage - 1)}>← Anterior</button>
        <span role="status">Página {currentPage} de {totalPages}</span>
        <button type="button" disabled={loading || currentPage >= totalPages} onclick={() => loadPage(currentPage + 1)}>Próxima →</button>
      </nav>
    {/if}
  </section>
</main>

<footer><span>VIVAION <strong>conecta.</strong></span><span>Profissionais com perfil aprovado e situação comercial ativa</span></footer>

<style>
  .top-line { height: 18px; background: var(--color-vivaion-navy); }
  .site-header { max-width: 1240px; margin: auto; padding: 25px 28px; display:flex; justify-content:space-between; align-items:center; }
  .brand { text-decoration:none; display:flex; align-items:center; gap:9px; color:var(--color-vivaion-navy); }
  .brand img { width:40px; height:40px; object-fit:contain; }
  .brand-copy { display:grid; gap:1px; }
  .brand-name { font-size:10px; font-weight:800; letter-spacing:.24em; }
  .brand-product { font-size:24px; font-weight:800; letter-spacing:-.06em; line-height:1; }
  .brand-dot { color:var(--color-vivaion-orange); }
  nav { display:flex; align-items:center; gap:32px; font-size:14px; font-weight:600; }
  nav a { color:var(--color-vivaion-navy); text-decoration:none; }
  .nav-cta { border:1px solid #cbd2d6; border-radius:999px; padding:12px 17px; }
  .hero { max-width:1184px; margin:50px auto 90px; padding:0 28px; }
  .eyebrow { color:#174f82; font-weight:800; letter-spacing:.16em; font-size:11px; display:flex; align-items:center; gap:12px; }
  .eyebrow span { width:19px; height:1px; background:var(--color-vivaion-orange); }
  h1 { color:var(--color-vivaion-navy); font-size:clamp(48px, 7vw, 86px); letter-spacing:-.065em; line-height:.99; margin:22px 0; font-weight:650; }
  h1 em { color:#3e7593; font-style:normal; }
  .hero-copy { color:#455967; font-size:18px; max-width:500px; line-height:1.6; }
  .directory { background:white; padding:70px max(28px, calc((100vw - 1184px)/2)); }
  .section-heading { display:flex; justify-content:space-between; align-items:end; gap:18px; margin-bottom:24px; }
  h2 { color:var(--color-vivaion-navy); font-size:36px; letter-spacing:-.04em; margin:7px 0 0; }
  .result-count { color:#667680; font-size:13px; padding-bottom:8px; }
  .search-panel { padding:18px; background:var(--color-vivaion-cream); border:1px solid #e8e5dc; border-radius:14px; display:grid; grid-template-columns:2fr 1fr 1fr auto; gap:12px; align-items:end; }
  .search-panel label { display:grid; gap:8px; font-size:12px; font-weight:700; color:#425766; }
  input, select { width:100%; height:46px; border:1px solid #cbd2d6; background:white; color:#172b3d; border-radius:7px; padding:0 12px; }
  .search-button { height:46px; padding:0 20px; border:0; border-radius:7px; background:var(--color-vivaion-navy); color:white; font-weight:700; cursor:pointer; }
  .search-button:disabled { opacity:.65; cursor:wait; }
  .pagination { display:flex; justify-content:center; flex-wrap:wrap; gap:16px; margin-top:28px; }
  .pagination button,.retry { border:1px solid #cbd2d6; border-radius:7px; padding:10px 14px; background:white; color:#174f82; cursor:pointer; font-weight:700; }
  .pagination button:disabled { opacity:.5; cursor:default; }
  .interpretation { color:#536671; font-size:14px; }
  .cards { display:grid; grid-template-columns:repeat(3,1fr); gap:18px; margin-top:28px; }
  .profile-card { border:1px solid #e5e7e5; border-radius:12px; padding:21px; background:white; }
  .profile-link { display:inline-flex; align-items:center; gap:8px; margin-top:16px; padding:10px 14px; border-radius:8px; background:#163b58; color:#fff; text-decoration:none; font-weight:700; }
  .profile-link:focus-visible { outline:3px solid #d36a2c; outline-offset:3px; }
  .card-top { display:flex; justify-content:space-between; align-items:center; }
  .avatar { width:44px; height:44px; display:grid; place-items:center; border-radius:50%; background:#edf4f6; color:#174f82; font-weight:800; }
  .student-badge { font-size:9px; letter-spacing:.1em; font-weight:800; color:#103254; background:#e8f2f5; border:1px solid #b7d2db; padding:7px 9px; border-radius:99px; }
  .verified-badge { font-size:9px; letter-spacing:.1em; font-weight:800; color:#315844; background:#edf5ee; border:1px solid #c7ddcc; padding:7px 9px; border-radius:99px; }
  h3 { color:var(--color-vivaion-navy); font-size:20px; margin:18px 0 4px; }
  .profession { color:#39728c; font-size:13px; font-weight:700; margin:0; }
  .headline { min-height:45px; line-height:1.5; color:#455967; }
  .meta { color:#596c78; font-size:13px; }
  .tags { display:flex; gap:7px; flex-wrap:wrap; }
  .tags span { background:#f2f4f1; color:#425766; border-radius:99px; padding:6px 9px; font-size:11px; }
  .professional-badges { display:grid; gap:8px; margin-top:14px; }
  .professional-badge { display:grid; grid-template-columns:20px 1fr; gap:3px 8px; align-items:center; background:#fff8ed; border:1px solid #f0ddc1; border-radius:9px; padding:9px 11px; color:#334e5e; }
  .professional-badge>span { grid-row:1/3; font-size:15px; }
  .professional-badge strong { font-size:12px; }
  .professional-badge small { color:#687985; font-size:10px; }
  .notice, .empty { margin-top:24px; padding:16px; border-radius:9px; background:#fff2df; color:#754d26; }
  .empty-state strong { color:var(--color-vivaion-navy); }
  .empty-state p { margin:8px 0 12px; line-height:1.55; }
  .empty-link { color:#174f82; font-weight:700; }
  footer { max-width:1240px; margin:auto; padding:25px 28px; display:flex; justify-content:space-between; color:#61717b; font-size:12px; }
  footer strong { color:var(--color-vivaion-navy); }
  @media(max-width:850px) { .search-panel { grid-template-columns:1fr 1fr; } .query-field { grid-column:1/-1; } .cards { grid-template-columns:repeat(2,1fr); } }
  @media(max-width:560px) { .site-header { padding:21px; } nav { gap:12px; font-size:12px; } nav>a:first-child { display:none; } .nav-cta { padding:10px 12px; } .hero { margin:36px auto 55px; } .directory { padding:45px 21px; } .section-heading { display:block; } .result-count { display:block; margin-top:14px; } .search-panel, .cards { grid-template-columns:1fr; } .query-field { grid-column:auto; } h2 { font-size:30px; } footer { display:grid; gap:8px; padding:20px; } }
</style>
