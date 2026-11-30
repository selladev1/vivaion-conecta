# Eduzz: operação assistida de suspensão — decisão de lançamento

> **Estado atual:** consulte [`ESTADO_OPERACIONAL_EDUZZ_HML.md`](ESTADO_OPERACIONAL_EDUZZ_HML.md). As pendências e provisionamento descritos abaixo são registros de etapas anteriores; use o estado operacional de 29/11/2026 para a situação atual.


**Atualizado em:** 27/11/2026  
**Fonte:** informação recebida do suporte técnico Eduzz; ainda não homologada em sandbox.

O suporte informou que suspender uma assinatura preserva o intervalo restante até o vencimento. A suspensão em si é manual no MyEduzz; confirmação de estado e reativação podem ser consultadas/solicitadas pela API. Esse comportamento ajuda a desenhar o saldo pago, mas não prova que os campos retornados correspondem exatamente ao crédito que o Conecta deve preservar.

## Fluxo operacional da primeira versão

1. Antes do benefício começar ou da próxima renovação — o que ocorrer primeiro — o Conecta cria uma pendência no Dashboard. A fila mostra a conta, assinatura mascarada, produto Conecta 3161694, próxima cobrança consultada, fim estimado do benefício e estado da assinatura. Ordenar pela próxima cobrança mais próxima e sinalizar vencimentos urgentes.
2. Um funcionário autorizado abre o MyEduzz e suspende a assinatura correta. O Dashboard registra operador e horário; não pede credenciais Eduzz nem automatiza a interface.
3. O Conecta consulta a API e aguarda o estado suspenso, o horário da suspensão, a próxima data de vencimento, zero cobranças pendentes e nenhuma fatura aberta ou financeiramente não finalizada na lista de faturas. Até todos esses dados serem confirmados, a pendência permanece urgente e o saldo pago não é considerado congelado.
4. Só após confirmação, o ledger registra um crédito separado com o intervalo restante demonstrado pela Eduzz e a evidência da consulta. Preservar pagamento, vencimento original e eventos. Divergências vão para revisão financeira.
5. Enquanto benefício ou crédito estiver vigente, nenhuma cobrança ou reativação é iniciada. Quando ambos terminarem, criar pendência de reativação. A reativação API só poderá ser ativada após homologar contrato, idempotência, autorização do titular, efeito sobre a próxima cobrança e recuperação após timeout. Uma resposta “solicitação aceita” não conclui a operação: consultar novamente e aguardar estado confirmado.
6. Não reativar automaticamente se houver cancelamento voluntário, chargeback/reembolso pendente, identidade de assinatura incerta ou dados divergentes.

## Confirmações ainda necessárias à Eduzz

- A suspensão interrompe faturas já emitidas e ainda não vencidas ou apenas preserva o período restante? Até confirmação, o Conecta exige que o contador de cobranças pendentes seja zero e a lista da API não contenha fatura aberta nem estado financeiro não finalizado.
- Existe duração máxima para uma assinatura suspensa?
- Em sandbox, os campos de período e próxima cobrança após suspender representam exatamente o saldo pago a preservar?
- Em sandbox, como a reativação altera a próxima cobrança? Como evitar duplicidade após timeout?
- Há autorização escrita para eventual automação via navegador? O lançamento inicial não depende de RPA.

## Estado técnico preparado

No workspace isolado, `_queue_eduzz_manual_operations` em `app/services/subscription_sync.py` cria operação Eduzz em estado `review`; não chama a Eduzz e não a entrega ao worker Appmax. O receptor HML correlaciona uma referência opaca da tentativa de checkout e mantém qualquer evento financeiro em revisão até assinatura, produto, valor, pagamento e datas serem verificados pela API. O webhook sozinho não concede acesso.

## Ajuste de segurança no código isolado — 27/11/2026

