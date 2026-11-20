# Estado da integração Student ↔ Conecta

> Registro de uma etapa anterior. As referências a releases, contadores e HML abaixo não foram revalidadas em 20/11/2026. Para continuar, use [o roteiro atual](../HOMOLOGACAO_E_MIGRACAO_CONECTA.md) e o relatório do workspace.

## Separação

Student segue autoridade de identidade, consentimento e produtos. Conecta mantém banco próprio, contas, perfis, revisão, documentos, assinatura, benefícios, selos, pontos, avaliações e busca. Conecta não consulta `unyomdb`.

## HML em 15/11/2026

- Stack Student HML isolado está saudável, com `STUDENT_CONECTA_SYNC_ENABLED=1`, endpoint/segredo HML configurados e data efetiva definida.
- API/web Conecta estão na release `fa6cbbb`, banco isolado na migration `0021_subscription_ops`; o Dashboard Conecta HML está na release `37af418`.
- Aggregate real no banco Conecta HML: `student.conecta.opted_in` 1 processado; `product_granted` 2 processados e 1 ignorado; `product_revoked` 2 processados. Sem evento de conclusão observado ainda.
- Dashboard HML informa vínculo, eventos e reconciliação; perfis/dados de profissionais continuam sujeitos a análise humana. Produção Student e Dashboard não foram alterados; worker Student de produção permanece desligado.

## Dados e benefícios

Eventos são HMAC assinados, deduplicáveis e usam identidade pareada. Opt-in pode carregar e-mail verificado necessário à criação da conta; CPF é somente fingerprint. Concessões históricas exigem pagamento integral e data de acesso liberado. Revogação por cancelamento/estorno proporcional recalcula o período; selo de vínculo, selo de acesso e conclusão acadêmica permanecem distintos.

## Gaps operacionais

1. Configurar Appmax sandbox e concluir checkout, pedido, assinatura e webhook em ponta a ponta.
2. Exercitar conclusão acadêmica Student HML e conferir selo distinto do acesso.
3. Homologar pausa/retomada de assinatura durante benefício no Appmax sandbox; fila, auditoria administrativa e timer estão instalados, mas o worker permanece desativado até configuração e validação sandbox. Executar cenários de extensão, estorno, expiração e carência de 60 dias.
4. Completar requisitos regulatórios/documentais por profissão e manter decisão humana.
5. Manter integração Student de produção desligada até aprovação do rollout, monitoramento, reconciliação financeira e plano de rollback.
