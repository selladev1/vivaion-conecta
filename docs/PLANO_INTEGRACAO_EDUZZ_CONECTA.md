# Plano de integração Eduzz × Vivaion Conecta

> **Nota de estado:** este plano registra o diagnóstico inicial de 27/11/2026. Consulte [`ESTADO_OPERACIONAL_EDUZZ_HML.md`](ESTADO_OPERACIONAL_EDUZZ_HML.md) para as releases, credenciais e verificações atuais.


**Revisão:** 27/11/2026  
**Produto Eduzz informado pelo titular:** Vivaion Conecta — Assinatura Profissional  
**ID Eduzz:** 3161694  
**Preço e recorrência previstos:** R$ 9,90 mensais  
**Checkout informado pelo titular:** https://chk.eduzz.com/6W4GK7Z30Z (recebido em 27/11/2026; ainda não validado pela API)  
**Escopo:** implementação isolada do receptor Conecta HML e preparação de uma ponte no código existente do webhook Eduzz. Nenhuma alteração foi publicada na VPS, nenhum segredo foi copiado e nenhuma cobrança foi feita.

## Resumo executivo

A integração é viável para avançar, mas ainda não está pronta para receber cobranças. A estrutura comercial do Conecta é parcialmente neutra quanto ao provedor: as tabelas de assinatura e pagamento aceitam Appmax e Eduzz, e já existem ledger financeiro, eventos de provedor, tentativas de checkout, proteção de saldo pago e worker de sincronização. A implementação operacional que encontramos, porém, é principalmente Appmax. A tabela de tentativas de checkout ainda restringe o provedor a Appmax, e a unidade HML de sincronização está descrita como pausa de benefícios Appmax.

O ID 3161694 já permite direcionar a validação exclusivamente ao produto Conecta. A configuração HML consultada não contém credenciais Eduzz identificáveis. Os valores de segredo foram ocultados e não foram reproduzidos. Não há base para reutilizar credenciais de outro sistema: além de não termos encontrado credenciais Eduzz no arquivo de ambiente do Conecta HML, qualquer segredo de outro produto/webhook teria escopo e ciclo de vida diferentes. A recomendação é credencial/aplicação própria com escopos mínimos e armazenamento separado para Conecta.

A documentação pública da Eduzz confirma OAuth 2.0, consulta de produtos/ofertas/contratos, criação de inscrição de webhook com filtro por metadados, assinatura HMAC SHA-256 no cabeçalho x-signature e reativação de contratos suspensos. Na busca feita não localizamos endpoint público de suspensão de assinatura nem de criação/edição de produto. A documentação consultada do Checkout Sun descreve criação de carrinho, mas não comprova que esse fluxo cria uma assinatura recorrente. Esses pontos precisam de confirmação da Eduzz e ensaio em ambiente de homologação antes de automação financeira.

**Regra operacional:** o titular cria o produto/oferta manualmente e fornece o ID da oferta e o checkout. O serviço Conecta passa a consultar e validar apenas o produto 3161694. Não habilitar cobrança nem pausa/retomada automática enquanto recorrência, identidade da compra e semântica de suspensão/reativação não estiverem demonstradas.

## 1. Diagnóstico baseado no código e na VPS

### 1.1 Workspace editável

O workspace existente chat-conecta-hml-0df1072 estava limpo na branch chat-mcp/conecta-hml-0df1072, HEAD f20c5a4888d70130a16c7f7a5f22592bb315e663. Esse é o snapshot usado para inspecionar o código. Ele não é prova de igualdade com o artefato HML atual.

No snapshot:

