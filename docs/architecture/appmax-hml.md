# Appmax HML e verificacao de cobrancas

> **LEGADO / NÃO USAR PARA NOVAS VENDAS:** a decisão vigente é usar somente Eduzz. Este documento descreve a integração antiga para preservar contexto, dados e reconciliação de assinaturas preexistentes. Não configure credenciais, não homologue checkout Appmax e não inicie novas cobranças. Consulte `../EDUZZ_ONLY_POLICY.md`.

## Provedor

A Appmax foi selecionada para o fluxo recorrente do Conecta porque documenta pausa temporaria com data final e retomada de assinatura. Isso e necessario para congelar a mensalidade enquanto um beneficio Vivaion estiver vigente.

O HML usa exclusivamente `https://auth.sandboxappmax.com.br` e `https://api.sandboxappmax.com.br`. Nenhum caminho do HML pode alternar para os hosts de producao por variavel de ambiente.

## Webhook e confianca

URL registrada no app de homologacao:

`https://conecta-hml.vivaion.com.br/api/v1/integrations/appmax/webhook`

A Appmax nao assina os webhooks da Appstore com HMAC nem envia token de autenticacao. O receptor implementado neste release espera o envelope Appstore com `site_id` e `app_id`: valida ambos contra a configuracao HML, autentica na API Appmax Sandbox, consulta a assinatura e, em cobranca aprovada, consulta tambem o pedido e confirma o pedido como `aprovado` ou `integrado`.

Nao configure neste endpoint os webhooks da aba API do painel da loja: eles usam outro envelope (`environment`, `event`, `data`) e nao incluem `app_id`/`site_id`. O HML atual ainda nao tem adaptador para webhooks do painel. A implementacao publicada segue o fluxo Appstore de um app instalado na loja Sandbox. A autenticacao transacional em `/v1/*` deve usar credenciais do **merchant/loja** emitidas para essa instalacao; as credenciais de desenvolvedor do app nao autorizam pedidos e pagamentos.

O webhook calcula uma chave idempotente por evento/assinatura/pedido e hash do corpo. O banco armazena somente os identificadores operacionais e os estados verificados; nao armazena o JSON bruto, CPF, email, endereco ou dados de cartao enviados no webhook.

## Configuracao externa

As credenciais devem existir somente em `/etc/vivaion-conecta-product-hml.env`, root-only:

- `APPMAX_SANDBOX_CLIENT_ID`
- `APPMAX_SANDBOX_CLIENT_SECRET`
- `APPMAX_SANDBOX_SITE_ID`
- `APPMAX_SANDBOX_APP_ID`

A URL de validação da instalação Appmax é `https://conecta-hml.vivaion.com.br/api/v1/integrations/appmax/validate`. A Appmax envia o `app_id` numérico no health check; o Conecta valida esse identificador, gera e persiste um UUID v4 novo e devolve o mesmo `external_id` no corpo. O checkout usa o último valor persistido. O identificador não deve ser copiado de testes sintéticos da ferramenta de validação; a instalação aprovada via `/app/client/generate` é que vincula o valor ao merchant.

As credenciais usadas por `/v1/*` precisam ser as credenciais **do merchant/loja** geradas ao instalar o app, não apenas o par de credenciais de desenvolvedor do aplicativo. As credenciais do app autorizam o fluxo de instalação; as do merchant autorizam clientes, pedidos, pagamentos e assinaturas. Para concluir checkout tokenizado, também é necessário registrar o UUID do app, o `site_id`, o App Numerical ID e completar a instalação sandbox para produzir o `external_id`.

A aplicação precisa de escopos de leitura de assinaturas e pedidos para validar callbacks. A fila transacional de pausa/retomada está implementada na migration `0021_subscription_ops`. O timer executa a cada minuto, mas `CONECTA_APPMAX_BENEFIT_SYNC_ENABLED` permanece desativado por padrão. Antes de habilitá-lo, configure escopos sandbox de escrita e homologue pausa, extensão de data, retomada, retries e estados ambíguos.

## Checkout e ligacao comercial

O checkout sandbox usa a tabela `commercial_checkout_attempts` para associar conta, profissional, politica comercial, pedido Appmax e assinatura. A chave idempotente e unica por conta; a criacao do pedido tambem serializa tentativas por conta. O checkout recebe o IP pelo callback `onIp` do Appmax JS. O numero do cartao e o CVV ficam no browser e a API Conecta recebe somente o token da Appmax. O CPF e validado contra o fingerprint HMAC ja associado a conta; o numero em claro so e enviado no pedido ao provedor e nao e persistido no Conecta.

A tela `/conta/assinar` fica fechada ate a configuracao sandbox completa. O pagamento so cria assinatura e entitlement depois que a API Appmax confirma pedido `aprovado` ou `integrado` e valor total igual ao da politica vigente. `autorizado` fica sem acesso e pode ser consultado sem reenviar cobranca. Estados ambíguos viram `review`; a aplicacao falha fechada e nao libera acesso automaticamente.

## Estado e limites atuais

O painel de cobranca agora pagina assinaturas, pagamentos e eventos Appmax pendentes (50 por pagina, limite 100 na API), com totais independentes. A conciliacao manual de evento exige MFA recente no BFF e grava ator, decisao e justificativa na auditoria.

O webhook de assinatura valida callbacks pela API Appmax e atualiza o ledger de pagamentos/entitlements quando a assinatura ja esta ligada a conta. Cada pedido de cobranca bem-sucedida registra o intervalo do ciclo coberto; falhas de cobranca tambem entram no ledger com o valor esperado pela politica, explicitamente distinto de um valor pago. Registros anteriores à migration 0028 podem nao ter intervalo de ciclo. Eventos de pedido (`order_refund`, `order_partial_refund`, chargebacks, `order_paid` e `order_approved`) tambem sao autenticados e verificados pelo estado atual do pedido na API antes de entrarem na fila de conciliacao do Dashboard. Essa fila nao altera acesso sozinha: a resolucao comercial exige permissao com MFA recente, motivo de auditoria, pedido confirmado, ledger correspondente e vinculo com a assinatura. Estornos integrais e parciais e contestacoes so alteram pagamento/entitlement quando os valores e estados conferem; eventos de pedidos nao vinculados permanecem pendentes. Os snapshots dos ciclos de cobrança e as tentativas falhas agora ficam registrados no ledger. A homologação ponta a ponta Appmax continua pendente. A fila de pausa/retomada durante isenções tem tentativas limitadas, estados de revisão e proteção contra retomada de pausas manuais; a chamada externa permanece desligada até credenciais/escopos sandbox e homologação operacional.

A tela administrativa `Credenciais presentes` informa somente que as quatro variaveis do webhook existem; nao prova escopos, instalacao Appmax, produto, `external_id` do sandbox ou evento real validado. Para tokenizacao, tambem e obrigatorio `APPMAX_SANDBOX_EXTERNAL_ID`. O fluxo nao pode ser testado ponta a ponta ate que as credenciais e o identificador dedicados da sandbox estejam configurados e uma homologacao Appmax seja executada.
