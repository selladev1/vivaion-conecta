# CONFIRMAÇÃO PÓS-DEPLOY HML — 29/11/2026 15:15 UTC

- Release do Product HML: `e4a7a23e9c609b88350dea141a74ed9e20c4f6f1`, diretório ativo `releases/e4a7a23`; manifesto contém 467 entradas e todas as somas SHA-256 conferem.
- API health e readiness: 200; página do editor por vhost local TLS/SNI: 200; endpoint privado sem sessão: 401. Revisão Alembic ativa `0041_profile_document_reuse`.
- Dashboard institucional HML: página 200; BFF 200; rotas administrativas sem autenticação 401. Os serviços do Product API, Web, Dashboard BFF, relay Eduzz e Student sidecar estão ativos. Timers de outbox, avisos e sincronização de assinatura ativos.
- Banco HML consultado somente por agregados: uma assinatura Eduzz ativa, um pagamento Eduzz pago, uma tentativa de checkout ativa; um evento Eduzz processado; 45 eventos Student processados e um Student ignorado; não há operação de pausa/retomada pendente registrada. Não foram lidos nomes, e-mails, CPF ou dados de documentos.
- Busca pública HML sem filtros retorna um perfil publicado. A política comercial ativa confirma R$ 9,90/mês e carência de 60 dias.
- Backup pré-release criado em `/var/backups/vivaion-conecta/hml/pre-profile-steps-20261129.dump`, proprietário root, modo `0600`, 324.642 bytes. `pg_restore --list` validou a estrutura e SHA-256 é `f963b0b96bdc0b28e837483a00435f3858fa1735a61cc2b3dba9e858e2ab3f53`. Não foi executada restauração.
- A release não alterou Student, checkout da plataforma, DNS nem produção; não houve nova cobrança, cancelamento, pausa ou estorno.

---

# ATUALIZAÇÃO DE CONTINUIDADE — 29/11/2026 · experiência profissional em etapas

## Implementação preparada para HML

- O editor profissional agora conduz o usuário por quatro etapas: identificação e registro, atendimento e busca, apresentação/formação, e contato/autorizações.
- A validação bloqueia o avanço somente pelos campos obrigatórios da etapa visível; as etapas anteriores podem ser revisitadas sem perder o que foi digitado.
- Os campos de conselho, número e UF ficam obrigatórios conforme as regras da profissão; títulos adicionais permanecem separados e não se tornam requisito geral.
- A prévia continua sincronizada no desktop e pode ser aberta/fechada no celular. O salvamento ainda mantém a versão privada até envio e aprovação humana.
- A seção documental continua depois de salvar: escolhe tipo explicitamente, valida tamanho e tipo, atualiza a lista após envio, limpa o input em sucesso, informa quarentena/estado e permite remover documento do rascunho. Referências herdadas da versão aprovada continuam protegidas.

## Verificações locais

- Product API: `332 passed, 2 skipped`; `compileall` e `git diff --check` passaram.
- Frontend: `svelte-check` sem erros/avisos, `npm test` 4/4, build concluído e Playwright 9/9. Playwright usa o Google Chrome já instalado no host; os testes bloqueiam chamadas externas e simulam as APIs.
- Browser coverage inclui erro de validação da etapa, navegação, preservação do perfil já aprovado, prévia móvel em 390 px sem overflow horizontal, upload, refresh da lista, remoção e resposta 415.

## Pendências que não podem ser fechadas por código isolado

- A Eduzz exige pausa manual da assinatura no MyEduzz; a equipe precisa confirmar a operação pelo painel/API de leitura. Não foi feita nova cobrança, suspensão, cancelamento nem estorno.
- O Client Secret Eduzz exposto anteriormente deve ser substituído pelo responsável no painel de aplicações do provedor; a VPS usa o arquivo HML root-only existente. Remover agora o segredo válido sem um substituto interromperia a leitura da integração.
- A equipe ainda precisa aprovar formalmente retenção/exclusão de documentos, política de privacidade, critérios de anúncio por conselho e processo de revisão. O código mantém documentos privados e acesso auditável, mas não inventa prazo legal de retenção.
- O backup de recuperação do Conecta é verificado por ferramenta isolada, mas não foi encontrado um timer de backup automático dedicado do banco HML. Será criado e validado um backup pontual antes do deploy desta versão; desenhar a rotina recorrente requer aceite operacional.
- O domínio oficial, credenciais de produção, política comercial final e aceite de piloto seguem separados. Este ciclo publica apenas no HML.

---

# ATUALIZAÇÃO DA CONTINUIDADE — 29/11/2026

## Editor do profissional e preservação da versão publicada

Foi corrigido o caso em que uma conta profissional já aprovada abria o formulário em branco. `GET /api/v1/professionals/draft` agora devolve a versão aprovada como base de edição, sem fornecer um ID gravável. O primeiro salvamento cria uma versão nova; a versão aprovada continua sendo a pública até que a equipe aprove a revisão.

Documentos verificados e limpos da versão aprovada são reutilizados por referência imutável na nova versão. Os arquivos privados e seus registros originais não são movidos, copiados ou tornados públicos. Documentos em quarentena/rejeitados não são reaproveitados. A submissão inclui documentos diretos e referenciados; quando a equipe pede correções, os mesmos documentos continuam disponíveis. A foto pública segue condicionada a consentimento, aprovação da versão, antivírus e demais gates existentes.

O editor agora mostra uma prévia atualizada em tempo real no desktop e um botão para abrir/fechar a prévia em telas móveis. A prévia não publica dados e indica se está exibindo a versão aprovada ou um rascunho privado. A seleção do tipo de documento exige escolha explícita, evitando envio silencioso para uma categoria incorreta.

## Mudanças

- Nova migração Alembic `0041_profile_document_reuse`, com FK para versão e documento, chave primária composta e remoção de referências em cascata apenas quando a versão é eliminada.
- Serviço de rascunho devolve a versão aprovada como base e vincula somente documentos limpos ao criar a próxima versão.
- Status, fila administrativa, submissão e validação de aprovação incluem documentos reutilizados.
- Submissão mantém os documentos da versão pública anterior intactos: arquivos novos são associados à versão em revisão; arquivos reutilizados permanecem em suas versões de origem e são referenciados pela versão em revisão.
- Interface responsiva e prévia em tempo real; botão de remover não aparece para evidências reutilizadas.
- Testes de unidade cobrem hidratação, preservação da versão pública e exclusão de documentos em quarentena da reutilização. Novo teste de navegador sintético cobre a edição de um perfil aprovado.

## Validação antes da publicação

- Python: `332 passed, 2 skipped` na suíte completa; os testes específicos após a última asserção adicional passaram (`46 passed`).
- Frontend: `npm test` (4 testes), `npm run check` (0 erros/avisos) e `npm run build` passaram.
- Navegador Chromium local, sem tráfego externo: `8 passed`, incluindo pré-preenchimento do perfil aprovado, prévia, salvamento e reaproveitamento visual de documento.
- `compileall` e `git diff --check` passaram.
- Alembic aponta uma única cabeça: `0041_profile_document_reuse`, dependente da cabeça anterior `0040_course_topics`.

## Pendências operacionais

Esta atualização não executa cobrança, estorno, suspensão ou reativação na Eduzz. Os cenários de cobrança, eventos repetidos, estornos, créditos pagos, carência, avisos e benefícios têm cobertura sintética nos testes existentes; uma nova cobrança ou mutação real da assinatura não é necessária para a correção do perfil. O usuário já confirmou anteriormente uma compra de homologação paga. A reconciliação real fica associada àquela transação e deve ser conferida no painel HML após a publicação.

A atualização está restrita ao Conecta Product HML. Não publicar no domínio oficial, não alterar Dashboard institucional fora do release Conecta já ativo, não mexer no Student ou em serviços de produção. Registrar aqui o release e as verificações pós-deploy depois da publicação.

---

# ATUALIZAÇÃO DE HOMOLOGAÇÃO — 22/11/2026

Este adendo prevalece sobre o estado histórico de 20/11 descrito abaixo. O objetivo continua sendo Conecta HML integrado e administrável; **não declarar lançamento oficial** até concluir os itens externos desta atualização.

## Estado técnico observado nesta data

- Conecta Product HML ativo em `6b31ab8`; Dashboard BFF/UI HML em `d7e705f`; banco PostgreSQL na revisão Alembic `0034_dashboard_reviewer_links`.
- `/api/v1/readyz` responde `ready` e `schema_current=true`; `/admin-dashboard/` responde HTTP 200; BFF responde `{ok:true, environment:"conecta-hml"}`. Rotas admin anônimas respondem 401, como esperado.
- Student HML (portal, API e banco) está saudável. Timers HML de e-mail, sincronização de assinatura e avisos estão habilitados; últimas execuções observadas com exit 0. A fila de e-mail não tinha retries ou dead letters no ciclo verificado.
- O módulo “Vivaion Conecta” no Dashboard institucional inclui o painel completo e “Acesso de revisores”. Release estático ativo: `ui-conecta-reviewer-links-394704e3`, commit `394704e30592d0493037c1d1b9116365c4122f0c`, `dirty=false`; release anterior preservado em `current-ui.rollback-conecta-reviewer-links-20261122`. Nenhum backend/PM2 da plataforma foi reiniciado.
- Regras HML consultadas: benefícios Student 3/6/12 meses conforme natureza; outras naturezas 3 meses; mensalidade R$ 9,90, carência 60 dias e pausa durante benefício; pontos publicados para indicação (1), avaliação enviada (2) e avaliação recebida (1 por estrela), com marcos de indicação 5/10/20/50/100.
- Requisitos profissionais versionados e ativos para 14 categorias; os documentos ficam sob revisão humana. Não há perfil aprovado no HML: há um perfil pendente, uma versão ainda em rascunho e um documento com antivírus limpo.
- Banco HML sem vínculo de revisor cadastrado, sem assinaturas/pagamentos Appmax. Há 2 vínculos Student ativos e 4 conclusões históricas; os 2 benefícios de produto estão revogados. Um evento ficou ignorado com razão `no_active_student_link`; aguarda evento oficial posterior ao consentimento válido.
- Domínio oficial `conecta.vivaion.com.br` não resolve no DNS atual. O vhost HML segue isolado e com TLS local válido.

## Verificações executadas

- Python: 242 testes passaram; os 2 testes de concorrência foram repetidos em PostgreSQL 17 sintético, socket exclusivo `/tmp/conecta-pg-socket`, banco `conecta_workspace_pgconcurrency`: **2 passaram**. Cluster, banco, socket e arquivos temporários foram encerrados e removidos.
- Python `compileall`: exit 0.
- Svelte check: 0 erros e 0 avisos; testes Node: 4 passaram.
- Build do Dashboard institucional: exit 0; os avisos do Vite são de chunk grande/importação compartilhada, sem erro de compilação.
- Nenhuma linha com CPF, endereço de e-mail ou conteúdo de documento foi consultada no relatório do banco; somente contagens agregadas.

## Ações externas restantes

1. **Consentimento Student:** titular da conta de teste precisa atualizar a autorização Student HML para a versão vigente. Depois, conferir no Dashboard Conecta a entrega do evento e o backfill histórico; não forçar o evento ignorado manualmente.
2. **Profissional e equipe revisora:** titular do perfil deve enviar o rascunho para avaliação. Um operador autorizado, com MFA recente e sem conflito de interesse, deve vincular sua própria identidade Conecta em “Acesso de revisores” e a equipe deve verificar os documentos/registro e decidir. Não aprovar o próprio perfil.
3. **Appmax:** responsável pela conta deve fornecer/configurar credenciais de sandbox em arquivo protegido na VPS, nunca no chat. Depois, executar homologação ponta a ponta de checkout, pagamento, pausa/retomada, estorno e chargeback.
4. **DNS oficial:** responsável pelo DNS deve apontar `conecta.vivaion.com.br` para a VPS. Quando propagar, preparar e testar vhost e certificado oficial; até lá, operar somente em HML.

As três primeiras ações destravam testes reais de integração e revisão; a quarta é a migração final para o domínio oficial. Produção não foi alterada nesta etapa.

---

# RELATÓRIO ATUAL DE CONTINUIDADE — VIVAION CONECTA (20/11/2026)

**Workspace único:** `chat-conecta-hml-0df1072`
**Branch:** `chat-mcp/conecta-hml-0df1072`
**Commit inicial desta missão:** `0aed0ca1fea37acb0cb3817bbc08d0b778462f98`
**Commit do código entregue nesta missão:** `9fb6f55e6022c1f44543800f12a21b9119a86bc8`
**Histórico anterior:** `0df1072e1fad5df55b141ae2023ca83447c234a0` → `0ecc73d5784c56a6a771ada23e94038a65f9c7ee` → `0aed0ca1fea37acb0cb3817bbc08d0b778462f98`.
**Estado:** pronto para **continuidade da integração e novos ensaios controlados**, não para publicação ou homologação final. **Nenhum HML ou produção foi tocado.**

## 1. Resumo executivo da etapa atual

A continuação foi executada **no mesmo workspace**, sem criar worktree nem importar código de VPS. No começo, `workspace_git_status` confirmou `head=0aed0ca1fea37acb0cb3817bbc08d0b778462f98`, branch esperada e o relatório prévio como único arquivo untracked. O relatório anterior foi preservado integralmente abaixo como apêndice histórico; esta seção superior prevalece para o novo estado.

Foram corrigidos **três defeitos concretos reproduzidos antes da correção** e ampliadas as APIs de administração:

1. Dois créditos de mensalidade com pedidos originais distintos eram agendados em paralelo, e o sistema utilizava o maior vencimento. Exemplo com 30 dias de gratuidade + 20 e 30 dias pagos: o cálculo errado retornava 60 dias, perdendo 20. Além disso, pedidos com períodos pagos de origem sobrepostos podiam duplicar concessões. Agora, créditos independentes são consumidos serialmente por ordem cronológica da evidência original; períodos de pedidos sobrepostos vão para revisão financeira, sem conceder ou descartar automaticamente. O gateway não foi consultado e a retomada automática segue bloqueada.
2. Um usuário local com papel de avaliador conseguia aprovar o próprio perfil. Agora `decide_profile_version` bloqueia autoaprovação; decisões assinadas do Dashboard sobre perfis ou avaliações exigem identidade Conecta verificada do operador **dentro do HMAC**. Autoavaliação/moderação por envolvido também é recusada, sem lançar pontos. O microfrontend/BFF institucional não está neste workspace e **precisa ser atualizado em conjunto**; sem o novo cabeçalho, a decisão falha fechada.
3. Na retirada de consentimento Student, a afiliação era inativada antes de a rotina de produtos revogar seus créditos; a rotina via a afiliação já inativa e ignorava a revogação, deixando compras `active` que poderiam voltar a dar isenção num opt-in posterior. Agora há uma revogação por produto, auditada e com preservação do tempo já consumido, **antes** do fechamento da afiliação. Um novo opt-in legítimo não reabre produtos anteriores e recupera de forma conservadora linhas legadas afetadas. Certificados/conclusões históricas permanecem separados e preservados.

