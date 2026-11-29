# Estado operacional Eduzz — Vivaion Conecta HML

**Verificado em:** 29/11/2026 · **Ambiente:** `conecta-hml.vivaion.com.br`

Este documento prevalece sobre os trechos de planejamento histórico nos documentos `EDUZZ_API_READ_ADAPTER.md`, `EDUZZ_OPERACAO_ASSISTIDA.md` e `PLANO_INTEGRACAO_EDUZZ_CONECTA.md` quando houver divergência de estado.

## Estado revalidado após as releases HML — 29/11/2026, 09:23 UTC

Esta seção descreve o estado observado após as releases atuais. Os trechos posteriores registram evidências e releases anteriores; em divergência, esta seção prevalece.

- **API e produto HML:** `/srv/vivaion-conecta/product-hml/current` aponta para `3ff8504`; `/api/v1/healthz=200` e `/api/v1/readyz=200`; migração de schema `0040_course_topics`. Site `conecta-hml.vivaion.com.br` respondeu `200` no VirtualHost local com SNI.
- **Administração dentro do Dashboard:** a aba institucional usa a release estática `ui-conecta-eduzz-ops-c7317ee5` (commit `c7317ee5`) em `/var/www/dashboard.vivaion.com.br/current-ui`; manifesto e checksums conferidos. A release anterior está preservada em `current-ui.rollback-conecta-eduzz-ops-20261129` (release anterior `ui-conecta-eduzz-panel-e399d906`). A atualização corrigiu as duas indicações separadas do webhook existente e do relay HML, removeu da interface a criação direta de webhook e mostrou a URL canônica da oferta. O bundle antigo não apresenta mais orientação para criar um segundo webhook.
- **BFF HML:** release `platform-237b34f-conecta-admin-hml`; `127.0.0.1:8093/healthz=200`. O resumo administrativo anônimo continua retornando `401`. O bundle da aba continua ligado ao BFF HML, sem alterar serviços da plataforma.
- **Eduzz e relay:** `webhookEduzz` e o relay isolado HML estão ativos; `127.0.0.1:3001/health=200` e `127.0.0.1:8094/healthz=200`. A rota de ingresso já foi exercitada com evento sintético HMAC, sem PII, e encaminhou ao HML sem conceder assinatura ou benefício. Evento sintético e dados de teste foram removidos. Não houve entrega originada pela Eduzz.
- **Consulta da configuração de webhook Eduzz:** OAuth de catálogo autenticou, mas `GET /webhook/v1/subscription` retornou `403`; a credencial OAuth não tem autorização suficiente (`webhook_read` retornou `403`). Nenhuma configuração foi criada ou alterada. A configuração ativa da conta e um ping originado pela Eduzz ainda precisam ser conferidos no MyEduzz.
- **Catálogo Eduzz (somente leitura):** produto `3161694` ativo como assinatura; oferta `2406162`, BRL 9,90; URL canônica `https://chk.eduzz.com/u2px72ll`. A API de catálogo não expõe periodicidade. `monthly_recurrence_verified=false`, sem declaração auditada. Checkout Conecta permanece fechado.
- **Operação financeira:** os timers de sincronização de assinatura, outbox de e-mail e avisos de vencimento estão ativos e os últimos serviços finalizaram com `success`. A base HML permanece sem eventos, tentativas de checkout, pagamentos ou assinaturas Eduzz reais. Não houve compra ou cobrança.
- **Estado agregado HML:** 3 contas, 2 vínculos Student ativos, 4 conclusões acadêmicas importadas; as 4 datas de conclusão antecedem tanto a criação da conta Conecta quanto o vínculo Student. Há 45 eventos Student processados e 1 ignorado; 14 benefícios de produto (1 ativo, 13 revogados). O período ativo calculado inicia em `07/12/2026` e vence em `07/12/2027`. Há 2 perfis (1 aprovado, 1 pendente) e 3 documentos, todos com verificação `clean`. Nenhum dado pessoal ou conteúdo de documento foi lido.
- **Entrega de e-mail:** a outbox HML registra 2 mensagens de ativação de conta entregues; não há mensagens pendentes ou em falha definitiva. Ainda não há avisos de vencimento, pois o benefício ativo só começa em dezembro de 2026.
- **Proteção da plataforma:** `plataformaVivaion` e `webhookEduzz` permaneceram `online`. Não reiniciei serviços da plataforma; somente publiquei a release estática autorizada da aba Conecta. Os serviços API, web, BFF, relay e sidecar Student HML estão ativos.
- **Validação da interface:** typecheck passou; build de produção passou; Playwright do Conecta passou `2/2`, incluindo Integrações com dados parciais e renderização das 11 seções administrativas. O build ainda mostra avisos já existentes de chunks/imports do Dashboard.

