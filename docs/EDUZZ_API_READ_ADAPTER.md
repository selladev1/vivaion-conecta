# Integração Eduzz do Vivaion Conecta

> **Estado atual:** consulte [`ESTADO_OPERACIONAL_EDUZZ_HML.md`](ESTADO_OPERACIONAL_EDUZZ_HML.md). O texto abaixo descreve etapas históricas de implementação e não representa o estado ativo da VPS em 29/11/2026.


Atualizado em 28/11/2026. Código candidato em workspaces isolados; integração externa ainda não ativada no HML.

## Fluxo implementado no candidato

- Checkout de assinatura profissional usa o produto Eduzz 3161694 e uma referência opaca `vc_<UUID>` em `utm_content`; a URL de checkout só é liberada quando URL, webhook próprio e aprovação explícita da oferta estão configurados.
- O receptor HML valida HMAC sobre o corpo original e guarda somente evento minimizado; não concede acesso ao receber webhook.
- O painel restringe a conciliação a faturas pagas correlacionadas. O operador com permissão comercial e MFA recente solicita uma verificação independente do contrato e da fatura na API; produto, contrato, valor, moeda, recorrência e datas precisam coincidir antes de escrever no ledger.
- A equipe suspende manualmente no MyEduzz. O Dashboard mantém uma pendência operacional e alerta a equipe para agir antes do vencimento; só depois da consulta de leitura confirmar contrato/produto/status `suspended`, tipo de interrupção `suspend`, horário efetivo e próxima cobrança preservada o Conecta registra a pausa e congela o saldo pago local. O saldo de um ciclo pago é capturado e escalonado depois da gratuidade; divergências ficam em revisão. A regra informada pelo técnico da Eduzz é que a suspensão preserva o intervalo restante até o vencimento.
- Nenhum endpoint Eduzz de suspensão é chamado pelo Conecta. A API pública documenta uma operação de reativação com escopo `myeduzz_subscriptions_write`; o candidato implementa essa operação atrás de duas travas (flag HML desligada por padrão e token OAuth de escrita separado). A chamada não é considerada concluída até uma nova leitura confirmar produto 3161694, assinatura mensal de R$ 9,90, zero cobranças pendentes, status ativo e vencimento futuro. A existência de cobrança pendente ou indisponibilidade desse dado bloqueia a chamada. Resultado incerto ou processamento assíncrono fica em revisão, sem repetir o POST.
- O serviço webhook compartilhado tem uma ponte candidata em branch isolada. Ela filtra o produto 3161694, envia envelope minimizado por HMAC ao endpoint exato HML e retorna erro temporário para retry em falha. Eventos do produto Conecta não caem no fluxo legado de venda Student. A ponte depende de URL e segredo próprios e não está configurada no processo ativo.

## Regra da pausa informada pela Eduzz

Em conversa com o suporte técnico, foi informado que suspender uma assinatura preserva o intervalo restante até o próximo vencimento e que a suspensão precisa ser feita manualmente no MyEduzz. O Conecta só registra esse saldo pago após a API confirmar a suspensão e o vencimento preservado coincidir com o ledger local. A informação do suporte é uma evidência comercial útil, mas ainda precisa ser comprovada em uma assinatura de teste antes de habilitar cobrança ou retomada automáticas.

Ainda aguardamos confirmação da Eduzz sobre (a) limite máximo de duração da suspensão e (b) se a suspensão impede cobranças de faturas já geradas e ainda não vencidas. Por isso, alertas da fila devem ser atendidos antes do próximo vencimento; divergências de datas/saldo ficam em revisão. Não usar RPA/navegação automatizada no MyEduzz sem autorização expressa da Eduzz. Até a homologação real, não habilitar a retomada automática nem executar uma cobrança real.

## Autenticação e limites

O adaptador HML obtém seu Bearer de leitura por `client_credentials` a partir das credenciais do aplicativo HML dedicado. O token fica apenas em memória no processo da API; não é exibido nem persistido no repositório ou no arquivo de ambiente. A documentação pública oferece OAuth2 `client_credentials` para integração servidor-servidor agindo em nome do próprio aplicativo; este é o fluxo usado pelo Conecta. O aplicativo HML deve ser dedicado a este processo, com somente `myeduzz_subscriptions_read` e `myeduzz_products_read` para consulta de assinatura, produto e oferta. O serviço mantém o token em memória, em um único worker, e o renova antes da expiração ou uma vez após HTTP 401; a Eduzz informa que cada aplicação mantém apenas um token ativo. A ferramenta operacional root-only valida os escopos efetivos via endpoints de leitura antes de salvar client ID/secret no arquivo HML. O fluxo `authorization_code` é para autorizar outro usuário e não é necessário para esta integração própria. A reativação usa app OAuth separado com `myeduzz_subscriptions_write` e a flag `CONECTA_EDUZZ_REACTIVATION_ENABLED=true`, que permanece desligada. Não reutilizar variáveis do processo `webhookEduzz`, access token fixo ou token pessoal de teste.

