# Operação do produto Conecta

## Ambientes e dados

A produção da plataforma e o HML Conecta são separados. O produto HML está na release `f3b6dbc`, usa o PostgreSQL `vivaion_conecta_hml` e está na migration `0019_checkout_attempts`. A conta de runtime só deve acessar o banco Conecta HML; não conceder acesso ao `unyomdb`, privilégios de criação ou administração do cluster. Migrações rodam por usuário separado da aplicação.

A área administrativa Vivaion Conecta usa um BFF separado e está montada como `/admin-dashboard/` no vhost HML. Release atual `d3f7853`. O Dashboard de produção não foi alterado.

## E-mail e documentos

O remetente SMTP dedicado está configurado em arquivo protegido fora do Git. O outbox durável é processado por timer systemd. O timer diário de avisos de vencimento está habilitado. Segredos, tokens e dados pessoais não devem aparecer em logs.

Documentos têm limite de 8 MB, ficam privados e passam por quarentena. `clamdscan` e ClamAV estão ativos em HML; somente arquivos com verificação limpa podem avançar para avaliação humana. A avaliação humana continua obrigatória para publicação profissional.

## Cobrança

O checkout mensal de R$ 9,90 está implementado para Appmax sandbox, com tokenização no navegador, registro mínimo no banco e reconciliação fail-closed. Credenciais `APPMAX_SANDBOX_*` ainda faltam no HML; não considerar o checkout homologado e não ativar cobrança real até concluir o fluxo de ponta a ponta.

A janela de atraso comercial definida é de 60 dias. Ainda falta automatizar pausa e retomada no gateway durante os períodos gratuitos Student. Eventos ambíguos, chargeback e estados sem vínculo não podem conceder acesso automaticamente.

## Student e benefícios

Conecta não consulta o banco Student. A origem deve enviar eventos assinados, deduplicáveis e com identificadores pareados e dados mínimos. A integração Student permanece desativada até instalar/validar ambiente HML próprio e concluir o gate operacional independente; não ativar flags em produção.

Os timers HML de outbox e avisos estão habilitados. O worker de benefícios deve ser monitorado e homologado com contas sintéticas antes de depender dele em operação real.

## Verificações e limites

Na conferência de 15/11/2026, API/web do produto e BFF administrativo estavam ativos, rotas locais HTTPS HML retornavam 200, health do BFF retornava `ok`, e `plataformaVivaion` estava online com zero reinícios. A rota protegida da API administrativa responde 401 sem sessão, como esperado.

Antes de produção: concluir Appmax sandbox, integração Student HML, pausa/retomada de assinatura, catálogo regulatório e campos de conselho, revisão de privacidade e retenção, backups/restauração, monitoramento e piloto controlado. HML deve continuar com `noindex`.
