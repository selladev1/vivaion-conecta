# Vivaion Conecta

Aplicacao web para descoberta de profissionais, cadastro privado, verificacao documental e publicacao apos aprovacao humana e elegibilidade comercial. O Conecta usa banco PostgreSQL proprio; dados de alunos chegam por eventos minimizados e assinados do Vivaion Student.

## Arquitetura

- Frontend SvelteKit + TypeScript (`web/`), servido separadamente da API.
- API Python/FastAPI e SQLAlchemy (`app/`).
- PostgreSQL isolado, migrações Alembic (`alembic/`).
- Arquivos profissionais em armazenamento privado, com verificacao antimalware antes da revisao.
- Login e sessoes proprios do Conecta. A plataforma Student nao recebe senha do Conecta nem acesso ao banco do Conecta.
- Com `VIVAION_OIDC_ENABLED=1`, novos cadastros passam obrigatoriamente pelo provedor canônico Vivaion; o Conecta cria apenas uma conta básica e vazia após consentimento. A criação local por e-mail/senha é recusada nesse modo, enquanto contas existentes podem entrar com suas credenciais e vincular explicitamente a identidade Vivaion.
- O endpoint servidor-servidor `POST /api/v1/auth/backchannel-logout` valida Logout Tokens OIDC RS256 pelo JWKS do issuer, audience do client Conecta, janela temporal, evento e `jti`; registra o identificador deduplicado e revoga as sessões locais do subject mapeado. Reentrega válida recebe 204 sem revogar sessões criadas depois do primeiro evento. A migration `0043_vivaion_backchannel_logout` precisa ser aplicada antes de habilitar o endpoint; registrar o callback no Identity Provider e validar a configuração isolada antes de ativar. Tokens e claims não são registrados em log.
- A integracao Student usa identificador CPF protegido por HMAC e eventos idempotentes; documentos e dados de perfil nao sao sincronizados.

## Regras de produto implementadas

- Perfis permanecem privados ate aprovacao humana e regularidade comercial.
- Status profissional e status comercial sao controles separados.
- Beneficios Student usam regras versionadas por natureza de produto; compras sao somadas pela data de liberacao. Estornos/cancelamentos revogam o beneficio da compra correspondente e o periodo agregado e recalculado.
- Selos de acesso a produto e de conclusao/certificacao sao apresentados separadamente.
- Regras de gamificacao, selos e pontos sao administraveis; o ledger de pontos e append-only e ajustes sao feitos por lancamentos compensatorios.
- Indicacoes dependem de nova conta verificada.
- Revisoes de perfil mantem versoes e auditoria.

## Desenvolvimento local

Requer Python 3.12+ e Node.js compativel com `web/package.json`. Configure um PostgreSQL de desenvolvimento sem dados de producao, instale `requirements.lock` e as dependencias de `web/`, e configure `CONECTA_DATABASE_URL`.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.lock
cd web && npm ci && npm run check && npm run build
```

O processo de publicacao em HML usa `ops/deploy-product-hml.sh`, aceita apenas worktree isolada e aplica migracoes somente ao banco `vivaion_conecta_hml`. Nao execute contra o banco do Dashboard/Student. Antes de qualquer build, staging ou migracao, o publisher exige que o vhost local `conecta-hml.vivaion.com.br` tenha TLS valido e responda HTTP 200 sem redirect; tambem recusa timers/servicos HML de efeitos externos ativos. Antes da primeira migracao, cria e verifica um dump completo do banco HML em `/srv/vivaion-conecta/product-hml/rollback/<commit>`. Em falha, `ops/rollback-product-hml.sh <commit>` restaura o banco e release anterior, com healthcheck. Depois da ativacao, o comando manual e `sudo /srv/vivaion-conecta/product-hml/current/ops/rollback-product-hml.sh <commit-completo>`. A ativacao HML nao liga jobs de e-mail, benefícios, sincronizacao ou egress externo; esses jobs requerem sink/configuracao isolada e ativacao operacional separada.

## Operacao HML

- Dominio: `https://conecta-hml.vivaion.com.br/`
- API e frontend usam servicos e portas isolados; a aplicacao antiga de demonstracao permanece separada.
- Segredos sao fornecidos por `/etc/vivaion-conecta-product-hml.env`, inacessivel ao usuario web.
- `conecta-product-hml-email-outbox.timer` processa convites e notificacoes por email.
- `conecta-product-hml-benefit-reminders.timer` agenda avisos de vencimento nos dias 30, 7 e 1, no fuso de Sao Paulo, dentro da conta e no email.
- A area administrativa do Conecta e uma aba dentro do Dashboard Vivaion; os servicos administrativos continuam isolados e autenticados.

## Limites atuais

A HML permite validar interface e integracao sem modificar o banco ou o processo PM2 da plataforma. O emissor de eventos do Student ainda requer liberacao propria pela esteira oficial da plataforma; o receptor HML foi validado isoladamente e nao cria vinculos sem uma afiliacao Student ativa. A HML nao deve ser tratada como lancamento publico.

## Continuidade e verificação local — 20/11/2026

A etapa no workspace `chat-conecta-hml-0df1072` acrescenta regressões de identidade,
eventos fora de ordem, revisão, documentos, benefícios, notificações e cobrança,
além de verificação de tipos/build e smoke de navegador com integrações simuladas.

- [Relatório de continuidade para o Codex](docs/RELATORIO_CONTINUIDADE_CODEX.md).
- [Homologação integrada, bloqueios e futura migração de domínio](docs/HOMOLOGACAO_E_MIGRACAO_CONECTA.md).
- [Contrato do Dashboard e fronteira de autenticação/MFA](docs/CONTRATO_DASHBOARD_CONECTA.md).
- [Saldo já pago e gates de liberação Appmax](docs/SALDO_PAGO_APPMAX.md).

`GET /api/v1/readyz` verifica a revisão Alembic esperada da release, sem aplicar
migrações. `GET /api/v1/healthz` continua verificando conectividade do banco.
Nenhum deles certifica integrações externas. A liberação de produção continua
bloqueada no código; esta etapa não fez publicação em HML ou produção.

Os registros antigos de operação em `docs/architecture/` descrevem observações
anteriores. Seus commits, contadores e estados não foram revalidados no ambiente
nesta etapa e não devem substituir as verificações da esteira oficial.
