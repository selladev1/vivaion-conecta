<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { onMount } from "svelte";
  type Notice = { id: string; category: string; title: string; message: string; read_at: string | null; created_at: string };
  let items = $state<Notice[]>([]);
  let loading = $state(true);
  let error = $state("");
  let busy = $state("");
  let unread = $state(0);
  function csrfToken() {
    const token = document.cookie.split("; ").find((part) => part.startsWith("conecta_csrf="))?.split("=").slice(1).join("=");
    return token ? decodeURIComponent(token) : "";
  }
  async function load() {
    error = "";
    const response = await fetch("/api/v1/account/notifications", { credentials: "same-origin", cache: "no-store" });
    if (response.status === 401) { window.location.replace("/conta?next=/conta/avisos"); return; }
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(apiErrorMessage(result, "Não foi possível carregar seus avisos."));
    items = result.items ?? [];
    unread = result.unread_count ?? 0;
  }
  onMount(async () => {
    try { await load(); }
    catch (cause) { error = cause instanceof Error ? cause.message : "Serviço indisponível."; }
    finally { loading = false; }
  });
  async function markRead(item: Notice) {
    if (item.read_at) return;
    busy = item.id; error = "";
    try {
      const response = await fetch(`/api/v1/account/notifications/${encodeURIComponent(item.id)}/read`, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Conecta-Request": "product", "X-CSRF-Token": csrfToken() },
        body: "{}",
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, "Não foi possível marcar o aviso como lido."));
      items = items.map((notice) => notice.id === item.id ? { ...notice, read_at: result.read_at } : notice);
      unread = Math.max(0, unread - 1);
    } catch (cause) { error = cause instanceof Error ? cause.message : "Serviço indisponível."; }
    finally { busy = ""; }
  }
  function dateLabel(value: string) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "" : date.toLocaleString("pt-BR");
  }
</script>
<svelte:head><title>Avisos da conta — Vivaion Conecta</title><meta name="robots" content="noindex, nofollow, noarchive" /></svelte:head>
<div class="top-line"></div>
<header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a><nav><a href={appPath('/profissional/rascunho')}>Meu perfil</a><a href={appPath('/')}>Busca</a></nav></header>
<main>
  <p class="eyebrow">SUA CONTA CONECTA · {unread} NÃO LIDOS</p>
  <h1>Avisos da sua conta.</h1>
  <p class="intro">Acompanhe benefícios e informações importantes do seu perfil. Se um benefício for prorrogado, os avisos da data anterior deixam de aparecer.</p>
  {#if error}<p class="alert" role="alert">{error}</p>{/if}
  {#if loading}<p class="state">Carregando seus avisos…</p>
  {:else if items.length === 0 && !error}<p class="state">Você não tem avisos no momento.</p>
  {:else}<section aria-label="Avisos da conta" class="list">
    {#each items as item}
      <article class:unread={!item.read_at}>
        <div><p class="date">{dateLabel(item.created_at)}</p><h2>{item.title}</h2><p>{item.message}</p></div>
        {#if !item.read_at}<button disabled={busy === item.id} onclick={() => markRead(item)}>{busy === item.id ? "Salvando…" : "Marcar como lido"}</button>{:else}<span class="read">Lido</span>{/if}
      </article>
    {/each}
  </section>{/if}
</main>
<footer>VIVAION <strong>conecta.</strong></footer>
<style>
.top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px;display:flex;align-items:center;justify-content:space-between}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}nav{display:flex;gap:20px}nav a{color:#31556d;text-decoration:none;font-size:14px;font-weight:650}main{max-width:850px;margin:42px auto 80px;padding:0 22px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(38px,8vw,58px);letter-spacing:-.06em;line-height:1;color:var(--color-vivaion-navy);margin:14px 0}.intro{color:#536671;line-height:1.6;margin-bottom:28px}.list{display:grid;gap:12px}article{background:white;border:1px solid #e8e5dc;border-radius:12px;padding:20px 22px;display:flex;justify-content:space-between;align-items:center;gap:20px}article.unread{border-left:4px solid #f3ae71}.date{margin:0 0 8px;color:#71818b;font-size:12px}h2{margin:0 0 8px;color:var(--color-vivaion-navy);font-size:18px}article p:last-child{margin:0;color:#536671;line-height:1.55}.state{padding:20px;background:white;border:1px solid #e8e5dc;border-radius:12px;color:#536671}.alert{padding:13px;border-radius:8px;background:#fff1e8;color:#803d16}.read{font-size:12px;color:#567160}button{border:0;border-radius:7px;background:var(--color-vivaion-navy);color:white;font-weight:700;padding:11px 14px;white-space:nowrap;cursor:pointer}button:disabled{opacity:.65}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}@media(max-width:600px){article{align-items:flex-start;flex-direction:column}header{padding:18px 20px}nav{gap:12px}main{margin-top:28px}}
</style>
