<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { onMount } from 'svelte';

  let status: 'loading' | 'success' | 'error' = $state('loading');
  let message = $state('Confirmando seu endereço de e-mail…');

  onMount(async () => {
    const token = new URLSearchParams(window.location.hash.slice(1)).get('token');
    window.history.replaceState(null, '', window.location.pathname);
    if (!token) {
      status = 'error';
      message = 'Link de confirmação inválido ou incompleto. Abra novamente a mensagem recebida.';
      return;
    }
    try {
      const response = await fetch('/api/v1/auth/verify-email', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product' },
        body: JSON.stringify({ token })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível confirmar o e-mail.'));
      status = 'success';
      message = 'E-mail confirmado. Agora você pode entrar e continuar o cadastro.';
    } catch (cause) {
      status = 'error';
      message = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.';
    }
  });
</script>

<svelte:head><title>Confirmar e-mail — Vivaion Conecta</title><meta name="description" content="Confirme seu endereço de e-mail Vivaion Conecta." /></svelte:head>
<div class="top-line"></div><header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a></header>
<main><section class="panel"><p class="eyebrow">CONFIRMAÇÃO DE E-MAIL</p><h1>{status === 'success' ? 'Tudo certo.' : status === 'error' ? 'Não conseguimos confirmar.' : 'Só um momento.'}</h1><p class:success={status === 'success'} class:alert={status === 'error'} role={status === 'error' ? 'alert' : 'status'}>{message}</p>{#if status === 'success'}<a class="button" href={appPath('/conta')}>Entrar <span aria-hidden="true">→</span></a>{/if}</section></main>
<footer>VIVAION <strong>conecta.</strong></footer>
<style>
.top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}main{min-height:calc(100vh - 140px);padding:40px 20px 80px;display:grid;place-items:start center}.panel{width:min(100%,540px);padding:clamp(25px,6vw,48px);background:white;border:1px solid #e8e5dc;border-radius:16px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}h1{font-size:clamp(32px,7vw,46px);letter-spacing:-.055em;line-height:1.02;color:var(--color-vivaion-navy);margin:15px 0}.panel>p:not(.eyebrow){color:#536671;line-height:1.6}.success,.alert{padding:13px;border-radius:8px;font-size:13px}.success{background:#edf6ef;color:#245937}.alert{background:#fff1e8;color:#803d16}.button{display:flex;align-items:center;justify-content:space-between;margin-top:25px;height:48px;padding:0 16px;border-radius:7px;background:var(--color-vivaion-navy);color:white;text-decoration:none;font-weight:700}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}
</style>
