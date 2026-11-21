# Saldo de mensalidade paga durante gratuidade Student — implementação local e gate Appmax

**Revisão:** 20/11/2026. **Fonte de verdade desta etapa:** somente código e banco sintéticos no workspace `chat-conecta-hml-0df1072`. Não houve HML, produção, pagamento nem consulta de credenciais reais.

## Semântica confirmada versus semântica não confirmada

Fontes oficiais consultadas em 20/11/2026:

- https://docs.appmax.com.br/api-reference/subscriptions/pausar-assinatura — `PATCH /v1/subscriptions/{id}/pause` aceita **opcionalmente** `paused_until` e `reason`, retorna estado `PAUSED`.
- https://docs.appmax.com.br/api-reference/subscriptions/reativar-assinatura — `PATCH /v1/subscriptions/{id}/activate` muda a assinatura para `ACTIVE` e retoma recorrência.
- https://docs.appmax.com.br/guides/webhooks — cobrança de assinatura é identificada por `event` + `subscription_id` + `order_id`; a ordem de callbacks não é garantida. **A Appmax não envia assinatura HMAC em cabeçalhos de webhook**. Verificar evento pela API autenticada do merchant e não confiar no payload do callback.
- https://docs.appmax.com.br/api-reference/subscriptions/alterar-dia-cobranca — mudar dia fixo muda ciclos futuros. **Não representa compensação de um saldo parcial pago** sem contrato explícito.

**Não confirmado:** reembolso automático de dias pagos ao pausar, próxima data/horário exatos de cobrança quando a recorrência é reativada, conversão de `paused_until` em cobrança, fuso de timestamps sem offset e tolerância a pausa/remissão idempotente. O Conecta não pode supor nenhum desses efeitos. A flag que libera reativação após saldo preservado vem **desligada por padrão**.

## Política de proteção implementada

Uma compra Vivaion cria uma isenção de mensalidade conforme a regra da natureza. Uma assinatura já paga tem outro direito: os segundos de serviço confirmados e **ainda não utilizados** no momento em que a pausa da assinatura é **verificada**. O histórico pago original não é reescrito.

1. Antes de pedir pausa ao provedor, o worker compara o ciclo atual da assinatura com **um único pedido `paid`** do mesmo provedor e do mesmo valor/política, inclusive os dois timestamps de início e fim. Se há período pago futuro sem essa prova, o comando vai a **`review`** sem chamar a Appmax.
2. A pausa é requisitada sem `paused_until` automático, porque o comportamento de auto-retomada ainda não está homologado. A resposta deve confirmar `paused`. Se o provedor já aparece pausado, mas o Conecta não consegue comprovar a origem da pausa, a operação vai a **`review`**, sem repetir PATCH ou assumir uma pausa manual como sua.
3. **Somente depois da resposta verificada**, cria-se um snapshot único por `payment_id`, com período original, momento de congelamento, segundos originais, segundos restantes e início da liberação. A tabela `paid_cycle_credits` contém o estado atual da proteção; `paid_cycle_credit_events` contém as transições append-only, com trigger PostgreSQL que recusa `UPDATE/DELETE`.
4. Durante a isenção Student, o tempo pago fica congelado; prorrogação da isenção desloca sua liberação sem conceder novamente dias já usados.
5. Quando a isenção termina/é encurtada, o saldo começa a ser consumido na mesma data. O direito local de publicação utiliza a janela do saldo preservado, sem inventar uma nova data de pagamento no ledger original.
6. Se uma nova isenção começa enquanto o crédito é consumido, apenas o saldo **não consumido** é congelado novamente. Não se cria um segundo snapshot do mesmo pedido.
7. Estorno parcial reduz o teto de segundos proporcionalmente ao valor líquido, compensando primeiro o tempo efetivamente consumido. Estorno integral/chargeback não concede novo tempo e gera uma transição auditável. O tempo já utilizado não vira dívida retroativa.
8. Quando não resta tempo protegido, a retomada automática de uma assinatura com crédito anterior só pode ser enfileirada **se** `CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED=true` tiver sido aprovada após prova em sandbox. A flag geral `CONECTA_APPMAX_BENEFIT_SYNC_ENABLED` é um gate **separado**.
9. Cobrança ou retomada inesperada enquanto existe gratuidade ou tempo pago protegido fica em `received` para conciliação. **Não** renova período, não reativa a assinatura local e não altera o benefício. Se a reconsulta autenticada confirmar retomada remota, o Conecta registra o estado externo e enfileira uma nova pausa quando há proteção e ownership local, sujeita à flag geral. Isso **não impede** financeiramente uma cobrança já realizada remotamente; a conciliação deverá verificar providência operacional, inclusive eventual estorno.
10. A interface da conta mostra dias locais preservados, estado e limite de proteção — **não** anuncia que a Appmax já reagendou o débito.

### Exemplo sintético (não é pagamento real)