Também foram adicionados filtros server-side paginados de profissão/situação/visibilidade para profissionais (`GET /api/v1/admin/professionals`) e profissão/paginação para a fila (`GET /api/v1/admin/reviews`). Filtros inválidos geram 422; `publicly_visible` é calculado pelos gates reais de publicação, não somente por aprovação.

## 2. Commit e arquivos alterados

O commit de código desta missão é:

```text
9fb6f55e6022c1f44543800f12a21b9119a86bc8
fix(conecta): serialize paid credits and protect Student and admin decisions
19 arquivos, 995 inserções e 89 remoções
```

Arquivos versionados no commit:

```text
app/product_app.py
app/services/appmax_api.py
app/services/paid_balance.py
app/services/professionals.py
app/services/student_benefits.py
app/services/subscription_sync.py
docs/CONTRATO_DASHBOARD_CONECTA.md
docs/HOMOLOGACAO_E_MIGRACAO_CONECTA.md
docs/SALDO_PAGO_APPMAX.md
docs/architecture/conclusoes-historicas-student-conecta.md
tests/test_api_integrity_regressions.py
tests/test_appmax_webhook_regressions.py
tests/test_dashboard_admin_api.py
tests/test_paid_balance_ledger.py
tests/test_paid_balance_postgres_concurrency.py
tests/test_professionals_persistence.py
tests/test_student_gamification_regressions.py
tests/test_subscription_worker_regressions.py
tools/process_subscription_sync.py
```

O documento `docs/RELATORIO_CONTINUIDADE_CODEX.md` é a entrega documental desta etapa. Ele deve constar como um commit adicional de documentação, separado do commit do código; confira a HEAD final com `workspace_git_status` ou `git log -1` porque o commit que contém o próprio relatório só é conhecido **depois** da gravação do documento. Não alterar a branch nem fazer push.

## 3. Resultado real dos gates executados

| Verificação | Resultado observado | Natureza |
|---|---|---|
| `./.wheel-env-check/bin/python -m pytest -q -p no:cacheprovider tests` com `CONECTA_TEST_LOCAL_PG_URL` apontando apenas ao socket do PostgreSQL sintético | **243 passed, 1 warning in 21.95s**, exit 0 | Suíte completa, inclusive 2 testes de concorrência PostgreSQL |
| `./.wheel-env-check/bin/python -m compileall -q app tools alembic` | Exit 0 | Compilação Python |
| `bash -n ops/deploy-product-hml.sh` | Exit 0 | **Somente análise sintática**, sem executar deploy |
| `git diff --check` / `git diff --cached --check` | Exit 0 | Higiene de alterações |
| `npm --prefix web run check` | 0 erros e 0 avisos | SvelteKit/TypeScript |
| `npm --prefix web test` | **4 passed, 0 failed** | Testes Node |
| `npm --prefix web run build` | Exit 0; client, SSR e adapter-node concluídos | Artefato local sem publicação |
| `npm --prefix web run test:browser` | **6 passed, 0 failed** | Chromium local com APIs/SDK de pagamento simuladas; requisições externas bloqueadas |
| `tests/test_paid_balance_postgres_concurrency.py` com PostgreSQL sintético por socket Unix | **2 passed in 0.80s** | Duas transações competindo por snapshot; duas reconciliações competindo por agenda FIFO |
| `alembic upgrade head → downgrade 0032 → upgrade head`, banco UTF8 vazio | **`0033_paid_cycle_credit (head)`** | Roundtrip PostgreSQL 16 local |
| Downgrade `0033 → 0032` no banco com créditos sintéticos | **Recusado corretamente**: `Paid credit history exists: preserve ledger and use application rollback`; head permaneceu 0033 | Proteção do ledger e dados |
| Encerramento PostgreSQL local | `server stopped`, exit 0 | Nenhum cluster de teste ativo |

O aviso do pytest é a depreciação de `anyio.abc.BlockingPortal` no TestClient da Starlette. Toda prova de Appmax aqui é **local/simulada**. Não houve transação, confirmação financeira, webhook, consentimento ou conta real. O teste concorrente usa nome de banco que começa com `conecta_workspace_`, socket exclusivo `/tmp/conecta-pg-socket`, porta 55432; sem esta URL validada, os 2 testes são ignorados com skip, para impedir conexão acidental a HML.

**Falhas reproduzidas como parte do desenvolvimento:** quatro casos de créditos múltiplos inicialmente falharam (prazos perdidos e sobreposição não bloqueada); um teste de autoaprovação local inicialmente falhou; um teste de revogação Student mostrou produto ainda ativo após revoke. Após os patches e os testes incrementais, a suíte completa passou. O teste novo de webhook ambíguo e os casos de moderação assinada/local também passaram. Ajustes de ambiente/teste (regex de erro capitalizado, chave sintética de evento, expectativa de autorização 401/403) foram corrigidos antes da consolidação.

## 4. Semântica financeira e limitações importantes

- Múltiplos ciclos pagos independentes são enfileirados em FIFO e preservam a **soma** dos segundos ainda utilizáveis; eventos repetidos não criam pagamento novo, e a agenda não permite dois créditos ativos contarem o mesmo segundo.
- Pagamentos com **períodos de serviço originais sobrepostos** não são automaticamente declarados legítimos nem duplicados: `PaidBalanceReviewRequired` coloca a operação em `review` (`paid_credit_sources_require_review`) sem perder o evento Student. No callback financeiro, a divergência permanece como evento `received` para revisão sem acesso inventado.
- Se janelas locais já foram consumidas de maneira sobreposta por código antigo, é necessário conciliar com evidência; não reescrever créditos passados presumindo quem consumiu quais dias.
- Pausa/retomada da Appmax e horário real de próxima cobrança **não** foram homologados, portanto `CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED` continua inativo por padrão. Resposta perdida do provedor/ativação já observada como `active` demanda revisão para evitar repetição de alteração remota; não deduzir efeito financeiro.
- **Limite ainda aberto:** o algoritmo calcula créditos legítimos já registrados, mas não possui uma via homologada para transformar um **segundo pagamento remoto recebido durante pausa** em crédito; isso pode ser cobrança indevida, não direito novo automático. Exigir reconsulta autenticada, política financeira e aceite da Appmax antes de implementar a importação de saldo adicional.
- Não houve alterações na migração histórica 0033 nesta missão. A sua revisão/rollback em PostgreSQL local foi repetida; se o esquema real de HML divergir, nova migração incremental específica e ensaio com backup são obrigatórios.

## 5. Administração: contrato que precisa ser implementado no Dashboard institucional

O repositório existente contém o receptor FastAPI e frontend SvelteKit Conecta, **não** o BFF React ou a sessão institucional. Não foi possível integrar esse front sem editar outro workspace/repositório, o que não está autorizado. O contrato está em `docs/CONTRATO_DASHBOARD_CONECTA.md`.

Para `POST /api/v1/admin/reviews/decision` e `POST /api/v1/admin/service-reviews/decision`, o BFF precisa:

1. Validar operador ativo, papel, escopo e MFA recente na sessão institucional.
2. Resolver de forma confiável seu vínculo com conta Conecta e distinguir `UUID` verdadeiro de ausência **comprovada** (`unlinked`). Não usar `unlinked` em falha de consulta/ambiguidade.
3. Assinar o corpo e os sete itens usuais do contrato, **mais** a linha canônica `reviewer_conecta_account=<UUID|unlinked>`; transmitir também `X-Conecta-Dashboard-Reviewer-Conecta-Account`. O browser nunca escolhe a identidade.
4. Confirmar que operador não está revisando próprio perfil, nem moderando avaliação que enviou/recebeu. A API Conecta recusa os casos conhecidos; a integridade do vínculo institucional é responsabilidade do BFF. Mudança de escopo/identity/replay deve falhar.
5. Consumir as filas filtradas/paginadas e distinguir `approved` de `publicly_visible`. Exibir saldos pagos FIFO, anomalias de ciclo, webhook `received`, créditos e eventos auditáveis. Resolução financeira não pode ser substituída por mudar manualmente o status.

**Quebra de compatibilidade planejada:** até a atualização conjunta do BFF, as duas decisões administrativas assinadas **falham fechadas** por falta do novo cabeçalho. Não publicar o receptor isoladamente sem preparar o BFF, testes 401/403/409 e rollback.

## 6. Student: regras e integração que ainda precisam de validação oficial

A retirada de consentimento assinada e atual revoga todos os produtos elegíveis, com `StudentBenefitLedgerEntry` por referência e compensações dos selos, **antes** de inativar `StudentAffiliation`. Revogação com timestamp antigo não sobrescreve decisão de consentimento posterior; uma linha de produto com atualização posterior ao momento da revogação não continua concedendo mensalidade. O re-opt-in novo não restaura os produtos antigos; somente evento oficial válido, posterior e com condições correspondentes, pode restabelecer compra.

Históricos de conclusão/certificação não são apagados nem convertidos em benefício de acesso atual; pontos e selos devem seguir regras versionadas publicadas. CPF cru não é enviado nem foi acessado em nenhum teste; o vínculo de CPF/tenant e a veracidade do emissor Student permanecem **fora** deste repositório. A homologação com consentimento real v4/backfill v7, certificado, outbox e identidade legada exige repositório/emissor oficial, tenant de teste e consentimento válido do titular.

## 7. Pendências com o próximo passo **exato**

| Dependência | Situação | Próxima ação concreta |
|---|---|---|
| **P0 Appmax real** | Não homologada; sem credenciais sandbox nesta tarefa, sem verificação de datas/fuso da próxima cobrança | No ambiente autorizado e com pedidos sintéticos, configurar merchant/escopos sandbox, consultar ciclos por API autenticada, executar `pause/activate`, verificar comportamento da próxima cobrança sem supor `paused_until`; testar timeout, estorno, múltiplos ciclos, webhook atrasado e documento da política. Só então deliberar sobre flags de automação. |
| **P0 segundo pedido remoto durante pausa** | Sem importação automática segura; suspeita de cobrança indevida pode exigir estorno real | Comprove por pedido, ciclo e período se é pagamento legítimo independente. Se houver sobreposição, concilie/estorne com o provedor; não crie novo crédito por callback recebido. |
| **P1 BFF/React Dashboard** | Repositório/código não presente no workspace; contrato pronto | Atualizar o BFF institucional para resolver a conta do operador, assinar a oitava linha nas duas decisões, cumprir MFA/role e exibir as filas e saldos; executar teste ponta a ponta antes de atualizar receptor em HML. |
| **P1 Student oficial** | Emissor não está no workspace; testes de receptor passaram | Na esteira Student, confirmar consentimento v4, histórico v7, vínculo CPF válido/único por tenant, emissões assinadas, cancelamentos/estornos, certificado e idempotência, com contas sintéticas e aceite válido do titular. |
| **P1 SMTP/ClamAV** | Verificado somente por mocks e regras locais | Testar scanner real em quarentena, reanálise documentada e mailer real em ambiente autorizado com destinatários sintéticos, falha/retry, 30/7/1 dias, CSRF e documentos privados. |
| **P1 produção/HML** | Não autorizado nesta etapa | Comparar SHA/release ativo, DB head e estrutura reais via esteira operacional; produzir backup restaurável, ensaio de migração 0033, verificar logs, readiness, proxy, SSL, callbacks e rollback, antes de publicar. **Não alterar Unyom, Área do Aluno ou checkout.** |
| **P1 Jurídico/éticas e experiência mobile** | Não homologados | Validar conselhos e exigências de documentos, publicidade de avaliações, consentimentos, LGPD; executar teste de acessibilidade e dispositivos reais antes de abrir o catálogo ao público. |

## 8. Riscos e separação de responsabilidade

- Créditos de ciclos já sobrepostos e consumidos no passado ficam para revisão; sem fonte do provedor não há algoritmo seguro de compensação automática.
- O assinante pode sofrer cobrança real enquanto o Conecta conserva uma proteção local; somente reconsulta ao provedor e providência financeira aprovada resolvem a divergência.
- A assinatura HMAC do Conecta prova a mensagem transmitida pelo BFF, mas **não prova por si** que a pessoa do Dashboard é quem diz ser nem que o MFA está atual. Isso depende da API institucional conectada.
- Revogar consentimento Student não apaga histórico acadêmico; o fluxo depende do emissor, da atualização do vínculo e dos eventos assinados. Não contornar consentimento nem reaproveitar identificadores para transformar evento ignorado em válido.
- A suíte Python roda majoritariamente em SQLite sintético; somente migração e os dois testes de concorrência usam PostgreSQL local. Não houve carga real, banco HML nem fila de múltiplos workers em produção.
- O backend ainda bloqueia `APP_ENV=production` e `readyz` não certifica sistemas externos; bloquear publicação até aceite operacional completo.

## 9. Estado e preservação do workspace

Todos os arquivos foram modificados **somente** dentro de `chat-conecta-hml-0df1072`. O código foi registrado no commit `9fb6f55e6022c1f44543800f12a21b9119a86bc8`, sem push. O relatório anterior está preservado abaixo na íntegra como histórico. Nenhum HML, banco real, DNS, serviço externo, repositório institucional ou dado pessoal real foi acessado ou alterado. PostgreSQL de teste foi encerrado (`server stopped`). A última verificação deve ser `workspace_git_status`; conferir a branch, a HEAD final **depois** do commit do relatório e a condição limpa/suja do Git, sem supor que todos os passos de integração estão concluídos.

**Conclusão:** o Conecta ganhou controles locais e testes adicionais mas **NÃO ESTÁ HOMOLOGADO PARA PUBLICAÇÃO**.

---

## ANEXO HISTÓRICO — RELATÓRIO PRESERVADO DA MISSÃO ANTERIOR (`0aed0ca`)

> O conteúdo abaixo registra o estado anterior à missão atual; commits, contagens e estado Git descritos nele são históricos. Para decisões e resultados atuais, usar as seções 1–9 acima.

# Relatório de continuidade para o Codex — Vivaion Conecta

> **Decisão vigente (09/12/2026):** Eduzz é o único provedor para novas vendas. Qualquer plano ou lista de credenciais Appmax abaixo é histórico e está supersedido por `EDUZZ_ONLY_POLICY.md`. Mantenha Appmax apenas para auditoria e reconciliação de registros antigos; não reative checkout.

**Atualização:** 20/11/2026 (Brasil, America/Sao_Paulo)
**Workspace único preservado:** `chat-conecta-hml-0df1072`
**Local:** `/srv/vivaion-chat-data/workspaces/chat-conecta-hml-0df1072`
**Branch:** `chat-mcp/conecta-hml-0df1072`
**Commit de entrada nesta missão:** `0ecc73d5784c56a6a771ada23e94038a65f9c7ee`
**Commit de saída do código:** `0aed0ca1fea37acb0cb3817bbc08d0b778462f98`
**Commit da origem histórica antes da missão anterior:** `0df1072e1fad5df55b141ae2023ca83447c234a0`
**Publicação:** nenhuma. **Status de homologação real:** NÃO homologado; **status de produto:** NÃO declarar pronto.

