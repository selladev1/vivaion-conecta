# Pausa de mensalidade durante benefício Vivaion Student

## Estado instalado

Release do produto HML `fa6cbbb` e migration `0021_subscription_ops`. O Dashboard HML `37af418` apresenta estados, tentativas e códigos de revisão. O timer do worker está instalado a cada minuto.

A fila é gravada junto com a atualização de benefícios. Cada solicitação fica vinculada à assinatura, ação e validade desejada; operações substituídas são preservadas para auditoria. A API só sincroniza assinaturas Appmax no host sandbox. O worker consulta primeiro o estado remoto, confirma a identidade e o status retornado, aplica tentativas com espera progressiva e encaminha conflitos para revisão. Ele só retoma uma assinatura que o próprio Conecta marcou como pausa por benefício; pausas manuais não recebem retomada automática.

## Bloqueio operacional atual

`CONECTA_APPMAX_BENEFIT_SYNC_ENABLED` está desativado no ambiente HML, e as cinco variáveis de configuração de checkout Appmax sandbox não estão configuradas. O timer pode executar sem executar chamadas externas. Não habilitar automaticamente: primeiro provisionar as credenciais/escopos de sandbox e provar cada transição com uma assinatura de teste.

## Homologação necessária

1. Configurar credenciais sandbox e escopos mínimos de leitura e pausa/retomada em `/etc/vivaion-conecta-product-hml.env`, sem compartilhar segredos em chat.
2. Criar uma assinatura sandbox ligada a uma conta de teste e conceder benefício Student ativo.
3. Confirmar pausa no provedor e no ledger Conecta, com data final alinhada ao vencimento do benefício.
4. Acrescentar nova compra durante pausa e confirmar extensão do período sem cobrança intermediária.
5. Revogar produto por estorno e confirmar recálculo proporcional e retomada somente se não restar benefício vigente.
6. Confirmar expiração natural, retentativas, falha transitória e estado de revisão para conflito de identidade/status.
7. Confirmar no Dashboard HML que os estados aparecem e que nenhuma credencial ou dado de cartão é exibido.
8. Manter integração e worker de produção desligados até aprovação separada e plano de monitoramento/rollback.
