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

O adaptador HML aceita um Bearer de leitura em `CONECTA_EDUZZ_ACCESS_TOKEN`, sem imprimir ou persistir o token. A reativação, quando homologada, exige uma credencial OAuth de escrita separada em `CONECTA_EDUZZ_WRITE_ACCESS_TOKEN` e `CONECTA_EDUZZ_REACTIVATION_ENABLED=true`; a configuração de exemplo mantém a flag em `false`. Não reutilizar variáveis do processo `webhookEduzz` nem token pessoal de teste. A documentação pública atualmente descreve autorização de usuário OAuth2 com troca de `code` por token; a autorização precisa ocorrer no Console Eduzz e conceder `myeduzz_subscriptions_read`. A resposta documentada não demonstra renovação automática disponível para este fluxo. Por isso, o Conecta não presume `client_credentials`, refresh token ou validade permanente. A credencial precisa ser provisionada e sua expiração/rotação operacional definida antes de habilitar uso contínuo.

O adaptador usa HTTPS, não segue redirecionamentos, desativa proxies herdados do ambiente, limita timeout, sanitiza erros e descarta PII da resposta. Não cria produtos/ofertas, não altera checkout nem cobra. Não suspende contratos. A reativação documentada fica desabilitada no HML até homologação funcional, autorização do titular para o escopo de escrita e provisionamento de credencial dedicada.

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