## 1. Resumo verificável e limite da entrega

A etapa anterior havia entregue o commit `0ecc73d` (50 arquivos, 206 testes Python) e deixado este relatório como único arquivo sem commit. A missão atual começou com `workspace_git_status`: branch e HEAD esperados; `changes=["?? docs/RELATORIO_CONTINUIDADE_CODEX.md"]` e `clean=false`. Esse relatório foi **preservado em conteúdo histórico** e atualizado para refletir o trabalho adicional.

Nesta etapa foi realizado um novo commit **local**, `0aed0ca`, com **17 arquivos alterados; 1.078 inserções e 20 exclusões**. Foi adicionada a migração incremental `0033` e um controle de tempo de serviço já pago, rastreável e separado de isenção acadêmica e de datas do provedor. A suíte final alcançou **221 testes Python aprovados (1 aviso de depreciação)**. O frontend passou em verificação de tipos (0 erros/0 avisos), build, 4 testes Node e **6 testes de navegador em ambiente simulado**, sem rede externa. O PostgreSQL 16 local confirmou migrações, rollback seguro e trigger de imutabilidade.

**Escopo negativo explícito:** não se acessou `conecta-hml.vivaion.com.br`, `dashboard.vivaion.com.br`, Student instalado, VPS, bancos reais, documentos reais ou credenciais; não houve webhook, compra, consentimento, e-mail ou pagamento real; nenhum deploy, push, publicação, DNS ou serviço real foi alterado. Os testes Appmax são simulações locais e **não** constituem homologação financeira.

## 2. O que foi implementado agora

### 2.1. Saldo já pago preservado — P0 implementado localmente, aceitação externa ainda bloqueada

- `app/db/models.py`: tabelas `paid_cycle_credits` (snapshot único por pagamento, com referência ao período original, segundos, captura, liberação e estado) e `paid_cycle_credit_events` (eventos auditáveis com antes/depois e motivo).
- `alembic/versions/0033_paid_cycle_credit.py`: migração nova dependente de `0032_public_profile_photo`. Não foram reescritas migrações antigas nesta etapa. Em PostgreSQL, trigger impede `UPDATE/DELETE` de eventos do saldo; o downgrade recusa apagar a tabela quando há qualquer snapshot.
- `app/services/paid_balance.py`: para congelar um ciclo, exige prova de **um único pagamento liquidado**, de mesmo provedor, valor, data inicial e final correspondentes à assinatura. O snapshot é criado **depois** da confirmação de pausa na resposta do provedor. Repetição do evento/operador não recria o saldo do mesmo pedido.
- O tempo preservado é contabilizado em segundos, sem reescrever o período original do pagamento. Prorrogar o benefício Student desloca o início de consumo; revogar/encurtar a gratuidade libera o crédito local; uma nova gratuidade durante o uso congela somente o saldo remanescente. Estorno parcial reduz proporcionalmente o saldo não consumido; estorno total/contestação não cria saldo e não gera dívida retroativa por dias já utilizados.
- `app/services/subscription_sync.py`: fila estende proteção até o limite da gratuidade e do saldo pago. A retomada de assinatura que possua histórico de crédito fica **bloqueada por padrão** até aceitação operacional separada com `CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED=true`. A flag global `CONECTA_APPMAX_BENEFIT_SYNC_ENABLED` continua sendo outra autorização necessária para operar o gateway. **Nenhuma flag foi habilitada nesta etapa.**
- `tools/process_subscription_sync.py`: pré-checagem do período pago antes de mutação remota; falta de prova abre `review` em vez de tentar pausa. Pausa é solicitada sem data de auto-retomada inventada; captura só ocorre depois da confirmação. Uma resposta remota perdida que deixe status de pausa sem origem comprovável é levada a revisão, não se repete PATCH cegamente nem se assume controle sobre uma pausa manual. A chamada conserva verificações já existentes de estado e reprocessamento.
- `app/services/appmax_api.py`: suporta a ação explícita `pause` sem enviar `paused_until` nulo; identifica pausa remota de ownership ambíguo e recusa adotá-la como pausada pelo Conecta.
- `app/product_app.py`: não cria período fictício de 31 dias no checkout; recusa data de próxima cobrança sem fuso verificável. Cobrança ou retomada inesperada durante benefício gratuito/saldo pago fica em `received` para conciliação, sem ativar acesso ou apagar o crédito. Retomada remota verificada gera nova operação de pausa sujeita à política/ownership, preservando o estado local de proteção. **Isso não desfaz financeiramente uma cobrança já realizada pela Appmax.**

### 2.2. Conta, operações e auditabilidade

- `GET /api/v1/account/overview` retorna somente ao titular saldos locais com dias restantes, data de proteção e estado, sem dados de cartão, CPF nem identificador do gateway.
- O painel de conta `web/src/routes/conta/painel/+page.svelte` exibe o saldo pago separadamente da gratuidade acadêmica e avisa que o prazo local **não comprova o dia de próxima cobrança na Appmax**.
- `GET /api/v1/admin/subscriptions` retorna `paid_balance.items`, `credit_event_total` e `provider_release_homologated` em contrato assinado do Dashboard.
- Novo `GET /api/v1/admin/subscriptions/paid-balance/events`: leitura assinada `conecta:subscriptions:read`, paginação e filtro UUID opcional, com a história de transições sem CPF/e-mail. Não permite reescrever os eventos.
- `docs/CONTRATO_DASHBOARD_CONECTA.md` descreve o consumo dessas APIs pelo BFF/microfrontend institucional ausente deste repositório; não foi criado um login de Dashboard paralelo.

### 2.3. Contrato Appmax e documentação

`docs/SALDO_PAGO_APPMAX.md` documenta, com fontes oficiais de 20/11/2026, o que a Appmax comprova (pausa, ativação, eventos), o que **não** comprova (conservação automática do período já pago, instante exato da cobrança após reativação, interpretação automática de datas), fluxos, riscos, cenário sintético e roteiro de validação real. `docs/HOMOLOGACAO_E_MIGRACAO_CONECTA.md` foi atualizado com as flags e o gate. `README.md` aponta ao documento.

- Pausa: https://docs.appmax.com.br/api-reference/subscriptions/pausar-assinatura
- Reativação: https://docs.appmax.com.br/api-reference/subscriptions/reativar-assinatura
- Webhooks: https://docs.appmax.com.br/guides/webhooks
- Dia de cobrança: https://docs.appmax.com.br/api-reference/subscriptions/alterar-dia-cobranca

**Importante:** a Appmax não envia HMAC nativo no webhook conforme o guia consultado. O receptor existente usa verificação por API autenticada da Appmax, controle da identidade do pedido e ledger para negar concessões baseadas somente no corpo do callback. Não inventar uma assinatura HMAC enviada pelo provedor. Em contraste, o contrato Student usa HMAC do emissor Student.

## 3. Arquivos alterados neste commit (17)

```text
README.md
alembic/versions/0033_paid_cycle_credit.py
app/db/models.py
app/product_app.py
app/services/appmax_api.py
app/services/paid_balance.py
app/services/subscription_sync.py
docs/CONTRATO_DASHBOARD_CONECTA.md
docs/HOMOLOGACAO_E_MIGRACAO_CONECTA.md
docs/SALDO_PAGO_APPMAX.md
tests/test_api_integrity_regressions.py
tests/test_appmax_webhook_regressions.py
tests/test_db_schema.py
tests/test_paid_balance_ledger.py
tools/process_subscription_sync.py
web/src/routes/conta/painel/+page.svelte
web/tests/browser-smoke.mjs
```

Os arquivos do relatório anterior permanecem no commit inicial `0ecc73d`. Este `docs/RELATORIO_CONTINUIDADE_CODEX.md` foi gerado **após** o commit para registrar o SHA exato; está preservado sem commit para o Codex revisar/versionar posteriormente. Não descartar esse arquivo em um `git clean`.

## 4. Gates locais: comandos e resultados de fato

| Operação executada | Resultado observado |
|---|---|
| `workspace_git_status` no início | `branch=chat-mcp/conecta-hml-0df1072`; `head=0ecc73d5784c56a6a771ada23e94038a65f9c7ee`; apenas relatório `??` |
| `./.wheel-env-check/bin/python -m pytest -q -p no:cacheprovider tests` — primeira rodada após implantação do schema | `217 passed, 1 failed` (teste de lista exata de tabelas não contemplava as duas tabelas 0033) |
| Mesmo comando, após atualizar o teste | `218 passed, 1 warning in 19.14s` |
| **Mesmo comando, gate final após demais correções** | **`221 passed, 1 warning in 19.38s`; exit 0** |
| `./.wheel-env-check/bin/python -m compileall -q app tools alembic` | Exit 0 |
| `bash -n ops/deploy-product-hml.sh` | Exit 0; **apenas sintaxe, script não executado** |
| `git diff --check` e `git diff --cached --check` | Exit 0 |
| `npm --prefix web run check` | `svelte-check found 0 errors and 0 warnings` |
| `npm --prefix web test` | 4 testes Node aprovados, 0 falhas |
| `npm --prefix web run build` | Build SSR + client SvelteKit/Vite concluído, adapter-node `done` |
| `npm --prefix web run test:browser` | **6 testes Chromium aprovados**, 0 falhas (simulação local; requisições externas bloqueadas) |
| `git commit` local | `0aed0ca1fea37acb0cb3817bbc08d0b778462f98`; 17 arquivos, 1.078 inserções, 20 exclusões |
| PostgreSQL 16 sintético | 33 revisões, head `0033_paid_cycle_credit`; cluster parado ao terminar |

A única advertência do pytest final foi depreciação de `anyio.abc.BlockingPortal` no TestClient Starlette. Os novos testes do saldo somam 11 cenários, com resposta do provedor **simulada**, e os testes existentes cobrem cobrança, segurança, Student, perfis e benefícios. Os 6 testes Chromium usam respostas de API/SDK inteiramente sintéticas; não constituem teste de serviço instalado ou de pagamento real.

**Falhas recuperáveis ocorridas e resolvidas:** expectativa antiga do esquema no `test_db_schema.py`; assert de timezone com SQLite devolvendo timestamp naive; assert de auditoria após reconciliação que gera mais de um evento legítimo; primeiro script PostgreSQL temporário sem `PYTHONPATH`; tentativa posterior de inserir num banco que havia sido deixado temporariamente na revisão 0032 após teste de downgrade. Foram corrigidos o ambiente e a sequência do ensaio; os gates de saída passaram. O primeiro teste do novo endpoint administrativo recebeu 401 em vez de 403 para escopo inválido; ambos negam acesso, e o teste agora exige negação sem mascarar o contrato de autorização.

## 5. PostgreSQL: migração incremental e rollback seguro

**Ambiente:** PostgreSQL 16.15 local ao container (sem listener TCP), cluster temporário `/tmp/conecta-pg-homologacao`, socket `/tmp/conecta-pg-socket`, porta 55432. Bancos UTF8 inteiramente sintéticos `conecta_workspace_credit_20261120` e `conecta_workspace_empty_roundtrip_20261120`, sem dados reais e sem acesso à VPS.

1. Aplicar `alembic upgrade head` em banco vazio criou todas as **33 migrações** e chegou a `0033_paid_cycle_credit (head)`.
2. Com tabelas 0033 vazias, `alembic downgrade 0032_public_profile_photo` e re-upgrade até head passaram.
3. No banco de roundtrip vazio, `alembic upgrade head → downgrade base → upgrade head` passou, terminando no head 0033. **Esse downgrade total só foi feito em banco sintético vazio e não é uma recomendação para HML.**
4. Em banco sintético com 1 pagamento, 1 saldo e 1 evento de saldo, o PostgreSQL rejeitou `UPDATE paid_cycle_credit_events` com erro que contém `append-only` (trigger efetiva).
5. No mesmo banco **não vazio**, `alembic downgrade 0032_public_profile_photo` foi recusado por `RuntimeError: Paid credit history exists: preserve ledger and use application rollback`, deixando o head 0033 e os registros íntegros.
6. O cluster foi parado com `pg_ctl ... -m fast -w stop`; resposta `server stopped`.

**Rollback operacional:** nunca usar `downgrade base` em HML/produção com dados. Mudanças em migrações antigas do commit `0ecc73d` **não** são reaplicadas automaticamente em bancos já migrados; a nova `0033` é incremental. Antes de qualquer release, comparar o head/DDL do banco isolado e do manifesto, ensaiar upgrade em cópia sintética representativa e manter backup restaurável. Em caso de rollback do código, manter esquema compatível e históricos; desligar workers e flags até correção. Rollback binário não reverte dados, eventos, URLs ou serviço do provedor.

## 6. Lacunas e bloqueios externos com próximo passo exato

### P0 externo — Appmax, saldo já pago e próxima cobrança

**Situação:** ledger local, proteção de acesso, anti-replay e gates implementados e testados. **NÃO** foi demonstrado que a Appmax preserva realmente dias pagos ou não cobra ao ativar assinatura. As flags ficam desligadas. Uma cobrança inesperada já executada pelo provedor ainda exige conciliação ou estorno real; o Conecta não pode apagá-la.

**Próxima ação exata:** pela esteira autorizada, configurar credenciais/merchant/sandbox e escopos de leitura/pausa/reativação, usar assinatura/pedido totalmente sintéticos, obter os timestamps reais com fuso, confirmar `PATCH /pause` sem `paused_until`, GET do estado, período futuro, pausa idempotente e comportamento da cobrança após `PATCH /activate`; verificar se o provedor cobra imediatamente ou aceita adiar/corrigir o ciclo para consumir **exatamente** o tempo congelado. Se não houver suporte para preservar o saldo diretamente, projetar uma compensação econômica suportada e auditada antes de ativar. Executar matriz extensão, estorno parcial/integral, chargeback, callback duplicado/fora de ordem, timeout, pausa manual, segunda gratuidade. Registrar evidência real no Dashboard e obter aceite formal antes de `CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED=true` e `CONECTA_APPMAX_BENEFIT_SYNC_ENABLED=true`.

### P1 externo — Student oficial, consentimento e histórico

**Situação:** receptor Conecta mantém HMAC, eventos minimizados, datas históricas, idempotência e revogações do commit anterior; a missão atual não modificou o emissor Student. Nenhuma autorização v4/backfill v7, identidade legada, certificado ou consentimento de pessoa real foi verificado aqui.

**Próxima ação exata:** no repositório e na esteira oficial do Student, com tenant/contas sintéticos e consentimento explícito válido, comprovar CPF válido e único por tenant, ausência de conflitos, resolução de identidades antigas, fonte acadêmica com certificado/registro de conclusão, eventos estáveis e outbox assinada. Não enviar CPF em texto ou sincronizar senha/documentos. Conclusões históricas nunca equivalem a acesso comercial atual. Opt-ins anteriormente ignorados exigem novo evento oficialmente autorizado após vinculação, não reaproveitamento artificial de ID.