O adaptador usa HTTPS, não segue redirecionamentos, desativa proxies herdados do ambiente, limita timeout, sanitiza erros e descarta PII da resposta. O serviço API HML mantém o bloqueio de rede padrão e libera apenas os endereços públicos resolvidos para `api.eduzz.com` e `accounts-api.eduzz.com`; um timer root-only atualiza essa lista a cada 15 minutos e restaura o estado anterior se a API não passar health check. Não cria produtos/ofertas, não altera checkout nem cobra. Não suspende contratos. A reativação documentada fica desabilitada no HML até homologação funcional, autorização do titular para o escopo de escrita e provisionamento de credencial dedicada.

## Provisionamento do OAuth da aplicação

A ferramenta `tools/provision_eduzz_hml_credentials.py` pede client ID/secret em prompts ocultos, obtém um token `client_credentials`, valida os acessos de leitura de subscriptions, product 3161694 e offers, e grava somente client ID/secret de forma atômica no arquivo root-only `/etc/vivaion-conecta-product-hml-eduzz.env`. Ela reinicia apenas a API HML e não exibe credenciais, token ou dados do produto.

## Verificação feita em workspace

- Regressões de API Eduzz, webhook de entrada, conciliação e fila assistida: cobertas pela suíte Python do Conecta.
- A ponte tem testes Node para HMAC, filtro de produto/evento, minimização de dados, URL exata e falha de entrega.
- Estes resultados são testes sintéticos locais; não provam configuração real do produto/oferta, OAuth, entrega da Eduzz ou comportamento após uma suspensão na conta real.

## Pendências para ativar no HML

1. Proprietário autorizar o aplicativo Eduzz e provisionar segredo de webhook exclusivo + token/credencial OAuth somente leitura no cofre HML.
2. Confirmar na API o produto 3161694, oferta, checkout `6W4GK7Z30Z`, preço de R$ 9,90, BRL e recorrência mensal.
3. Configurar o evento Eduzz para a URL da ponte e provisionar `CONECTA_EDUZZ_WEBHOOK_URL` e `CONECTA_EDUZZ_WEBHOOK_SECRET` no processo HML de webhook; nunca no serviço ativo até a mudança revisada.
4. Fazer compra sintética autorizada ou cobrança de teste expressamente aprovada, confirmar evento, conciliação e acesso no HML.
5. Suspender assinatura de teste no MyEduzz, confirmar API/tempo pago restante e, após vencimento do benefício, homologar a reativação sem efetuar cobrança não autorizada.
6. Revisar, publicar e monitorar releases HML; manter plano de rollback.

Fontes oficiais: [autorização OAuth2 e troca de código](https://developers.eduzz.com/docs/api/user-token), [token pessoal somente para teste](https://developers.eduzz.com/docs/api/personal-token), [detalhes da assinatura](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions-id), [faturas da assinatura](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions-id-invoices) e [reativação da assinatura (escopo de escrita)](https://developers.eduzz.com/reference/api/post-myeduzz-v1-subscriptions-id-reactivate).

## Separação do OAuth de escrita — 28/11/2026

A futura reativação usa um segundo aplicativo OAuth exclusivo com escopo `myeduzz_subscriptions_write`; não usa token pessoal nem o token do webhook. O worker solicita e mantém esse access token somente em memória, renova após expiração ou uma resposta HTTP 401 e envia o POST no máximo uma vez após a renovação segura do token rejeitado. Resultado de timeout após o POST continua incerto e não é repetido. A feature flag segue desligada.

Este era o procedimento planejado em 28/11 e foi substituído pela atualização do aplicativo compartilhado em 30/11. Não use o provisionador antigo de credencial de escrita separada.

## Atualização do aplicativo compartilhado — 30/11/2026

O titular adicionou `myeduzz_subscriptions_write` ao aplicativo já usado para leitura. O código candidato agora compartilha as credenciais `CONECTA_EDUZZ_OAUTH_CLIENT_ID` / `CONECTA_EDUZZ_OAUTH_CLIENT_SECRET` e o cache de token entre operações; não requer `CONECTA_EDUZZ_WRITE_OAUTH_*`. HML já possui o aplicativo no arquivo de ambiente root-only, mas a produção não possui credenciais Eduzz instaladas. O utilitário `tools/validate_eduzz_hml_scopes.py` testa leitura do produto e autorização de escrita com um lote vazio; não altera arquivo de ambiente ou serviço. A flag de cancelamento permanece desligada até a validação completa e autorização operacional.

Validação real em 30/11: token OAuth emitido; leituras de produto e assinaturas responderam HTTP 200; POST de lote vazio recebeu HTTP 422 de validação sem IDs, sem alterar contratos. A rota HML em execução confirmou leitura após renovação de token, HTTP 200, sem restart. A resposta indica `catalog_pending_manual_recurrence`; portanto, a recorrência ainda aguarda atestação manual. Não executar ou habilitar cancelamentos reais nesta etapa. Como a Eduzz mantém um token ativo por aplicativo, a produção precisa de app/credenciais próprios, enquanto leitura e escrita compartilham o app dentro de cada ambiente.
