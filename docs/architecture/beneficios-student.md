# Benefícios de produtos Vivaion para o Conecta

## Regra comercial aprovada

Cada produto elegível concede meses corridos de isenção:

| product_type | Meses |
| --- | ---: |
| pos_graduacao | 12 |
| formacao | 6 |
| curso_livre | 3 |

Os prazos somam quando uma pessoa possui produtos diferentes. O sistema soma concessões por curso/produto, não por repetição do mesmo evento de sincronização. A chave opaca da origem é única, então a repetição de uma compra não acrescenta meses duas vezes.

## Cálculo de vigência

As compras são ordenadas por data de aquisição; aquisições com a mesma data usam o prazo maior primeiro para manter o resultado determinístico. Cada período começa na aquisição se ainda não houver prazo corrente; do contrário começa no maior entre a aquisição e o vencimento atual. O cálculo usa meses de calendário e limita dias inexistentes ao último dia do mês de destino.

Uma revogação ou estorno marca a concessão daquela origem como revogada e recalcula o vencimento com as demais compras ativas. Reenvios são idempotentes. Eventos atrasados não substituem um estado mais recente.

## Dados trocados

O Student envia ao Conecta somente:

- emissor e identificador pareado do aluno após adesão explícita;
- tipo do produto;
- data de aquisição e data da última mudança;
- referência opaca de 64 caracteres para deduplicação e estorno.

CPF, e-mail, nome, título do curso, valor pago e identificador da fatura não integram o evento de benefício. A assinatura HMAC e a janela de timestamp continuam obrigatórias. O Conecta não consulta o banco Vivaion.

## Persistência no Conecta

student_product_benefits mantém o histórico de concessões por conta. A isenção agregada fica em commercial_entitlements quando a conta já tem perfil profissional. Se o perfil ainda não existe, as concessões ficam registradas e são agregadas quando a pessoa inicia o cadastro.

As regras de 12, 6 e 3 meses são linhas versionadas e configuráveis em benefit_rules. Cada concessão guarda a versão da regra usada para preservar o período concedido quando parâmetros futuros forem alterados.

## Estado da integração

A API Conecta valida e processa os novos eventos. A migração 0003_student_product_benefits e as regras estão instaladas apenas no banco vazio vivaion_conecta_hml. A emissão dos eventos no Student continua pendente e desativada; não foi feita gravação na plataforma Vivaion nem no unyomdb.