- A migração 0016 cria política comercial versionada com preço, carência e opção de pausar assinatura durante benefício.
- A migração 0017 cria commercial_subscriptions e commercial_payments e aceita appmax e eduzz como provedores.
- A migração 0019 cria tentativas idempotentes de checkout, mas limita provider a appmax. Essa constraint precisa ser ampliada por nova migration, nunca editando uma migration já aplicada.
- Os modelos possuem ledger de pagamentos e assinatura, operações comerciais e ProviderEvent com unicidade por provedor e ID do evento.
- app/services/appmax_api.py verifica eventos e estados por API autenticada Appmax Sandbox; é referência de arquitetura, não cliente Eduzz reutilizável.
- app/services/subscription_sync.py e tools/process_subscription_sync.py implementam fila/worker de pausa e retomada orientados à Appmax.
- app/services/paid_balance.py conserva ciclo pago não usado quando a pausa remota foi confirmada; o saldo não pode ser inferido de um webhook isolado.
- O middleware já reconhecia a rota Eduzz; agora o workspace contém um receptor isolado com validação HMAC, allowlist do produto 3161694, idempotência e armazenamento mínimo no ProviderEvent. Ele apenas registra eventos para reconciliação, sem ativar benefício ou assinatura.
- Há testes de Appmax, assinatura/checkout, ledger, idempotência, eventos financeiros e concorrência. A integração Eduzz precisa de testes próprios sem substituir a regressão Appmax.

### 1.2 Estado observado na VPS

O observador read-only confirmou host sp1-sd-paivaavila-1, API e web do produto Conecta HML ativos, BFF administrativo HML ativo e sidecar Student Conecta HML ativo. Timers HML de lembretes de benefícios, outbox de e-mail e sincronização comercial estão habilitados. O unit de sincronização comercial consultado é descrito como sincronização de pausa de benefícios Appmax.

O último alvo de release do produto anotado em continuidade anterior foi e436a12. A leitura atual confirmou os serviços, mas não conseguiu ler o symlink/manifests de current nesta chamada. Antes de publicar qualquer mudança, reconfirmar alvo, manifesto, SHA do artefato, schema aplicado e relação com o HEAD que será desenvolvido. Não afirmar que o workspace f20c5a4 e a release HML são iguais.

A leitura do arquivo de ambiente do produto HML não encontrou credenciais Eduzz. O arquivo continha apenas configurações do serviço e flag de sincronização Appmax desligada; valores secretos foram mascarados. Isso não prova que nenhuma credencial exista em outro cofre/host, mas significa que não há credencial Eduzz pronta demonstrada para reaproveitar no serviço Conecta HML. Não copiar segredos de webhooks Student, SMTP, Appmax ou outros produtos.

### 1.3 Webhook Eduzz já existente na VPS

A inspeção read-only localizou o processo PM2 `webhookEduzz` online no snapshot enviado pelo titular, sem reinicializações reportadas. O código da aplicação está em `/var/www/webhook.vivaion.com.br/server.js` (pacote `webhookeduzz`) e expõe `POST /eduzz/invoices` e `POST /eduzz/contracts`.

O receptor guarda o corpo bruto durante o parse, valida HMAC-SHA256 usando o segredo configurado e compara a assinatura em tempo constante. Esse padrão é compatível com a documentação de assinatura de webhook da Eduzz. O código também usa uma variável de ambiente `EDUZZ_API_TOKEN` como Bearer token para consultas GET a contratos/assinaturas e vendas, mas não foi possível validar a presença, validade, expiração ou scopes desse token; não inspecionei nem copiei seu valor. O código consultável não mostra um fluxo de renovação OAuth para esse token. O env do Conecta HML é separado e não contém configuração Eduzz identificada.

**O webhook atual não é um relay neutro do Conecta.** Os handlers de invoices/contracts encaminham eventos para endpoints `/api/eduzz/webhook/invoices` e `/api/eduzz/webhook/contracts` configurados para o backend Unyom; também persistem usuários, invoices e contratos no banco dessa aplicação, com dados pessoais e payload. Portanto:

- não trocar o destino atual para o Conecta;
- não reutilizar o segredo HMAC do receptor existente no endpoint Conecta;
- não alterar handlers ou filtros globais sem revisão do impacto nos produtos/fluxos que já usam o webhook;
- não usar o endpoint público de webhook para enviar evento de teste, pois ele grava dados e encaminha para outro sistema.

