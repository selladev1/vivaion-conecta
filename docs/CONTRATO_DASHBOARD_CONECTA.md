# Contrato de integração administrativa do Conecta

Revisado no workspace em 20/11/2026. Este documento descreve o contrato deste código. Não certifica o Dashboard instalado, MFA da plataforma, sessões reais nem publicação em HML.

## Fronteira de autenticação

A área Conecta deve continuar sendo uma aba do Dashboard Vivaion, autenticada pela sessão existente da plataforma. O código do microfrontend React e do BFF do Dashboard não está neste repositório. Este workspace contém o receptor FastAPI e a tela local de revisão profissional; essa tela não substitui a integração institucional.

O BFF deve validar usuário ativo, permissões por ação e MFA recente quando exigido antes de assinar a requisição. O segredo HMAC é exclusivo do servidor e não pode ir ao navegador. A API Conecta valida a declaração assinada; ela não consulta a sessão ou a idade do MFA na plataforma. Essa responsabilidade precisa de teste integrado no repositório do Dashboard.

Cabeçalhos do contrato:
- `X-Conecta-Dashboard-Timestamp`: segundos Unix, tolerância máxima de 60 segundos.
- `X-Conecta-Dashboard-Request-Id`: UUID novo por comando.
- `X-Conecta-Dashboard-Actor`: UUID do operador.
- `X-Conecta-Dashboard-Permission`: escopo exato da operação.
- `X-Conecta-Dashboard-Signature`: HMAC-SHA256 hexadecimal do texto canônico.

Texto canônico: timestamp, request-id, método em maiúsculas, caminho **incluindo query string**, SHA256 dos bytes exatos do corpo, ator e permissão, nessa ordem, separados por uma quebra de linha. GET sem corpo usa SHA256 de bytes vazios. Reordenar parâmetros ou reserializar o JSON depois de assinar invalida a assinatura.

Comandos persistem o request-id para recusar replay. A reanálise de documentos também usa essa proteção. O caminho alternativo de sessão local exige CSRF para mutações; ele não demonstra MFA do Dashboard.

## Operações que o Dashboard deve consumir

Todos os caminhos abaixo começam com `/api/v1/admin`.

| Módulo | Rotas principais | Escopo |
|---|---|---|
| Visão geral | GET `/dashboard` | `conecta:admin:read` |
| Integrações | GET `/events` | `conecta:admin:read` |
| Revisão profissional | GET `/reviews`; POST `/reviews/decision` | `conecta:reviews:read` / `conecta:reviews:write` |
| Documentos privados | GET `/documents/{id}`; POST `/documents/{id}/rescan` | `conecta:reviews:read` / `conecta:reviews:write` |
| Profissionais | GET `/professionals`; POST `/professionals/suspension` | `conecta:reviews:read` / `conecta:professionals:suspend` |
| Avaliações de atendimento | GET `/service-reviews`; POST `/service-reviews/decision` | `conecta:reviews:read` / `conecta:reviews:write` |
| Benefícios | GET `/benefits`; POST `/benefits/rules` | `conecta:benefits:read` / `conecta:benefits:write` |
| Assinaturas | GET `/subscriptions`; POST `/subscriptions/policy`; POST `/subscriptions/appmax-events/resolve`; POST `/subscriptions/appmax-subscription-events/resolve` | `conecta:subscriptions:read` / `conecta:subscriptions:write` |
| Gamificação | GET `/gamification`; POST `/gamification/rules`, `/gamification/badges`, `/gamification/publish`, `/gamification/reconcile`, `/gamification/points/compensate`, `/gamification/ledger/search` | `conecta:gamification:read` em leitura e ledger/search; `conecta:gamification:write` em regras, selos e compensação; `conecta:gamification:publish` em publish/reconcile |
| Requisitos profissionais | GET/POST `/professional-requirements` | `conecta:requirements:read` / `conecta:requirements:write` |
| Conclusões | GET `/course-completions` | `conecta:admin:read` |
| Auditoria | GET `/audit` | `conecta:admin:read` |

O repositório do Dashboard deve importar esses contratos em seu cliente tipado e cobrir 401, 403, 409, 422, 429 e 503. Não deduzir permissão de um botão visível. Evitar reenviar automaticamente decisões com um request-id diferente depois de um timeout: primeiro conferir a auditoria e o resultado persistido.

## Campos de interface essenciais

A revisão humana precisa mostrar todos os campos que serão públicos: nome, título, cidade/UF, descrição, formação, experiência, modalidades, públicos, temas, disponibilidade, WhatsApp e consentimentos de contato/foto. Os documentos continuam privados e só podem ser baixados depois de verificação antivírus e integridade do conteúdo. A escolha de profissão e o pagamento não comprovam habilitação.