## Verificação posterior das APIs Eduzz — 29/11/2026, 09:35 UTC

- A lista de webhooks foi consultada em modo somente leitura com a credencial já usada pelo processo `webhookEduzz`; a resposta contém **três configurações ativas**: uma rota de compra Meta e as rotas Vivaion `/eduzz/invoices` e `/eduzz/contracts`. Nenhuma configuração foi criada ou modificada. A aplicação OAuth exclusiva do Conecta continua sem `webhook_read`; isso não impede a inspeção pelo token do webhook existente.
- A consulta abrangeu todas as páginas de contratos criados entre 01/11/2026 e 30/11/2026. A Eduzz retornou 20 contratos na conta nesse período, nenhum para o produto Conecta `3161694`. A consulta foi agregada em memória; dados de clientes não foram exibidos ou gravados. Portanto, não há contrato real de Conecta para conferir mensalidade ou exercitar conciliação.
- A documentação oficial de leitura de contratos expõe frequência da recorrência, próxima cobrança, status e dados da interrupção. A API documenta reativação com `myeduzz_subscriptions_write`; esse recurso permanece desligado no HML, sem credencial de escrita. Não localizei endpoint público documentado para suspender contratos. A suspensão continua assistida/manual até confirmação da Eduzz. Referências: [consulta de contratos](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions), [reativação](https://developers.eduzz.com/reference/api/post-myeduzz-v1-subscriptions-id-reactivate).
- Estado dos serviços revalidado: API `healthz=200`, `readyz=200` com schema atual; BFF e relay `healthz=200`; página do Conecta HML `200`; resumo administrativo sem sessão `401`. Nenhum serviço foi reiniciado nesta verificação.

## Suíte completa e integridade da release — 29/11/2026, 09:42 UTC

- Após atualizar o verificador de release no workspace, a release HML ativa passou na validação de integridade. O verificador anterior aceitava apenas o manifesto offline schema 2, enquanto o deploy do produto gera schema 1; agora ambos são aceitos e caches Python gerados em runtime são ignorados. Quatro testes cobrem os dois formatos, conteúdo alterado e cache runtime.
- Validação do produto: suíte completa Python `322 passed, 2 skipped`, `compileall` e verificação da release ativa passaram após a correção. O aviso remanescente é somente a depreciação do alias Starlette `anyio.abc.BlockingPortal`.
- Validação do site: `npm test` 4/4, `svelte-check` sem erros/avisos, build SvelteKit concluído e browser smoke 7/7. Casos incluem filtros/paginação, perfil, rascunho, checkout sem criar pagamento no refresh, moderação e benefício histórico com início em 07/12.
- Validação administrativa: build/typecheck do Dashboard concluídos; BFF TypeScript e 3 testes de segurança passaram; Playwright das 11 áreas e aba Eduzz passou 2/2. A checagem das somas SHA-256 dos arquivos da release estática ativa passou. A compilação geral mantém avisos de chunks já existentes.
- Essas validações foram executadas em worktrees locais. Nenhum serviço foi reiniciado ou publicado durante a rodada.

## Busca pública HML e elegibilidade até o lançamento — 29/11/2026, 09:48 UTC

- O catálogo público HML respondeu com 16 filtros de profissão, nenhuma cidade e `has_public_professionals=false`. A busca POST, feita com origem e cabeçalho de produto corretos, retornou `total=0`.
- Consulta agregada ao PostgreSQL HML: 2 perfis profissionais no total; 1 aprovado, não suspenso, com conta ativa e versão aprovada. Nenhum tem benefício comercial elegível hoje; esse perfil possui somente um benefício com início futuro. Nenhum dado pessoal foi consultado ou exibido.
- Uma avaliação da mesma regra para `2026-12-07T03:00:00Z` (meia-noite de Brasília) resulta em 1 perfil elegível. O navegador no domínio HML recebeu HTTP 200, mostrou “Ainda não há profissionais com perfil liberado para exibição”, contou `0 profissionais`, sem erros JavaScript ou chamadas externas.
- A busca vazia atual é consequência esperada do início dos benefícios na data de lançamento, não falha da busca. A UI já informa que perfis precisam de avaliação e conta regular; nenhuma elegibilidade ou perfil fictício foi criado para preencher os resultados.

## Campos de recorrência do catálogo — 29/11/2026, 09:51 UTC

- Reconsultei em modo somente leitura os endpoints do produto `3161694` e da oferta `2406162` usando o aplicativo HML. A validação de detalhes de catálogo passou: produto ativo, tipo `subscription`, preço/oferta esperados e URL canônica correspondente.
- Os nomes dos campos retornados no produto e na oferta foram inspecionados em memória. Não há campo de frequência, periodicidade, ciclo ou intervalo. `monthly_recurrence_data_available=false`, `monthly_recurrence_verified=false` e `checkout_released=false`.
- A documentação oficial confirma que os endpoints de produto/oferta expõem preço e checkout, sem frequência; frequência aparece nos detalhes de contratos existentes. Como a consulta de contratos do período não encontrou venda do produto Conecta, a periodicidade mensal precisa de conferência humana no MyEduzz. Referências: [detalhes de produto](https://developers.eduzz.com/reference/api/get-myeduzz-v1-products-id), [ofertas](https://developers.eduzz.com/reference/api/get-myeduzz-v1-products-id-offers), [frequência de contratos](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions).

### Requisitos restantes para fechar a homologação financeira HML

1. No MyEduzz, confirmar a assinatura mensal de R$ 9,90 e verificar se a configuração existente aponta ao ingresso Vivaion com os eventos necessários; pedir um ping de teste para comprovar entrega real. Nenhum webhook novo deve ser criado.
2. Registrar a declaração auditada de recorrência na aba **Integrações**, após a conferência comercial.
3. A compra de teste de R$ 9,90 pode gerar cobrança; só fazer com autorização explícita do titular. Em seguida, validar webhook real, contrato/fatura Eduzz e conciliação no ledger HML.
4. Concluir a homologação da pausa manual no MyEduzz e validar a verificação de estado; reativação automática segue desligada até homologação independente.
5. Rotacionar o Client Secret que foi compartilhado na conversa antes da produção e atualizá-lo no arquivo root-only pelo provisionador. Não registrar o valor neste documento.

## Histórico — estado implantado

- Release da API HML: `a4574ed`; release do Dashboard HML: `f6a1121`.
- API responde `ready` com schema atual; web, BFF administrativo, relay Eduzz e API estão ativos.
- OAuth de leitura Eduzz está configurado no arquivo root-only `/etc/vivaion-conecta-product-hml-eduzz.env` (modo `0600`) e foi usado para consultar o catálogo sem iniciar compra.
- Em 29/11/2026, as credenciais fornecidas pelo operador foram validadas e instaladas pelo provisionador interativo, sem eco de segredo. A primeira sonda de `/subscriptions` sem `filterBy` retornou 422 de validação; com `filterBy=creation`, a lista retornou 200 e zero contratos Conecta na janela consultada. Produto e ofertas retornaram 200. A sonda de assinaturas não imprime nem persiste dados de compradores. A API HML foi reiniciada e passou no readiness. O arquivo permaneceu `0600 root:root`.
- Produto `3161694` está ativo como assinatura, valor BRL 9,90. Oferta `2406162` (`Oferta Base`), também BRL 9,90.
- URL de checkout retornada pela API e configurada no HML: `https://chk.eduzz.com/u2px72ll`. O link recebido anteriormente (`6W4GK7Z30Z`) não é o checkout canônico retornado pela API atual.
- A API de catálogo não informa a periodicidade. `catalog_details_passed=true`, `monthly_recurrence_data_available=false`, `monthly_recurrence_verified=false`; por isso a validação completa de catálogo permanece pendente.
- `CONECTA_EDUZZ_CHECKOUT_HOMOLOGATED` está ausente/desligada. Nenhuma compra ou cobrança real foi feita.

## Evidência da ponte de webhook

O processo ativo `webhookEduzz` valida a assinatura original Eduzz antes de encaminhar. Para o produto Conecta, o manipulador devolve a resposta após o relay HML e não segue para o fluxo legado de escrita do Student.

Em 29/11/2026, um evento sintético `myeduzz.invoice_paid`, sem PII e sem tentativa de compra, atravessou `webhookEduzz` → relay HML → API HML. O webhook respondeu HTTP 200; o inbox HML recebeu o evento com `entitlement_applied=false`; as contagens de assinaturas e pagamentos não mudaram; o evento temporário foi removido. O processo PM2 do webhook não foi reiniciado durante o teste. Isso prova o transporte assinado entre os serviços, não uma entrega real da Eduzz nem uma compra conciliada.

## Painel administrativo HML

O painel em `/admin-dashboard/` contém as áreas Visão geral, Avaliar perfis, Avaliações de atendimento, Visibilidade, Benefícios, Assinaturas, Selos e pontos, Profissões e requisitos, Integrações, Acesso de revisores e Auditoria. A API administrativa retorna 401 sem sessão.

A aba **Integrações** valida produto e oferta. Quando a API não informa a periodicidade, um operador com sessão ativa e permissão comercial (`conecta:subscriptions:attest`) pode registrar uma confirmação explícita auditada no MyEduzz. Essa confirmação está vinculada à versão atual do produto/oferta, não exige MFA adicional e não libera checkout, cobrança ou acesso. Nenhuma confirmação foi registrada até a última consulta.

## Controles e lacunas

1. O Client ID informado coincide com o aplicativo já configurado no HML; o arquivo atual continua root-only (`0600`). Como a Secret foi exposta na conversa, deve ser rotacionada no Console Eduzz e substituída pelo provisionador root-only antes de uso em produção. Não colar o novo valor no chat.
2. Uma pessoa autorizada deve verificar no MyEduzz que a oferta atual é mensal e registrar essa conferência na aba Integrações.
3. O teste ponta a ponta de compra exige autorização explícita do titular para uma compra de R$ 9,90, que pode gerar cobrança. Até lá, o checkout permanece fechado.
4. Depois da compra autorizada, verificar evento real, contrato e fatura pela API, conciliar com o ledger HML e confirmar acesso comercial.
5. Pausa e reativação não foram homologadas em um contrato real. A pausa continua manual no MyEduzz; a reativação automática permanece desabilitada e precisa de uma validação própria, inclusive do efeito sobre a próxima cobrança.
6. A aba Conecta em `dashboard.vivaion.com.br` pertence ao bundle principal da Plataforma. Esta rodada publicou somente no HML; a promoção do painel para o bundle principal é uma etapa separada.

## Validações de código e runtime

- Testes focados atuais da API: 13 aprovados.
- Testes de segurança do BFF: 3 aprovados.
- Typecheck e build do Dashboard passaram; smoke pós-deploy confirmou HTML/JS 200 e API administrativa anônima 401.
- Teste negativo da confirmação sem checkbox: HTTP 422 e zero eventos de auditoria.
- Revalidação em 29/11/2026: suíte completa do produto `310 passed, 2 skipped`; `compileall` passou. No Dashboard, typecheck, build de produção, build do BFF, 3 testes de segurança e `git diff --check` passaram. O build frontend mantém avisos existentes de imports mistos e chunk acima de 500 kB, sem falhar.
- Smoke do Apache local com Host HML: `/`, `/profissional/rascunho` e `/admin-dashboard/` retornaram HTTP 200; API administrativa sem sessão retornou 401. O bundle servido contém as 11 áreas administrativas e a ação de conferência auditada da recorrência.
- Consulta de catálogo repetida na API Eduzz confirmou produto/oferta/preço e checkout configurado, sem periodicidade na resposta. Uma sonda de escrita contra identificador de assinatura reservado como inexistente retornou HTTP 405; não atingiu contrato real e não prova escopo de escrita. Nenhuma operação de assinatura foi realizada.
- Investigação somente leitura dos detalhes da oferta: `GET /products/3161694/offers/2406162` e `GET /offers/2406162` responderam HTTP 404. Nenhum desses caminhos expõe dados adicionais de recorrência; a confirmação mensal continua exigindo conferência no MyEduzz.
- Isolamento operacional conferido em transação PostgreSQL somente leitura: banco `vivaion_conecta_hml`, papel `vivaion_conecta_hml_app`, servidor local `127.0.0.1`; `/api/v1/readyz` indicou schema atual. Os timers de sincronização de assinaturas, outbox de e-mail e lembretes estavam ativos; as últimas execuções dos serviços oneshot terminaram com `Result=success` e código 0.
- Configuração comercial HML conferida sem expor segredos: provedor selecionado `eduzz`, política ativa v1 em R$ 9,90, carência de 60 dias e pausa durante benefício Student. `CONECTA_EDUZZ_CHECKOUT_HOMOLOGATED=false` e reativação=false. No banco HML não há assinaturas, operações de cobrança ou tentativas de checkout Eduzz; o inbox não contém evento Eduzz real. A ponte havia sido exercitada somente com evento sintético removido ao final.
- Ajuste de roteamento HML em 29/11: o Apache encaminhava as rotas de validação e conferência Eduzz ao sidecar Student, que não possui esses handlers. Foram adicionadas regras exatas para o BFF Conecta HML `127.0.0.1:8093`, antes do fallback Student. Smoke com token inválido retornou `INVALID_SESSION` do BFF nas duas rotas; as páginas HML mantiveram HTTP 200 e o Dashboard principal também respondeu HTTP 200 após reload gracioso do Apache. O script de release agora valida essas rotas para evitar regressão; commit de ops `870364a5`.
- Release do painel `f6a1121cbd79d1998fbc38334d9a48670582db40` publicada em 29/11. O componente de requisitos agora normaliza campos opcionais de catálogo, evitando a exceção `guidance` indefinido que quebrava a aba. Typecheck, build e os 3 testes de segurança passaram; o SHA-256 do bundle do workspace coincide com o servido no HML. API ready, BFF healthy e as páginas HML e Dashboard principal responderam HTTP 200 após deploy.
- A mesma release seleciona automaticamente a primeira profissão válida quando o catálogo chega após a renderização inicial. O script de deploy agora corrige a propriedade do `frontend/dist` gerado e limpa diretório staging incompleto em falhas; o deploy `f6a1121` concluiu sem staging residual, com typecheck/build e 3 testes de segurança aprovados.


## Revalidação adicional — 29/11/2026

- Suíte completa do produto reexecutada no worktree: `310 passed, 2 skipped`.
- Dashboard HML revalidado: `pnpm --dir frontend typecheck`, build do frontend com `VITE_ROUTER_BASENAME=/admin-dashboard` e `VITE_BASE_PATH=/admin-dashboard/`, build TypeScript do BFF e `test:security` (3/3) passaram. O frontend conserva avisos não bloqueantes de imports mistos e bundle principal acima de 500 kB.
- Worktrees de produto e Dashboard estavam limpos antes da validação. O build gerou somente artefatos ignorados em `frontend/dist`.
- HML foi verificado diretamente no vhost local com SNI/Host corretos: `/`, `/admin-dashboard/` e API readiness 200; API administrativa sem sessão 401. A conexão do servidor para o hostname público expirou; isso é uma limitação da sondagem de saída/hairpin da VPS e não contradiz o teste TLS local.
- Consulta PostgreSQL somente leitura da conta de teste confirmou benefício de 12 meses iniciado em `2026-12-07 00:00` no fuso de Brasília, com término em `2027-12-07 00:00`. Nenhum dado foi alterado.
- As credenciais Eduzz enviadas na conversa coincidem com as instaladas no HML e permanecem em arquivo `0600 root:root`; como o segredo foi compartilhado no chat, ele deve ser rotacionado antes de qualquer uso em produção. Checkout, recorrência e reativação permanecem sem homologação comercial até conferência humana no MyEduzz e teste de compra expressamente autorizado.

## Gamificação de cursos e conferência histórica — 29/11/2026

- Na conta sintética de homologação há quatro registros Student de conclusão (uma pós-graduação e três cursos livres); todos antecedem tanto a criação da conta Conecta como o marco de lançamento. A leitura foi agregada e somente leitura, sem imprimir identificador pessoal.
- A mesma conta possui benefício ativo iniciado no marco de 07/12/2026, mas nenhum lançamento de pontos nem evento de selo. No banco HML há regras publicadas de indicação e avaliação e selos de indicação, porém ainda não existem regras publicadas de pontos nem selos para acesso/conclusão de curso.
- Para tornar essa lacuna visível aos administradores, o Dashboard HML `7085593f19f79d6905ff40f8f1643596acc8041b` agora sinaliza regras e selos de curso ausentes na aba **Selos e pontos**, sem escolher pontuações ou nomes comerciais. O bundle servido contém o aviso; o HTML e a API readiness responderam 200.
- A equipe deve definir e publicar os pontos e os selos de acesso/conclusão. Depois, a reconciliação histórica disponível no painel pode aplicar os novos critérios às conclusões já importadas sem reescrever lançamentos anteriores.

## Regra de pontuação positiva dos selos — 29/11/2026

- O HML continha cinco selos de indicação publicados com `points_awarded=0`; não havia eventos de concessão desses selos. Nenhuma conta foi alterada.
- Nova versão de selo sem pontuação positiva agora recebe HTTP 422 na API de administração. O motor também ignora selos legados com zero pontos, evitando novas concessões silenciosas. O Dashboard apresenta a quantidade de selos antigos sem pontos e exige valor positivo na criação de novas versões.
- Validação: suíte do produto `310 passed, 2 skipped`; `compileall` passou. Dashboard: typecheck, build e 3 testes de segurança passaram.
- Releases HML: API `272e0e1080d0fbd1b9c81dff882a2d37db6a7bfa`; Dashboard `21f033444fcd381b72240443fb32aff66ab758bd`. Testes de release confirmaram schema atual, homepage, web app, API protegida e BFF saudável.
- Para conceder os selos de indicação novamente e ativar gamificação de cursos, é necessário publicar novas versões com pontos definidos pela Vivaion; não se modificaram os selos nem pontos já concedidos.

## Revalidação do relay existente e do Dashboard — 29/11/2026

- Releases observadas em `current`: Product API `67d331b`, Dashboard/BFF `a06176e3b38a63b58466b24c95196a32cb524415`, relay HML `57f983d24c26`. Os três serviços estão ativos; Product API e BFF respondem health/readiness, e `/admin-dashboard/` responde HTTP 200 no vhost HML. A API administrativa continua 401 sem sessão.
- Reexecutei a suíte da API: `323 passed, 2 skipped`; no Dashboard, typecheck, 3 testes de segurança do BFF, build do BFF e build do frontend passaram. A compilação mantém avisos Vite existentes de imports mistos/chunk.
- A consulta somente de leitura à API de gestão Eduzz retornou `scope_missing` para `webhook_read`/`webhook_write`. Esta capacidade serve para consultar/criar configurações por OAuth; não é necessária para a ponte atualmente existente. A consulta de catálogo continua validando os detalhes do produto/oferta, mas não informa recorrência mensal.
- Consultei a lista Eduzz pelo token já usado pelo serviço existente, sem imprimir tokens, IDs, outras URLs ou segredos. Há duas configurações ativas na conta, nas rotas `/eduzz/invoices` e `/eduzz/contracts` do host de webhook da Vivaion. Elas não possuem filtro de produto na Eduzz. O `webhookEduzz` ativo valida a assinatura original, encaminha somente eventos do produto `3161694`, minimiza o payload para remover PII e assina o tráfego ao relay HML. O relay valida a HMAC intermediária e assina para o receptor HML. As comparações de chaves foram feitas somente em memória e retornaram correspondência nas fronteiras previstas.
- O relay HML respondeu `/healthz=200`. O repositório registra um teste sintético de transporte assinado; nenhum evento comercial real foi recebido. A contagem atual no banco HML é zero para eventos Eduzz, tentativas de checkout, pagamentos e assinaturas.
- A tela Integrações passou a separar “Gerenciamento direto do webhook pela API Eduzz” da entrega de eventos pelo relay existente; release `a06176e` já ativa no HML. Os escopos OAuth continuam opcionais caso a equipe queira administrar webhooks diretamente pela API.
- Gamificação observada em transação somente leitura: as regras publicadas de indicação e avaliação correspondem a 1 ponto por indicação verificada, 2 por avaliação enviada e 1 por estrela recebida. Cinco selos de indicação permanecem publicados com zero pontos extras; não há regras de pontos nem selos de acesso/conclusão de cursos. Há quatro conclusões Student no HML e zero lançamentos no ledger de pontos/selo. O Dashboard sinaliza essas lacunas e oferece criação de rascunhos; nenhum valor foi inventado ou publicado.
- Permanecem: confirmar manualmente a recorrência mensal no MyEduzz; realizar compra HML somente após autorização expressa do titular; definir/publicar as pontuações dos selos e regras de cursos; rotacionar o Client Secret exposto no chat antes de qualquer uso em produção. Nenhuma alteração de produção foi feita nesta revalidação.
- Smoke browser local reexecutado nesta retomada: `svelte-check` sem erros/avisos, 4 testes unitários, build e 7 testes Playwright aprovados usando `/usr/bin/google-chrome`. Os mocks bloquearam tráfego externo; o teste de checkout confirmou que renderização/refresh não criam pagamento. `web/tests/browser-smoke.mjs` agora aceita `PLAYWRIGHT_CHROMIUM_EXECUTABLE` para usar Chromium do sistema.


## Revalidação de credenciais e interface administrativa — 29/11/2026

- Comparei em memória (sem imprimir valores) o Client ID e o Client Secret informados com o arquivo HML; ambos coincidem. O arquivo continua `0600 root:root`. Nenhuma escrita, reinício ou nova cobrança foi realizada.
- A consulta HML de gerenciamento direto de webhooks retorna `scope_missing` para `webhook_read`/`webhook_write`. O estado é distinto da credencial de leitura e não desabilita o relay existente. As permissões diretas são opcionais enquanto o relay ativo continuar a rota operacional.
- Com essas credenciais, a API Eduzz confirmou produto `3161694` ativo como assinatura, oferta `2406162`, valor de R$ 9,90 e correspondência com o checkout cadastrado. A API não informa periodicidade mensal; a declaração manual segue pendente. O checkout continua fechado.
- O Dashboard HML recebeu smoke Playwright isolado com APIs simuladas para a aba Eduzz e as 11 seções administrativas. O teste cobre resposta parcial da Eduzz, credencial presente, relay saudável, checkout fechado, periodicidade pendente e ausência dos escopos opcionais sem exceção de runtime. Resultado: `2 passed`.
- Dashboard HML: `pnpm --dir frontend run typecheck` e `pnpm --dir frontend run build` passaram. A compilação mantém avisos existentes de imports mistos, bundle principal grande e atualização pendente do `baseline-browser-mapping`.
- Product API HML: suíte completa reexecutada, `323 passed, 2 skipped`; `compileall` e `git diff --check` passaram. Serviços API, BFF e relay ativos; readiness/health locais 200; páginas HML locais 200; API administrativa sem sessão 401. A sondagem do host público a partir da VPS expirou, enquanto a rota local com Host/SNI corretos respondeu.
- A expansão de gamificação continua sem pontos comerciais definidos para acesso/conclusão de cursos e níveis de selo. Nenhum valor foi criado. A periodicidade mensal ainda requer conferência humana no MyEduzz; a compra real de homologação continua pendente de autorização expressa. O segredo HML precisa ser rotacionado antes da produção.


## Monitoramento da fila de avisos e Dashboard HML — 29/11/2026

- O Dashboard HML agora mostra na Visão geral as contagens de e-mails pendentes e com falha definitiva, além dos 20 estados recentes. A apresentação não inclui destinatário nem conteúdo da mensagem; códigos técnicos de erro são limitados e exibidos como texto. O deploy inclui uma verificação do marcador no bundle para impedir regressão.
- Nova release isolada do Dashboard: `platform-e94f63f-conecta-admin-hml`, commit `e94f63fe0c26a6c327c4af402a987d7f86e0fbf6`. Deploy concluiu os builds e typecheck, `test:security` BFF `3/3`, smoke UI local `2/2`, health BFF, HTML/asset `200` e rejeição anônima `401`. O source tree está limpo após o commit.
- Timers HML `conecta-product-hml-benefit-reminders.timer` e `conecta-product-hml-email-outbox.timer` estão habilitados e ativos; seus jobs mais recentes terminaram com sucesso. Host SMTP, remetente e credenciais estão configurados no arquivo de ambiente root-only.
- Consulta somente de contagens ao banco: fila de e-mail `conecta_notifications` sem mensagens; nenhuma notificação de benefício foi enfileirada. Isso é esperado porque não há benefício dentro das janelas de 30/7/1 dias no estado observado. Como a fila está vazia, não existe entrega real de lembrete para confirmar nesta etapa; a prova anterior de envio refere-se ao e-mail de ativação.
- Revalidei por vhost local/SNI `/admin-dashboard/ = 200` e endpoint administrativo anônimo `401`. Nenhum serviço ou dado da plataforma de produção foi alterado.