**Forma segura escolhida para preparar a integração:** manter o webhook Eduzz compartilhado e adicionar nele uma ponte opcional por allowlist, ativada somente por variáveis próprias de destino/segredo e somente para o produto 3161694. A ponte encaminha um envelope mínimo assinado por HMAC e mantém a rota Unyom existente. O código foi preparado em branch isolada; não foi instalado no processo PM2. Em paralelo, o receptor Conecta HML já está no workspace isolado. A alternativa de uma inscrição Eduzz dedicada continua disponível caso se prefira separar o recebimento.

O código do webhook demonstra uma implementação HMAC e acesso Bearer legado, mas não demonstra que as credenciais existentes têm os scopes certos, nem que o token seja OAuth renovável. A decisão é não copiar esse token para o Conecta; autorizar credencial de aplicação própria, read-only inicialmente, e expandir scopes somente depois de identificar as operações realmente necessárias.

### 1.4 Fontes oficiais consultadas

A documentação oficial foi consultada em 27/11/2026:

- OAuth 2.0 para autenticação da API.
- GET de produto e de ofertas, com URL do checkout e preços.
- GET de assinatura, com status, recorrência e próxima data de vencimento.
- POST para reativar assinatura suspensa; o retorno diz que a solicitação será processada, não que uma próxima cobrança foi agendada com segurança.
- Webhooks de fatura paga, reembolso, chargeback e contrato atualizado.
- Segurança de webhook via x-signature = HMAC-SHA256 da chave secreta sobre o corpo da requisição.
- POST para criar configuração de webhook com eventos e filtros; escopo webhook_write.
- MCP oficial que gera ferramentas para endpoints publicados; operações de escrita dependem dos escopos concedidos.
- Checkout Sun para criação de carrinho e URL de pagamento.

Na referência pública consultada não localizamos endpoint de suspender assinatura nem de criar/editar produto. Não tratar “não localizado” como prova de que não exista operação privada ou de acesso negociado; pedir confirmação escrita à Eduzz. A documentação consultada do Sun não prova suporte à assinatura recorrente no caso do Conecta.

## 2. Escopo fixo do produto 3161694

Todas as operações da integração devem exigir igualdade exata do ID de produto configurado com 3161694. Nunca usar busca por nome como critério de autorização, pois nomes podem mudar ou se repetir.

Antes de checkout em HML, consultar produto e suas ofertas com OAuth e registrar, sem dados de comprador:

- produto ID, nome, status e tipo;
- ID da oferta aprovada;
- URL oficial do checkout;
- moeda, preço e tipo de pagamento;
- indicação comprovada de recorrência mensal;
- ambiente/conta produtora consultada e data da verificação.

O preço previsto é BRL 9,90 por mês. Representar valor no Conecta como 990 centavos. Se produto/oferta não estiver ativo, o preço divergir, houver pagamento único em vez de recorrência, ou o produto/conta não corresponderem, marcar a integração como divergente e bloquear checkout. Não atualizar automaticamente a política comercial com o valor recebido do webhook.

O ID do produto e o link de checkout foram informados pelo titular. O link ainda não pôde ser validado: a navegação pública de verificação não conseguiu abrir a página e o ambiente HML não tem credenciais Eduzz configuradas. Ainda faltam ID da oferta, confirmação por API de que o checkout pertence ao produto 3161694, preço efetivo e recorrência mensal. O nome/preço esperado informado pelo titular não prova as configurações efetivas.

## 3. Regras de negócio a preservar

### 3.1 Fonte de verdade

- Conecta é fonte de verdade de conta, vínculo, elegibilidade comercial, benefícios, créditos de mensalidade e publicação de perfil.
- Eduzz é fonte de verdade de contrato, invoices/faturas, pagamentos, estornos, chargebacks e recorrência da assinatura Eduzz.
- Student continua sendo origem dos benefícios por produtos e cursos Vivaion, após consentimento do titular. Não substituir eventos Student por consulta genérica de compras Eduzz.
- Avaliação profissional humana é independente da situação de pagamento; assinatura não aprova nem publica perfil.

### 3.2 Benefícios Vivaion e lançamento

Regra comercial aprovada:

| Natureza | Benefício |
|---|---:|
| Pós-graduação | 12 meses |
| Formação | 6 meses |
| Curso livre, eventos, imersões, seminários e demais naturezas ainda não classificadas | 3 meses |

Benefícios acumulam conforme as concessões válidas. Estorno/perda de pagamento de um produto remove ou ajusta proporcionalmente o benefício ligado àquele produto; o ledger deve registrar a decisão e manter histórico. Reembolso em análise e chargeback pendente não devem ser tratados como resultado final sem regra e confirmação apropriadas.

Para o lançamento previsto em 07/12/2026, benefícios de produtos liberados antes do marco começam nessa data; liberações posteriores seguem a data de liberação. O fuso de negócio é America/Sao_Paulo. Essas regras não mudam por trocar Appmax por Eduzz.

### 3.3 Mensalidade e saldo pago

- Mensalidade inicial: R$ 9,90/mês.
- Carência comercial por atraso: 60 dias, separada do período de benefício gratuito. Definir a data de início conforme evento de vencimento/última cobertura confirmada; não usar o campo de política sem teste de fronteira temporal.
- Enquanto benefício cobrir a conta, não solicitar nova assinatura nem cobrar.
- Se existir período mensal pago no início do benefício, congelar apenas o tempo ainda não utilizado depois de a pausa remota ser confirmada e o ciclo ser associado a uma fatura paga comprovada.
- Saldo de mensalidades pagas é ledger separado. Usar ciclo e valores confirmados; não sobrescrever paid_at nem datas originais. Estorno parcial ajusta proporcionalmente o crédito da fatura correspondente.
- Ao acabar benefício e créditos, avisar a pessoa e apresentar a opção de pagar/retomar. Não presumir data de cobrança após reativação.
- Cancelamento voluntário não pode ser reativado automaticamente. Nenhuma cobrança real sem consentimento explícito do titular.

## 4. Arquitetura proposta

### 4.1 Adaptador de pagamento

Criar integração Eduzz isolada e uma interface neutra para o domínio, sem espalhar condicionais específicas:

- cliente OAuth e consultas GET de produto/ofertas, faturas, contrato e estado;
- criação de checkout/URL somente após confirmar oferta recorrente;
- verificação e normalização de webhook;
- operações remotas de pausa/reativação apenas quando a Eduzz documentar e a homologação provar semântica;
- reconciliação periódica por janela/cursor;
- status neutros de assinatura compartilhados com o ledger existente.

Provider determina qual cliente pode operar o contrato. Appmax existente permanece separado; alterar uma não deve mudar a outra. Não encaminhar evento Eduzz à lógica de validação Appmax.

### 4.2 OAuth e armazenamento de segredo

Solicitar aplicação própria ou configuração com escopos mínimos: leitura de produto/oferta e assinatura/fatura; webhook_write apenas se a inscrição for criada/atualizada automaticamente; escrita de assinatura apenas quando a Eduzz confirmar operação necessária. O fluxo server-side deve obedecer exatamente ao OAuth autorizado no Console.

Guardar Client Secret, tokens e chave do webhook em arquivo root-only/secret store exclusivo do Conecta HML, separado da produção e da Appmax. Mostrar somente “presente/ausente/validado” no painel. Não incluir token em chat, código, log, banco de eventos ou documentação. Não há credenciais Eduzz encontradas no env HML consultado; será necessária configuração dedicada por operador autorizado.

### 4.3 Webhook dedicado e seguro

Criar inscrição e URL exclusivas do produto Conecta. A API documenta criação de inscrição com nome, URL, eventos e filtros; usar filtro de metadado productId=3161694 quando compatível com todos os eventos escolhidos. Não alterar os webhooks atuais de outros cursos/produtos Vivaion.

Fluxo obrigatório:

