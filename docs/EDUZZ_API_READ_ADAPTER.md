# Integração Eduzz do Vivaion Conecta

Atualizado em 28/11/2026. Código candidato em workspaces isolados; integração externa ainda não ativada no HML.

## Fluxo implementado no candidato

- Checkout de assinatura profissional usa o produto Eduzz 3161694 e uma referência opaca `vc_<UUID>` em `utm_content`; a URL de checkout só é liberada quando URL, webhook próprio e aprovação explícita da oferta estão configurados.
- O receptor HML valida HMAC sobre o corpo original e guarda somente evento minimizado; não concede acesso ao receber webhook.
- O painel restringe a conciliação a faturas pagas correlacionadas. O operador com permissão comercial e MFA recente solicita uma verificação independente do contrato e da fatura na API; produto, contrato, valor, moeda, recorrência e datas precisam coincidir antes de escrever no ledger.
- A equipe suspende manualmente no MyEduzz. O botão do Dashboard consulta a API de leitura e só registra a pausa se contrato/produto/status `suspended`, tipo de interrupção `suspend`, horário efetivo, próxima cobrança preservada e período pago local coincidirem. O saldo de um ciclo pago é capturado e escalonado depois do benefício; divergências ficam em revisão.
- Nenhum endpoint Eduzz de suspensão é chamado pelo Conecta. A retomada continua como pendência humana; a chamada de reativação não foi habilitada.
- O serviço webhook compartilhado tem uma ponte candidata em branch isolada. Ela filtra o produto 3161694, envia envelope minimizado por HMAC ao endpoint exato HML e retorna erro temporário para retry em falha. Eventos do produto Conecta não caem no fluxo legado de venda Student. A ponte depende de URL e segredo próprios e não está configurada no processo ativo.

## Regra da pausa informada pela Eduzz

Em conversa com o suporte técnico, foi informado que suspender uma assinatura preserva o intervalo restante até o próximo vencimento e que a suspensão precisa ser feita manualmente no MyEduzz. O candidato registra esse saldo pago somente depois que a API confirmar a suspensão e o vencimento preservado coincidir com o ledger local. Essa informação ainda precisa ser comprovada em uma assinatura de teste antes de habilitar cobrança/retomada no lançamento.

Ainda aguardamos confirmação da Eduzz sobre limite máximo de duração da suspensão e sobre faturas já geradas antes da pausa. Até essa validação, divergências de datas/saldo ficam em revisão e nenhuma reativação ou cobrança é disparada automaticamente.

## Autenticação e limites

O adaptador HML aceita um Bearer de leitura em `CONECTA_EDUZZ_ACCESS_TOKEN`, sem imprimir ou persistir o token. Não reutilizar variáveis do processo `webhookEduzz` nem token pessoal de teste. A documentação pública atualmente descreve autorização de usuário OAuth2 com troca de `code` por token; a autorização precisa ocorrer no Console Eduzz e conceder `myeduzz_subscriptions_read`. A resposta documentada não demonstra renovação automática disponível para este fluxo. Por isso, o Conecta não presume `client_credentials`, refresh token ou validade permanente. A credencial precisa ser provisionada e sua expiração/rotação operacional definida antes de habilitar uso contínuo.

O adaptador usa HTTPS, não segue redirecionamentos, desativa proxies herdados do ambiente, limita timeout, sanitiza erros e descarta PII da resposta. Não cria produtos/ofertas, não altera checkout, não cobra, não suspende e não reativa contratos.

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

Fontes oficiais: [autorização OAuth2 e troca de código](https://developers.eduzz.com/docs/api/user-token), [token pessoal somente para teste](https://developers.eduzz.com/docs/api/personal-token), [detalhes da assinatura](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions-id) e [faturas da assinatura](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions-id-invoices).
