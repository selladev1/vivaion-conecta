# Política de provedor único: Eduzz

A Eduzz é o único provedor para novos checkouts, pagamentos e conciliação de novos eventos do Vivaion Conecta. O seletor legado `CONECTA_SUBSCRIPTION_PROVIDER` não habilita Appmax; novos checkouts são direcionados exclusivamente ao fluxo Eduzz.

## Comportamento do candidato

- A tela de assinatura oferece somente checkout Eduzz, por redirecionamento para a URL HTTPS validada de `chk.eduzz.com`. Não coleta CPF nem dados do cartão.
- A API de configuração informa `provider=eduzz`; os endpoints legados de início e pagamento Appmax retornam HTTP 410.
- A tentativa Eduzz é idempotente e não concede acesso quando criada. O webhook requer assinatura HMAC; a concessão continua condicionada à conciliação autenticada.
- Credenciais OAuth, URL da oferta, segredo HMAC e prova de homologação Eduzz são requisitos separados. Sem todos os gates válidos, o checkout permanece desabilitado. Reativação e cancelamento pela API permanecem desligados até homologação específica.

## Registros legados

As migrations e os modelos continuam aceitando `appmax` para preservar assinaturas, pagamentos e eventos existentes. Não reescrever o campo `provider` de registros antigos nem remover suas tabelas. O webhook e as rotas administrativas antigas são mantidos somente para histórico/reconciliação enquanto dados legados puderem existir; eles não devem ser usados para iniciar novos pedidos ou cobranças.

Antes de remover esse suporte histórico, verificar contagens agregadas e fechar reconciliação sem expor e-mails, CPFs ou payloads.
