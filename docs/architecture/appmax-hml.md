# Appmax HML e verificacao de cobrancas

## Provedor

A Appmax foi selecionada para o fluxo recorrente do Conecta porque documenta pausa temporaria com data final e retomada de assinatura. Isso e necessario para congelar a mensalidade enquanto um beneficio Vivaion estiver vigente.

O HML usa exclusivamente `https://auth.sandboxappmax.com.br` e `https://api.sandboxappmax.com.br`. Nenhum caminho do HML pode alternar para os hosts de producao por variavel de ambiente.

## Webhook e confianca

URL registrada no app de homologacao:

`https://conecta-hml.vivaion.com.br/api/v1/integrations/appmax/webhook`

A Appmax nao assina os webhooks com HMAC nem envia token de autenticacao. Portanto, o Conecta nao confia no corpo recebido: valida `site_id` e `app_id` contra a configuracao HML, autentica na API Appmax Sandbox, consulta a assinatura e, em cobranca aprovada, consulta tambem o pedido e confirma o pedido como `aprovado` ou `integrado`.

O webhook calcula uma chave idempotente por evento/assinatura/pedido e hash do corpo. O banco armazena somente os identificadores operacionais e os estados verificados; nao armazena o JSON bruto, CPF, email, endereco ou dados de cartao enviados no webhook.

## Configuracao externa

As credenciais devem existir somente em `/etc/vivaion-conecta-product-hml.env`, root-only:

- `APPMAX_SANDBOX_CLIENT_ID`
- `APPMAX_SANDBOX_CLIENT_SECRET`
- `APPMAX_SANDBOX_SITE_ID`
- `APPMAX_SANDBOX_APP_ID`

A aplicacao precisa de escopos de leitura de assinaturas e pedidos para validar callbacks. Pausa/retomada automatica exigira os escopos de escrita correspondentes, adicionados apenas quando a rotina de cobranca for validada.

## Estado atual

O endpoint apenas recebe e registra eventos confirmados pela API; nao cria/pausa/retoma assinatura e nao altera beneficios nem publicacao. Ainda faltam produto e checkout sandbox, ledger de ciclos e pagamentos, conciliacao de estornos/chargebacks, associacao segura do contrato a uma conta Conecta e execucao idempotente de pausa/retomada pelo periodo de isencao. Ativar a automacao antes de concluir esses itens pode cobrar durante uma isencao ou conceder acesso indevido.

No painel, `Credenciais presentes` informa somente que as quatro variaveis existem; nao prova que o token tenha os escopos necessarios nem que haja um produto ou evento real de sandbox validado.
