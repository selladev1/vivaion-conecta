<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { page } from '$app/state';

  type Badge = { title: string; description: string; category: string; icon: string; kind: string };
  type Profile = {
    id: string;
    name: string;
    photo_url: string | null;
    profession_label: string;
    headline: string;
    about: string;
    education: string;
    experience: string;
    city: string;
    state: string;
    topics: string[];
    audiences: string[];
    modes: string[];
    accepting: boolean;
    registration_verified: boolean;
    is_vivaion_student: boolean;
    badges: Badge[];
    gamification_points: number;
    public_contact_whatsapp: string | null;
  };

  let profile = $state<Profile | null>(null);
  let loading = $state(true);
  let error = $state('');
  const initials = $derived(profile?.name.split(' ').slice(0, 2).map((part) => part[0]).join('').toUpperCase() ?? '');
  const whatsappUrl = $derived(profile?.public_contact_whatsapp ? `https://wa.me/${profile.public_contact_whatsapp.replace(/\D/g, '')}` : '');

  $effect(() => {
    const professionalId = page.params.id ?? '';
    const controller = new AbortController();
    void loadProfile(professionalId, controller.signal);
    return () => controller.abort();
  });

  async function loadProfile(professionalId: string, signal: AbortSignal) {
    profile = null;
    error = '';
    loading = true;
    try {
      const response = await fetch(`/api/v1/public/professionals/${encodeURIComponent(professionalId)}`, { cache: 'no-store', signal });
      if (response.status === 404) throw new Error('Este perfil não está disponível para exibição.');
      if (!response.ok) throw new Error('Não foi possível carregar o perfil agora. Tente novamente em instantes.');
      const result: Profile = await response.json();
      if (!signal.aborted) profile = result;
    } catch (cause) {
      if (!signal.aborted) error = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.';
    } finally {
      if (!signal.aborted) loading = false;
    }
  }
</script>

<svelte:head>
  <title>{profile ? `${profile.name} | Vivaion Conecta` : 'Perfil profissional | Vivaion Conecta'}</title>
  <meta name="description" content={profile ? `${profile.profession_label} em ${profile.city}, ${profile.state}. Consulte o perfil profissional no Vivaion Conecta.` : 'Perfil profissional no Vivaion Conecta.'} />
  <meta name="robots" content="noindex, nofollow" />
</svelte:head>

<div class="top-line"></div>
<header>
  <a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a>
  <nav aria-label="Navegação principal"><a href={appPath('/#busca')}>Encontrar profissionais</a><a href={appPath('/conta')}>Entrar</a></nav>
