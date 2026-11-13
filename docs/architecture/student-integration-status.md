# Estado da integração Student ↔ Conecta

## Limite entre sistemas

A plataforma Vivaion Student continua sendo autoridade para identidade, consentimento e produtos comprados. Ela deve enviar projeções mínimas por HTTPS; Conecta mantém suas contas, aprovação profissional, benefícios comerciais, selo de vínculo e busca. Conecta não consulta diretamente o unyomdb.

## O que existe no código

- Na árvore de integração Student (/home/ubuntu/unyom-conecta-integration-20261111), o opt-in e a revogação gravam uma projeção e outbox no banco Student na mesma transação. Um worker desativado por padrão assina os eventos HMAC e envia e-mail verificado apenas no opt-in. Esse código está em alterações locais ainda não publicadas.
- O contrato local inclui opt-in, revogação, concessão/revogação de produto e conclusão acadêmica. O worker continua desativado por padrão; os eventos financeiros ainda exigem reconciliação real com estados de cobrança e reembolso antes de habilitação.
- No worktree isolado do Conecta, a API verifica assinatura e replay, mantém identidade pareada sem cruzar contas por e-mail e cria um token de uso único para definir senha.
- Benefícios configuráveis de produto: pós-graduação 12 meses, formação 6 meses, curso livre 3 meses e demais naturezas 3 meses por padrão. Concessões usam `access_released_at`; `benefit_fraction` suporta ajuste proporcional quando a fonte envia fração validada. O cálculo usa meses de calendário e recompõe a vigência pelas concessões ativas.
- O Student registra conclusão acadêmica canônica por matrícula. A alteração local em `academic-completion-service` acrescenta à mesma transação um evento mínimo `student.conecta.course_completed` na outbox apenas para contas com opt-in. O evento leva categoria, referência opaca e datas, sem CPF, nome ou título. O Conecta persiste essa conclusão como um selo distinto do simples acesso ao produto.
- A decisão humana de habilitação profissional é separada da situação comercial e ambas são necessárias para publicar.

## Estado operacional conferido em 12/11/2026

- O banco dedicado vivaion_conecta_hml existe no cluster PostgreSQL e recebeu migrations 0001–0003. A migration 0004 está aplicada em HML; backup root-only anterior à alteração foi gerado em `/var/backups/vivaion-conecta/hml-pre-0004-20261113.dump`. A role de runtime não consegue conectar no unyomdb; a consulta de saúde do unyomdb foi preservada.
- O demo continua ativo em conecta-hml.vivaion.com.br, com modo demo e 40 perfis sintéticos. A nova API SvelteKit não foi conectada ao serviço ou ao proxy e não existe domínio de produção instalado.
- SMTP dedicado e antivírus estão configurados em HML; uploads limpos só saem da quarentena após verificação bem-sucedida. Produção continua sem alterações.
- A release HML `8bbfacc` expõe produtos liberados e conclusões acadêmicas em listas separadas dentro do rascunho profissional. Os eventos de origem Student permanecem em worktree local; nenhum worker de produção foi alterado.

## Próximas etapas e critérios para ativação

1. HML: migration 0004 e releases imutáveis aplicadas; a API trata assinatura em `payment_pending` com janela de 60 dias e só libera busca/publicação dentro da janela. Release atual `a12efb9`; health 200, rota protegida 401 sem sessão e frontend/VirtualHost 200 localmente.
2. Configurar `CONECTA_LAUNCH_EFFECTIVE_AT` somente após Vivaion aprovar a data oficial. Sem esse valor, o Student mantém o backfill pendente.
3. Completar reconciliação de reembolso parcial, estorno total, chargeback, reativação e alteração de nível; não há fração automática confiável para reembolso parcial até reconciliar montantes cumulativos da Eduzz.
4. Construir um ambiente Student HML isolado e validar opt-in, revogação, conclusão acadêmica, backfill, retries, colisões de identidade, upload, revisão, expiração e isolamento; só então habilitar o worker nesse ambiente.
5. Implementar cobrança, avisos 30/7/1 dias, recuperação de conta e administração do Conecta no dashboard, em código isolado e com autorização por recurso. A regra de 60 dias já é aplicada na elegibilidade quando o gateway marcar uma assinatura como `payment_pending`.
6. Antes de produção: concluir catálogo regulatório, política de privacidade/retensão, revisão jurídica, backup/restauração, monitoramento e piloto controlado.

A integração Student deve permanecer desativada em produção até o ambiente Student HML e o receptor HML, banco isolado, HTTPS, segredo, e-mail dedicado e reconciliação financeira estarem instalados e validados em conjunto.
