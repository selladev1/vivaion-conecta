# Estado da integração Student ↔ Conecta

## Limite entre sistemas

A plataforma Vivaion Student continua sendo autoridade para identidade, consentimento e produtos comprados. Ela deve enviar projeções mínimas por HTTPS; Conecta mantém suas contas, aprovação profissional, benefícios comerciais, selo de vínculo e busca. Conecta não consulta diretamente o unyomdb.

## O que existe no código

- Na árvore de integração Student (/home/ubuntu/unyom-conecta-integration-20261111), o opt-in e a revogação gravam uma projeção e outbox no banco Student na mesma transação. Um worker desativado por padrão assina os eventos HMAC e envia e-mail verificado apenas no opt-in. Esse código está em alterações locais ainda não publicadas.
- O contrato e o worker Student cobrem hoje student.conecta.opted_in e student.conecta.revoked. Eventos de compra, estorno, cancelamento e alteração de nível de produto ainda não são produzidos.
- No worktree isolado do Conecta, a API verifica assinatura e replay, mantém identidade pareada sem cruzar contas por e-mail e cria um token de uso único para definir senha.
- Benefícios configuráveis de produto estão no Conecta: pós-graduação 12 meses, formação 6 meses e curso livre 3 meses. Os prazos sucessivos são somados. Sem emissor de produto no Student, essas regras ainda não recebem compras reais.
- A decisão humana de habilitação profissional é separada da situação comercial e ambas são necessárias para publicar.

## Estado operacional conferido em 12/11/2026

- O banco dedicado vivaion_conecta_hml existe no cluster PostgreSQL e recebeu migrations 0001–0003. Ele está vazio, exceto esquema/regras. A role de runtime não consegue conectar no unyomdb; a consulta de saúde do unyomdb foi preservada.
- O demo continua ativo em conecta-hml.vivaion.com.br, com modo demo e 40 perfis sintéticos. A nova API SvelteKit não foi conectada ao serviço ou ao proxy e não existe domínio de produção instalado.
- O adaptador SMTP dedicado existe no código, porém a conta/domínio e as credenciais ainda não foram provisionados.
- clamdscan não está instalado. Uploads permanecem em quarentena até a infraestrutura de antivírus ser configurada.
- Nenhum evento de Student foi habilitado nem enviado para a API nova.

## Próximas etapas e critérios para ativação

1. Provisionar remetente transacional dedicado ao Conecta; validar SPF, DKIM, DMARC e entrega sem reutilizar as credenciais SMTP da Vivaion.
2. Escolher e instalar/configurar antivírus em armazenamento privado com recursos compatíveis com a VPS. Testar conteúdo limpo, infectado, erro e timeout; manter quarentena no fail-closed.
3. Emitir eventos de concessão/revogação de produtos na mesma transação que altera a fonte acadêmica autoritativa. Primeiro mapear os produtos e estados reais; não inferir nível por texto ou integração de compra sem validação.
4. Definir estornos, cancelamentos, upgrades, compras simultâneas e idempotência; os períodos elegíveis somam conforme a regra aprovada.
5. Instalar API e frontend em serviço/subdomínio HML independentes, com banco, diretório privado, segredo HMAC e SMTP próprios. Manter o demo e os vhosts acadêmicos intactos.
6. Validar opt-in, revogação, colisões de e-mail, retries, benefícios, upload, revisão, expiração e isolamento. Só então liberar o worker no ambiente HML.
7. Antes de produção: restaurar backup de ensaio, revisar privacidade/retensão, validar monitoramento, segurança e operação e conduzir piloto controlado.

A integração Student deve permanecer desativada até o receptor, banco isolado, HTTPS, segredo, e-mail dedicado e eventos de produto estarem instalados e validados em conjunto.
