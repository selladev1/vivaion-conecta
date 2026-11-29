# Relay Eduzz exclusivo do Conecta em produção

Estado: código testado; deploy de infraestrutura em andamento. Esta rota é nova e não substitui nem altera os destinos Eduzz atuais.

## Fluxo

`Eduzz → https://webhook.vivaion.com.br/eduzz/conecta-production → relay dedicado em 127.0.0.1:8095 → API Conecta produção em 127.0.0.1:8090`.

O relay valida HMAC SHA-256 do corpo original pelo cabeçalho `X-Signature`, filtra o produto `3161694` e os eventos permitidos, remove comprador, CPF, telefone, endereço, preço e payload bruto, assina o envelope mínimo com uma chave interna separada e o envia somente à API de produção. Produto diferente ou evento não suportado é descartado com HTTP 204. Falha de entrega para evento Conecta válido retorna 503 para permitir retry da Eduzz. A API só concilia os eventos com checkout/conta conhecidos; receber webhook não concede assinatura nem acesso.

## Eventos aceitos

- `myeduzz.invoice_paid`
- `myeduzz.invoice_refunded`
- `myeduzz.invoice_waiting_refund`
- `myeduzz.invoice_chargeback`
- `myeduzz.contract_created`
- `myeduzz.contract_updated`

## Configuração externa ainda necessária

Criar na Eduzz um destino adicional HTTPS para o produto Conecta usando a URL acima e a chave de assinatura guardada no arquivo root-only `/etc/vivaion-conecta-eduzz-prod-relay.env`. Selecionar os seis eventos. Não remover nem editar os destinos `webhook.vivaion.com.br/eduzz/invoices` e `/eduzz/contracts`. A chave pode ser lida no terminal da VPS pelo operador e colada diretamente na tela da Eduzz; não a envie pelo chat.

Antes de abrir checkout, fornecer a credencial OAuth Eduzz de leitura de uma aplicação separada de produção, instalar seus valores em arquivo root-only e validar produto/oferta/assinatura por leitura. O app HML não é reutilizado: seu contrato limita o token ativo por aplicativo.

O checkout de produção permanece bloqueado até completar a configuração externa e aprovar o BFF administrativo de produção.