Na revisão da implementação foi identificado e removido um comportamento incorreto: a criação da pendência de pausa não deve conciliar nem deslocar créditos pagos enquanto a assinatura Eduzz ainda aparece ativa. O ledger só é recalculado quando a assinatura já consta pausada e marcada como pausa de benefício. Essa conciliação roda em savepoint; uma fonte ambígua não pode deixar alterações parciais confirmadas. A fila continua em revisão e não chama o gateway.

Foram acrescentados testes para impedir a conciliação antes da confirmação e para garantir rollback de alterações parciais. Os testes do receptor assinado cobrem filtragem exclusiva do produto 3161694, idempotência e minimização de dados. A suíte completa do candidato passou em 27/11/2026: 266 aprovados, 2 ignorados; `compileall` e `git diff --check` também passaram. Isso valida o código isolado, mas não substitui homologação com a API Eduzz real.


## 3. Confirmação adicional do técnico Eduzz — recebida em 27/11/2026

O titular confirmou que conversou com um técnico da Eduzz. Segundo essa confirmação:

- suspender preserva o intervalo restante do contrato até o vencimento;
- a suspensão do contrato continua sendo feita manualmente no MyEduzz;
- o Conecta pode identificar a necessidade e gerar uma tarefa para a equipe;
- o estado da suspensão pode ser confirmado pela API;
- a reativação pela API é possível, mas precisa ser homologada para a oferta e as regras do Conecta;
- alterar vencimento continua sendo uma operação manual.

Essa informação reduz a incerteza sobre o fluxo disponível, mas não substitui a homologação técnica do contrato real. Em especial, “preservar o intervalo” só pode virar crédito local quando a assinatura e o ciclo pago correspondente estiverem identificados e a consulta mostrar as datas esperadas.

## Decisão operacional para o lançamento

1. **Detecção e fila automáticas:** quando o benefício for concedido, o Conecta verifica a assinatura associada e abre uma pendência de suspensão com prazo ordenado pela próxima cobrança. O painel deve deixar claro que a tarefa ainda depende da equipe.
2. **Suspensão manual:** uma pessoa autorizada suspende o contrato correto no MyEduzz e registra a ação auditada no Dashboard. Não guardar senha da Eduzz e não automatizar o navegador nesta fase.
3. **Confirmação automática:** o backend consulta a assinatura pela API e só conclui a pendência quando o ID consultado, produto 3161694 e estado suspenso coincidirem. Até lá, não marca a assinatura pausada e não congela saldo pago.
4. **Saldo protegido:** após confirmação, conciliar o período restante com pagamentos e ciclos comprovados. Inconsistência de valor, datas, estorno ou identidade envia o caso para revisão financeira.
5. **Reativação:** ao terminar o benefício e o saldo protegido, o sistema pode preparar a operação pela API, mas ela permanece desabilitada até homologarmos autorização do titular, idempotência após timeout, estado de cancelamento/estorno e data da próxima cobrança. Uma resposta de aceite não equivale à confirmação final.
6. **Alteração de vencimento:** continua fora da automação. Se a API devolver datas inesperadas, abrir pendência manual; não alterar a data local para mascarar a divergência.
7. **RPA:** não entra no caminho de lançamento. Só avaliar se a Eduzz autorizar expressamente por escrito e se houver uma justificativa operacional depois da primeira fase.

## Critérios mínimos para liberar cada etapa

- **Fila manual de suspensão:** contrato vinculado sem ambiguidade, prazo de cobrança visível, ator e horário auditados, aviso de pendência ainda não executada.
- **Confirmação automática:** credencial exclusiva Conecta com escopo mínimo de leitura, consulta real em sandbox/HML, estados e datas documentados, tratamento de indisponibilidade e divergência.
- **Crédito de saldo:** prova do pagamento e do ciclo original, resultado de suspensão confirmado, regra de proporcionalidade de estorno coberta por testes e ledger sem mutação parcial.
- **Reativação via API:** autorização contratual confirmada, homologação em sandbox, proteção contra dupla chamada, verificação posterior do contrato e prova da próxima data/cobrança.
- **Produção:** CI verde, migração revisada e ensaiada, segredo próprio instalado fora do repositório, alertas operacionais e rollback documentado.

