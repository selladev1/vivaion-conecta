<script lang="ts">
  import { appPath } from '../../../lib/app-path.js';
  import { apiErrorMessage } from '../../../lib/api-error.js';
  import { onMount, tick } from 'svelte';

  type Document = { document_id: string; scan_status: string; media_type: string; size_bytes: number; document_type: string; reused_from_approved_version?: boolean };
  type Draft = { status?: string; version_id: string | null; source_version_id?: string | null; profession_code: string; content: { modes?: string[]; audiences?: string[]; topics?: string[]; accepting?: boolean; display_name?: string; headline?: string; city?: string; state?: string; about?: string; education?: string; experience?: string; public_contact_whatsapp?: string; public_contact_consent?: boolean; public_photo_consent?: boolean; registry_name?: string; registry_number?: string; registry_state?: string; specialty_registration?: string } };
  type AccessSeal = { nature: string; status: string; access_released_at: string; benefit_months: number };
  type CompletionSeal = { nature: string; status: string; completed_at: string };
  type ProfessionRule = { code: string; label: string; classification: string; council_name: string; requires_registration: boolean; registry_name_required?: boolean; registry_number_required?: boolean; registry_state_required?: boolean; required_document_types: string[]; required_document_any_of?: string[]; specialty_document_required: boolean; guidance: string };
  let professions = $state<ProfessionRule[]>([]);
  const modeOptions: Record<string, string> = { online: 'Online', presencial: 'Presencial', hibrido: 'Híbrido' };
  let audienceOptions = $state<Record<string, string>>({});
  let topicOptions = $state<Record<string, string>>({});
  let modes = $state<string[]>([]);
  let audiences = $state<string[]>([]);
  let topics = $state<string[]>([]);
  let accepting = $state(false);
  let dirty = $state(false);
  let loadFailed = $state(false);
  let profession = $state('fono');
  let selectedRule = $derived(professions.find((item) => item.code === profession));
  let displayName = $state('');
  let headline = $state('');
  let city = $state('');
  let region = $state('');
  let about = $state('');
  let education = $state('');
  let experience = $state('');
  let publicWhatsapp = $state('');
  let publicContactConsent = $state(false);
  let publicPhotoConsent = $state(false);
  let registryName = $state('');
  let registryNumber = $state('');
  let registryState = $state('');
  let specialtyRegistration = $state('');
  let documentType = $state('');
  let busy = $state(true);
  let saving = $state(false);
  let error = $state('');
  let notice = $state('');
  let noticeElement = $state<HTMLElement>();
  let logoutError = $state('');
  let versionId = $state('');
  let sourceVersionId = $state('');
  let previewOpen = $state(false);
  let editorStep = $state(1);
  const editorSteps = ['Identificação', 'Atendimento', 'Apresentação', 'Contato'];
  let documents = $state<Document[]>([]);
  let uploading = $state(false);
  let submitting = $state(false);
  let fileInput = $state<HTMLInputElement>();
  let reviewStatus = $state('');
  let reviewReason = $state('');
  let accessSeals = $state<AccessSeal[]>([]);
  let completionSeals = $state<CompletionSeal[]>([]);
  let referralUrl = $state('');
  let referralMessage = $state('');
  let cpfInput = $state('');
  let cpfLinking = $state(false);
  let cpfLinkMessage = $state('');
  let cpfLinkFailed = $state(false);
  let reviewInviteUrl = $state('');
  let reviewInviteMessage = $state('');
  let creatingReviewInvite = $state(false);
  let professionalStatus = $state('');
  let publicPhotoUrl = $state('');
  let loadedProfileStatus = $state('');

  function csrfToken() {
    const token = document.cookie.split('; ').find((part) => part.startsWith('conecta_csrf='))?.split('=').slice(1).join('=');
    return token ? decodeURIComponent(token) : '';
  }

  async function linkStudentIdentity(event: SubmitEvent) {
    event.preventDefault();
    cpfLinking = true;
    cpfLinkMessage = '';
    cpfLinkFailed = false;
    try {
      const response = await fetch('/api/v1/account/student-link', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ cpf: cpfInput })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível registrar o vínculo.'));
      cpfLinkMessage = 'Vínculo protegido registrado. Se o CPF corresponder ao Student, a próxima autorização poderá encontrar esta conta.';
      cpfInput = '';
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.';
      cpfLinkMessage = message === 'Não foi possível concluir o vínculo com este CPF'
        ? 'Não foi possível registrar o vínculo. Confira os números. Por privacidade, o sistema não informa se o CPF já está associado a outra conta.'
        : message;
      cpfLinkFailed = true;
    } finally {
      cpfLinking = false;
    }
  }

  async function createReviewInvitation() {
    creatingReviewInvite = true;
    reviewInviteMessage = '';
    reviewInviteUrl = '';
    try {
      const response = await fetch('/api/v1/professionals/reviews/invitations', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ completed_service: true })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Somente um perfil aprovado e regular pode criar convites.'));
      reviewInviteUrl = result.review_url ?? '';
      reviewInviteMessage = 'Link de uso único criado. Ele expira em 30 dias. Compartilhe somente com a pessoa atendida.';
    } catch (cause) {
      reviewInviteMessage = cause instanceof Error ? cause.message : 'Não foi possível criar o link agora.';
    } finally { creatingReviewInvite = false; }
  }

  async function copyReviewInvitation() {
    try { await navigator.clipboard.writeText(reviewInviteUrl); reviewInviteMessage = 'Link de avaliação copiado.'; }
    catch { reviewInviteMessage = 'Copie o link exibido e envie à pessoa atendida.'; }
  }

  async function copyReferralLink() {
    try {
      await navigator.clipboard.writeText(referralUrl);
      referralMessage = 'Link copiado. A indicação será validada quando a nova conta confirmar o e-mail.';
    } catch {
      referralMessage = 'Copie o link exibido e compartilhe com a pessoa indicada.';
    }
  }

  async function logout() {
    logoutError = '';
    try {
      const response = await fetch('/api/v1/auth/logout', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({})
      });
      if (!response.ok) throw new Error('Não foi possível encerrar a sessão. Tente novamente.');
      window.location.assign('/');
    } catch (cause) {
      logoutError = cause instanceof Error ? cause.message : 'Serviço indisponível.';
    }
  }

  onMount(async () => {
    try {
      const session = await fetch('/api/v1/auth/me', { credentials: 'same-origin' });
      if (!session.ok) { window.location.replace('/conta?next=/profissional/rascunho'); return; }
      const catalogResponse = await fetch('/api/v1/public/catalog', { credentials: 'same-origin' });
      if (!catalogResponse.ok) throw new Error('Não foi possível carregar as opções do cadastro. Recarregue a página para continuar.');
      if (catalogResponse.ok) {
        const catalog = await catalogResponse.json();
        professions = Array.isArray(catalog.profession_requirements) ? catalog.profession_requirements : [];
        audienceOptions = catalog.audiences ?? {};
        topicOptions = catalog.topics ?? {};
        if (professions.length && !professions.some((item) => item.code === profession)) profession = professions[0].code;
      }
      const referralResponse = await fetch('/api/v1/referrals/code', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({})
      });
      if (referralResponse.ok) referralUrl = (await referralResponse.json()).referral_url ?? '';
      const response = await fetch('/api/v1/professionals/draft', { credentials: 'same-origin' });
      if (response.ok) {
        const draft: Draft = await response.json();
        loadedProfileStatus = draft.status ?? '';
        versionId = draft.version_id ?? '';
        sourceVersionId = draft.source_version_id ?? '';
        profession = draft.profession_code;
        const draftRule = professions.find((item) => item.code === draft.profession_code);
        documentType = draftRule?.required_document_types?.[0] ?? draftRule?.required_document_any_of?.[0] ?? '';
        displayName = draft.content.display_name ?? '';
        headline = draft.content.headline ?? '';
        city = draft.content.city ?? '';
        region = draft.content.state ?? '';
        about = draft.content.about ?? '';
        modes = draft.content.modes ?? [];
        audiences = draft.content.audiences ?? [];
        topics = draft.content.topics ?? [];
        accepting = draft.content.accepting ?? false;
        education = draft.content.education ?? '';
        experience = draft.content.experience ?? '';
        publicWhatsapp = draft.content.public_contact_whatsapp ?? '';
        publicContactConsent = draft.content.public_contact_consent ?? false;
        publicPhotoConsent = draft.content.public_photo_consent ?? false;
        registryName = draft.content.registry_name ?? '';
        registryNumber = draft.content.registry_number ?? '';
        registryState = draft.content.registry_state ?? '';
        specialtyRegistration = draft.content.specialty_registration ?? '';
        await loadDocuments();
      } else if (response.status !== 404) {
        throw new Error('Não foi possível carregar seu rascunho. Tente novamente.');
      }
      const statusResponse = await fetch('/api/v1/professionals/status', { credentials: 'same-origin' });
      if (statusResponse.ok) {
        const status = await statusResponse.json();
        updateStudentSeals(status);
        professionalStatus = status.professional_status ?? '';
        publicPhotoUrl = status.professional_id ? `/api/v1/public/professionals/${encodeURIComponent(status.professional_id)}/photo` : '';
        if (loadedProfileStatus === 'approved') notice = 'Seu perfil aprovado foi carregado. Ao salvar, você cria uma nova versão para avaliação; a versão pública atual permanece ativa até a nova aprovação.';
        const latest = status.versions?.[0];
    reviewStatus = status.versions?.some((item: { status: string }) => item.status === 'pending_review') ? 'pending_review' : (latest?.status === 'changes_requested' ? 'changes_requested' : (status.professional_status ?? ''));
        reviewReason = latest?.status === 'changes_requested' ? (latest.review_reason ?? '') : '';
      }
    } catch (cause) {
      loadFailed = true;
      error = cause instanceof Error ? cause.message : 'Serviço indisponível.';
    } finally {
      busy = false;
    }
  });


  function updateStudentSeals(status: { product_access_seals?: AccessSeal[]; completed_course_seals?: CompletionSeal[] }) {
    accessSeals = Array.isArray(status.product_access_seals) ? status.product_access_seals : [];
    completionSeals = Array.isArray(status.completed_course_seals) ? status.completed_course_seals : [];
  }

  function productNatureLabel(nature: string) {
    return ({ pos_graduacao: 'Pós-graduação', formacao: 'Formação', curso_livre: 'Curso livre', mentoria: 'Mentoria', evento: 'Evento', imersao: 'Imersão', seminario: 'Seminário', outro: 'Outra natureza' } as Record<string, string>)[nature] ?? 'Produto Vivaion';
  }

  async function loadDocuments() {
    const response = await fetch('/api/v1/professionals/status', { credentials: 'same-origin' });
    if (!response.ok) throw new Error('Não foi possível carregar o estado dos documentos.');
    const status = await response.json();
    updateStudentSeals(status);
    professionalStatus = status.professional_status ?? '';
    const current = versionId
      ? status.versions?.find((item: { version_id: string }) => item.version_id === versionId)
      : status.versions?.find((item: { version_id: string; status: string }) => item.version_id === sourceVersionId)
        ?? status.versions?.find((item: { status: string }) => item.status === 'approved');
    documents = current?.documents ?? [];
    const latest = status.versions?.[0];
    reviewStatus = status.versions?.some((item: { status: string }) => item.status === 'pending_review') ? 'pending_review' : (latest?.status === 'changes_requested' ? 'changes_requested' : (status.professional_status ?? ''));
    reviewReason = latest?.status === 'changes_requested' ? (latest.review_reason ?? '') : '';
  }

  async function uploadDocument(event: SubmitEvent) {
    event.preventDefault();
    error = ''; notice = '';
    const file = fileInput?.files?.[0];
    if (!file || !versionId) { error = 'Salve o rascunho antes de enviar um documento.'; return; }
    if (file.size > 8 * 1024 * 1024) { error = 'O arquivo precisa ter até 8 MB.'; return; }
    uploading = true;
    try {
      const response = await fetch('/api/v1/professionals/documents?version_id=' + encodeURIComponent(versionId) + '&document_type=' + encodeURIComponent(documentType), {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/octet-stream', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: file
      });
      const result = await response.json().catch(() => ({}));
      if (response.status === 413) {
        throw new Error('O servidor recusou o arquivo por tamanho. O limite é 8 MB; reduza o arquivo e tente novamente.');
      }
      if (response.status === 415) {
        throw new Error('Formato não aceito. Envie uma imagem JPG ou PNG, ou um documento PDF.');
      }
      if (!response.ok) {
        throw new Error(apiErrorMessage(result, 'Não foi possível enviar o documento. Tente novamente.'));
      }
      notice = result.message ?? 'Documento recebido e verificado.';
      if (fileInput) fileInput.value = '';
      await tick();
      noticeElement?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      try {
        await loadDocuments();
      } catch {
        error = 'O documento foi recebido, mas não foi possível atualizar a lista. Recarregue a página para conferir o estado.';
      }
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível.';
    } finally { uploading = false; }
  }

  async function deleteDocument(documentId: string) {
    error = ''; notice = '';
    try {
      const response = await fetch('/api/v1/professionals/documents/' + encodeURIComponent(documentId), {
        method: 'DELETE', credentials: 'same-origin',
        headers: { 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() }
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível remover o documento.'));
      await loadDocuments();
      notice = 'Documento removido do rascunho.';
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível.';
    }
  }

  async function submitForReview() {
    error = ''; notice = ''; submitting = true;
    try {
      const response = await fetch('/api/v1/professionals/submit', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({})
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível enviar para avaliação.'));
      notice = 'Perfil enviado à equipe Vivaion para avaliação humana.';
      await loadDocuments();
      versionId = '';
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível.';
    } finally { submitting = false; }
  }

  function continueEditorStep() {
    const form = document.querySelector<HTMLFormElement>('[data-profile-editor]');
    if (!form) return;
    const invalid = [...form.querySelectorAll<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>('[required]')].find((field) => !field.checkValidity());
    if (invalid) { invalid.reportValidity(); invalid.focus(); return; }
    editorStep = Math.min(editorSteps.length, editorStep + 1);
    document.querySelector('[data-profile-editor]')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function goToEditorStep(step: number) {
    if (step >= 1 && step <= editorStep) editorStep = step;
  }

  async function save(event: SubmitEvent) {
    event.preventDefault(); saving = true; error = ''; notice = '';
    try {
      const response = await fetch('/api/v1/professionals/draft', {
        method: 'PUT', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Conecta-Request': 'product', 'X-CSRF-Token': csrfToken() },
        body: JSON.stringify({ modes, audiences, topics, accepting, profession_code: profession, display_name: displayName, headline, city, state: region.toUpperCase(), about, education, experience, public_contact_whatsapp: publicWhatsapp, public_contact_consent: publicContactConsent, public_photo_consent: publicPhotoConsent, registry_name: registryName, registry_number: registryNumber, registry_state: registryState.toUpperCase(), specialty_registration: specialtyRegistration })
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(apiErrorMessage(result, 'Não foi possível salvar agora.'));
      versionId = result.version_id;
      dirty = false;
      notice = 'Rascunho salvo. Ele continua privado e ainda não foi enviado para avaliação.';
      await loadDocuments();
    } catch (cause) {
      error = cause instanceof Error ? cause.message : 'Serviço indisponível. Tente novamente.';
    } finally { saving = false; }
  }
</script>

<svelte:head><title>Rascunho profissional — Vivaion Conecta</title><meta name="description" content="Prepare seu perfil profissional Vivaion Conecta." /></svelte:head>
<div class="top-line"></div>
<header><a class="brand" href={appPath('/')} aria-label="Vivaion Conecta início"><img src={appPath('/vivaion-mark.svg')} alt="" width="40" height="40" /><span><small>VIVAION</small><strong>conecta<span>.</span></strong></span></a><nav><a href={appPath('/conta/painel')}>Minha conta</a><a href={appPath('/conta/avisos')}>Avisos</a><a href={appPath('/conta/cobranca')}>Dados de cobrança</a><a href={appPath('/')}>Busca</a><button class="logout" type="button" onclick={logout}>Sair</button></nav></header>
<main>
  <div class="intro"><p class="eyebrow">CADASTRO PROFISSIONAL · 4 ETAPAS</p><h1>Prepare seu perfil.</h1><p>Preencha as informações iniciais. Seu perfil fica privado enquanto estiver em rascunho.</p></div>
  <section class="private-note"><span aria-hidden="true">◌</span><p><strong>Salvar não publica seu perfil.</strong> A publicação depende de documentos verificados, aprovação humana e condição comercial ativa ou isenção vigente.</p></section>
  {#if busy}<p class="status">Carregando…</p>{:else}
    {#if error}<p class="alert" role="alert">{error}</p>{/if}
    {#if notice}<p bind:this={noticeElement} class="success" role="status">{notice}</p>{/if}
    {#if logoutError}<p class="alert" role="alert">{logoutError}</p>{/if}
    {#if loadFailed}<button type="button" onclick={() => window.location.reload()}>Recarregar cadastro</button>{/if}
    {#if reviewStatus !== 'pending_review' && !loadFailed}
    <button class="preview-toggle" type="button" aria-expanded={previewOpen} onclick={() => previewOpen = !previewOpen}>{previewOpen ? 'Fechar prévia' : 'Ver prévia do perfil'}</button>
    <div class="editor-grid">
    <form data-profile-editor onsubmit={save} oninput={() => { dirty = true; }}>
      <nav class="stepper" aria-label="Etapas do perfil">
        {#each editorSteps as step, index}
          <button type="button" class:current={editorStep === index + 1} class:complete={editorStep > index + 1} disabled={index + 1 > editorStep} aria-current={editorStep === index + 1 ? 'step' : undefined} onclick={() => goToEditorStep(index + 1)}>
            <span>Etapa {index + 1}</span>{step}
          </button>
        {/each}
      </nav>
      <p class="step-caption" aria-live="polite">Etapa {editorStep} de {editorSteps.length} · {editorSteps[editorStep - 1]}</p>
      {#if editorStep === 1}
        <section class="editor-step" aria-labelledby="identity-heading">
          <h2 id="identity-heading">Identificação profissional</h2>
          <label>Nome profissional<input bind:value={displayName} required minlength="2" maxlength="100" autocomplete="name" placeholder="Como deseja aparecer no perfil" /></label>
          <label>Profissão ou área<select bind:value={profession} required onchange={(event) => { const rule = professions.find((item) => item.code === event.currentTarget.value); documentType = rule?.required_document_types?.[0] ?? rule?.required_document_any_of?.[0] ?? ''; }}><option value="" disabled>Selecione sua área</option>{#each professions as item}<option value={item.code}>{item.label}</option>{/each}</select><small>Alterar a profissão depois poderá exigir nova avaliação.</small></label>
          {#if selectedRule}<div class="hint" role="note">{selectedRule.guidance} {selectedRule.requires_registration ? `Registro exigido: ${selectedRule.council_name}.` : 'A área não exige registro em conselho específico nesta configuração.'}</div>{/if}
          <label>Frase de apresentação<input bind:value={headline} required minlength="8" maxlength="160" placeholder="Ex.: Cuidado em linguagem e comunicação" /></label>
          <div class="row"><label>Cidade<input bind:value={city} required minlength="2" maxlength="100" autocomplete="address-level2" /></label><label>Estado (UF)<input bind:value={region} required minlength="2" maxlength="2" autocomplete="address-level1" placeholder="SP" oninput={(event) => region = event.currentTarget.value.toUpperCase()} /></label></div>
          {#if selectedRule?.requires_registration && (selectedRule.registry_name_required !== false || selectedRule.registry_number_required !== false || selectedRule.registry_state_required !== false)}
            <fieldset class="registry-fields">
              <legend>Registro profissional para conferência</legend>
              <p class="hint">{selectedRule.council_name}. A equipe Vivaion confere os dados e os documentos; informar o registro não aprova nem publica o perfil.</p>
              <div class="row">{#if selectedRule.registry_name_required !== false}<label>Conselho ou órgão de registro<input bind:value={registryName} required maxlength="80" placeholder={selectedRule.council_name || 'Ex.: CRP, CRM, CREFITO'} /></label>{/if}{#if selectedRule.registry_state_required !== false}<label>UF do registro<input bind:value={registryState} required maxlength="2" placeholder="SP" oninput={(event) => registryState = event.currentTarget.value.toUpperCase()} /></label>{/if}</div>
              {#if selectedRule.registry_number_required !== false}<label>Número do registro<input bind:value={registryNumber} required maxlength="80" autocomplete="off" placeholder="Número como consta no registro" /></label>{/if}
              {#if selectedRule.registry_number_required !== false}<label>Qualificação ou título adicional<input bind:value={specialtyRegistration} maxlength="160" placeholder="Ex.: RQE ou título de especialista, quando aplicável" /></label>{/if}
            </fieldset>
          {/if}
        </section>
      {:else if editorStep === 2}
        <section class="editor-step" aria-labelledby="care-heading">
          <h2 id="care-heading">Atendimento e busca</h2>
          <p class="hint">Selecione somente modalidades, públicos e temas que correspondam à sua atuação. Estas informações também passam pela avaliação humana.</p>
          <div class="option-group"><strong>Modalidades</strong>{#each Object.entries(modeOptions) as [code, label]}<label class="consent"><input type="checkbox" bind:group={modes} value={code} />{label}</label>{/each}</div>
          <div class="option-group"><strong>Públicos atendidos</strong>{#each Object.entries(audienceOptions) as [code, label]}<label class="consent"><input type="checkbox" bind:group={audiences} value={code} />{label}</label>{/each}</div>
          <div class="option-group"><strong>Temas de atuação</strong>{#each Object.entries(topicOptions) as [code, label]}<label class="consent"><input type="checkbox" bind:group={topics} value={code} />{label}</label>{/each}</div>
          <label class="consent"><input type="checkbox" bind:checked={accepting} />Estou aceitando solicitações de atendimento.</label>
        </section>
      {:else if editorStep === 3}
        <section class="editor-step" aria-labelledby="presentation-heading">
          <h2 id="presentation-heading">Apresentação e formação</h2>
          <label>Sobre seu trabalho<textarea bind:value={about} required minlength="20" maxlength="1200" rows="6" placeholder="Conte brevemente sua abordagem e as pessoas que atende."></textarea></label>
          <p class="count">{about.length}/1200 caracteres</p>
          <label>Formação acadêmica<textarea bind:value={education} maxlength="800" rows="3" placeholder="Informe cursos ou títulos relevantes que queira apresentar"></textarea></label>
          <label>Experiência profissional<textarea bind:value={experience} maxlength="800" rows="3" placeholder="Descreva sua experiência relevante"></textarea></label>
        </section>
      {:else}
        <section class="editor-step" aria-labelledby="contact-heading">
          <h2 id="contact-heading">Contato e autorizações</h2>
          <label>WhatsApp para solicitações de atendimento<input bind:value={publicWhatsapp} maxlength="24" inputmode="tel" autocomplete="tel" placeholder="+55 11 99999-9999" /></label>
          <label class="consent"><input bind:checked={publicContactConsent} type="checkbox" />Autorizo exibir este WhatsApp no meu perfil público para que pessoas interessadas possam iniciar uma conversa.</label>
          <label class="consent"><input bind:checked={publicPhotoConsent} type="checkbox" />Autorizo exibir publicamente a foto profissional que enviar neste rascunho, se o perfil for aprovado.</label>
          <p class="hint">A foto só fica pública após aprovação e verificação antivírus, com esta autorização marcada. E-mail, documentos e dados de cobrança continuam privados.</p>
        </section>
      {/if}
      <div class="step-actions">
        {#if editorStep > 1}<button class="secondary" type="button" onclick={() => goToEditorStep(editorStep - 1)}>Voltar</button>{/if}
        {#if editorStep < editorSteps.length}<button type="button" onclick={continueEditorStep}>Continuar</button>{:else}<button disabled={saving || uploading || submitting}>{saving ? 'Salvando…' : 'Salvar rascunho'} <span aria-hidden="true">→</span></button>{/if}
      </div>
    </form>
    <aside class:open={previewOpen} class="profile-preview" aria-label="Prévia do perfil público" aria-live="polite">
      <p class="eyebrow">PRÉVIA DO PERFIL</p>
      <article class="preview-card">
        {#if publicPhotoUrl && professionalStatus === 'approved'}<img class="preview-photo" src={publicPhotoUrl} alt="Foto pública atual" onerror={(event) => { (event.currentTarget as HTMLImageElement).hidden = true; }} />{:else}<div class="preview-avatar" aria-hidden="true">{displayName.trim().slice(0, 1).toUpperCase() || 'V'}</div>{/if}
        <p class="preview-profession">{selectedRule?.label ?? 'Sua profissão'}</p>
        <h2>{displayName || 'Seu nome profissional'}</h2>
        <p class="preview-headline">{headline || 'Sua frase de apresentação'}</p>
        <p class="preview-location">{[city, region.toUpperCase()].filter(Boolean).join(' · ') || 'Cidade · UF'}</p>
        {#if accepting}<span class="accepting">Aceitando solicitações</span>{/if}
        {#if modes.length}<div class="preview-chips">{#each modes as mode}<span>{modeOptions[mode] ?? mode}</span>{/each}</div>{/if}
        {#if audiences.length}<p class="preview-small">Atende: {audiences.map((item) => audienceOptions[item] ?? item).join(', ')}</p>{/if}
        {#if topics.length}<div class="preview-chips">{#each topics.slice(0, 4) as topic}<span>{topicOptions[topic] ?? topic}</span>{/each}{#if topics.length > 4}<span>+{topics.length - 4}</span>{/if}</div>{/if}
        <p class="preview-about">{about || 'Seu texto sobre o trabalho aparecerá aqui.'}</p>
        <p class="preview-footnote">{professionalStatus === 'approved' && !versionId ? 'Versão pública aprovada' : 'Prévia privada · ainda não publicada'}</p>
      </article>
    </aside>
    </div>
    {#if versionId}
      <section class="documents">
        <h2>Documentos profissionais</h2>
        <p>Comece pelo tipo de documento exigido para sua área. A foto profissional é separada e não substitui a comprovação. PDFs, JPGs ou PNGs de até 8 MB ficam privados e só a equipe autorizada pode acessá-los.</p>
        {#if selectedRule?.required_document_any_of?.length}<p class="hint" role="note">Envie ao menos uma destas comprovações: {selectedRule.required_document_any_of.map((item) => ({diploma:'diploma ou formação',professional_registration:'registro profissional',specialty_certificate:'certificado ou título',other:'outra evidência documental'} as Record<string,string>)[item] ?? item).join(', ')}. A equipe verificará manualmente qual via se aplica.</p>{/if}
        {#if selectedRule?.required_document_types?.length}<p class="hint" role="note">Documentos obrigatórios: {selectedRule.required_document_types.map((item) => ({diploma:'diploma ou formação',professional_registration:'registro profissional',specialty_certificate:'certificado ou título',other:'outra evidência documental'} as Record<string,string>)[item] ?? item).join(', ')}.</p>{/if}
        <form class="upload" onsubmit={uploadDocument}>
          <label>Tipo de documento<select bind:value={documentType} required><option value="" disabled>Selecione o tipo correto</option><option value="professional_registration">Registro profissional ou documento do órgão competente</option><option value="diploma">Diploma ou formação</option><option value="specialty_certificate">Título ou habilitação</option><option value="profile_photo">Foto profissional pública</option><option value="other">Outra comprovação profissional</option></select></label>
          <label>Escolha um documento<input bind:this={fileInput} type="file" accept={documentType === 'profile_photo' ? 'image/jpeg,image/png' : 'application/pdf,image/jpeg,image/png'} required /></label>
          <button disabled={uploading || saving || submitting}>{uploading ? 'Enviando…' : 'Enviar documento'}</button>
        </form>
        {#if documents.length}
          <ul>{#each documents as document}
            <li><span>{({ diploma: 'Diploma ou formação', professional_registration: 'Registro profissional ou documento do órgão competente', specialty_certificate: 'Título ou habilitação', profile_photo: 'Foto profissional pública', other: 'Outra comprovação profissional' } as Record<string, string>)[document.document_type] ?? 'Documento'} · {document.media_type} · {(document.size_bytes / 1024).toFixed(0)} KB · {document.scan_status === 'clean' ? 'Verificado' : document.scan_status === 'rejected' ? 'Rejeitado pela verificação' : 'Em quarentena'}{document.reused_from_approved_version ? ' · mantido da versão aprovada' : ''}</span>{#if !document.reused_from_approved_version}<button class="remove" type="button" disabled={submitting || uploading || saving} onclick={() => deleteDocument(document.document_id)}>Remover</button>{/if}</li>
          {/each}</ul>
        {:else}<p class="empty">Nenhum documento enviado para este rascunho.</p>{/if}
        {#if dirty}<p class="hint" role="status">Você alterou o perfil. Salve o rascunho antes de enviar para avaliação.</p>{/if}
        <button class="submit" type="button" disabled={submitting || saving || uploading || dirty || !documents.length || documents.some((doc) => doc.scan_status !== 'clean')} onclick={submitForReview}>{submitting ? 'Enviando…' : 'Enviar perfil para avaliação humana'}</button>
        {#if !documents.length}<p class="hint" role="status">Envie ao menos um documento profissional e aguarde a verificação para liberar o envio à equipe.</p>{:else if documents.some((doc) => doc.scan_status !== 'clean')}<p class="hint" role="status">O envio à equipe fica bloqueado até que todos os arquivos passem pela verificação antivírus.</p>{/if}
      </section>
    {/if}
    {/if}
    {#if reviewStatus === 'pending_review'}<p class="review-state">Seu perfil está aguardando avaliação humana da equipe Vivaion.</p>{:else if reviewStatus === 'changes_requested'}<p class="review-state">A equipe Vivaion solicitou ajustes: {reviewReason}</p>{:else if reviewStatus === 'approved' || reviewStatus === 'rejected' || reviewStatus === 'suspended'}<p class="review-state">Situação profissional: {reviewStatus === 'approved' ? 'aprovado' : reviewStatus === 'rejected' ? 'reprovado' : 'suspenso'}.</p>{/if}
    <section class="student-seals" aria-labelledby="student-link-heading">
      <h2 id="student-link-heading">Vínculo com a Vivaion</h2>
      <p>Se sua conta Conecta foi criada antes de participar pelo Student, informe seu CPF para permitir a correspondência segura. O número não é armazenado: o Conecta guarda apenas uma impressão criptográfica e não a exibe no perfil.</p>
      <form onsubmit={linkStudentIdentity}>
        <label>CPF<input bind:value={cpfInput} type="text" inputmode="numeric" autocomplete="off" required minlength="11" maxlength="20" /></label>
        <button type="submit" disabled={cpfLinking}>{cpfLinking ? 'Protegendo vínculo…' : 'Registrar vínculo Vivaion'}</button>
      </form>
      {#if cpfLinkMessage}<p class={cpfLinkFailed ? 'alert' : 'success'} role={cpfLinkFailed ? 'alert' : 'status'}>{cpfLinkMessage}</p>{/if}
    </section>
    {#if professionalStatus === 'approved'}
      <section class="student-seals" aria-labelledby="service-review-heading">
        <h2 id="service-review-heading">Avaliação de atendimento</h2>
        <p>Depois de concluir um atendimento, gere um convite de uso único para o cliente avaliar com estrelas. O cliente confirma o e-mail; a equipe Vivaion modera. A avaliação não fica pública.</p>
        <button type="button" onclick={createReviewInvitation} disabled={creatingReviewInvite}>{creatingReviewInvite ? 'Criando link…' : 'Confirmar atendimento e gerar link'}</button>
        {#if reviewInviteUrl}<label>Link de uso único<input readonly value={reviewInviteUrl} aria-label="Link de avaliação do atendimento" /></label><button type="button" onclick={copyReviewInvitation}>Copiar link de avaliação</button>{/if}
        {#if reviewInviteMessage}<p class="success" role="status">{reviewInviteMessage}</p>{/if}
      </section>
    {/if}
    {#if referralUrl}
      <section class="student-seals" aria-labelledby="referral-heading">
        <h2 id="referral-heading">Convide alguém para o Conecta</h2>
        <p>Compartilhe seu link. A indicação só conta quando a nova pessoa cria a conta e confirma o e-mail.</p>
        <label>Seu link de indicação<input readonly value={referralUrl} aria-label="Seu link de indicação" /></label>
        <button type="button" onclick={copyReferralLink}>Copiar link</button>
        {#if referralMessage}<p class="success" role="status">{referralMessage}</p>{/if}
      </section>
    {/if}
    {#if accessSeals.length || completionSeals.length}
      <section class="student-seals" aria-labelledby="student-seals-heading">
        <h2 id="student-seals-heading">Seus vínculos Vivaion</h2>
        <p>O selo de acesso indica um produto liberado. O selo de conclusão só aparece quando o Student registra a conclusão acadêmica.</p>
        {#if accessSeals.length}<h3>Acesso a produtos</h3><ul>{#each accessSeals as seal}<li><strong>{productNatureLabel(seal.nature)}</strong><span>Acesso liberado em {new Date(seal.access_released_at).toLocaleDateString('pt-BR')} · {seal.benefit_months} meses de benefício</span></li>{/each}</ul>{/if}
        {#if completionSeals.length}<h3>Conclusões acadêmicas</h3><ul>{#each completionSeals as seal}<li><strong>{productNatureLabel(seal.nature)} concluído</strong><span>Conclusão registrada em {new Date(seal.completed_at).toLocaleDateString('pt-BR')}</span></li>{/each}</ul>{/if}
      </section>
    {/if}
  {/if}
</main>
<footer>VIVAION <strong>conecta.</strong></footer>
<style>
 .consent{display:flex;align-items:flex-start;gap:10px;font-weight:500;line-height:1.5}.consent input{width:18px;height:18px;flex:0 0 18px;margin:2px 0 0}.option-group{display:grid;gap:10px}.option-group>strong{font-size:13px;color:#334e5e}
 .stepper{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;padding:0;background:transparent;border:0}.stepper button{height:auto;min-height:56px;padding:9px;background:#f3f6f6;color:#526b78;border:1px solid #dfe6e5;display:grid;gap:3px;text-align:left;font-size:12px}.stepper button span{font-size:10px;font-weight:500}.stepper button.current{background:#e9f1f4;border-color:#39728c;color:var(--color-vivaion-navy)}.stepper button.complete{background:#edf6ef;color:#245937}.step-caption{margin:-8px 0 0;color:#536671;font-size:12px}.editor-step{display:grid;gap:19px}.editor-step h2{margin:0;color:var(--color-vivaion-navy);font-size:21px}.step-actions{display:flex;justify-content:flex-end;gap:10px}.step-actions button{min-width:160px;padding:0 18px}.step-actions .secondary{background:#fff;color:var(--color-vivaion-navy);border:1px solid #cbd2d6}.registry-fields{border:1px solid #dfe6e5;border-radius:10px;padding:16px;display:grid;gap:14px}.registry-fields legend{font-weight:750;color:var(--color-vivaion-navy);padding:0 6px}.registry-fields>p{margin:0}.top-line{height:18px;background:var(--color-vivaion-navy)}header{max-width:1120px;margin:auto;padding:24px 26px;display:flex;align-items:center;justify-content:space-between}.brand{display:flex;gap:9px;align-items:center;text-decoration:none;color:var(--color-vivaion-navy)}.brand img{object-fit:contain}.brand span{display:grid}.brand small{font-size:9px;font-weight:800;letter-spacing:.24em}.brand strong{font-size:23px;letter-spacing:-.06em}.brand strong span,footer strong{color:var(--color-vivaion-orange)}nav{display:flex;align-items:center;gap:22px}nav a,.logout{color:#31556d;text-decoration:none;font-size:14px;font-weight:650}.logout{border:0;background:none;padding:8px 0;cursor:pointer;font-family:inherit}main{max-width:1180px;margin:35px auto 80px;padding:0 22px}.intro .eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}.intro h1{font-size:clamp(38px,8vw,60px);letter-spacing:-.06em;line-height:1;color:var(--color-vivaion-navy);margin:14px 0}.intro>p:last-child{color:#536671;line-height:1.6}.private-note{display:flex;gap:13px;padding:17px 19px;background:#fff2df;border:1px solid #f4dfc3;border-radius:10px;margin:27px 0 30px;color:#664c30}.private-note>span{font-size:22px;color:#bc7841}.private-note p{margin:0;font-size:13px;line-height:1.55}.private-note strong{color:#46351f}form{background:white;border:1px solid #e8e5dc;border-radius:14px;padding:clamp(20px,5vw,34px);display:grid;gap:19px}.documents{background:white;border:1px solid #e8e5dc;border-radius:14px;padding:clamp(20px,5vw,34px);margin-top:22px}.documents h2{margin:0 0 8px;color:var(--color-vivaion-navy);font-size:23px}.documents>p{color:#536671;line-height:1.55;font-size:13px}.documents .upload{border:0;padding:15px 0;display:grid;grid-template-columns:1fr auto;align-items:end;gap:12px}.upload input{height:auto;padding:11px}.documents .upload button,.documents .submit{padding:0 18px}.documents ul{list-style:none;padding:0;margin:8px 0 18px}.documents li{display:flex;gap:12px;align-items:center;justify-content:space-between;padding:12px 0;border-top:1px solid #edf0ed;font-size:12px}.documents .remove{height:auto;background:none;color:#8a4022;border:1px solid #ead0c2;padding:7px 10px}.documents .submit{width:100%}.hint,.empty,.review-state{font-size:12px;color:#65747c}.review-state{padding:13px;background:#edf6ef;border-radius:8px}.student-seals{background:white;border:1px solid #e8e5dc;border-radius:14px;padding:clamp(20px,5vw,34px);margin-top:22px}.student-seals h2{margin:0;color:var(--color-vivaion-navy);font-size:23px}.student-seals h3{margin:22px 0 8px;color:#31556d;font-size:15px}.student-seals>p,.student-seals li span{font-size:13px;color:#65747c;line-height:1.5}.student-seals ul{list-style:none;padding:0;margin:8px 0}.student-seals li{display:grid;gap:4px;padding:12px 0;border-top:1px solid #edf0ed}.student-seals li strong{color:#334e5e}label{display:grid;gap:8px;font-size:13px;font-weight:700;color:#334e5e}input,select,textarea{width:100%;border:1px solid #cbd2d6;border-radius:7px;padding:12px;color:#102530;background:white;font:inherit}input,select{height:47px;padding-top:0;padding-bottom:0}textarea{resize:vertical;line-height:1.55}label small{font-weight:400;color:#697984}.row{display:grid;grid-template-columns:1fr 115px;gap:15px}.count{margin:-14px 0 0;text-align:right;font-size:11px;color:#72808a}button{height:49px;border:0;border-radius:7px;background:var(--color-vivaion-navy);color:white;font-weight:750;cursor:pointer}button:disabled{opacity:.65}.alert,.success{padding:13px;border-radius:8px;font-size:13px;line-height:1.5}.alert{background:#fff1e8;color:#803d16}.success{background:#edf6ef;color:#245937}.status{color:#536671}.editor-grid{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(280px,.8fr);gap:20px;align-items:start}.profile-preview{position:sticky;top:18px}.profile-preview>.eyebrow{font-size:10px;font-weight:800;letter-spacing:.18em;color:#39728c}.preview-card{background:#fff;border:1px solid #e8e5dc;border-radius:14px;padding:22px;box-shadow:0 10px 28px #1025300a}.preview-avatar,.preview-photo{width:64px;height:64px;border-radius:50%;object-fit:cover}.preview-avatar{display:grid;place-items:center;background:#eaf3ef;color:var(--color-vivaion-navy);font-size:25px;font-weight:800}.preview-profession{font-size:12px;color:#39728c;font-weight:750}.preview-card h2{font-size:23px;color:var(--color-vivaion-navy);margin:8px 0}.preview-headline{font-weight:650;color:#39576a}.preview-location,.preview-small{font-size:13px;color:#65747c}.accepting{display:inline-block;background:#edf6ef;color:#245937;border-radius:99px;padding:6px 10px;font-size:12px}.preview-chips{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}.preview-chips span{background:#f3f6f6;border-radius:99px;padding:5px 9px;font-size:11px;color:#34566a}.preview-about{white-space:pre-line;font-size:13px;line-height:1.55;color:#4f616b}.preview-footnote{border-top:1px solid #edf0ed;padding-top:12px;font-size:11px;color:#7a858c}.preview-toggle{display:none}footer{max-width:1120px;margin:auto;padding:20px 26px;color:#61717b;font-size:12px}footer strong{color:var(--color-vivaion-navy)}@media(max-width:850px){.editor-grid{grid-template-columns:1fr}.profile-preview{position:static;display:none}.profile-preview.open{display:block}.preview-toggle{display:block;width:100%;margin:0 0 12px;background:#fff;color:var(--color-vivaion-navy);border:1px solid #cbd2d6}}@media(max-width:550px){.stepper{grid-template-columns:repeat(2,minmax(0,1fr))}.step-actions{flex-direction:column-reverse}.step-actions button{width:100%}header{padding:18px 20px}nav{gap:12px}nav a{font-size:12px}.row{grid-template-columns:1fr 90px}main{margin-top:25px}.documents .upload{grid-template-columns:1fr}.documents li{align-items:flex-start;flex-direction:column}}
</style>