- Pagamento de R$ 9,90: período conhecido de 10/11/2026 às 12h UTC até 10/12/2026 às 12h UTC.
- Gratuidade Student começa em 20/11/2026 às 12h UTC. A Appmax confirma pausa. Restam 20 dias pagos, registrados em um único snapshot.
- A gratuidade termina em 20/12/2026 às 12h UTC. Os 20 dias pagos passam a ser utilizados até 09/01/2027 às 12h UTC, sem iniciar outra cobrança para produzir esse acesso local.
- Se o benefício se estender até 18/02/2027 **antes** do consumo, o início do crédito se desloca, mas seus 20 dias não aumentam.
- Se o benefício for revogado antes de 20/12, o crédito começa após a revogação. Nova compra durante o consumo congela somente o tempo restante.

A reativação da **cobrança remota** depois desse período depende do gate separado; até lá, uma operação de revisão é a ação correta.

## Contratos técnicos

- Migração incremental: `alembic/versions/0033_paid_cycle_credit.py`, dependente de `0032`. Não se alterou o conteúdo de nenhuma migração antiga nesta etapa.
- Modelos: `PaidCycleCredit`, `PaidCycleCreditEvent` em `app/db/models.py`.
- Regras: `app/services/paid_balance.py`, integradas a `app/services/subscription_sync.py` e `tools/process_subscription_sync.py`.
- Receptor: `app/product_app.py` não concede acesso a cobrança inesperada durante saldo protegido e não inventa período futuro no checkout.
- Conta: `GET /api/v1/account/overview` inclui `paid_balance` apenas do titular, sem ID do gateway ou CPF.
- Administração assinada: `GET /api/v1/admin/subscriptions` inclui `paid_balance.items`, `credit_event_total` e `provider_release_homologated`. `GET /api/v1/admin/subscriptions/paid-balance/events` pagina transições auditáveis com escopo `conecta:subscriptions:read`; a interface institucional depende de `CONTRATO_DASHBOARD_CONECTA.md`.
- Testes: `tests/test_paid_balance_ledger.py`, `tests/test_appmax_webhook_regressions.py`, `tests/test_subscription_worker_regressions.py`.

**Invariantes:** o ID do pedido pago permanece único; `paid_at` e `period_starts_at`/`period_ends_at` originais não são reescritos pela isenção; a soma dos segundos usados e disponíveis nunca excede os segundos autorizados após ajuste; o ledger só aumenta por uma nova cobrança legítima com pedido distinto; o evento capturado não é sobrescrito; não há concessão financeira por uma mera reentrega de webhook.

**Limitações intencionais:** não há reconstrução retroativa automática de saldos de assinaturas já pausadas antes da migração. Não há inferência de ciclo para evento sem data e fuso verificáveis. Não há autorização para uma assinatura pausada manualmente ser retomada pelo worker. O checksum/assinatura do webhook Student é próprio do Student; o webhook da Appmax não possui HMAC nativo e deve ser reconsultado em API autenticada.

## Gates finais de sandbox, sob esteira autorizada

1. Configurar apenas credenciais e escopos da sandbox, jamais credenciais reais nesta documentação. Aplicar a migração no ambiente apropriado **somente após backup e ensaio de compatibilidade**.
2. Consultar pedido, ciclo, zona horária e assinatura pelo provedor e comparar com o ledger Conecta antes da pausa. Não aceitar preço divergente ou ciclo sem offset sem reconciliação.
3. Pausar e verificar a resposta, o status persistido e a ausência de cobrança no provedor durante gratuidade e saldo pago. Confirmar com Appmax o comportamento quando se omite `paused_until`.
4. Testar resposta perdida: simular `PATCH` recebido pelo provedor com timeout local; comprovar que o worker não repete cegamente a mutação e encaminha à revisão. Definir procedimento de reconciliação de `paused_from`, pedido e proprietário da pausa.
5. Simular extensão, encurtamento, estorno parcial/integral, chargeback e segunda gratuidade. Conferir que cada pedido contribui uma vez e que não há dívida retroativa.
6. Obter confirmação documentada e evidência com pedido sintético do instante da próxima cobrança **após `activate`**, e de como o saldo do período original é protegido. Se a reativação cobrar imediatamente, implementar previamente solução suportada (por exemplo, agendamento confirmado ou conciliação com crédito/estorno autorizada) em vez de ativar automaticamente.
7. Somente após o aceite assinado habilitar `CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED=true` e, separadamente, `CONECTA_APPMAX_BENEFIT_SYNC_ENABLED=true` em ambiente autorizado. Observar filas e divergências, com plano de desligamento imediato dessas flags.
8. Verificar com o Dashboard institucional que estados `review`, `received` e snapshots são visíveis somente com autorização e MFA correspondente. Nenhuma decisão financeira pode ser inferida de `checkout_configured=true`.

## Rollback e auditoria

O downgrade de `0033` é permitido apenas **com tabelas vazias**. Com qualquer snapshot, recusa operação para evitar apagar tempo pago e sua auditoria. Em HML com dados, prefira reverter só o código se for compatível, mantendo as tabelas e desativando os workers. Em migrações anteriores, um `downgrade base` pode remover outros ledgers; nunca executar em base real sem cópia verificada e plano de recuperação.