A confirmação do técnico altera o plano ao permitir projetar a API para confirmar suspensão e, depois da homologação, reativar. Ela **não** autoriza executar pausa ou reativação automaticamente agora e **não** elimina a etapa manual de suspensão.


## Correlação da compra com uma tentativa Conecta — 27/11/2026

A documentação oficial do evento `myeduzz.invoice_paid` confirma o campo `data.utm.content`, preenchido a partir dos parâmetros de checkout. O receptor HML agora aceita somente uma referência opaca no formato `vc_<UUID hex>` nesse campo. Quando a tentativa existe, associa o ID candidato do contrato à tentativa, marca-a para revisão e mantém a fatura no inbox. O Dashboard mostra apenas e-mail mascarado e o estado da correlação.

Essa associação **não confirma pagamento nem concede acesso**. A conta, produto 3161694, valor, status da fatura e contrato ainda precisam ser consultados pela API Eduzz antes de criar assinatura/pagamento no ledger. Referência desconhecida ou contrato conflitante permanece em revisão. O receptor não guarda e-mail, documento, telefone, UTM livre nem payload bruto.

A ponte compartilhada `webhookEduzz` foi integrada em branch isolada e ativada na release `conecta-hml-e6570d95f257` em 28/11/2026. Depois de validar a assinatura HMAC original, encaminha ao relay HML somente eventos permitidos do produto 3161694, campos minimizados e `utm.content` se tiver o formato opaco esperado; eventos de outros produtos continuam no fluxo existente. O relay HML é privado em `127.0.0.1:8094`, valida uma segunda assinatura e envia o evento à API HML. Testes isolados da ponte e do relay passaram; isso ainda não equivale a uma compra real homologada nem à validação das credenciais e configuração de webhook na conta Eduzz.

Fonte de payload: https://developers.eduzz.com/reference/webhook/myeduzz-invoice-paid


## Conferência com a referência pública Eduzz — 27/11/2026

A referência oficial confirma que `GET /myeduzz/v1/subscriptions/:id` exige `myeduzz_subscriptions_read` e expõe `status` (incluindo `suspended`), os dados de interrupção (`type`, `createdAt`, `removeAccessDate`) e datas de recorrência como `currentDueDate` e `nextDueDate`. Isso permite desenhar a verificação após a equipe suspender manualmente no MyEduzz. A documentação de `POST /myeduzz/v1/subscriptions/:id/reactivate` exige `myeduzz_subscriptions_write`; a resposta diz que a solicitação foi aceita e que o processamento deve ser aguardado, então o Conecta ainda precisa consultar o contrato novamente antes de concluir a reativação.

Na referência pública de Assinaturas que foi revisada, localizei a consulta e a reativação, mas não um endpoint MyEduzz para suspender contrato. Isso é coerente com a orientação recebida do técnico: pausa manual, confirmação pela API. A documentação oficial confirma OAuth2 `client_credentials` para autenticação servidor-servidor em nome do aplicativo. O app HML deve ser exclusivo e conceder apenas `myeduzz_subscriptions_read` e `myeduzz_products_read`; não reutilizar o app/token do webhook compartilhado. O serviço obtém e mantém o token em memória em um worker e renova uma vez após HTTP 401; a ferramenta operacional root-only valida os endpoints e grava apenas client ID/secret no arquivo HML. O `authorization_code` destina-se à autorização de outro usuário, não necessária neste cenário. A escrita permanece em credencial separada e com feature flag desligada. A primeira versão mantém a ação humana para suspender e não usa RPA. A confirmação do suporte de que o intervalo restante é preservado ainda precisa ser reproduzida em uma conta de homologação e conciliada com `currentDueDate`/`nextDueDate`, faturas pagas, estornos e o saldo exato que o Conecta congelará.