A lista de profissionais agora retorna `commercial_eligible` e `publicly_visible`. Um perfil `approved` pode estar fora da busca por situação comercial, suspensão ou conta inativa. O rótulo “Publicado” deve usar `publicly_visible`, nunca apenas `professional_status`.

Os estados de Student são separados:
1. Eventos e conclusões recebidos pelo Conecta: fonte deste banco.
2. Consentimento atual, contas antigas, backfill pendente/concluído e erros do emissor: fonte Student.
3. Configuração do receptor: existência de configuração, sem expor segredos.

O Dashboard precisa mostrar “não consultado/indisponível” quando a fonte Student falha. Um total zero no Conecta não prova que não há cursos antigos nem que existe autorização v4. O link de atualização de autorização é uma ação do titular e deve apontar ao tenant HML correto, obtido da configuração da integração, sem automatizar o aceite.

Os estados Appmax precisam distinguir configuração, evidência de checkout e webhook, pendências de conciliação e sincronização de pausa. Credenciais presentes não comprovam instalação, escopos ou uma cobrança de sandbox.

## Aceite integrado ainda necessário

No repositório oficial do Dashboard, executar com contas sintéticas:
- Operador autorizado com MFA recente realiza decisão e aparece na auditoria.
- Leitor, usuário inativo, escopo incorreto e MFA vencido são recusados.
- Assinatura com caminho/query/corpo alterados é recusada; replay do comando não repete efeitos.
- Documentos em quarentena não são baixados ou aprovados; reanálise registra ator e request-id.
- Aprovação profissional sem acesso comercial aparece como aprovada, mas não publicada.
- Novos campos do perfil aparecem integralmente para o revisor.
- Falha do Student aparece como fonte indisponível; v4/backfill não são inferidos.
- Indicadores de checkout e webhook correspondem a evidências sintéticas reais e não a textos fixos.

Não criar uma autenticação administrativa paralela para contornar essa etapa.

## Conciliação de cobranças recebidas durante pausa ou com ledger divergente

O endpoint de pedidos `/subscriptions/appmax-events/resolve` continua tratando
estorno/contestação e reconhecimento de pedidos. Cobranças de assinatura em
`received` usam o novo endpoint
`/subscriptions/appmax-subscription-events/resolve`, com escopo
`conecta:subscriptions:write`, request-id e motivo mínimo de 12 caracteres.

O corpo contém `event_id`, `decision` e `reason`. As decisões disponíveis são:

- `record_verified_payment_without_access`: reconsulta assinatura/pedido,
  confere vínculo e preço, registra o pagamento confirmado e mantém
  `period_starts_at/period_ends_at` nulos se não houver ciclo comprovado.
  Não altera acesso, estado da assinatura ou pausa.
- `acknowledge_no_financial_change`: reconsulta o pedido e encerra somente
  quando o ledger já corresponde ao fato confirmado. Não apaga estorno.

A resposta explicita `access_changed=false` e
`subscription_state_changed=false`. O horário de confirmação financeira não
é tratado como data acadêmica ou ciclo de cobrança inferido. O Dashboard deve
apresentar essa distinção e continuar mostrando o período não comprovado.

O estado operacional de cobrança em `/events` distingue configuração do
provedor, configuração de checkout, checkout ainda não demonstrado, webhook
ainda não demonstrado, conciliação pendente e evidências de sandbox
registradas. `readiness_scope=configuration_and_database_evidence` explicita
que o endpoint não faz um teste de saúde remoto. `benefit_sync_enabled` mostra
a flag do worker, sem garantir a conclusão da homologação.


## Saldo de tempo pago — extensão do contrato (20/11/2026)

A API de assinaturas (`GET /api/v1/admin/subscriptions`) agora expõe
`paid_balance.provider_release_homologated`, `credit_event_total` e `items`,
com snapshot por pagamento (captura, saldo restante, liberação, status e prazo de
proteção **local**). Não representar esse prazo como `next_charge_at` da Appmax.
O histórico do saldo fica em `paid_cycle_credit_events` e não deve ser apagado.

É obrigatório indicar separadamente `CONECTA_APPMAX_BENEFIT_SYNC_ENABLED` e
`CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED`. Um saldo consumido sem liberação
homologada significa **revisão financeira pendente**, não autorização implícita
para retomar cobrança. Eventos `unexpected_charge_during_protected_balance`
e `unexpected_provider_resume_during_protection` vão à conciliação.

Consulte [`SALDO_PAGO_APPMAX.md`](SALDO_PAGO_APPMAX.md) para estados,
exemplos, limites e homologação obrigatória.


### Consulta auditável do tempo pago

