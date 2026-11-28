# Integração Eduzz do Vivaion Conecta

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

O adaptador HML aceita somente um Bearer de leitura explicitamente provisionado em `CONECTA_EDUZZ_ACCESS_TOKEN`. A troca OAuth ocorre fora do processo da API por uma ferramenta operacional root-only; o token não é exibido nem persistido no repositório. A documentação pública descreve autorização do titular via OAuth2 `authorization_code`; não há base documental para o fluxo `client_credentials` neste caso. O aplicativo deve conceder apenas `myeduzz_subscriptions_read`. A resposta documentada pode trazer `refresh_token=null` e `expires_in=0`; o Conecta não presume refresh token nem renovação automática. Uma resposta 401 exige nova autorização/provisionamento manual. A reativação continua dependente de autorização e token de escrita separados, e da flag `CONECTA_EDUZZ_REACTIVATION_ENABLED=true`, que permanece desligada. Não reutilizar variáveis do processo `webhookEduzz` nem token pessoal de teste.

O adaptador usa HTTPS, não segue redirecionamentos, desativa proxies herdados do ambiente, limita timeout, sanitiza erros e descarta PII da resposta. O serviço API HML mantém o bloqueio de rede padrão e libera apenas os endereços públicos resolvidos para `api.eduzz.com` e `accounts-api.eduzz.com`; um timer root-only atualiza essa lista a cada 15 minutos e restaura o estado anterior se a API não passar health check. Não cria produtos/ofertas, não altera checkout nem cobra. Não suspende contratos. A reativação documentada fica desabilitada no HML até homologação funcional, autorização do titular para o escopo de escrita e provisionamento de credencial dedicada.

## Provisionamento do OAuth de leitura

A ferramenta `tools/provision_eduzz_hml_token.py` gera uma URL OAuth com `state` aleatório e troca o código de autorização por um token somente após conferir o escopo `myeduzz_subscriptions_read` e rejeitar escopos de escrita. Execute `sudo /srv/vivaion-conecta/product-hml/current/tools/provision_eduzz_hml_token.py start --client-id ID --redirect-uri URL` e, depois da autorização, `sudo /srv/vivaion-conecta/product-hml/current/tools/provision_eduzz_hml_token.py complete`. Ela grava o token atomicamente no arquivo root-only `/etc/vivaion-conecta-product-hml-eduzz.env`, sem imprimir credenciais ou token. O operador precisa criar o aplicativo Eduzz HML, cadastrar a URL de retorno autorizada, abrir a URL gerada, autenticar como titular e fornecer o `state` e o `code` diretamente no prompt oculto da ferramenta via SSH. O token deve ser renovado manualmente caso a Eduzz o invalide.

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