</header>
<main>
  <a class="back" href={appPath('/#busca')}>← Voltar à busca</a>
  {#if loading}
    <p class="state" role="status">Carregando perfil…</p>
  {:else if error}
    <section class="state error" role="alert"><h1>Perfil indisponível</h1><p>{error}</p><a href={appPath('/#busca')}>Voltar para a busca</a></section>
  {:else if profile}
    <article class="profile">
      <section class="intro">
        {#if profile.photo_url}<img class="avatar photo" src={profile.photo_url} alt={`Foto profissional de ${profile.name}`} />{:else}<div class="avatar" aria-hidden="true">{initials}</div>{/if}
        <div class="identity">
          <p class="eyebrow">VIVAION CONECTA · PERFIL PROFISSIONAL</p>
          <h1>{profile.name}</h1>
          <p class="profession">{profile.profession_label}</p>
          {#if profile.registration_verified}<span class="verified">Registro profissional conferido</span>{/if}
          {#if profile.is_vivaion_student}<span class="student">Vínculo Vivaion ativo</span>{/if}
        </div>
        <div class="place">{profile.city} / {profile.state}</div>
      </section>
      <section class="summary">
        <h2>{profile.headline}</h2>
        <p>{profile.about}</p>
        <div class="tags">{#each profile.modes as mode}<span>{mode === 'online' ? 'Online' : mode === 'presencial' ? 'Presencial' : 'Híbrido'}</span>{/each}{#each profile.audiences as audience}<span>{audience}</span>{/each}</div>
        {#if profile.accepting}<p class="accepting">Aceitando solicitações de atendimento</p>{/if}
      </section>
      {#if profile.topics.length || profile.education || profile.experience}
        <section class="details">
          {#if profile.topics.length}<div><h2>Especialidades e temas</h2><div class="tags">{#each profile.topics as topic}<span>{topic}</span>{/each}</div></div>{/if}
          {#if profile.education}<div><h2>Formação acadêmica</h2><p>{profile.education}</p></div>{/if}
          {#if profile.experience}<div><h2>Experiência profissional</h2><p>{profile.experience}</p></div>{/if}
        </section>
      {/if}
      {#if profile.badges.length || profile.gamification_points > 0}
        <section class="achievements"><h2>Conquistas Vivaion</h2>
          {#if profile.badges.length}<div class="badges">{#each profile.badges as badge}<span class="badge" title={badge.description}><span aria-hidden="true">🏅</span><span><strong>{badge.title}</strong><small>{badge.kind === 'course_access' ? 'Acesso ou matrícula' : badge.kind === 'course_completion' ? 'Conclusão ou certificação' : badge.category}</small></span></span>{/each}</div>{/if}
          {#if profile.gamification_points > 0}<p>{profile.gamification_points} pontos Vivaion Conecta</p>{/if}
        </section>
      {/if}
      <section class="contact">
        <div><p class="eyebrow">PRÓXIMO PASSO</p><h2>Solicite contato</h2><p>Você não precisa criar uma conta para falar com este profissional.</p></div>
        {#if whatsappUrl}<a class="contact-button" href={whatsappUrl} target="_blank" rel="noopener noreferrer">Conversar pelo WhatsApp <span aria-hidden="true">↗</span></a>{:else}<p class="no-contact">Este profissional ainda não disponibilizou um canal público de contato.</p>{/if}
      </section>
    </article>
  {/if}
</main>
<footer><a href={appPath('/#busca')}>VIVAION <strong>conecta.</strong></a><span>Perfis aprovados e com situação comercial ativa</span></footer>

<style>
  :global(body) { margin:0; background:#f5f7f8; color:#17384e; font-family:Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }
  .top-line { height:14px; background:#153d5d; }
  header, main, footer { max-width:1120px; margin:0 auto; padding-left:24px; padding-right:24px; }
  header { min-height:86px; display:flex; align-items:center; justify-content:space-between; }
  .brand { display:flex; align-items:center; gap:10px; text-decoration:none; color:#153d5d; }
  .brand img { object-fit:contain; }
  .brand small,.brand strong { display:block; }
  .brand small { font-size:9px; letter-spacing:.22em; font-weight:800; }
  .brand strong { font-size:22px; letter-spacing:-.06em; }
  .brand strong span { color:#d86f34; }
  nav { display:flex; gap:24px; }
  nav a,.back { color:#174d70; font-weight:700; text-decoration:none; }
  main { padding-top:20px; padding-bottom:80px; }
  .back { display:inline-block; margin:12px 0 20px; }
  .profile { background:#fff; border:1px solid #dfe6e9; border-radius:18px; overflow:hidden; box-shadow:0 12px 36px #12354a10; }
  .intro { display:flex; align-items:center; gap:22px; padding:34px; background:linear-gradient(120deg,#edf5f6,#f9fbfc); }
  .avatar { width:92px; height:92px; flex:0 0 92px; border-radius:50%; background:#dcecef; color:#174d70; display:grid; place-items:center; font-size:28px; font-weight:800; }
  .avatar.photo { object-fit:cover; border:2px solid #fff; box-shadow:0 2px 12px #12354a20; }
  .identity { min-width:0; flex:1; }
  .eyebrow { margin:0 0 8px; color:#416c7a; letter-spacing:.14em; font-size:10px; font-weight:800; }
  h1 { margin:0; color:#153d5d; font-size:clamp(30px,5vw,48px); letter-spacing:-.05em; line-height:1.05; }
  .profession { margin:8px 0 10px; font-size:18px; font-weight:650; }
  .verified,.student { display:inline-block; margin:3px 6px 0 0; border-radius:999px; padding:6px 10px; background:#e4f3eb; color:#216444; font-size:12px; font-weight:700; }
  .student { background:#e7eff8; color:#25567b; }
  .place { white-space:nowrap; align-self:flex-start; color:#536b79; font-weight:650; }
  .summary,.details,.achievements { padding:28px 34px; border-top:1px solid #e7ecef; }
  h2 { color:#153d5d; margin:0 0 12px; font-size:22px; letter-spacing:-.025em; }
  .summary > p,.details p,.contact p { color:#465e6b; line-height:1.65; white-space:pre-line; }
  .tags { display:flex; flex-wrap:wrap; gap:8px; margin-top:16px; }
  .tags span { background:#eef3f5; color:#355c71; padding:7px 11px; border-radius:999px; font-size:13px; }
  .accepting { color:#26724d!important; font-weight:700; }
  .details { display:grid; gap:22px; }
  .details h2 { font-size:18px; }
  .details p { margin-bottom:0; }
  .badges { display:flex; flex-wrap:wrap; gap:12px; }
  .badge { display:flex; gap:10px; align-items:center; padding:11px 13px; border:1px solid #e2e8ea; border-radius:11px; }
  .badge strong,.badge small { display:block; }
  .badge small { margin-top:3px; color:#61737b; }
  .contact { padding:28px 34px; border-top:1px solid #e7ecef; background:#f8fbfc; display:flex; align-items:center; justify-content:space-between; gap:22px; }
  .contact h2 { margin-bottom:4px; }
  .contact p { margin:0; }
  .contact-button { display:inline-flex; align-items:center; gap:12px; white-space:nowrap; padding:14px 20px; border-radius:9px; background:#177b57; color:white; text-decoration:none; font-weight:800; }
  .contact-button:focus-visible,a:focus-visible { outline:3px solid #e57835; outline-offset:3px; }
  .no-contact { max-width:340px; }
  .state { padding:40px; background:#fff; border-radius:12px; }
  .state.error h1 { font-size:32px; }
  footer { display:flex; justify-content:space-between; gap:20px; padding-top:22px; padding-bottom:24px; color:#61737b; font-size:13px; }
  footer a { color:#153d5d; text-decoration:none; }
  @media (max-width:680px) {
    header,main,footer { padding-left:16px; padding-right:16px; }
    header { min-height:74px; }
    nav { gap:14px; font-size:13px; }
    .intro { padding:24px 20px; gap:15px; align-items:flex-start; flex-wrap:wrap; }
    .avatar { width:68px; height:68px; flex-basis:68px; font-size:22px; }
    .identity { flex-basis:calc(100% - 85px); }
    .place { margin-left:83px; }
    .summary,.details,.achievements,.contact { padding:22px 20px; }
    .contact { align-items:stretch; flex-direction:column; }
    .contact-button { justify-content:center; }
    footer { flex-direction:column; }
  }
</style>