### P1 externo — Dashboard institucional React/BFF

**Situação:** neste workspace o frontend é SvelteKit e a API é FastAPI; não se encontra o microfrontend institucional React nem o BFF oficial que valida sessão, permissões e MFA do Dashboard. Não declarar que houve integração.

**Próxima ação exata:** localizar o repositório oficial pela esteira autorizada e consumir `docs/CONTRATO_DASHBOARD_CONECTA.md`. Expor saldos/ledger, filas de revisão e documentos, aprovação humana, publicação real versus aprovação, benefícios, Student, cursos, selos/pontos, indicações, avaliações, Appmax/checkout, reconciliação, auditoria e estados `review`/`received`. Testar role, MFA recente, replay HMAC, CSRF, erros 401/403/409/503 e ocultação de CPF, tokens e anexos. Não criar login BFF paralelo ou contornar MFA.

### P1 externo — SMTP, antivírus e requisitos regulatórios

**Próxima ação exata:** via ambiente autorizado com destinatários/arquivos sintéticos, verificar SMTP, retries, token substituído, lembretes 30/7/1, ClamAV indisponível/quarentena/reanálise humana. Conferir matriz de conselhos, habilitação, documentos exigidos e publicidade de avaliações com parecer jurídico/ético aplicável. A seleção de profissão e o pagamento nunca certificam habilitação.

### Gate de HML, produção e domínio

**Próxima ação exata, ainda não autorizada:** comparar release real de HML, manifesto/SHA e DB head; executar ensaio de migração em cópia representativa; registrar backup/teste de restauração, configurar segredos próprios por ambiente e `readyz`, depois obter aceite operacional separado. Só então publicar via rotina autorizada, com checklist de TLS, proxy, cookies, callbacks, logs, filas e rollback. O domínio futuro `conecta.vivaion.com.br` exige DNS/TLS/host/rota/URLs/cookies/credenciais/banco de produção **separados** de HML. O bloqueio `APP_ENV=production` foi mantido: não o contornar renomeando ambiente. Não alterar Unyom, Área do Aluno ou checkout existentes.

## 7. Riscos, decisões e verificações que precisam de revisão

- **Garantia financeira externa ainda incompleta.** O ledger local registra um direito de tempo; não é prova de reagendamento, desconto ou estorno de uma cobrança Appmax. Sem sandbox real, manter flags de automação fechadas.
- **Operação recebida remotamente e resposta perdida.** Se a assinatura já estiver pausada no provedor sem prova de ownership, a nova operação exige análise humana. Isso evita assumir pausa manual mas impede resolução automática sem evidência externa.
- **Falta de período conhecido ou fuso.** Não se cria 31 dias fictícios, não se captura saldo sem correspondência de um pedido liquidado, não se habilita retomada com data ambígua. Perfis antigos ou períodos parciais anteriores à migração podem exigir reconstrução manual documentada, nunca backfill por suposição.
- **Múltiplos pagamentos com saldo ao mesmo tempo:** o modelo aceita um snapshot por pedido, mas casos de múltiplos créditos concorrentes e regras de prioridade de consumo precisam de ensaio financeiro em sandbox antes de automatizar reativação. Hoje o sistema calcula o maior prazo de proteção local; não certificar contabilidade de créditos complexos como finalizada.
- **Testes de concorrência reais não realizados.** A suíte da aplicação usa SQLite sintético; a migração/trigger e rollback foram verificados em PostgreSQL local, mas não houve teste de concorrência/carga de múltiplos workers, transações e callbacks remotos.
- **Segurança:** revisão/assinatura Admin do Conecta está implementada na API, mas a sessão e MFA oficiais dependem do BFF externo. O limiter em memória requer revisão antes de múltiplas instâncias. Validação de documento não equivale a validação automática de credencial profissional ou saneamento completo de imagem.
- **Interface:** os 6 testes de navegador são fluxos locais em Chromium com rede externa bloqueada; não equivalem a aceite de acessibilidade integral, múltiplos dispositivos ou homologação visual final.
- **Rollback:** os eventos de saldo são append-only; proibir downgrades que descartem registros. Rollback de artefato não reverte cobrança, banco ou outbox; registrar operação compensatória e revisão.
- **Migrações históricas:** mudanças do commit anterior em versões já aplicadas precisam de revisão de drift e nova correção incremental se DDL real divergir; não reexecutar ou editar retrospectivamente sem compatibilidade.

## 8. Instrução objetiva de retomada para o Codex

Retomar **este** workspace na branch `chat-mcp/conecta-hml-0df1072`, preservar o commit `0aed0ca1fea37acb0cb3817bbc08d0b778462f98`, revisar o novo ledger/migração e **versionar este relatório posteriormente**. Não usar `git clean` em `docs/RELATORIO_CONTINUIDADE_CODEX.md`.

Reexecutar, se houver novos patches:

```sh
./.wheel-env-check/bin/python -m pytest -q -p no:cacheprovider tests
./.wheel-env-check/bin/python -m compileall -q app tools alembic
bash -n ops/deploy-product-hml.sh
git diff --check
export PATH=/tmp/conecta-node-runtime/node-v22.23.5-linux-x64/bin:$PATH
npm --prefix web run check
npm --prefix web test
npm --prefix web run build
npm --prefix web run test:browser
```

Antes de qualquer aplicação de migrations ou deploy em HML: validar primeiro no clone sintético, conferir a única head 0033, fazer backup e ensaio de rollback da aplicação; respeitar proibição de downgrade destrutivo quando existem dados. Ler `docs/SALDO_PAGO_APPMAX.md` para matriz e gates do provedor. Concluir integrações Student/Dashboard/SMTP/ClamAV na esteira correta, sem contornar autorização, consentimento ou credenciais.

## 9. Confirmação de preservação e verificação final

**Nada foi publicado em HML ou produção.** Não houve push, alteração de DNS, instalação na VPS, migration de banco real, envio de e-mail, consulta de CPF real, consentimento ou cobrança. Todo o código ficou no workspace isolado. O PostgreSQL sintético local foi encerrado após os ensaios.

O relatório foi atualizado após o commit do código. A última operação da tarefa deve ser uma chamada **`workspace_git_status`**; o estado esperado é branch `chat-mcp/conecta-hml-0df1072`, HEAD `0aed0ca1fea37acb0cb3817bbc08d0b778462f98` e apenas `?? docs/RELATORIO_CONTINUIDADE_CODEX.md` pendente. **Registrar o resultado observado na resposta final, sem presumir workspace limpo.**

**Não declarar o Conecta pronto:** integração Appmax real, manutenção da cobrança após crédito, integração oficial do Dashboard/Student, testes operacionais e aceites ético/jurídico permanecem dependências externas.

---

## Atualização Codex — 21/11/2026

Esta atualização foi acrescentada pelo Codex após revisão independente do estado entregue pelo ChatGPT.

### Validação independente do workspace Conecta

- Branch chat-mcp/conecta-hml-0df1072; estado limpo antes desta atualização; código em 6b6e7fe83e3f3e3ae78ed181f227a214f1f27aed.
- Suíte completa executada com PostgreSQL 16 sintético, usando somente socket Unix local e o banco conecta_workspace_codex_20261121: **243 passed, 1 warning**. O cluster temporário foi parado e removido ao final.
- python -m compileall -q app tools alembic: passou.
- npm --prefix web run check: 0 erros e 0 avisos.
- npm --prefix web test: 4 passaram.
- npm --prefix web run build: passou.
- npm --prefix web run test:browser: 6 passaram com APIs sintéticas e requisições externas bloqueadas. O Playwright usou o Chrome 149 já instalado no host via caminho temporário de cache; esse cache temporário foi removido.
- O primeiro ensaio dos testes PostgreSQL falhou apenas por permissões/role do cluster temporário; a configuração foi corrigida, os 2 testes concorrentes passaram e depois a suíte inteira passou. Nenhum banco HML foi acessado por esses testes.

### BFF do Dashboard: correção local de contrato

Foi encontrado um checkout isolado já existente, limpo no início, em /srv/vivaion-dev/worktrees/v2/conecta-dashboard-prod-compat-hml-20261114, branch codex/conecta-dashboard-prod-compat-hml-20261114. O código BFF anterior assinava somente sete linhas e não enviava a identidade Conecta do avaliador exigida pelo receptor atualizado.

No checkout isolado do Dashboard foi implementado e commitado localmente:
- Commit 5f287d9da — fix(dashboard): sign verified Conecta reviewer identity.
- O BFF agora inclui reviewer_conecta_account=<UUID|unlinked> no HMAC e envia o cabeçalho correspondente somente nas duas decisões administrativas.
- O mapeamento é explícito via CONECTA_ADMIN_REVIEWER_LINKS_JSON, lido apenas no servidor. Entrada ausente ou configuração inválida falha fechada com 503; o navegador nunca escolhe o vínculo.
- Foram adicionados quatro testes unitários e docs/conecta-reviewer-identity.md.
- Validação: 4 testes novos passaram, tsc --noEmit passou e git diff --check passou.
- Checkout terminou limpo. Não houve push, atualização de ambiente, reinício ou deploy.

O mapa de identidade não foi configurado: os UUIDs de operadores e as contas Conecta correspondentes precisam ser verificados e fornecidos pelos responsáveis institucionais. Não declarar unlinked sem essa conferência.

### Estado HML observado em leitura somente

- vivaion-conecta-product-hml-api.service, vivaion-conecta-product-hml-web.service e vivaion-conecta-admin-hml.service: ativos.
- Timers de outbox de e-mail e sincronização de assinatura: ativos; clamav-daemon.service: ativo.
- Release apontada por /srv/vivaion-conecta/product-hml/current: 0df1072; manifesto confirma source_commit=0df1072e1fad5df55b141ae2023ca83447c234a0.
- Banco isolado vivaion_conecta_hml: Alembic 0032_public_profile_photo. O candidato contém a migração 0033_paid_cycle_credit; portanto, o banco HML ainda não a recebeu.
- API local healthz: HTTP 200. O readyz retornou HTTP 404 na release atual. A tentativa do host de acessar o domínio público HML expirou em 5 segundos; isso não basta para concluir que o domínio esteja fora do ar.
- Nenhuma release, banco, unidade, timer, DNS ou serviço foi alterado nesta revisão.

### Próximas dependências para concluir homologação

1. Configurar e validar o mapa dos avaliadores no BFF HML; sem isso, decisões humanas ficam corretamente bloqueadas.
2. Atualizar e testar o BFF HML junto com o receptor Conecta, incluindo MFA, papéis, assinatura, autoaprovação e moderação de avaliação.
3. Homologar Appmax sandbox: pausa, retomada, data real da próxima cobrança, pedidos múltiplos, reembolsos, timeouts e webhooks atrasados. A retomada automática continua bloqueada.
4. Validar o emissor Student oficial com consentimento legítimo, contas sintéticas, backfill v7, identidades legadas, cancelamentos e eventos assinados.
5. Fazer testes integrados de SMTP e ClamAV, restore de backup, migração 0033 em banco isolado HML, smoke tests do HML e rollback operacional.
6. Investigar por que o endpoint local readyz não existe na release HML atual e por que o acesso público expirou, usando a rotina operacional antes de qualquer publicação.
7. Somente depois dos gates anteriores, preparar a mudança para conecta.vivaion.com.br com DNS, TLS, callbacks, cookies, CORS e aceite operacional.

**Estado após esta atualização: não homologado e não publicado.** O código e os testes locais avançaram; os gates externos e a migração do HML permanecem pendentes.

### Confirmação adicional — BFF HML ativo

Leitura somente do manifesto e artefato ativos mostrou que o BFF HML está na release 6db41d, source commit 6db41d18e366d7fe8bdb25e5f6f42c7bf2f7583e. O bundle ativo não contém o cabeçalho nem a linha HMAC reviewer_conecta_account. Portanto, publicar agora o receptor da branch Conecta 6b6e7fe sem atualizar também o BFF e configurar associações verificadas quebraria as duas decisões administrativas, que passariam a falhar fechadas. A correção BFF 5f287d9da continua apenas no checkout isolado; não foi publicada nem configurada. Essa dependência bloqueia o deploy combinado no HML até haver os UUIDs verificados dos operadores e teste integrado.

### Dashboard financeiro e assinatura de consultas — 21/11/2026

Em continuidade ao trabalho da área financeira, foi implementado no mesmo checkout isolado do Dashboard:
- Commit 5ebcd1e48 — feat(dashboard): expose audited Conecta billing ledger.
- O BFF agora encaminha o endpoint paginado de eventos do saldo pago.
- Consultas GET são assinadas com path + query string exatamente como encaminhadas. Antes, o BFF assinava só o path, o que invalidava HMAC em consultas paginadas/filtradas.
- A aba Assinaturas agora apresenta, em leitura, assinaturas, pagamentos do ledger, checkouts pendentes/em revisão, saldo pago FIFO, histórico append-only, operações e eventos Appmax não vinculados. Há paginação para assinaturas, pagamentos e eventos do saldo.
- A interface deixa claro que o prazo de proteção local não é a próxima cobrança Appmax e que operações financeiras exigem conciliação humana/MFA. Não foram adicionados controles para reembolso, resolução ou retomada.
- Validação após as mudanças: cinco testes unitários do BFF passaram; TypeScript do backend e frontend passou; build Vite passou (avisos existentes de chunks/dynamic imports grandes); diff check passou. O branch Dashboard terminou limpo.
- Ainda não houve deploy. O BFF HML ativo continua na release 6db41d sem essa correção. Configuração de identidade verificada dos operadores é necessária antes de ativar decisões humanas no receptor novo.

### SMTP e ClamAV — validação operacional limitada (21/11/2026)

- A configuração HML, consultada pela interface de leitura com segredos ocultos, aponta para o host SMTP dedicado e confirma que usuário autenticado e remetente correspondem à caixa própria do Conecta. Nenhum valor de senha foi lido ou exposto neste registro.
- A tentativa de validar o transporte SMTP não pôde ser executada: o acesso disponibilizado à VPS neste turno é estritamente somente leitura. Não foi enviada mensagem. A autorização anterior para um único teste para o endereço sintético indicado continua válida, mas é necessário executar o envio pela rotina operacional autorizada ou disponibilizar uma ferramenta de execução aprovada.
- O scanner ClamAV foi exercitado localmente no código HML ativo com um PDF sintético limpo em quarentena; retornou estado limpo. O arquivo temporário foi removido. Isso não substitui teste de arquivo infectado EICAR, falha do daemon, quarentena, reanálise e integração completa de upload no HML.
- Não houve alteração de configuração, serviço, outbox ou arquivo na VPS. O e-mail e a integração completa SMTP/ClamAV permanecem como gate de homologação.



### Atualização de integração BFF HML — 21/11/2026