1. Aceitar somente POST JSON com limite de corpo e rate limit próprios.
2. Ler bytes originais e verificar o cabeçalho x-signature por HMAC-SHA256 antes do parse. Comparar assinatura em tempo constante.
3. Validar assinatura, estrutura, nome do evento, conta/producer esperado e produto 3161694.
4. Persistir id do evento, provider, hash do corpo, estado e dados financeiros mínimos necessários; não guardar payload bruto, CPF, endereço ou telefone sem necessidade.
5. Impor unique(provider, provider_event_id) e unique(provider, invoice_id) para conter replay/duplicidade entre eventos diferentes.
6. Commit da mensagem durável antes do HTTP 2xx. Processar por fila/worker, com retry/backoff e estados de falha/revisão.
7. Eventos fora de ordem devem causar leitura autenticada do contrato/fatura antes de mudar acesso.
8. Evento sem conta ligada, produto desconhecido, valor/moeda diferente ou assinatura inválida vai para revisão e nunca concede assinatura/acesso automaticamente.

Eventos de primeira fase:

- myeduzz.invoice_paid: confirmação da fatura, somente após conferir invoice, produto, valor, recorrência e associação da tentativa.
- myeduzz.invoice_refunded e myeduzz.invoice_waiting_refund: distinguir reembolso em processamento do efetivado, preservar rastreio e aplicar ajuste conforme estado final.
- myeduzz.invoice_chargeback: separar disputa pendente de resultado final.
- myeduzz.contract_updated: reconciliar status, reason (inclui suspensão, reativação, cancelamento), frequência e próxima recorrência.

Confirmar na conta Eduzz os nomes exatos dos eventos de falha/atraso/recuperação que serão habilitados. Não projetar lógica por semelhança de nome.

### 4.4 Checkout e identidade

O checkout sempre nasce de sessão Conecta autenticada; o servidor vincula uma tentativa à conta, política/preço vigentes, chave idempotente e nonce opaco de curta duração. Não aceitar account_id em query como autoridade. Não iniciar checkout com benefício ou crédito cobrindo o período nem com assinatura/tentativa existente.

O checkout fixo da oferta aprovada é a primeira opção. Checkout Sun só entra após prova de assinatura recorrente. Não usar parâmetros de URL, e-mail nem retorno do navegador como confirmação de pagamento ou de identidade. O retorno é estado “aguardando confirmação”; somente webhook assinado mais conferência autenticad

## 10. Estado da conexão preparada — 27/11/2026

### Receptor Conecta HML no workspace

- Arquivo novo: `app/services/eduzz_webhook.py`; montado em `app/product_entrypoint.py`.
- Rota: `POST /api/v1/integrations/eduzz/webhook`.
- Valida assinatura HMAC-SHA256 em `x-signature` sobre o corpo recebido e exige `CONECTA_EDUZZ_WEBHOOK_SECRET` próprio (mínimo 32 caracteres).
- Permite somente o produto `3161694`, guarda hash e campos mínimos sem CPF, e-mail, telefone ou corpo bruto; eventos duplicados idênticos são aceitos idempotentemente.
- Persiste em `ProviderEvent` com estado `received`. **Ainda não cria cobrança, assinatura ou benefício.** O reconciliador comercial precisa consultar a Eduzz e associar a compra à conta Conecta antes de alterar direitos.
- A configuração HML observada ainda não contém segredo Eduzz para essa rota.

### Ponte no webhook Eduzz compartilhado

