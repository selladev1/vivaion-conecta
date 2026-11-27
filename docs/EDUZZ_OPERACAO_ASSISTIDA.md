# Eduzz: operação assistida de suspensão — decisão de lançamento

**Atualizado em:** 27/11/2026  
**Fonte:** informação recebida do suporte técnico Eduzz; ainda não homologada em sandbox.

O suporte informou que suspender uma assinatura preserva o intervalo restante até o vencimento. A suspensão em si é manual no MyEduzz; confirmação de estado e reativação podem ser consultadas/solicitadas pela API. Esse comportamento ajuda a desenhar o saldo pago, mas não prova que os campos retornados correspondem exatamente ao crédito que o Conecta deve preservar.

## Fluxo operacional da primeira versão

1. Antes do benefício começar ou da próxima renovação — o que ocorrer primeiro — o Conecta cria uma pendência no Dashboard. A fila mostra a conta, assinatura mascarada, produto Conecta 3161694, próxima cobrança consultada, fim estimado do benefício e estado da assinatura. Ordenar pela próxima cobrança mais próxima e sinalizar vencimentos urgentes.
2. Um funcionário autorizado abre o MyEduzz e suspende a assinatura correta. O Dashboard registra operador e horário; não pede credenciais Eduzz nem automatiza a interface.
3. O Conecta consulta a API e aguarda o estado suspenso, o horário da suspensão e a próxima data de vencimento. Até confirmação, a pendência permanece urgente e o saldo pago não é considerado congelado.
4. Só após confirmação, o ledger registra um crédito separado com o intervalo restante demonstrado pela Eduzz e a evidência da consulta. Preservar pagamento, vencimento original e eventos. Divergências vão para revisão financeira.
5. Enquanto benefício ou crédito estiver vigente, nenhuma cobrança ou reativação é iniciada. Quando ambos terminarem, criar pendência de reativação. A reativação API só poderá ser ativada após homologar contrato, idempotência, autorização do titular, efeito sobre a próxima cobrança e recuperação após timeout. Uma resposta “solicitação aceita” não conclui a operação: consultar novamente e aguardar estado confirmado.
6. Não reativar automaticamente se houver cancelamento voluntário, chargeback/reembolso pendente, identidade de assinatura incerta ou dados divergentes.

## Confirmações ainda necessárias à Eduzz

- A suspensão interrompe faturas já emitidas e ainda não vencidas ou apenas preserva o período restante?
- Existe duração máxima para uma assinatura suspensa?
- Em sandbox, os campos de período e próxima cobrança após suspender representam exatamente o saldo pago a preservar?
- Em sandbox, como a reativação altera a próxima cobrança? Como evitar duplicidade após timeout?
- Há autorização escrita para eventual automação via navegador? O lançamento inicial não depende de RPA.

## Estado técnico preparado

No workspace isolado, `_queue_eduzz_manual_operations` em `app/services/subscription_sync.py` cria operação Eduzz em estado `review`; não chama a Eduzz e não a entrega ao worker Appmax. A integração ainda não associa o checkout 3161694 a uma conta Conecta nem reconcilia eventos em assinatura e pagamento. A fila do Dashboard precisa exibir urgência baseada na próxima cobrança e permitir registrar a ação manual com auditoria. Até a associação e a reconciliação serem validadas em HML, não habilitar cobrança, concessão de acesso nem reativação automática.

## Ajuste de segurança no código isolado — 27/11/2026

Na revisão da implementação foi identificado e removido um comportamento incorreto: a criação da pendência de pausa não deve conciliar nem deslocar créditos pagos enquanto a assinatura Eduzz ainda aparece ativa. O ledger só é recalculado quando a assinatura já consta pausada e marcada como pausa de benefício. Essa conciliação roda em savepoint; uma fonte ambígua não pode deixar alterações parciais confirmadas. A fila continua em revisão e não chama o gateway.