- No worktree HML existente `/srv/vivaion-dev/worktrees/dashboard-conecta-admin-hml`, o BFF foi atualizado para assinar a identidade Conecta verificada nas duas decisões de avaliação e encaminhar o histórico paginado de créditos. A consulta GET assina caminho e query completos.
- A tela HML de Assinaturas agora mostra a trilha append-only de créditos pagos, os períodos, motivo e datas, e informa que o saldo local não substitui a cobrança Appmax.
- O script `deploy-conecta-admin-hml.sh` valida e preserva o mapa de operadores no arquivo de ambiente root-only quando houver configuração. Isso evita perder os vínculos após um release.
- Commit local: `1b99870f fix(conecta-hml): sign reviewer identity and expose credit ledger` (seis arquivos). Testes da identidade: 4 passaram; `pnpm run typecheck` passou; build da interface passou (com avisos preexistentes de chunks grandes/imports dinâmicos); `bash -n` e `git diff --check` passaram. Nenhum push ou deploy foi feito.
- A configuração HML ainda não contém `CONECTA_ADMIN_REVIEWER_LINKS_JSON`. Portanto, as decisões devem falhar fechadas até que os UUIDs dos operadores sejam validados e mapeados; não inferir vínculos por e-mail nem configurar `unlinked` sem verificação institucional.
- O arquivo de ambiente HML já tem segredo HMAC comum entre BFF e API, mas o BFF atualizado e a API candidata ainda precisam ser liberados juntos para compatibilidade de assinatura.


### Publicação pareada em HML e atualização da aba no Dashboard — 21/11/2026

**O Conecta e a administração HML foram ativados no ambiente de homologação; a homologação funcional completa ainda não está concluída.**

#### Releases ativos

- Produto Conecta HML: release `e7716dd`, source commit `e7716dd95c0db91aeb807dc85b33d40bd9986f60` em `/srv/vivaion-conecta/product-hml/current`.
- PostgreSQL HML `vivaion_conecta_hml`: migração `0033_paid_cycle_credit (head)`. Antes da migração foi criado e validado com `pg_restore --list` o backup root-only `/var/backups/vivaion-conecta/vivaion_conecta_hml-pre-release-20261121.dump` (144.492 bytes; SHA-256 `a3cd62ca11e5daa802f939c942d6ce6489edc02925a18300321a7a4f34fdec47`).
- BFF/painel administrativo HML: release `1b99870`, source commit `1b99870f82330d073f1b51595808fb620cbabfe7` em `/srv/vivaion-conecta/dashboard-hml/current`.
- Aba estática do Dashboard Vivaion: release `ui-conecta-credit-ledger-4d24256b`, código `4d24256b3f684a7a033a4ab30f434b00e4e4c09f`, servido por `/var/www/dashboard.vivaion.com.br/current-ui`. O worktree-fonte corresponde ao commit publicado antes da mudança e ficou limpo após o commit. O artefato anterior foi preservado em `current-ui.rollback-conecta-ledger-20261121`.
- A interface explicita “PAINEL ADMINISTRATIVO HML”. O vhost já encaminhava `/api/conecta/admin/` ao BFF HML; não alterei Apache, PM2, backend principal do Dashboard ou banco de produção.

#### Verificações após os releases

- Conecta API `healthz=200`, `readyz=200`; web local `200`; vhost `conecta-hml.vivaion.com.br=200`.
- BFF `/healthz=200`; painel `/admin-dashboard/=200`; endpoint administrativo sem sessão `401`, como esperado.
- No domínio `dashboard.vivaion.com.br`, página `200` e API administrativa sem sessão `401`; o bundle ativo contém a aba Vivaion Conecta e o histórico novo de créditos.
- Consulta HMAC assinada ao endpoint HML `/api/v1/admin/subscriptions/paid-balance/events?page=1&page_size=1` retornou `200` com estrutura válida; a saída registrou somente formato/tamanho, sem dados de conta.
- `0033_paid_cycle_credit` migrou de 0032 para 0033 durante o release aditivo; o script completo de deploy confirmou readiness e vhost. O backup foi criado antes.
- Build Svelte/TypeScript do produto passou com 0 erros/avisos. Testes no release tree: 241 passaram e 2 testes PostgreSQL foram ignorados porque o venv de runtime do serviço não contém pytest. A mesma revisão de código já havia passado anteriormente com o venv isolado e PostgreSQL sintético: 243 passaram, incluindo os dois testes concorrentes. Testes BFF de identidade: 4 passaram; `pnpm run typecheck`, build React, build BFF, bash syntax e diff checks passaram.
- SMTP: enviado exatamente um teste técnico para `vivaion.sella@gmail.com`, autorizado anteriormente pelo responsável, da caixa dedicada; sem link, senha ou dado pessoal. O servidor SMTP aceitou a mensagem.
- ClamAV: fixture PDF sintética retornou `clean`; fixture EICAR de teste retornou `rejected`. Ambos os arquivos temporários foram removidos. O daemon está ativo.

#### Gates ainda abertos

1. `CONECTA_ADMIN_REVIEWER_LINKS_JSON` permanece ausente. Decisões administrativas de aprovação e moderação continuam falhando fechadas até a equipe identificar os UUIDs dos operadores Dashboard e verificar individualmente seus vínculos com contas Conecta. Não inferir por e-mail nem configurar `unlinked` sem validação. Assim, leitura e demais operações autorizadas funcionam, mas **aprovação/moderação real ainda não foi homologada ponta a ponta**.
2. A conta autenticada real do Dashboard não foi usada neste teste automatizado; provamos a recusa sem sessão e uma consulta de leitura assinada diretamente à API, não uma sessão humana ponta a ponta.
3. A aba de Créditos foi publicada e seu endpoint HML respondeu 200, mas não há créditos reais/sintéticos no ledger HML (consulta de uma linha trouxe zero), então a tabela ainda não foi observada com evento de ponta a ponta.
4. Appmax sandbox, cobrança/pausa/retomada, estornos e webhooks continuam sem homologação; a automação financeira permanece desligada. O email foi aceito pelo SMTP, mas a confirmação de recebimento na caixa depende do destinatário.
5. Emissor Student oficial e histórico real/legado de cursos ainda precisam de ensaio autorizado; não foram alterados cursos, conta Student ou compras reais nesta publicação.
6. Revisão de upload ponta a ponta com sessão real, permissões do avaliador, testes de acessibilidade/dispositivos e aceite regulatório continuam necessários antes de abertura pública.

Nenhuma release ou alteração de domínio `conecta.vivaion.com.br` foi feita; esta missão manteve o produto em `conecta-hml.vivaion.com.br`. O banco e serviços de produção da plataforma Vivaion não foram alterados. A interface está instalada e disponível para teste pela aba do Conecta no Dashboard; **não declarar o Conecta homologado nem pronto para produção enquanto os gates acima persistirem**.

### Continuação Codex — ajuste da mensagem administrativa e validação local — 21/11/2026

- O worktree existente do Dashboard `/srv/vivaion-dev/worktrees/dashboard-conecta-admin-livebase` contém o commit `fbc7e1fac0b81bbf9d6df0d01b178e031b1792b0`, com mensagem específica para `CONECTA_REVIEWER_IDENTITY_UNVERIFIED`; TypeScript e build passaram e o worktree está limpo.
- A interface foi publicada atomicamente em `/var/www/dashboard.vivaion.com.br/current-ui`, release `ui-conecta-reviewer-errors-fbc7e1fa`. O build servido declara `dirty=false`; rollback preservado em `current-ui.rollback-conecta-reviewer-errors-20261121` apontando para `ui-conecta-credit-ledger-4d24256b`.
- Validação pelo Apache local com SNI/Host corretos: Dashboard `/`=200, `/version.json` identifica `fbc7e1fac0b8`, API `/api/conecta/admin/` sem sessão=401 (esperado). No Conecta HML, `/`=200 e `/api/v1/healthz` e `/api/v1/readyz`=200 (`schema_current=true`). A consulta dos domínios pela rota externa da própria VPS expirou; estes resultados provam o vhost local, não uma conexão externa independente.
- Correção de interpretação: `https://conecta-hml.vivaion.com.br/admin-dashboard/` responde com o HTML da “Área do Aluno” (bundle `index-CMKTr65F.js`), não com a administração do Conecta. A administração está integrada como aba `Conecta` em `dashboard.vivaion.com.br`; a rota `/admin-dashboard/` não deve ser citada como tela administrativa Conecta.
- A API administrativa sem sessão foi recusada como esperado. Ainda não foi possível validar a aba através de uma sessão humana autorizada nem gravar uma decisão, porque falta mapear/verificar a identidade Conecta dos operadores no `CONECTA_ADMIN_REVIEWER_LINKS_JSON`. Não inferir identidade por e-mail.
- Os gates de Appmax sandbox, consentimento legítimo Student, confirmação de recebimento SMTP e autorização de operadores continuam abertos conforme a seção “Gates ainda abertos”. Esta publicação de UI não altera o backend principal, banco ou processos PM2 da plataforma Vivaion.

#### Pré-requisitos verificados para o domínio oficial

- `getent ahostsv4 conecta.vivaion.com.br` não retornou endereço na VPS; não foi encontrada configuração Apache com esse `ServerName` e o certificado `/etc/letsencrypt/live/conecta.vivaion.com.br/fullchain.pem` não existe. A migração do domínio oficial ainda exige publicar DNS e emitir/instalar TLS; não alterei DNS nem vhost.
- Os timers HML `conecta-product-hml-email-outbox.timer`, `conecta-product-hml-subscription-sync.timer` e `conecta-product-hml-benefit-reminders.timer` estão ativos. Os serviços correspondentes são tarefas oneshot curtas e ficam `inactive/dead` depois de terminar; os dois primeiros executaram com status 0 no ciclo consultado. Isso não significa que sejam daemons parados.

### Ajuste de acesso por escopo no Dashboard — 21/11/2026

- Corrigida a regra de navegação em `frontend/src/pages/Dashboard.tsx`: antes, usuários com permissões específicas somente de `conecta:requirements:*`, `conecta:subscriptions:*` ou `conecta:professionals:suspend` podiam ter suas funções administrativas escondidas porque a aba não reconhecia essas permissões. A aba `Conecta` agora é liberada para qualquer escopo Conecta que o próprio painel administra; cada seção e operação mantém sua autorização de servidor.
- Commit Dashboard `747748e668934b0aa71dc2e7ecd5403c794bae2b`. `npm run typecheck` e `npm run build` passaram. Build reportou apenas avisos preexistentes de imports/chunks grandes.
- Release ativa: `/var/www/dashboard.vivaion.com.br/releases/ui-conecta-scoped-access-747748e6`; rollback preservado para `ui-conecta-reviewer-errors-fbc7e1fa`. Verificação local do vhost: Dashboard 200; endpoint administrativo sem sessão 401; `/version.json` registra SHA `747748e66893`, `dirty=false`; bundle contém os escopos de requisitos e assinaturas.
- A verificação de login humano e operações autorizadas continua pendente; a publicação de UI não concede novas permissões na API nem altera papéis de usuários.

#### Refinamento da regra de navegação Conecta — release final do turno

- Refinei a correção de acesso: a aba requer ao menos uma permissão de leitura/administração que habilite seção visível. `conecta:professionals:suspend` isolado não habilita a aba, pois a listagem de profissionais requer `conecta:reviews:read`; quando ambos os escopos existem, a lista e a ação de suspensão seguem separadas no frontend e backend.
- Commit final Dashboard `f2bdb6ee9706f6f40124048dbb71d180fcb3d40a`; `npm run build` executou também `tsc -b` e concluiu. Permanecem avisos de imports/chunk grandes preexistentes.
- Release ativa `/var/www/dashboard.vivaion.com.br/releases/ui-conecta-scoped-access-f2bdb6ee`; `/version.json` confirma SHA `f2bdb6ee9706`, `dirty=false`. Rollback aponta para `ui-conecta-scoped-access-747748e6`. O vhost Dashboard respondeu 200 e a API administrativa sem token 401 após a publicação.
- O commit anterior `747748e6` incluiu temporariamente o escopo isolado de suspensão na regra de visibilidade; foi substituído pelo refinamento acima antes de encerrar o turno. A release anterior permanece preservada como rollback.

### Catálogo Student de produção em leitura no Dashboard HML — 21/11/2026

- A auditoria do processo que atende a API Student de produção (porta local 8081) confirmou, sem exibir valores de segredo: `STUDENT_CONECTA_ENABLED=1`, `STUDENT_CONECTA_TARGET=hml`, URL de evento para o host `conecta-hml.vivaion.com.br` e segredo HMAC presente. Isso comprova configuração da origem de produção para HML; a fila consultada pelo status `127.0.0.1:18881` continua sendo a do clone Student HML, não a fila de produção.
- Acrescentei no BFF HML uma consulta do catálogo real de cursos, encaminhando a sessão autenticada do Dashboard ao endpoint interno da plataforma. O método aceito é GET. O caminho PATCH de produção responde 403 antes de encaminhar a requisição; as alterações de tópicos continuam disponíveis apenas no clone Student HML.
- A configuração `/etc/vivaion-conecta-dashboard-hml.env` agora contém somente a URL fixa de loopback `http://127.0.0.1:8081/api/admin/conecta-product-mappings/` para essa consulta. O arquivo mantém modo 0600 e foi preservado antes da alteração em `/var/backups/vivaion-conecta/dashboard-hml-env-pre-production-catalog-20261121.env`. O script de release valida e preserva essa URL exata.
- BFF HML: commit `16c47416`, release ativa `/srv/vivaion-conecta/dashboard-hml/releases/16c4741`; serviço ativo e `/healthz`=200. Dashboard UI: commit `35a92b8c`, release ativa `/var/www/dashboard.vivaion.com.br/releases/ui-conecta-production-course-readonly-35a92b8c`. O bundle separa o catálogo real, somente leitura, do catálogo de HML editável.
- Validação executada: `pnpm run typecheck` do BFF, teste da política de somente leitura (1 aprovado), build da UI (488 módulos) e release BFF concluídos; Conecta HML `/`=200, `/api/v1/readyz`=200, Dashboard `/`=200. As APIs administrativas retornaram 401 sem sessão, como esperado.
- Limite da validação: não havia uma sessão humana autorizada para confirmar a lista de cursos da conta/tenant na tela. O acesso real permanece condicionado a uma sessão Dashboard válida com `conecta:admin:read`. Nenhum dado ou configuração de curso foi escrito no Student de produção.

### Conciliação de eventos Appmax de assinatura — 21/11/2026

