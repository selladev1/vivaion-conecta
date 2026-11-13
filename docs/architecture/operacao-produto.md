# Operação do produto Conecta

## Separação de bancos

O produto usa PostgreSQL dedicado por aplicação: banco vivaion_conecta_hml, sem leitura direta do unyomdb. A conta Unix/PostgreSQL vivaion_conecta_hml_app usa autenticação local por peer; regras do cluster permitem a essa conta conectar apenas no banco Conecta HML. Migrações rodam separadas da conta de runtime. Não conceder CREATEDB, CREATEROLE, SUPERUSER nem privilégios em outros bancos.

O banco HML recebeu as migrations 0001–0003 e contém apenas esquema e regras comerciais; não há contas ou perfis. As regras versionadas são: pós-graduação 12 meses, formação 6 meses e curso livre 3 meses. A role de runtime foi verificada sem acesso ao unyomdb.

## E-mail transacional

O Conecta precisa de uma conta SMTP própria, com credencial guardada em arquivo de ambiente protegido fora do Git. Não reutilizar o arquivo .env do Dashboard e não usar credenciais SMTP compartilhadas da plataforma. Configure apenas SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, MAIL_FROM, APP_PUBLIC_URL e SMTP_USE_SSL.

Antes de habilitar cadastros reais, validar SPF, DKIM e alinhamento DMARC do remetente dedicado; testar entrega em uma caixa controlada; definir limites e alertas do provedor. A aplicação não envia teste automático nem registra tokens em logs. O adaptador está implementado, mas o remetente e as credenciais dedicadas ainda não existem na VPS.

## Integração Student

A API Conecta aceita eventos assinados para adesão/revogação e concessões de produto. O Student hoje só emite eventos de adesão/revogação; compras e mudanças de produtos ainda não são emitidas. A origem deve enviar somente um identificador pareado e dados mínimos de produto. Nunca incluir CPF, e-mail, nome, valor pago ou título da fatura no evento de benefício.

O emissor e o worker Student permanecem desativados. A adesão/revogação e o outbox estão em alterações não publicadas; antes de habilitar será necessário instalar o receptor e emitir também eventos de produto. O teste do receptor usa uma chave efêmera em memória. Primeiro validar os eventos em uma integração isolada; somente depois ativar os flags de sincronização e entrega.

## Publicação

A API de produto e as telas de upload/revisão existem no worktree, mas não estão instaladas nem conectadas ao vhost HML. O antivírus está ausente, então os arquivos ficam em quarentena. Não mudar o proxy nem remover o demo até que serviço isolado, remetente dedicado, scanner, eventos reais de produto, regras comerciais, integração de cobrança quando definida e rollback estejam instalados e verificados em HML.

Produção requer domínio/vhost próprio, DNS/TLS, política de privacidade e retenção revisadas, contas de equipe autorizadas, backups e restauração ensaiados, monitoramento, limites de tráfego e um piloto controlado. HML continua sem indexação.