Foram acrescentados testes para impedir a conciliação antes da confirmação e para garantir rollback de alterações parciais. Os testes do receptor assinado cobrem filtragem exclusiva do produto 3161694, idempotência e minimização de dados. A suíte completa do candidato passou em 27/11/2026: 262 aprovados, 2 ignorados; `compileall` e `git diff --check` também passaram. Isso valida o código isolado, mas não substitui homologação com a API Eduzz real.


## 3. Confirmação adicional do técnico Eduzz — recebida em 27/11/2026

O titular confirmou que conversou com um técnico da Eduzz. Segundo essa confirmação:

- suspender preserva o intervalo restante do contrato até o vencimento;
- a suspensão do contrato continua sendo feita manualmente no MyEduzz;
- o Conecta pode identificar a necessidade e gerar uma tarefa para a equipe;
- o estado da suspensão pode ser confirmado pela API;
- a reativação pela API é possível, mas precisa ser homologada para a oferta e as regras do Conecta;
- alterar vencimento continua sendo uma operação manual.

Essa informação reduz a incerteza sobre o fluxo disponível, mas não substitui a homologação técnica do contrato real. Em especial, “preservar o intervalo” só pode virar crédito local quando a assinatura e o ciclo pago correspondente estiverem identificados e a consulta mostrar as datas esperadas.

## Decisão operacional para o lançamento

1. **Detecção e fila automáticas:** quando o benefício for concedido, o Conecta verifica a assinatura associada e abre uma pendência de suspensão com prazo ordenado pela próxima cobrança. O painel deve deixar claro que a tarefa ainda depende da equipe.
2. **Suspensão manual:** uma pessoa autorizada suspende o contrato correto no MyEduzz e registra a ação auditada no Dashboard. Não guardar senha da Eduzz e não automatizar o navegador nesta fase.
3. **Confirmação automática:** o backend consulta a assinatura pela API e só conclui a pendência quando o ID consultado, produto 3161694 e estado suspenso coincidirem. Até lá, não marca a assinatura pausada e não congela saldo pago.
4. **Saldo protegido:** após confirmação, conciliar o período restante com pagamentos e ciclos comprovados. Inconsistência de valor, datas, estorno ou identidade envia o caso para revisão financeira.
5. **Reativação:** ao terminar o benefício e o saldo protegido, o sistema pode preparar a operação pela API, mas ela permanece desabilitada até homologarmos autorização do titular, idempotência após timeout, estado de cancelamento/estorno e data da próxima cobrança. Uma resposta de aceite não equivale à confirmação final.
6. **Alteração de vencimento:** continua fora da automação. Se a API devolver datas inesperadas, abrir pendência manual; não alterar a data local para mascarar a divergência.
7. **RPA:** não entra no caminho de lançamento. Só avaliar se a Eduzz autorizar expressamente por escrito e se houver uma justificativa operacional depois da primeira fase.

## Critérios mínimos para liberar cada etapa

- **Fila manual de suspensão:** contrato vinculado sem ambiguidade, prazo de cobrança visível, ator e horário auditados, aviso de pendência ainda não executada.
- **Confirmação automática:** credencial exclusiva Conecta com escopo mínimo de leitura, consulta real em sandbox/HML, estados e datas documentados, tratamento de indisponibilidade e divergência.
- **Crédito de saldo:** prova do pagamento e do ciclo original, resultado de suspensão confirmado, regra de proporcionalidade de estorno coberta por testes e ledger sem mutação parcial.
- **Reativação via API:** autorização contratual confirmada, homologação em sandbox, proteção contra dupla chamada, verificação posterior do contrato e prova da próxima data/cobrança.
- **Produção:** CI verde, migração revisada e ensaiada, segredo próprio instalado fora do repositório, alertas operacionais e rollback documentado.

A confirmação do técnico altera o plano ao permitir projetar a API para confirmar suspensão e, depois da homologação, reativar. Ela **não** autoriza executar pausa ou reativação automaticamente agora e **não** elimina a etapa manual de suspensão.
