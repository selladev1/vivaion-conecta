# Estado da integração Student ↔ Conecta

## Separação de responsabilidades

Student permanece autoridade para conta acadêmica, consentimento e produtos. Conecta tem banco próprio, perfis, documentos, aprovação, pagamentos, benefícios, selos, pontos, avaliações e busca. Conecta não consulta diretamente o `unyomdb`.

## Conecta HML — 15/11/2026

- Produto HML ativo na release `f3b6dbc`, banco `vivaion_conecta_hml`, migration `0019_checkout_attempts`; API e frontend em serviços isolados.
- Área administrativa integrada ao vhost HML sob `/admin-dashboard/`, release `d3f7853`, usando autenticação HML da plataforma e BFF isolado.
- SMTP dedicado e timers de outbox/avisos estão configurados. ClamAV e `clamdscan` estão ativos para a quarentena de documentos.
- Checkout Appmax está implementado em sandbox, porém sem os cinco segredos/identificadores de sandbox necessários e sem homologação ponta a ponta.
- O processo `plataformaVivaion` estava online com zero reinícios; produção da plataforma e do Dashboard não foi alterada.

## Código de integração Student

Existe código isolado para opt-in/revogação, eventos de produto e conclusão acadêmica via outbox transacional e assinatura HMAC. O worker segue desativado; o código local não significa integração operacional homologada. O lançamento deve usar data efetiva aprovada, exigir pagamento integral confirmado e evitar associação automática por e-mail/CPF.

A sincronização continua bloqueada até ambiente Student HML, receptor, segredo separado, retries/deduplicação, reconciliação de pagamentos/estornos e homologação independente. Não habilitar worker nem flags de produção antes desse gate.

## Benefícios e cobranças

Regras de duração existentes: pós-graduação 12 meses, formação 6 meses, curso livre 3 meses e demais naturezas 3 meses. A origem do benefício e a fração validada determinam recomposição proporcional em cancelamentos/estornos; selos de acesso e conclusão acadêmica permanecem distintos. O livro de pontos e versões de gamificação são imutáveis para eventos já lançados.

A política prevê mensalidade pausada durante benefício Student e carência de 60 dias. O controle no Conecta está preparado, mas a pausa/retomada automática no gateway ainda precisa ser implementada e homologada. O checkout Appmax também aguarda credenciais sandbox e conciliação ponta a ponta.

## Próximos gates

1. Configurar credenciais e `external_id` de Appmax sandbox no arquivo root-only do HML e concluir homologação com transação sintética.
2. Concluir revisão operacional independente e executar Student HML de opt-in, revogação, produto, estorno, conclusão, retries, deduplicação e colisões de identidade.
3. Implementar e homologar pausa/retomada de assinatura no gateway e avisos de vencimento.
4. Completar dados de conselho/categoria documental por profissão e aprovar política jurídica, privacidade, retenção, backup/restauração e suporte.
5. Somente depois preparar piloto e release de produção com rollback e monitoramento.