- No BFF do Dashboard HML foi publicada a rota `POST /api/conecta/admin/subscriptions/appmax-subscription-events/resolve`, protegida por `conecta:subscriptions:write` e MFA recente, com encaminhamento assinado à API HML. Commit `163dcac7305144630cfe40738115b2625cab0155`; release `/srv/vivaion-conecta/dashboard-hml/releases/163dcac`, manifesto confirma o commit e `api_target=conecta-hml`.
- Na aba Conecta do Dashboard foram adicionadas ações de conciliação para cobranças recorrentes: sucesso permite registrar pagamento verificado sem conceder acesso nem alterar período/ciclo; falha permite registrar conferência sem ajuste financeiro. O motivo exige justificativa mínima e a interface confirma o efeito antes do envio. Commit da UI `115b6fc02046639ff75300022702708533fbe527`.
- Build de produção da UI completou (`tsc -b` + Vite); `version.json` informa o commit acima e `dirty=false`. O bundle está ativo em `/var/www/dashboard.vivaion.com.br/current-ui`, release `/var/www/dashboard.vivaion.com.br/releases/ui-conecta-appmax-subscription-events-115b6fc0`. O build mostrou apenas avisos de imports/chunks grandes já presentes no Dashboard.
- Verificações locais com SNI/vhost: Conecta HML `/`, `/api/v1/healthz` e `/api/v1/readyz` responderam 200; Dashboard `/` e `/version.json` responderam 200; chamada sem sessão ao endpoint BFF de conciliação foi recusada com 401, como esperado. O BFF HML está ativo e `/healthz` responde 200; a rota administrativa direta sem sessão também responde 401.
- A checagem externa da VPS para os domínios expirou por timeout durante este turno; os resultados acima provam os vhosts locais da VPS, não conectividade independente de fora. A tentativa HTTP sem Host correto foi redirecionada/bloqueada e não foi tratada como evidência de falha do serviço.
- Não foi executada decisão financeira real, nem alterado evento, assinatura, cobrança ou acesso. Appmax sandbox e uma sessão humana autorizada com MFA continuam necessários para ensaiar os dois fluxos de ponta a ponta. A automação de cobrança segue desligada; esta alteração só fornece ferramenta de reconciliação manual e auditada.
- O Dashboard principal foi atualizado somente no frontend estático autorizado; backend principal, banco, Student de produção, PM2 e Apache não foram alterados neste passo. A release estática anterior permanece preservada em `/var/www/dashboard.vivaion.com.br/releases/ui-conecta-production-course-readonly-35a92b8c`.

#### Auditoria operacional final do turno

- Unidades HML de API, web e BFF (`vivaion-conecta-product-hml-api.service`, `vivaion-conecta-product-hml-web.service`, `vivaion-conecta-admin-hml.service`) estão `active`; Apache também está ativo. Os timers de outbox, sincronização e avisos estão habilitados; os serviços oneshot aparecerem `inactive/dead` entre execuções é o comportamento esperado.
- A unidade `vivaion-conecta-demo.service` está ativa como demonstração isolada sintética; não foi usada para validar os dados nem os fluxos da release HML real.
- O domínio oficial ainda não resolve para IPv4 na VPS e o certificado local `conecta.vivaion.com.br` não existe. Portanto, a release oficial continua tecnicamente impedida por DNS/TLS; não alterei vhost, DNS ou certificado.
- Worktrees fonte do BFF HML e da UI do Dashboard ficaram limpos após os commits de release. Os commits são locais aos repositórios de trabalho; não fiz push remoto.

### Reauditoria de fechamento do HML — 21/11/2026

- Reexecutei a suíte completa no workspace compartilhado: `241 passed, 2 skipped`; depois iniciei um PostgreSQL 17 descartável em socket Unix local e rodei os dois testes de concorrência: `2 passed`. O container e o socket foram removidos ao fim. Não houve conexão desses testes ao banco HML nem aos bancos Vivaion.
- TypeScript do BFF HML (`pnpm run typecheck`) e da UI Dashboard (`npm run typecheck`) passaram. Os worktrees fonte continuam limpos.
- Em consulta SQL estritamente read-only ao banco `vivaion_conecta_hml`, a política ativa é v1, R$ 9,90/mês, carência 60 dias e pausa durante benefício Student. Estão publicadas 3 regras de pontos (1 por indicação verificada; +2 para quem envia avaliação válida; +1 por estrela para quem recebe) e 5 selos-marco de indicação (5, 10, 20, 50 e 100). Há 14 critérios profissionais ativos e 5 históricos. Não li nem registrei dados pessoais nesta auditoria.
- No processo PM2 `plataformaVivaion` que atende localmente a porta 8081, confirmei somente os estados não secretos do emissor: `STUDENT_CONECTA_ENABLED=1`, destino `hml`, URL de eventos no host `conecta-hml.vivaion.com.br` e segredo HMAC presente. Isso confirma a configuração do emissor, não a entrega de um evento real iniciado por um aluno.
- Limite novo identificado: `GET http://127.0.0.1:8081/api/conecta/admin/student-source-status` responde 404 no backend Dashboard ativo; o endpoint equivalente da branch fonte existe, mas não está no processo ativo. A tela HML, corretamente, mostra separadamente a outbox do clone Student HML e não consegue mostrar os contadores da outbox de origem Student em produção. O catálogo Student de produção permanece acessível por outra rota somente leitura. Não vou afirmar visibilidade operacional completa da outbox de produção até integrar esse endpoint de forma aditiva e protegida.
- Appmax sandbox continua sem os quatro segredos/identificadores exigidos. A opção de sincronização está configurada como valor presente, mas deve permanecer desativada até validar o valor booleano, as credenciais e o ciclo real no sandbox. Mapeamento de identidade Conecta dos revisores permanece ausente.

### Regra de estorno de produto Student — release HML 21/11/2026

- Corrigida a divergência em `app/services/student_benefits.py`: uma concessão nova com pagamento incompleto continua sem gerar benefício; se um produto antes elegível receber depois um evento confiável com pagamento parcial/saldo pendente (`benefit_fraction < 1`), o benefício restante daquele produto é revogado por inteiro. O histórico preserva o tempo já consumido. Uma confirmação posterior de pagamento integral (`fraction=1`) pode restaurar a concessão pela data de liberação original. Os benefícios de outros produtos da mesma conta permanecem ativos e são recalculados em sequência.
- Testes atualizados e adicionados para compra incompleta, estorno parcial após concessão, compensação posterior e preservação de outro produto. Suite sintética: 241 passed, 2 PostgreSQL concorrentes skipped sem DSN; em PostgreSQL 17 descartável, os dois testes concorrentes passaram (`2 passed`). Container/socket temporários foram removidos. `compileall`, `git diff --check` e os testes direcionados passaram.
- Commit no workspace compartilhado `chat-conecta-hml-0df1072`: `065b072 fix(conecta): revoke full benefit on partial payment`. O commit de release aplicado ao worktree HML é `f558ad38259881ed77fa5b520cb1ca7ad0452c8c`.
- Release HML ativa: `/srv/vivaion-conecta/product-hml/releases/f558ad3`; release anterior `e7716dd` permanece disponível para rollback. Não houve migração de schema: `alembic_version` continua `0033_paid_cycle_credit`.
- Verificações após deploy: API health=200, ready=200, web=200, vhost `conecta-hml.vivaion.com.br`=200 e rota de perfil sem sessão=401. API/web/BFF Conecta HML ativos.
- O deploy não reprocessou retroativamente concessões já existentes nem modificou registros de contas, produtos, Student ou cobranças; a nova regra vale para eventos Student recebidos a partir desta versão. Não alterei Dashboard/PM2 principal: o processo `plataformaVivaion` manteve PID `1333550`, uptime superior a 3 dias e estado `online`.

#### Conferência dos parâmetros e estado público HML — 21/11/2026

- As regras de benefício vigentes no banco próprio HML estão conforme a decisão comercial: pós-graduação 12 meses; formação 6; curso livre, evento, imersão, seminário, mentoria e natureza adicional `outro` 3 meses.
- A integração de pausa Appmax está efetivamente desativada; IDs e segredos de sandbox permanecem ausentes. Nenhum ciclo de cobrança pode ser considerado homologado.
- O catálogo profissional HML tem 1 perfil pendente e 1 versão em rascunho; não há perfil aprovado/publicado. Portanto, a busca pública não exibe profissionais reais no momento. Não criei perfis fictícios para preencher a busca.

### Reconciliação do relatório recebido e smoke final — 21/11/2026

- Revisei o relatório recebido com os commits 9fb6f55 e 6b6e7fe contra os repositórios presentes na VPS. Ambos estão na ancestralidade da release de produto f558ad3; as correções de saldo, identidade do avaliador, retirada de consentimento e paginação descritas no relatório fazem parte do código publicado em HML. O workspace compartilhado segue na branch chat-mcp/conecta-hml-0df1072, HEAD 538ebf27c81634e0244d01c88d4a067a8b94f553.
- O release manifest HML confirma source_commit=f558ad38259881ed77fa5b520cb1ca7ad0452c8c; product-hml/current resolve para releases/f558ad3. A migration head é 0033_paid_cycle_credit.
- A aba está no Dashboard existente: Apache serve o bundle 115b6fc02046639ff75300022702708533fbe527 pelo domínio dashboard.vivaion.com.br e encaminha /api/conecta/admin/ ao BFF HML dedicado 163dcac. A interface contém o módulo Vivaion Conecta. As rotas summary, subscriptions e gamification retornam 401 MISSING_TOKEN sem sessão, demonstrando que o proxy alcança o BFF e a autenticação continua fechada. A sessão administrativa humana e as mutações não foram exercitadas.
- Smoke local sem gravar dados: API HML /api/v1/healthz=200, /api/v1/readyz=200, perfil sem autenticação=401; Dashboard público=200; API administrativa do Dashboard sem token=401. O PM2 plataformaVivaion continuou online, PID 1333550; não houve restart nem alteração do backend principal nesta conferência.
- Reexecutei a suíte no workspace: 241 passed, 2 skipped, 1 warning. Os dois skips são os testes concorrentes que requerem URL de PostgreSQL sintético isolado. compileall e git diff --check também passaram. O relatório anterior registra execução separada desses dois testes com PostgreSQL 17 descartável (2 passed) e suíte total de 243 aprovados naquele ensaio; esta execução não iniciou banco local, por isso os dois ficaram em skip.
- Estado funcional HML: há um perfil pendente e uma versão em rascunho, sem profissionais públicos aprovados; a busca vazia é consistente com esse estado. Appmax e decisões de revisão permanecem travados por ausência de credenciais sandbox e mapeamento institucional verificado de identidade. Não habilitei pagamentos, não inventei vínculos e não criei perfis de teste públicos.
- Conclusão: a aplicação Conecta e a aba administrativa estão instaladas no HML e no Dashboard existente, mas não é correto declarar homologação ponta a ponta concluída enquanto faltarem sessão autenticada de operador e aprovação de perfil, sandbox financeiro, ensaio autorizado da origem Student e testes operacionais com atores reais autorizados.


### Verificação da ligação Dashboard → Student HML — 21/11/2026

- Revalidei o caminho da aba Integrações no bundle ativo do Dashboard (115b6fc). O BFF HML (163dcac) tem a rota protegida student-source-status e encaminha a consulta somente ao endpoint loopback fixo do clone Student HML (127.0.0.1:18881). A URL e a chave dedicada estão configuradas no arquivo root-only; os valores secretos não foram exibidos.
- Consulta GET interna autenticada, sem alteração de dados, respondeu HTTP 200: ambiente HML, worker ativo, receptor configurado, 2 bancos verificados, 0 sem schema de outbox, sem itens pendentes/retry/erro nos eventos de adesão/produto, e versões do backfill v7/consentimento v4.
- O backfill do clone tem 1 vínculo ativo aguardando atualização de consentimento, 0 com o consentimento atual, 1 pendente e 0 concluídos. Não forcei o backfill nem simulei aceite; o titular precisa renovar o consentimento no Student HML para concluir essa prova. Estes números pertencem ao clone Student HML e não comprovam um evento iniciado no Student de produção.
- A rota do Dashboard sem Bearer token segue retornando 401; o acesso protegido continua exigindo a autenticação e permissão conecta:admin:read. A antiga verificação 404 feita diretamente na porta 8081 não é falha do endpoint do clone: a rota de status fica no BFF HML e consulta o serviço Student HML em 18881.


### Verificação dos workers HML — 21/11/2026

- Readiness da API retornou status ready e schema_current=true.
- Os timers de sincronização de assinatura, outbox de e-mail e avisos estão ativos; suas últimas execuções terminaram com Result=success e ExecMainStatus=0.
- Nas execuções recentes, o worker de assinatura informou enabled=false, pending=0 e processed=0; a pausa Appmax continua fechada até a homologação do sandbox. O worker de e-mail informou dead=0, retrying=0 e sent=0 no período observado, sem mensagens pendentes.
- Nenhuma cobrança ou mensagem foi iniciada nesta verificação. O processo principal PM2 plataformaVivaion permaneceu online sem restart.


### Otimização e release estática da aba Conecta no Dashboard — 21/11/2026

- Em /srv/vivaion-dev/worktrees/dashboard-conecta-admin-livebase, commit 00eddd668dd2d8a4520403bc85c22982b46d3b5b torna ConectaAdmin lazy-loaded, preservando o mesmo gate de permissão. Um fallback acessível informa o carregamento ao abrir a aba.
- O typecheck passou. O build de produção em diretório temporário passou; o chunk inicial JavaScript caiu de 1.872,36 kB para 1.776,86 kB. O módulo Conecta foi separado em ConectaAdmin-CpfmtgIi.js (95,24 kB, 23,20 kB gzip), carregado ao abrir a aba. Vite ainda reporta advertências pré-existentes de imports mistos em outras páginas e chunk inicial acima de 500 kB.
- A primeira tentativa de build no dist existente foi recusada por EACCES porque havia artefatos root-owned; nenhum arquivo foi removido. Reexecutei typecheck/build com outDir temporário exclusivo.
- Release estática ativa: /var/www/dashboard.vivaion.com.br/releases/ui-conecta-lazy-load-00eddd66; rollback preservado em /var/www/dashboard.vivaion.com.br/releases/ui-conecta-appmax-subscription-events-115b6fc0. O symlink atual-ui foi trocado atomicamente; não reiniciei Apache nem PM2.
- Smoke após publicação: Dashboard /=200, version.json aponta para 00eddd668dd2d8a4520403bc85c22982b46d3b5b com dirty=false, bundle principal e chunk lazy Conecta=200; endpoint administrativo sem token continua 401 MISSING_TOKEN. Conecta API health=200 e ready/schema_current=true; BFF, API e web HML ativos. PM2 plataformaVivaion permaneceu PID 1333550, online.
- A suíte Python inteira foi executada nesta etapa com PostgreSQL 17 em container descartável sem rede, DB conecta_workspace_codex_20261121 e socket Unix exclusivo: 243 passed, 1 warning. Container e socket foram removidos; nenhuma base real foi usada.

### Mensagem de consentimento histórico na aba Conecta — 21/11/2026

