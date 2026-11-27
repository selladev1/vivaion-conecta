# Adaptador de leitura da API Eduzz

Atualizado em 27/11/2026. Preparação isolada; sem credencial e sem consultas reais nesta etapa.

## Implementação no workspace

- Novo módulo: `app/services/eduzz_api.py`.
- Variável esperada: `CONECTA_EDUZZ_ACCESS_TOKEN`, emitida para a aplicação OAuth própria do Conecta. Não reutilizar o token do processo `webhookEduzz` nem o token pessoal de testes; a documentação Eduzz reserva o token pessoal para teste e recomenda OAuth para produção.
- Escopo requerido: `myeduzz_subscriptions_read`; o adaptador não oferece operação de escrita.
- O módulo só consome um bearer token já emitido: não implementa o fluxo OAuth `client_credentials`, armazenamento/rotação do token nem renovação. Esses itens precisam ser concluídos antes de operação contínua; a presença de variável não comprova que o token esteja válido ou possua o escopo correto.
- Usa HTTPS, não segue redirecionamentos, desativa proxies herdados do ambiente, limita o tempo da requisição e não inclui resposta bruta ou token em erros.
- Consulta detalhes de assinatura, próxima data de vencimento, interrupção, cobranças e frequência; confirma igualdade exata do produto 3161694 e permite conferir se a oferta é mensal.
- Consulta lista de faturas de uma assinatura, confere que a fatura pertence à assinatura e confirma o produto. Retorna somente estado, datas, moeda e valor; descarta dados do cliente.
- Não cancela, pausa, reativa, cobra, cria produto ou altera checkout.
- A migration `0037_eduzz_checkout_provider` e o modelo aceitam provider Eduzz em tentativas de checkout, mantendo intactas as tentativas Appmax. O fluxo HTTP de checkout ainda não foi criado.
- Testes isolados estão em `tests/test_eduzz_api.py` e `tests/test_db_schema.py`; ainda precisam ser executados.

## Ligação ainda necessária

O receptor webhook existente persiste eventos em `ProviderEvent` com estado `received`, mas ainda não há worker que use esse adaptador para reconciliar eventos com `CommercialSubscription` e `CommercialPayment`. O adaptador também ainda não está ligado à fila do Dashboard. Não tratar o evento recebido como pagamento confirmado até consultar a API e validar fatura, assinatura e produto.

Antes de produzir qualquer efeito no ledger ou no acesso, também é necessário provar o fluxo de correspondência entre checkout 6W4GK7Z30Z, uma tentativa Conecta autenticada, assinatura Eduzz e conta do profissional. O preço R$ 9,90 e a recorrência mensal ainda precisam ser conferidos na oferta efetiva.

A configuração HML observada em 27/11/2026 não contém uma variável de token de leitura Eduzz. Nenhuma credencial foi copiada ou adicionada.

## Contratos oficiais considerados

- A autenticação oficial de aplicação usa OAuth 2.0 `client_credentials` com `client_id` e `client_secret`; token pessoal é apenas atalho de teste e não deve ser usado em produção. O token deve carregar os escopos aprovados.
- Detalhes de assinatura exigem `myeduzz_subscriptions_read` e retornam status, interrupção, recorrência, próxima data, produtos e dados do cliente. O adaptador mantém fora do retorno os dados do cliente.
- Lista de faturas também exige `myeduzz_subscriptions_read` e informa status, vencimento, valor e produtos da fatura.

Fontes: [Autenticação de usuário Eduzz](https://developers.eduzz.com/docs/api/user-token), [detalhes da assinatura](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions-id), [faturas da assinatura](https://developers.eduzz.com/reference/api/get-myeduzz-v1-subscriptions-id-invoices).


## Esquema de checkout preparado

A migração `0037_eduzz_checkout_provider` e o modelo agora aceitam `eduzz` em tentativas de checkout, além de Appmax. A migration mantém tentativas atuais intactas e o downgrade recusa apagar registros Eduzz. Isso remove uma incompatibilidade do schema; não implementa a criação do checkout nem associa pagamento à conta. A API existente continua sem fluxo Eduzz de checkout até a integração e os testes serem concluídos.