- Repositório existente: `VivaionDev1/Vivaion`; arquivo `server.js`; base observada `45d03da2ca2e60c498a702fa759ee2ab3ba3ee6b`.
- Branch isolada atual criada sobre a branch GitHub `WebhookEduzz`: `feature/conecta-eduzz-3161694-current`.
- Commit preparado: `dfcba28d5f8c1eea0fd05812f57b3f58ea022476`.
- A primeira proposta, baseada no snapshot live antigo, foi fechada após comparar com a branch atual; o PR ativo é o #3.
- A ponte é desativada quando as variáveis `CONECTA_EDUZZ_WEBHOOK_URL` e `CONECTA_EDUZZ_WEBHOOK_SECRET` não estão configuradas. Quando configurada, detecta o produto 3161694, envia apenas envelope minimizado por HTTPS e assina o corpo para o receptor Conecta. Produtos diferentes seguem pelo fluxo existente.
- Falha de entrega ao Conecta retorna erro temporário ao provedor antes dos efeitos locais desse evento, permitindo reenvio da Eduzz. O processo ativo e suas variáveis não foram alterados.
- A branch atual está registrada no PR [#3](https://github.com/VivaionDev1/Vivaion/pull/3). A comparação GitHub indica a branch-base como ancestral direto e apenas um commit à frente; o status de mergeability do PR ainda aparece como falso e deve ser confirmado antes de qualquer merge. A proposta antiga #2 foi fechada. Precisa de revisão e validação em CI. Não houve deploy nem configuração de secrets.

### Pendências para conectar ponta a ponta

1. Revisar o diff da branch e abrir PR para revisão independente; executar validação Node/CI nela.
2. Configurar no HML o segredo próprio e URL da rota acima nos dois lados; segredo deve ser gerado/guardado no cofre, sem copiar o segredo antigo da Eduzz.
3. Confirmar via API Eduzz o produto, a oferta correspondente, preço, moeda, recorrência e se o checkout fornecido `6W4GK7Z30Z` pertence a essa oferta.
4. Validar os eventos reais enviados para compra aprovada, pagamento recusado, renovação, cancelamento, estorno e chargeback, sem cobrar cliente real.
5. Implementar e validar a consulta autenticada e reconciliação Eduzz antes de aplicar status financeiro ao ledger/benefício.
6. Testar ponta a ponta em HML, comparar dados/assinaturas e só depois planejar o deploy, com rollback explícito.

**Limite atual:** a conexão de transporte está codificada em duas cópias isoladas, mas ainda não está ativa. A branch do webhook está em revisão pendente; o receptor Conecta não foi testado nem implantado.

## 11. Regra operacional confirmada com o suporte técnico Eduzz — 27/11/2026

O titular confirmou o retorno do técnico Eduzz: suspender o contrato preserva o intervalo que ainda restava até o vencimento; a suspensão do contrato é manual no MyEduzz, enquanto a consulta/confirmação de estado e a reativação são candidatas a automação pela API. A informação veio do titular e ainda não foi reproduzida em sandbox.

### Fluxo assistido para a primeira versão

1. O Conecta mantém o benefício do aluno e identifica que uma assinatura Eduzz ativa precisa ser suspensa.
2. O Dashboard cria uma pendência financeira auditável, com contrato parcialmente mascarado, data do próximo vencimento, prazo-limite da ação e impacto estimado se a equipe atrasar.
3. A equipe pausa o contrato manualmente no MyEduzz e registra a execução na pendência. O sistema não deve fingir que clicou ou suspendeu automaticamente.
4. O Conecta consulta o contrato pela API, compara o identificador e o estado esperado, registra a evidência mínima e só então marca a suspensão como confirmada.
5. O intervalo remanescente informado pela Eduzz deve ser comparado ao saldo pago/creditado no ledger do Conecta; divergência vira revisão, nunca ajuste silencioso de vencimento.
6. No fim da gratuidade e do saldo protegido, o sistema cria uma pendência de reativação. A reativação automática só pode ser habilitada após comprovar autorização contratual, estado elegível, data da próxima cobrança e ausência de cancelamento/estorno. O retorno da API deve confirmar o contrato antes de liberar a operação.

### Alertas e controles exigidos

- Alertar com antecedência baseada no próximo vencimento e escalar uma pendência ainda aberta antes do prazo que poderia gerar cobrança durante a gratuidade. Os horários exatos serão definidos após medir o fluxo e o fuso da Eduzz.
- O Dashboard deve mostrar fila por prioridade: suspensões urgentes, confirmação pendente, reativações, erros de consulta e divergências do ledger.
- Cada ação guarda ator do Dashboard, contrato, motivo, datas antes/depois, request-id e resposta resumida da Eduzz; nunca guarda token, CPF ou payload bruto no painel.
- Repetição de evento não cria nova operação. A equipe não pode marcar como suspenso sem a consulta independente confirmar o estado.
- Alteração manual de vencimento permanece fora da automação.

### Limites ainda não esclarecidos pela Eduzz

- Se uma suspensão cancela faturas já geradas e ainda não vencidas.
- Limite máximo ou renovação de período suspenso quando o benefício excede 12 meses.
- Se reativar preserva o dia original, agenda uma cobrança imediata ou cria uma nova data; isso precisa ser medido no sandbox.
- Se a confirmação de contrato expõe nextDue atualizado após suspensão e reativação.

**Estado de implementação:** além do receptor de eventos no workspace isolado, `subscription_sync.py` agora cria uma operação durável com estado `review` quando uma assinatura Eduzz já vinculada fica coberta por benefício e precisa de suspensão manual; a operação aparece na fila operacional existente de Assinaturas. Quando o benefício e o saldo protegido terminam, também registra a pendência de reativação para revisão, sem chamar a API automaticamente. A consulta autenticada do contrato, confirmação do estado e o caminho de ativação ainda não estão implementados nem homologados. Não considero o fluxo financeiro ponta a ponta pronto.


## 12. Progresso da fila Eduzz assistida — 27/11/2026

- `queue_benefit_subscription_sync` continua isolando as chamadas Appmax; adicionei um caminho separado para assinaturas já registradas com `provider='eduzz'`.
- Ao entrar em benefício, o sistema cria uma operação `pause` em estado `review` com o horizonte de benefício/saldo protegido e o código interno `eduzz_manual_pause_required`. Nenhum worker chama a Eduzz e nenhuma assinatura muda para pausada por essa fila.
- Ao fim da cobertura, uma operação `activate` fica em `review` com código `eduzz_activation_api_requires_homologation`; não reativa nem cobra.
- Mudança de benefício supersede a operação de revisão anterior; a chave idempotente por assinatura/ação/horizonte evita duplicar a mesma pendência.
- O painel administrativo já carrega operações em `review` na área de Assinaturas. A descrição amigável específica desses códigos foi preparada no PR draft #136 do painel. A confirmação da operação pela API Eduzz ainda precisa ser implementada.
- Alteração permanece no workspace isolado; não foi testada nem publicada.


## 13. Painel administrativo e validações remotas — 27/11/2026

- PR [#136](https://github.com/selladev1/plataforma-vivaion/pull/136) no repositório Plataforma Vivaion: identifica o produto/checkout Eduzz como dados informados e pendentes de API, diferencia operações Eduzz na fila e traduz a orientação manual. Corrige também a ordem de habilitação do pnpm no workflow de validação.
- O painel não apresenta a ponte como ativa nem permite declarar uma suspensão concluída sem evidência. PR #136 está pronto para revisão e mergeable; não foi mesclado nem publicado. A CI ainda não apresentou execução para o head.
- A branch do webhook do PR draft [#3](https://github.com/VivaionDev1/Vivaion/pull/3) tem workflow Node concluído com sucesso no commit verificado: node --check server.js, node --check identitySafety.js, node --test test/*.test.js e git diff --check. Isso valida a branch do webhook, não o receptor Python nem o fluxo financeiro.
- A comparação da branch do webhook com WebhookEduzz indica dois commits à frente e nenhum atrás. O código da VPS continua identificado em evidência anterior no commit 45d03da; não foi possível confirmar ou alterar o symlink ativo por esta sessão.
- A fila Eduzz no workspace ainda não foi testada. O estado atual deve ser tratado como código candidato, não homologado.

- Confirmei por SSH a partir do ambiente desktop e a autenticação ao host falhou (`Permission denied (publickey,password)`); não há chave privada nem configuração SSH local. O observador Vivaion Direto segue somente leitura, portanto não consigo publicar ou configurar secrets na VPS nesta sessão.


## Atualização técnica — correlação opaca Eduzz (27/11/2026)

O receptor HML passou a extrair `data.utm.content` do webhook de fatura paga somente quando o conteúdo corresponde ao formato interno `vc_<UUID hex>`. Uma referência que corresponda a uma tentativa Eduzz associa o contrato como candidato e põe a tentativa em revisão; não cria `CommercialSubscription`, `CommercialPayment`, assinatura ativa ou entitlement. O painel revela apenas estado da associação e e-mail mascarado.

Pendências para completar o fluxo: (1) alterar o relay compartilhado em branch revisada para preservar apenas essa referência opaca e encaminhá-la com a assinatura HMAC Conecta; (2) criar o handoff de checkout Conecta que gera a tentativa e acrescenta a referência como `utm_content`; (3) consultar contrato e invoice pela API com `myeduzz_subscriptions_read`, confirmar produto/oferta/preço e só então reconciliar o ledger; (4) validar eventos reais em HML sem cobrar além de uma compra de teste autorizada. Até esses passos passarem, o checkout fica indisponível e qualquer evento requer revisão.

## Verificação HML e catálogo Eduzz — 28/11/2026

A verificação atual substitui afirmações anteriores deste histórico que diziam que o checkout ainda não podia ser consultado:

- A release HML ativa tem `source_commit=699f314092fcdee08439120061cdec7f1e357d12`; `/api/v1/healthz` responde `ok` e `/api/v1/readyz` confirma `schema_current=true`.
- Uma consulta GET usando em memória a credencial já existente no serviço `webhookEduzz` confirmou o produto `3161694` ativo, do tipo assinatura, por R$ 9,90 em BRL. A resposta trouxe uma única oferta: `2406162` (“Oferta Base”), também por R$ 9,90. O valor da credencial não foi exibido nem copiado para o Conecta.
- A API da Eduzz associa essa oferta ao checkout canônico `https://chk.eduzz.com/u2px72ll`. O link fornecido pelo titular (`https://chk.eduzz.com/6W4GK7Z30Z`) também abre a página do mesmo produto `3161694`, mas não é o URL retornado pela oferta na API. O arquivo HML foi alinhado ao URL canônico da oferta.
- A flag `CONECTA_EDUZZ_CHECKOUT_HOMOLOGATED` continua falsa; portanto, o checkout permanece indisponível no Conecta. Nenhuma compra ou cobrança foi iniciada.
- O segredo do webhook HML está configurado, mas as credenciais OAuth dedicadas para consulta e escrita ainda não estão configuradas. A confirmação do produto/oferta acima usou apenas uma consulta pontual de leitura; ela não habilita o fluxo autenticado contínuo no serviço.
- Timers HML de fila de e-mail, sincronização e lembretes estão ativos; API, web, BFF, relay Eduzz e sidecar Student reportaram `active`.

**Na verificação anterior:** ainda era necessário provisionar o OAuth e validar o catálogo. Essa etapa foi concluída na atualização de 28/11 abaixo. Permanecem a confirmação mensal no MyEduzz e o teste controlado e autorizado de compra, webhook, conciliação e acesso. A reativação requer credencial de escrita separada e teste controlado da data da próxima cobrança. Não habilitar checkout por apenas validar o catálogo.


## Atualização de estado HML — 28/11/2026

O aplicativo OAuth dedicado foi provisionado em `/etc/vivaion-conecta-product-hml-eduzz.env` com acesso restrito a `root` (`0600`) e validado pelo provisionador operacional. A validação confirmou OAuth e leitura do produto `3161694` e da lista de ofertas; nenhuma cobrança foi iniciada. O serviço da API HML reiniciou e passou no readiness check.

A verificação do catálogo continua sem conseguir provar a periodicidade mensal, porque os campos da oferta consultados pela API não expõem essa informação. O operador deve confirmar no MyEduzz que a oferta `2406162` cobra R$ 9,90 por mês. O checkout permanece fechado até essa conferência e um teste ponta a ponta autorizado que prove compra, webhook, conciliação e ativação.

As credenciais foram compartilhadas em uma conversa e devem ser rotacionadas no painel Eduzz; provisionar a nova credencial pelo prompt oculto da ferramenta HML. A integração existente encaminha eventos correspondentes ao produto Conecta para o relay isolado HML. Essa validação do roteamento não substitui uma notificação genuína da Eduzz.

A descrição da unidade de sincronização foi tornada neutra quanto ao gateway: o worker processa filas de assinatura e benefício, enquanto a capacidade de reativação Eduzz segue desabilitada até existir credencial de escrita separada e homologação financeira.