Fontes oficiais: [OAuth de aplicação](https://developers.eduzz.com/docs/api/app-token) · [Escopo e detalhes de assinatura](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions-id) · [Listar faturas](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions-id-invoices) · [Reativar contrato](https://developers.eduzz.com/reference/api/post-myeduzz-v1-subscriptions-id-reactivate).

**Estado da implementação em 28/11/2026:** o checkout cria uma tentativa idempotente e envia uma referência opaca em `utm.content`. A API HML consulta assinatura, fatura, produto e ofertas usando `client_credentials` de um aplicativo HML dedicado com escopos mínimos de leitura; o Dashboard valida o produto/oferta sem abrir o checkout. A suspensão continua manual no MyEduzz: a fila do Dashboard prioriza pela próxima cobrança, e a confirmação consulta a API antes de congelar o saldo pago. A reativação continua protegida por credencial separada e feature flag desligada por padrão. O bridge compartilhado e o relay HML estão instalados e saudáveis, sem compra real enviada nesta homologação. Ainda faltam provisionar a credencial dedicada, validar produto/oferta/webhook via API, testar em conta de sandbox a preservação do ciclo e o tratamento de faturas já emitidas, confirmar o limite de tempo suspenso e executar uma compra e suspensão controladas antes de liberar cobrança ou reativação automática.

## Atualização de operação HML — 28/11/2026

O catálogo foi consultado com GET pela credencial já mantida no webhook existente (somente em memória durante a consulta): produto ativo `3161694`, R$ 9,90/mês; oferta única `2406162`, “Oferta Base”, R$ 9,90. O checkout canônico devolvido pela oferta é `https://chk.eduzz.com/u2px72ll`. O checkout enviado pelo titular abre o mesmo produto, mas não coincide com o URL da oferta na API. O HML foi configurado com o URL canônico. A flag de homologação continua desligada e o sistema não iniciou compra nem cobrança.

A consulta pontual não substitui o aplicativo OAuth dedicado do Conecta: as credenciais de leitura e escrita continuam ausentes do ambiente HML. A API e o schema estão prontos (`healthz=ok`, `readyz=ready`); relay, BFF, web, sidecar Student e timers HML estão ativos. Antes de liberar cobrança: provisionar OAuth de leitura, validar oferta na administração e executar compra controlada autorizada. Antes de automatizar reativação: provisionar escrita separada e homologar o efeito na próxima cobrança.

## Segurança do OAuth para reativação — 28/11/2026

O cliente HML não aceita mais access token fixo para escrita. A reativação futura usará um aplicativo OAuth distinto do app somente-leitura, tokens em memória e renovação coordenada após expiração/401. O novo provisionador `tools/provision_eduzz_hml_write_credentials.py` nunca ativa a feature flag; ela fica forçada a `false`, e o POST de reativação continua bloqueado até homologação explícita.

## Verificação HML pós-release OAuth — 28/11/2026

- Release do produto HML: `3b18e5939dd08e1e1b465a10495fd85e9fc2fdbe`. A API responde `healthz=ok` e `readyz=ready`; a interface pública, rascunho profissional e painel administrativo respondem HTTP 200. O BFF administrativo retorna 401 sem autenticação, como esperado.
- Os testes do produto passaram com **302 aprovados e 2 ignorados**; `compileall` e `git diff --check` passaram. O typecheck/build do frontend e o typecheck/build do BFF também passaram; 7 testes focados do BFF passaram.
- No banco HML, as oito regras Student ativas correspondem à política definida: pós 12 meses, formação 6, curso livre 3 e evento, imersão, mentoria, seminário e outros 3. A política comercial ativa é R$ 9,90/mês, carência de 60 dias e pausa durante benefício Student. A regra de início dos benefícios antigos em 07/12/2026 está coberta por teste de regressão.
- ClamAV e timers de outbox, avisos e sincronização estão ativos; armazenamento de documentos HML é privado (`0700`). SMTP e segredo do emissor Student estão configurados no arquivo root-only.
- **Gates financeiros permanecem fechados:** nenhum OAuth está instalado no serviço Conecta; checkout homologado e reativação automática permanecem falsos. Nenhuma compra ou cobrança real foi realizada. O provisionador de leitura e o novo provisionador de escrita estão disponíveis no release; a ferramenta de escrita força a flag de reativação para `false`.

A evidência comprova prontidão do código e do painel HML, mas não a integração Eduzz ponta a ponta. Para continuar, provisionar o app OAuth exclusivo de leitura; depois verificar a oferta autenticada no Dashboard e homologar o webhook e a compra. Credenciais de escrita só devem ser instaladas e reativação liberada depois de validar a próxima cobrança.

## Nova opção documentada — cancelamento via API (29/11/2026)

A referência pública da Eduzz documenta `POST /myeduzz/v1/subscriptions/bulk-cancel`, com escopo `myeduzz_subscriptions_write`, para cancelar contratos por seus IDs. A operação aceita uma lista; o Conecta deve enviar apenas um contrato previamente verificado do produto `3161694`, conferir `202` como aceite da solicitação (não conclusão) e consultar o contrato até confirmar `status=canceled` e `interruption.type=cancel`. O webhook `myeduzz.contract_updated` pode confirmar a mudança; o webhook, sozinho, não executa o cancelamento.

O cancelamento é definitivo: não há reativação do mesmo contrato; ao fim dos benefícios e de eventual saldo pago protegido, o profissional precisará contratar novamente ou comprar um produto Vivaion. As notificações existentes de 30, 7 e 1 dia avisam sobre o término e orientam a consultar a mensalidade e ofertas. O sistema não deve cancelar com faturas pendentes, contrato divergente, saldo pago sem evidência ou resultado remoto ambíguo.

O código foi preparado no workspace com flag separada `CONECTA_EDUZZ_CANCELLATION_ENABLED`, desligada por padrão, e o cancelamento só é enfileirado quando uma credencial OAuth de escrita está configurada. Produção ainda não tem credencial OAuth Eduzz; HML tem apenas credencial de leitura conforme inventário. Para habilitar após revisão, provisionar aplicativo OAuth separado com `myeduzz_subscriptions_write`, validar em contrato controlado de HML, confirmar a atualização via API/webhook e só então decidir a ativação em produção. Não foi enviada nenhuma solicitação de cancelamento a contrato real.

## Atualização OAuth do aplicativo compartilhado — 30/11/2026

O titular informou que adicionou `myeduzz_subscriptions_write` ao aplicativo Eduzz já usado pelo Conecta, mantendo as credenciais existentes. O código candidato foi adaptado para usar o mesmo par Client ID/Secret e um único cache de token para as operações de leitura e escrita. Assim, o refresh de escrita também renova o token usado pelas consultas; a flag `CONECTA_EDUZZ_CANCELLATION_ENABLED` permanece `false` e nenhuma operação financeira é executada automaticamente.

O HML já tem as credenciais desse aplicativo no arquivo root-only; a produção continua sem credenciais Eduzz instaladas. A validação operacional deve obter um token novo e conferir os escopos de leitura mais uma sonda de escrita para um identificador deliberadamente inexistente, sem persistir o token, alterar o ambiente, reiniciar serviços ou atingir contrato real. O novo utilitário candidato é `tools/validate_eduzz_hml_scopes.py`. A adição de escopo não autoriza por si só cancelamentos de contratos reais: o cancelamento continua bloqueado até concluir a homologação comercial e aprovar a ativação explícita da flag.

**Resultado da validação em 30/11/2026:** OAuth e as consultas do produto e das assinaturas retornaram HTTP 200. O endpoint de cancelamento retornou HTTP 422 para um lote vazio, sem IDs de contrato; nenhum cancelamento foi solicitado. Em seguida, a API HML ativa voltou a consultar produto/oferta e respondeu HTTP 200, confirmando que recuperou o token sem reiniciar o serviço. O status retornado continua `catalog_pending_manual_recurrence`: a recorrência ainda depende da atestação manual já prevista. A flag de cancelamento permanece desligada. O aplicativo Eduzz permite um token ativo por app; a produção deve usar credenciais próprias, distintas das do HML, para não invalidar o token deste ambiente.
