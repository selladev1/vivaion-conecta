# Conclusões acadêmicas anteriores ao Conecta

> Registro de uma etapa anterior. As referências a releases, contadores e HML abaixo não foram revalidadas em 20/11/2026. Para continuar, use [o roteiro atual](../HOMOLOGACAO_E_MIGRACAO_CONECTA.md) e o relatório do workspace.

## Regra de negócio

Conclusões válidas no Student continuam contando mesmo quando ocorreram antes da criação da conta Conecta ou antes da existência do Conecta. A conclusão acadêmica é independente da data do vínculo com o Conecta.

Conclusão não comprova acesso ou pagamento ativo. Benefícios de mensalidade gratuita e selos de acesso dependem dos eventos de produto liberado e revogado; certificados e conclusão acadêmica alimentam os critérios de conclusão, pontos e selos acadêmicos.

## Fontes aceitas

A reconciliação Student coleta, por ordem de confiança:

1. Certificados com código de validação e hash presentes.
2. Registros acadêmicos imutáveis de conclusão associados à matrícula/oferta.
3. Matrículas legadas marcadas como concluídas e com data de conclusão.

O progresso de aulas, isoladamente, não é promovido a conclusão. Correspondência de CPF só é usada quando o identificador está validado e único; grafos de identidade ambíguos são ignorados para revisão segura.

## Fluxo

1. A pessoa autoriza o vínculo Student–Conecta.
2. O Student relaciona a conta atual com identidades históricas autorizadas.
3. Um backfill versionado consulta as fontes acima em lotes pequenos e grava um evento idempotente por curso no outbox do Student.
4. O evento envia ao Conecta somente o identificador pseudônimo, referência estável do curso, natureza, data original de conclusão e tópicos públicos filtrados. CPF e e-mail não seguem no evento.
5. O Conecta grava uma conclusão por referência de origem, mantém a data original de conclusão e pode reprocessar a entrega sem duplicar a conclusão.
6. Pontos e selos usam as regras publicadas na primeira concessão. O livro é append-only, grava a versão/regra aplicada e não recalcula concessões existentes ao alterar regras.
7. Uma regra de pontos por conclusão publicada reconcilia o histórico já importado. O comando administrativo também executa a reconciliação de pontos e de selos de conclusão.

## Operação administrativa

No Dashboard Vivaion Conecta:

- Mapeie cada curso Student para sua natureza e tópicos de busca, evitando incluir dados pessoais nos tópicos.
- Configure e publique as regras de pontos e os selos desejados.
- Ao publicar uma regra de pontos por conclusão, confira o número de lançamentos históricos retornado.
- Use Reconciliar histórico Student para repetir o processamento. A operação é idempotente e informa quantos pontos e selos novos foram concedidos.
- Consulte o livro de gamificação e a auditoria para confirmar a versão da regra e o resultado.

Não se deve inventar nomes ou quantidades padrão de pontos: esses valores permanecem configuráveis pela equipe.

## Homologação observada

A conta sintética Student usada na HML possui quatro cursos anteriores à criação da conta Conecta. O Student marcou o backfill como concluído; os quatro eventos foram aceitos e processados no banco isolado do Conecta HML. No momento da auditoria, não havia regra publicada de pontos por conclusão nem selo de conclusão na HML, portanto os cursos estavam preservados como histórico, mas ainda não tinham recebido pontuação ou selo. A publicação da regra configurada pela equipe fará a reconciliação dos pontos sem alterar os valores anteriormente concedidos.

## Adendo de segurança — retirada do consentimento (20/11/2026, testes locais)

Foi corrigido um problema do receptor: antes, o vínculo era marcado `revoked` e só depois a rotina de benefícios tentava revogar produtos, mas essa rotina recusava executar porque o vínculo já estava inativo. Com isso, linhas de produtos podiam continuar marcadas `active` e serem consideradas por um opt-in posterior. **Esse comportamento foi reproduzido em teste antes da correção.**

Agora a retirada de consentimento assinada e não obsoleta registra uma revogação auditável de cada produto ainda ativo **antes** de inativar a afiliação. Uma conclusão histórica continua preservada como registro acadêmico, mas não dá direito comercial. Um novo consentimento legítimo não reativa automaticamente acessos antigos; precisa de novos eventos oficiais de aquisição/regularização do Student conforme sua política. Quando um vínculo já revogado possui produtos ativos por efeito da versão anterior, o novo opt-in faz a reconciliação segura das linhas legadas antes de reativar o vínculo. Não reescrever a referência do curso, CPF ou data original de conclusão.

Os testes locais cobrem revogação após um grant, grant com `source_changed_at` posterior ao instante de revogação, novo opt-in e repetição de evento, inclusive o reparo legado. **Não valida a autorização real v4 nem o backfill v7 no emissor institucional**; esses itens continuam dependentes de consentimento do titular e da esteira Student apropriada.