- Atualizei `frontend/src/modules/conecta/ConectaAdmin.tsx` no worktree `/srv/vivaion-dev/worktrees/dashboard-conecta-admin-livebase`, commit `a8737bb593e7f54d714b804d3e2482771f336c7f`. Quando o status agregado informa vínculos Student HML que precisam de consentimento atualizado, a tela explica que o titular deve aceitar a versão indicada antes do backfill e que a fila não deve ser forçada nem marcada como sincronizada.
- Typecheck e build limpo do commit passaram. O build foi gerado em `/tmp/conecta-dashboard-ui-a8737bb5`; não sobrescrevi artefatos root-owned existentes no `dist` do Dashboard.
- Publicação estática ativa: `/var/www/dashboard.vivaion.com.br/releases/ui-conecta-consent-refresh-a8737bb5`; `current-ui` aponta para esse release. Rollback preservado em `/var/www/dashboard.vivaion.com.br/current-ui.rollback-conecta-consent-20261121`, apontando ao release anterior `ui-conecta-lazy-load-00eddd66`. Manifesto registra o commit e hashes dos arquivos.
- Smoke local com SNI: Dashboard `/`=200 e `version.json` aponta para `a8737bb593e7f54d714b804d3e2482771f336c7f`, `dirty=false`; o bundle lazy `ConectaAdmin-NqXot8Bw.js`=200 e contém a mensagem de consentimento. A API administrativa sem sessão retorna 401 `MISSING_TOKEN`, como esperado. Conecta HML `/api/v1/readyz` permanece `ready`, `schema_current=true`.
- `plataformaVivaion` permaneceu online com PID `1333550`; não houve reinício do PM2 nem alteração no backend principal, banco, Student de produção, Apache ou cobrança.
- O status consultado continua sendo do clone Student HML. Um vínculo precisa que seu titular aceite o consentimento v4; a interface torna essa dependência explícita. Isso não comprova consentimento na origem Student de produção. Permanece necessária uma sessão humana autorizada no Student HML para completar o teste histórico.

### Correção da auditoria do BFF de revisão — 21/11/2026

- A inspeção inicial deste turno encontrou um arquivo legado de rotas (`backend/src/routes/conecta-admin.ts`) sem assinatura da identidade Conecta. Esse arquivo não é o processo HML ativo. Confirmei o `ExecStart` do serviço: ele executa `/srv/vivaion-conecta/dashboard-hml/current/backend/dist/conecta-admin-hml.js`.
- O BFF HML ativo, release `163dcac` / source commit `163dcac7305144630cfe40738115b2625cab0155`, já resolve o vínculo explícito por operador, inclui `reviewer_conecta_account` no HMAC e envia o cabeçalho assinado. Sem vínculo retorna `503 CONECTA_REVIEWER_IDENTITY_UNVERIFIED`; portanto, não aprova silenciosamente.
- `/etc/vivaion-conecta-dashboard-hml.env` não contém `CONECTA_ADMIN_REVIEWER_LINKS_JSON` (0 operadores mapeados). Confirmei somente presença/ausência e quantidade, sem mostrar valores secretos. A configuração ausente é intencionalmente fail-closed; precisa ser preenchida por operador institucional após verificação da identidade e da conta Conecta correspondente.
- O bundle ativo do Dashboard já traduz esse erro em orientação ao operador. Serviço BFF permanece ativo e `/healthz` retorna `200`. Nenhuma alteração foi feita no BFF ou em configuração de identidade neste turno.

### Verificação operacional de antivírus e e-mail HML — 21/11/2026

- Os serviços de API, web e BFF do Conecta HML estão ativos; `healthz`=200 e `readyz` informa `schema_current=true`. `clamav-daemon` e `clamav-freshclam` estão ativos. O socket local `/run/clamav/clamd.ctl` está disponível e a atualização de assinaturas consta no log do daemon.
- Rodei uma verificação sintética EICAR via `clamdscan --stream` como usuário do serviço (`vscdev`): o scanner rejeitou a assinatura de teste (retorno esperado 1). O arquivo sintético foi removido imediatamente; nenhum documento real foi lido ou alterado.
- As variáveis não secretas confirmam que host/porta/usuário/senha SMTP estão configurados no ambiente root-only; não exibi valores nem enviei e-mail nesta auditoria. Uma tentativa SMTP real de ponta a ponta continua sendo evidência separada, não inferida por haver configuração.
- A configuração Appmax continua desativada e sem confirmação de sandbox; nenhum pagamento, e-mail ou documento real foi iniciado nesta verificação.

### Verificação corrente da integração Student HML e documento enviado — 21/11/2026

- Consultei o status agregado autenticado do emissor Student HML: schema pronto, worker ativo a cada 5 s, receptor configurado, duas bases verificadas e nenhuma sem outbox. Há 1 evento `student.conecta.opted_in`, 2 concessões e 2 revogações entregues; pendentes, tentativas e erros estão em zero. Esses dados são do HML e não comprovam a integração com Student de produção.
- O backfill histórico v7 permanece pendente para 1 vínculo ativo sem consentimento atualizado; consentimento corrente é `2026-11-18-v4`, com 0 vínculos aceitos na versão corrente e 0 backfills completos. O titular precisa aceitar v4 no Student HML; não alterei consentimentos nem forcei a fila.
- Consultei apenas agregados do banco Conecta HML: 1 perfil pendente, 1 versão em rascunho e 1 documento com scan status `clean`; não há perfil aprovado/publicado. Isso confirma que o anexo do cadastro foi armazenado e passou pelo antivírus, mas ainda depende de revisão humana.
- Testei o fluxo real `store_private_document` do release ativo como usuário do serviço, usando um PDF sintético limpo e um PDF sintético contendo a assinatura EICAR no stream: resultado `clean` e `rejected`, respectivamente. O diretório temporário privado e seus arquivos foram removidos. Nenhum documento de usuário foi aberto, alterado ou reenviado.
- Nenhuma alteração de dados ocorreu na integração Student ou no banco Conecta durante as consultas; nenhuma aprovação foi registrada.

### Acesso direto à renovação de consentimento Student HML — 21/11/2026

- Confirmei que o portal Student HML está publicado no mesmo domínio do Conecta em `/student-hml/`, com API isolada em `/api/student-hml/`. A rota de configurações de conta responde com a aplicação; a API protegida sem sessão responde 401, como esperado.
- O build ativo do portal é `unyom-portal:conecta-student-history-hml-00f2a5b`. A interface implementa `Atualizar autorização do Conecta` para vínculo antigo, sem exigir revogar primeiro. Essa ação só é executada pelo próprio titular autenticado.
- Para reduzir a fricção no Dashboard, acrescentei na mensagem de consentimento pendente da aba Integrações o link direto `https://conecta-hml.vivaion.com.br/student-hml/student/perfil`, abrindo em nova aba. Commit de UI `32a71ae980cea85918baddb180e753df7d81de53`; typecheck e build de produção passaram.
- Release estática ativa `/var/www/dashboard.vivaion.com.br/releases/ui-conecta-student-consent-link-32a71ae9`; release anterior `ui-conecta-consent-refresh-a8737bb5` preservado para rollback. Manifesto e `version.json` indicam o commit exato com `dirty=false`.
- Smoke local: Dashboard `/` e módulo Conecta servidos; bundle contém o link exato; API administrativa sem sessão continua 401; portal Student HML responde 200; Conecta HML readiness `ready/schema_current=true`; PM2 `plataformaVivaion` continua online no PID `1333550`.
- O link remove a barreira de navegação, mas não executa consentimento nem transmite sessão do Dashboard. O titular deve entrar no Student HML e confirmar a atualização para o histórico ser importado.

### Desativação do serviço sintético de demonstração — 21/11/2026

- Confirmei que o vhost HML ativo serve a aplicação de produto em API `127.0.0.1:8089` e web `127.0.0.1:8087`; a unidade `vivaion-conecta-demo.service` era apenas sintética, isolada em `127.0.0.1:8088`, sem referência em qualquer vhost habilitado. O arquivo SSL antigo na área `sites-available` não está habilitado.
- Conforme a orientação anterior para retirar o Conecta do modo demo, desabilitei e parei somente `vivaion-conecta-demo.service`. A unidade e os dados isolados foram preservados para reversão; não alterei o produto HML.
- Pós-ação: porta 8088 fechada; Conecta HML `/`=200 e `/api/v1/readyz`=`ready/schema_current=true`; Dashboard mantém release `32a71ae9`; PM2 `plataformaVivaion` PID `1333550` segue online. Não houve restart do PM2 ou do Apache.

### Rota de pré-verificação da identidade de revisor — 21/11/2026

- Acrescentei ao BFF administrativo HML `GET /api/conecta/admin/reviewer-identity-status`, sob a permissão `conecta:reviews:read`. A resposta revela apenas se o mapa de identidade está disponível e se o operador autenticado está mapeado; não expõe IDs. A política permanece fechada se faltar vínculo.
- Commit BFF `e5cb46ac9a14bd4d9d40e1d815b8851d80dfffb5`; deploy isolado ativo em `/srv/vivaion-conecta/dashboard-hml/releases/e5cb46a`, substituindo `163dcac`. Health check `/healthz`=200; a nova rota sem assinatura/autorização retorna 401. Reiniciei apenas `vivaion-conecta-admin-hml.service` pelo script de release com rollback; nenhum processo da plataforma principal foi reiniciado.
- Validação: `backend pnpm run typecheck` passou; os quatro testes de identidade passaram via `node --test -r ts-node/register`; o typecheck e build de produção do frontend candidato passaram. `vitest` não existe no backend; usei o executor nativo Node disponível, sem instalar dependências.
- Commit da UI candidata `4e77acc1` no worktree `/srv/vivaion-dev/worktrees/dashboard-conecta-admin-livebase`. Não publiquei essa UI: a rota proxy correspondente ainda não existe em `backend/src/routes/conecta-admin.ts` no Dashboard e o processo PM2 ativo não tem `CONECTA_ADMIN_API_URL`. Sem essa ponte, o fetch da UI falharia. A alteração fica candidata, sem tocar no frontend público ou no backend principal.
- `plataformaVivaion` permaneceu online no PID `1333550`; nenhum deploy/restart do PM2, banco, Apache, Student de produção, API de pagamento ou plataforma principal foi feito.
- Pendências que não posso executar legitimamente: titular aceitar o consentimento Student HML v4; equipe institucional mapear o operador real do Dashboard à conta administrativa Conecta após conferir identidade; profissional autorizado concluir revisão humana do perfil; fornecer credenciais de sandbox Appmax. Esses atos não são simulados pelo Codex.

### Dashboard administrativo consolidado no Conecta HML — 21/11/2026

- Reconciliei a interface administrativa do worktree HML com o módulo Conecta mais recente já desenvolvido e versionado para o Dashboard: commit HML `e177c2caecfaa0849d9f665363dad7521d1996e8` (`feat(conecta-hml): complete admin dashboard panels`). A cópia foi limitada a `frontend/src/modules/conecta`; não alterei o restante da plataforma nem o Dashboard principal.
- O painel HML agora reúne as áreas já previstas no módulo atual: visão geral, fila de profissionais, avaliações de atendimento, profissionais publicados/suspensão, benefícios com filtro/paginação, assinaturas/pagamentos/eventos Appmax, regras versionadas de mensalidade, selos/pontos e ledger, requisitos profissionais versionados, catálogo de cursos Student de produção somente leitura, cursos concluídos/histórico, integrações e auditoria. Inclui o aviso de identidade de revisor não mapeada e mantém mutações atrás de permissões e MFA.
- Conferi as chamadas administrativas encontradas nos componentes contra as rotas presentes no BFF HML, incluindo catálogo de produção Student, catálogo histórico do clone, consentimento/backfill, revisão, documentos, gamificação, cobrança e auditoria.
- Verificações: typecheck do frontend HML, typecheck do backend BFF, cinco testes focados e `git diff --check` passaram. O deploy via `deploy-conecta-admin-hml.sh` publicou `/srv/vivaion-conecta/dashboard-hml/releases/e177c2c`; o manifesto aponta para o commit exato. O bundle servido por `/admin-dashboard/version.json` informa o mesmo SHA e `dirty=false`.
- Smoke depois do release: página HML `/admin-dashboard/`=200; API do BFF `/healthz`=200; API do produto `/api/v1/readyz`=`ready/schema_current=true`; rota de revisor sem Bearer=401, como esperado. O endpoint e a chamada do catálogo de cursos Student de produção constam no bundle estático ativo.
- O serviço reiniciado foi exclusivamente `vivaion-conecta-admin-hml.service`. O PM2 principal `plataformaVivaion` permaneceu PID `1333550`, online; nenhum restart ou deploy do Dashboard principal, Student de produção, pagamentos ou banco de produção ocorreu.
- Limites de homologação funcional: não executei mutações reais nem acessei sessão administrativa autenticada. O HML segue sem vínculo institucional de revisor configurado; o consentimento Student v4 continua dependendo do titular; a revisão do perfil é decisão humana; e a Appmax Sandbox continua sem credenciais. A interface explicita esses estados e mantém as ações fechadas, mas essas condições impedem certificar ponta a ponta.

### Revalidação da integração e do Dashboard HML — 21/11/2026

- Reconfirmei o release `e177c2c` em `dashboard-hml/current`; `/admin-dashboard/` responde 200 e `version.json` indica `e177c2caecfaa0849d9f665363dad7521d1996e8`, `dirty=false`. A API Conecta retorna `ready/schema_current=true`; o BFF HML retorna health 200 e exige Bearer na rota administrativa (401 sem sessão).
- Reconsultei diretamente o endpoint agregado de status Student HML através do segredo interno, sem exibir o segredo nem ler dados pessoais: worker habilitado, polling de 5 s, receptor configurado, 2 bancos verificados e nenhum sem outbox. Eventos agregados: 1 adesão, 2 concessões e 2 revogações entregues; zero pendente, retry ou erro.
- Backfill v7: 1 vínculo ativo aguardando refresh do consentimento `2026-11-18-v4`; 0 vínculos com consentimento corrente e 0 completos. Somente o titular pode concluir essa atualização.
- Reconfirmei presença/ausência de configuração sem ler valores: SMTP HML configurado; `CONECTA_ADMIN_REVIEWER_LINKS_JSON` ausente; credenciais/identificadores Appmax ausentes. A sincronização de benefícios Appmax ainda não pode ser homologada.
- Serviço principal `plataformaVivaion` continua PID `1333550`, online. Não houve escrita em Student, produto ou banco; apenas consultas agregadas.

### Resumo de prontidão operacional no Dashboard HML — 21/11/2026

- Acrescentei à visão geral um quadro de prontidão com status de Student HML (worker, outbox e consentimento pendente), vínculo de revisor e Appmax Sandbox, com atalhos para as seções detalhadas. O quadro diferencia configuração de homologação concluída e trata respostas sem permissão como indisponíveis; não exibe segredo ou identificador pessoal.
- Commit `f734e643eee7a022aeab5318a30c52e916978f77` (`feat(conecta-hml): surface admin readiness overview`). Typecheck do frontend e BFF passaram. Release HML ativo `/srv/vivaion-conecta/dashboard-hml/releases/f734e64`; `version.json` corresponde ao commit exato com `dirty=false`; o bundle publicado contém as consultas e rótulos do novo quadro.
- Smoke: `/admin-dashboard/` responde 200, BFF `/healthz` responde 200 e API do produto `/api/v1/readyz` informa `ready/schema_current=true`. A consulta sem sessão continua protegida. Nenhum endpoint de escrita foi chamado.
- Apenas `vivaion-conecta-admin-hml.service` foi reiniciado pelo deploy versionado. `plataformaVivaion` continuou online no PID `1333550`.
- Os estados Student, identidade do revisor e Appmax permanecem dependentes dos atos/credenciais descritos acima; o novo quadro os torna visíveis ao operador em vez de presumir sucesso.