O único Postgres envolvido no ensaio é o cluster efêmero do container, com socket em `/tmp/conecta-pg-socket`. A verificação de dados, migracão e rollback fica registrada no relatório final desta etapa, sem qualquer publicação em HML/produção.

## Adendo da revisão local — múltiplos créditos, concorrência e pendências de aceite (20/11/2026)

A versão anterior calculava individualmente cada `release_at + remaining_seconds` e escolhia a maior data. Com dois pedidos válidos de 20 e 30 dias preservados, liberados após uma gratuidade de 30 dias, esse cálculo acabava em 60 dias após a captura, em vez de 80. **Defeito reproduzido antes da correção.**

### Regra implementada e comprovada apenas em ambiente sintético

1. **Não sobrepor direitos de pagamentos distintos.** As fontes pagas têm `source_period_starts_at` e `source_period_ends_at`. Para a mesma assinatura, períodos originais de dois pedidos que se sobrepõem indicam possível duplicidade de cobrança/ajuste. O Conecta não soma nem apaga esses pagamentos: exige revisão financeira explícita (`paid_credit_sources_require_review`) e não executa nova mutação remota por esse motivo.
2. **Créditos de origem legítima e não sobreposta são consumidos em série**: ordenar por início/fim do ciclo original, captura e ID; programar o próximo saldo após o consumo do anterior. Exemplo puramente sintético: 30 dias gratuitos + 20 dias do primeiro pagamento + 30 dias do segundo = 80 dias desde o início. A ordem usa o período de origem verificável, nunca preferência de exibição ou tempo de chegada do webhook.
3. Extensões de gratuidade empurram os saldos que ainda não começaram; revogações antecipadas liberam o primeiro saldo e mantêm a fila FIFO. Ao conceder gratuidade enquanto parte do segundo saldo já foi utilizada, preservam-se apenas os segundos restantes. Estorno parcial/integral afeta apenas o pedido correspondente; não pode reduzir dias verificados de outro pagamento independente.
4. **Não corrigir retroativamente períodos de consumo já sobrepostos.** Se há janelas locais sobrepostas que já começaram a ser usadas, a contabilidade é ambígua: colocar em revisão financeira, documentar evidências e reconciliar manualmente. Não inventar preferência ou debitar retroativamente do usuário.
5. A função de reconciliação segura bloqueia a assinatura antes de ler/modificar créditos; os snapshots são únicos por pagamento, com índice exclusivo. A fila registra apenas uma operação de revisão estável por assinatura quando há anomalia de fontes. Se a falha for encontrada num webhook, o evento verificado fica `received` para conciliação, sem renovar período ou mudar acesso. O ledger append-only registra antes/depois de movimentos reais.
6. **A garantia de não cobrança Appmax continua pendente de sandbox oficial.** A automação de retomada após saldo preservado permanece desativada por padrão; nem o cálculo FIFO nem um teste PostgreSQL demonstram o comportamento comercial remoto.

### Evidências técnicas (testes locais sintéticos)

- `tests/test_paid_balance_ledger.py`: primeiro e segundo pagamentos, FIFO 20+30, idempotência, consumo de parte do segundo, nova gratuidade, estornos parciais e integrais, períodos originais sobrepostos, recusa e quarentena sem reverter o evento Student.
- `tests/test_paid_balance_postgres_concurrency.py`: PostgreSQL 16.15 local, duas transações simultâneas não criam snapshots duplicados para o mesmo pagamento, nem repetem lançamentos de reagendamento serial. O teste exige `CONECTA_TEST_LOCAL_PG_URL`, nome de banco sintético `conecta_workspace_...` e o socket privado `/tmp/conecta-pg-socket`; sem essas condições, fica `skipped`.
- `tests/test_appmax_webhook_regressions.py`: evento financeiro de origem ambígua persiste para revisão, sem mudar acesso; testes existentes de replay e estorno permanecem.
- `tests/test_subscription_worker_regressions.py`: resultado remoto de ativação já ativa/ambígua não implica repetição de PATCH nem controle automático sobre recorrência.

Uma falha de conciliador local, interrupção de processo ou duas instâncias não dá direito a alterar cobrança remota sem prova. O processo de reconciliação e aceitação do operador precisa distinguir crédito já consumido, crédito remanescente e pedido suspeito. Se múltiplos pagamentos originais comprovadamente pertencem ao mesmo ciclo, a resolução do provedor — estorno/crédito/ajuste — deve ser registrada fora de inferência automática do Conecta.

### Limite do caminho de origem para segundo pagamento

O reconciliador local está preparado para **vários créditos válidos e independentes já registrados**, porém a captura automática de um novo crédito continua exigindo status ativo e um ciclo único confirmado pela Appmax na pausa. Um segundo pagamento recebido enquanto a assinatura está pausada **não deve** ser tratado automaticamente como uma extensão legítima: pode ser cobrança indevida do gateway. Ele deve ser conciliado por operador com a evidência da API autenticada e a política do provedor. Os testes de múltiplos créditos injetam pedidos **sintéticos** para validar a aritmética e o bloqueio, não um segundo débito real. A criação segura de créditos múltiplos a partir de reconciliação externa continua bloqueada por aceite financeiro.
