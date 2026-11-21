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