### Vínculo persistente dos revisores e smoke pós-publicação — 21/11/2026

- Implementei a gestão do vínculo Dashboard → conta de equipe Conecta dentro da aba administrativa. O operador só pode vincular a própria identidade autenticada, precisa de permissão administrativa e MFA recente; a conta Conecta precisa estar ativa e ter associação de equipe ativa. A relação é um-para-um, mostra somente e-mail mascarado e registra criação/remoção em auditoria. As decisões de revisão continuam bloqueadas sem vínculo persistido válido.
- Rebaseei a mudança sobre o release realmente ativo (`f558ad3`) após detectar que um worktree candidato partia de uma linha antiga e não continha as migrações até `0033_paid_cycle_credit`. Não publiquei esse candidato antigo. A nova migração é `0034_dashboard_reviewer_links`, descendente de `0033_paid_cycle_credit`.
- Commits do produto HML: `fa386ae` (`feat(conecta): persist dashboard reviewer links`), `6b31ab8` (`build(conecta): reuse matching isolated frontend dependencies`) e `9642a62` (contrato de teste de schema). O release ativo Product HML é `6b31ab8`; `9642a62` altera somente o teste, sem mudar o artefato executável. Commit do BFF/Dashboard: `d7e705f3` (`feat(conecta-admin): manage reviewer identity links`). Release ativo Dashboard/BFF HML: `d7e705f`.
- Validações: TypeScript frontend e backend do Dashboard aprovados; teste backend do BFF aprovado; compilação Python aprovada; suíte Python completa: `242 passed, 2 skipped`; cadeia completa Alembic aplicada em PostgreSQL temporário até `0034` e tabela/constraints conferidas. Build Svelte executado sem erros/avisos. A primeira execução da suíte revelou que o teste de contrato do schema não listava a tabela nova; corrigi em `9642a62` e a suíte passou integralmente. O Pytest foi instalado em diretório temporário, fora do ambiente ativo.
- Smoke pós-deploy: Product API `ready`, `schema_current=true`; Product API, web e BFF ativos; `/admin-dashboard/`=200; BFF `/healthz`=200; endpoint administrativo sem sessão=401; o `version.json` do Dashboard indica `d7e705f3946cf6bff6f731cfead9253d2dab37bd`, `dirty=false`; versão Alembic HML=`0034_dashboard_reviewer_links`.
- A execução modificou apenas releases e banco do Conecta HML, além do relatório. `plataformaVivaion` permaneceu online, PID `1333550`; não houve restart ou deploy do Dashboard principal, Student de produção ou PM2 principal.
- A configuração real do vínculo permanece deliberadamente pendente de um administrador autenticado: a equipe precisa conferir qual conta de equipe pertence ao operador, e o titular deve concluir a confirmação institucional na nova seção do painel. Não usei uma sessão alheia nem escolhi conta em nome da equipe.
- Gaps externos atuais: titular aceitar o consentimento Student HML v4 para o backfill histórico; revisão profissional humana do perfil/documento já enviado; credenciais/IDs Appmax Sandbox para testar cobrança e sincronização; DNS e VirtualHost Apache para `conecta.vivaion.com.br`. A consulta DNS não retorna endereço para `conecta.vivaion.com.br`, enquanto HML resolve para `186.194.49.174`; Apache só anuncia o vhost HML. Não alterei DNS, vhost nem serviços de produção.

### Continuação da homologação no workspace compartilhado — 21/11/2026

- Sincronizei a implementação do produto publicada no HML com o workspace `chat-conecta-hml-0df1072`, que usa o mesmo conteúdo-base do release ativo. Commits espelhados no workspace: `c93f1b2` (vínculo persistente), `b8d407d` (dependências de build isoladas) e `5ebf4ac` (contrato do schema). O relatório está registrado no commit `7025531`.
- Reexecutei a suíte Python diretamente no workspace compartilhado: `242 passed, 2 skipped`. Os seis testes de navegador Playwright passaram (`npm run test:browser`): busca/paginação, navegação ao perfil, persistência de rascunho, checkout sintético sem criar pagamento, moderação que bloqueia documento em quarentena e exibição do saldo já pago. O Chromium foi guardado em cache temporário, sem instalar dependências do sistema, e o teste não fez chamadas externas.
- Reconsultei o status agregado Student HML pelo endpoint interno: worker habilitado, receptor configurado, polling de 5 s, duas bases conferidas e nenhuma sem outbox; uma adesão, duas concessões e duas revogações entregues, sem pendências/erros de outbox. O histórico v7 segue com 1 vínculo ativo, 0 consentimentos v4, 1 aguardando consentimento e 0 backfills completos. A pendência requer ação do titular; nenhum vínculo ou evento foi alterado.
- HML permanece nos releases Product `6b31ab8` e Dashboard/BFF `d7e705f`; API `ready/schema_current=true`, rotas do Dashboard protegidas sem sessão e serviços ativos. `plataformaVivaion` continua online no PID `1333550`.


### Continuação da homologação pós-correção de evidência — 22/11/2026

- Publiquei no Conecta Product HML o release `a08b1ca7809eabe7685a1a8f01886d2be8b9f4ae`. O symlink `current` aponta para `/srv/vivaion-conecta/product-hml/releases/a08b1ca`; os serviços API, web e BFF do Dashboard HML estão ativos.
- Corrigi o envio para avaliação humana: um perfil com profissão sem tipo de documento obrigatório não pode ser enviado apenas com foto pública. É necessária ao menos uma comprovação profissional digitalizada e limpa; a foto continua sendo apenas foto de perfil. O teste de regressão no release implantado passou (`1 passed, 29 deselected`).
- Na revisão integral do commit no workspace: `243 passed, 2 skipped`; `compileall` passou. O frontend Svelte passou `svelte-check` sem erros/avisos, build de produção passou e os quatro testes Node passaram.
- Smoke verificado diretamente no serviço HML: `/api/v1/readyz` retorna `ready`, `schema_current=true`; endpoint `/api/v1/admin/dashboard-reviewer-links/current` retorna 401 sem sessão, conforme esperado; `/admin-dashboard/` retorna 200. A versão Alembic permanece em `0034_dashboard_reviewer_links (head)`.
- Nenhuma decisão de perfil foi registrada. Continuam zero profissionais aprovados/publicados; isso mantém a busca vazia até que a equipe analise e decida sobre evidência real. Não injetei dados fictícios. A revisão humana e o consentimento pertencem aos titulares/equipe e não foram simulados.
- Não houve alteração de banco, autenticação, PM2 ou backend principal da plataforma Vivaion. As chamadas acima foram leituras e health checks; deploy somente nos serviços/release do Conecta HML.

### Ações finais fora do alcance autônomo do Codex

1. **Consentimento do titular no Student HML:** o titular do vínculo deve entrar em `https://conecta-hml.vivaion.com.br/student-hml/student/perfil`, autenticar-se e atualizar a autorização do Conecta para a versão corrente. Depois disso, o worker deve entregar o evento e o backfill histórico pode ser revalidado. Não forçar consentimento nem usar conta de terceiro.
2. **Revisão profissional humana:** o titular deve completar o rascunho e enviar diploma, registro profissional, certificado de especialidade ou outra comprovação válida; a equipe deve conferir documentos, conselho/registro quando aplicável, escopo profissional e decidir aprovar, pedir correção ou rejeitar. Um administrador autenticado com MFA recente deve vincular a própria conta revisora na aba Vivaion Conecta do Dashboard; ninguém deve aprovar o próprio perfil.
3. **Appmax Sandbox:** o responsável pela conta Appmax deve fornecer/gerar credenciais e identificadores do ambiente Sandbox. Inserir no arquivo root-only `/etc/vivaion-conecta-product-hml.env` as variáveis `APPMAX_SANDBOX_CLIENT_ID`, `APPMAX_SANDBOX_CLIENT_SECRET`, `APPMAX_SANDBOX_SITE_ID`, `APPMAX_SANDBOX_APP_ID`, sem compartilhar valores no chat. Com isso posso configurar e testar checkout, confirmação/duplicidade de webhook, pausa durante benefício, retomada, estorno/cancelamento proporcional e inadimplência/carência.
4. **DNS de produção:** o administrador do DNS deve criar o registro `A conecta.vivaion.com.br -> 186.194.49.174`. Após propagação, posso configurar e validar o VirtualHost/TLS de `conecta.vivaion.com.br`, checar isolamento, redirecionamentos e readiness e preparar a migração gradual de HML para o domínio real.

Até a conclusão e evidência desses quatro itens, o sistema está homologado tecnicamente em HML, mas não pode ser declarado pronto para lançamento público.


### Retomada do fechamento HML e auditoria do Dashboard — 22/11/2026

- Confirmei a VPS `sp1-sd-paivaavila-1` como `ubuntu` com sudo e revalidei o workspace compartilhado. Product HML está no release `a08b1ca7809eabe7685a1a8f01886d2be8b9f4ae`; Dashboard BFF HML permanece no release `d7e705f`. API, web e BFF HML estão ativos. O Dashboard principal serve a aba Conecta via `current-ui -> ui-conecta-reviewer-links-394704e3`, sem reiniciar nem alterar a plataforma principal.
- Verifiquei a superfície administrativa publicada: módulos de visão geral, revisão profissional, profissionais publicados, avaliações, benefícios, assinaturas, gamificação (selos e pontos), requisitos profissionais, catálogo e integração Student, vínculo de revisores e auditoria. A interface mostra configuração/estado do Appmax e fila de eventos, sem habilitar cobrança até as credenciais serem configuradas.
- Smoke pelo VirtualHost local com SNI: `dashboard.vivaion.com.br/` e asset `ConectaAdmin-BVLNSXZ2.js` respondem 200; `/api/conecta/admin/summary` sem sessão responde 401. Em `conecta-hml.vivaion.com.br`, `/admin-dashboard/` e `/api/v1/readyz` respondem 200; a readiness retorna `ready/schema_current=true`; `/api/v1/admin/dashboard-reviewer-links/current` sem sessão responde 401.
- Revalidei o estado agregado do banco isolado `vivaion_conecta_hml`: 2 vínculos Student ativos; 1 perfil profissional em estado `pending`; 1 documento de tipo `other`, com scan `clean`; 2 benefícios Student revogados; 0 assinaturas e 0 pagamentos. Há zero vínculos de revisores Dashboard e uma associação ativa de equipe com papel `admin`. Nenhum dado pessoal ou conteúdo documental foi consultado. O consentimento atual e a decisão humana permanecem pendentes.
- Os timers de sincronização de assinatura, fila de e-mail e avisos de expiração estão ativos. As credenciais Appmax sandbox continuam ausentes; `conecta.vivaion.com.br` não resolve, enquanto o host HML resolve para `186.194.49.174`.
- Validações no commit implantado/workspace compartilhado: Python `243 passed, 2 skipped`; Node `4/4`; Playwright browser smoke `6/6`; `svelte-check` sem erros ou avisos; build Vite/adapter-node aprovado. O primeiro browser run não executou os casos porque o Chromium estava ausente; instalei o navegador em cache temporário `/tmp/conecta-playwright-browsers` e a repetição passou integralmente.
- Não houve chamadas de escrita ao Student nem decisões de revisão, pagamentos ou alterações de DNS. Nenhum serviço da plataforma Vivaion foi reiniciado. O estado atual permanece HML, isolado e protegido.

### Próxima sequência após as ações externas

1. Após o titular atualizar o consentimento Student HML, conferir outbox, evento entregue e backfill histórico; corrigir qualquer incompatibilidade sem editar o banco Student de origem.
2. Após a equipe validar o profissional e o revisor autorizado concluir o vínculo, acompanhar a decisão humana na fila, verificar publicação e confirmar a busca pública com o perfil real.
3. Após disponibilizarem a Appmax Sandbox no arquivo root-only, testar o ciclo real de checkout, pagamentos, notificações/webhooks idempotentes, pausa durante benefício, retomada, estorno proporcional e carência de 60 dias.
4. Após propagação do DNS, configurar o VirtualHost e o certificado TLS do domínio oficial, validar segurança e saúde ponta a ponta e fazer a migração controlada de HML para o host final.


### Ajuste de instalação Appmax e novo release — 22/11/2026

- Ao comparar o endpoint de instalação com a documentação oficial atual da Appmax, corrigi um erro: cada chamada válida de health check agora gera um UUID v4 novo, grava-o atomicamente e devolve exatamente o valor gravado. Antes, o endpoint devolvia o mesmo identificador em reinstalações, podendo deixar o checkout associado a um `external_id` antigo. O release Product HML é `4524228a075d9309126c2c037141ab6397f0d37b`; `/srv/vivaion-conecta/product-hml/current` aponta para `/srv/vivaion-conecta/product-hml/releases/4524228`.
- Adicionei duas regressões: UUID novo e persistido a cada health check; app numérico não autorizado não altera o identificador. Os dois testes passaram no próprio release ativo. Na suíte completa do workspace, `245 passed, 2 skipped`; compileall passou. O deploy repetiu `svelte-check` sem erros/avisos e build Vite/adapter-node; API, Web e BFF ficaram ativos; `/api/v1/readyz` continua `ready/schema_current=true`; rotas administrativas anônimas continuam 401; vhost e `/admin-dashboard/` retornam 200.
- Revisei a documentação Appmax atual. As credenciais do painel API para a própria loja são credenciais de merchant e diferem das credenciais do desenvolvedor de Appstore. Além disso, os webhooks da aba API da loja têm formato próprio (`environment`, `event`, `data`) e não carregam `app_id` nem `site_id`. O receptor do release HML atual implementa apenas o formato de webhooks Appstore, verificando `app_id`/`site_id` e confirmando cada evento na API. Portanto, não se deve registrar a URL atual como webhook da aba API do painel; para usar o código agora, é necessário instalar o app Appstore Sandbox na loja e configurar o webhook Appstore. O adaptador do webhook de painel continua sendo uma melhoria técnica possível, caso a Vivaion prefira credenciais diretas de API para sua própria loja.
- Referências oficiais consultadas: [instalação do aplicativo](https://docs.appmax.com.br/guides/instalacao), [credenciais da própria loja via painel](https://docs.appmax.com.br/guides/meus-tokens) e [webhooks do painel](https://docs.appmax.com.br/guides/webhooks-painel).
- As credenciais/IDs Appmax continuam ausentes; não houve chamada de autorização, pagamento ou webhook real. Continuam necessários: App UUID, App Numerical ID, `site_id`, instalação Sandbox e credenciais merchant resultantes. O perfil humano segue pendente, não existe vínculo de revisor, e o titular ainda não atualizou consentimento. `conecta.vivaion.com.br` segue sem DNS.