`GET /api/v1/admin/subscriptions/paid-balance/events` requer
`conecta:subscriptions:read`, HMAC válido do Dashboard e permite `page`,
`page_size` (1–100) e `subscription_id` opcional (UUID). A resposta retorna
`total`, `pages`, `items`, com `action`, `reason`, `previous_seconds`,
`remaining_seconds`, `old_release_at`, `new_release_at`, `occurred_at` e IDs
técnicos. Não retorna CPF, e-mail, dados de cartão ou payload bruto do gateway.
A consulta não recalcula nem confirma direitos: serve para auditoria do ledger
append-only. A próxima ação operacional continua condicionada à conciliação.

## Adendo obrigatório: identidade assinada e conflito de interesses

O receptor Conecta passou a exigir uma **declaração de vínculo Conecta do operador institucional** nos comandos:

- `POST /api/v1/admin/reviews/decision` (decisão de perfil profissional);
- `POST /api/v1/admin/service-reviews/decision` (moderação de avaliação de atendimento).

O BFF do Dashboard institucional **deve** consultar sua fonte de identidade autorizada e resolver a conta Conecta correspondente ao operador. Adicione o cabeçalho:

`X-Conecta-Dashboard-Reviewer-Conecta-Account: <UUID da conta Conecta ou unlinked>`

O valor `unlinked` é permitido somente quando o BFF **verificou** que o operador institucional não possui conta Conecta vinculada. O navegador não pode escolher o valor; o BFF não pode aceitar `unlinked` como atalho em caso de falha na consulta de identidade. Em erro/ambiguidade, a decisão deve ser bloqueada para revisão.

Para **essas duas rotas POST apenas**, o texto canônico HMAC já descrito neste documento recebe uma oitava linha exata:

```text
reviewer_conecta_account=<UUID ou unlinked>
```

Sem declaração válida assinada, o Conecta devolve 401/403 e **não realiza a decisão**. Para demais rotas, o texto canônico continua inalterado. Não habilitar esse contrato no Dashboard instalado sem coordenar a versão do BFF: essa mudança é intencionalmente **fail-closed** e gera indisponibilidade de decisões até o BFF ser atualizado.

**Invariantes de autorização:** nenhuma pessoa pode aprovar, reprovar ou pedir mudanças no próprio perfil; a aprovação humana deve ser distinta da pessoa proprietária da conta. Moderador de avaliação não pode ser o avaliado nem o avaliador. A API compara a conta Conecta assinada com `professional_profiles.account_id`, `service_reviews.reviewer_account_id` e o ator HMAC quando aplicável. A assinatura HMAC prova quem assinou o cabeçalho; **a veracidade do mapeamento entre operador do Dashboard e conta Conecta depende da verificação efetiva do BFF** e de MFA recente/role no Dashboard.

Testes negativos locais: `tests/test_professionals_persistence.py`, `tests/test_api_integrity_regressions.py`, `tests/test_student_gamification_regressions.py`. Em homologação institucional verificar autoaprovação com dupla conta, operador sem vínculo, vínculo ambíguo, conta desativada, troca de cabeçalho após assinatura, replay do request-id, MFA vencido, operador com permissão de leitura e mudança de papel entre criação e execução do comando.

### Revisão financeira dos créditos múltiplos

A fila de operações financeiras registra uma única operação `review` com `last_error_code=paid_credit_sources_require_review` quando os ciclos originais de dois pagamentos se sobrepõem. O webhook financeiro ambíguo fica com `processing_status=received` e `normalized_data.reason=paid_credit_sources_require_review`. A interface institucional deve diferenciar **crédito legítimo em série**, **pedido duplicado em conflito** e **cobrança inesperada durante proteção**; não calcular prazo pela maior data individual. Consultar `docs/SALDO_PAGO_APPMAX.md`.

## Filtros de filas administrativas disponíveis nesta versão

Para a revisão profissional, `GET /api/v1/admin/reviews` aceita `page` (1–10000), `page_size` (1–100, padrão 50) e `profession` opcional com código válido do catálogo. A resposta retorna `items`, `total`, `page`, `page_size` e `pages`, calculados **após** a filtragem no banco. Continuam obrigatórios autorização de avaliador e HMAC da consulta exata quando o BFF assina.

`GET /api/v1/admin/professionals` aceita `page`, `page_size`, `profession`, `status` (`approved` ou `suspended`) e `publication` (`visible` ou `hidden`). A filtragem de visibilidade usa os **mesmos gates de publicação** da consulta: conta ativa, perfil aprovado e não suspenso, versão aprovada e direito comercial válido. Não exibir `professional_status=approved` como sinônimo de `publicly_visible=true`. Filtros inválidos geram HTTP 422; consultar sem permissão não deve retornar dados privados. Testes com paginação e filtros permanecem em `tests/test_api_integrity_regressions.py`.
