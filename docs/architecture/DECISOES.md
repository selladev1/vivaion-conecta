# Arquitetura alvo do Vivaion Conecta

## Decisoes desta etapa

- Manter FastAPI/Python: ja e o backend existente e atende a validacao e a API do produto. A modularizacao deve ocorrer dentro do backend atual, sem reescrita.
- Adotar SvelteKit + TypeScript para os novos fluxos de conta, cadastro e painel. A interface demonstrativa atual permanece disponivel ate a nova interface cobrir os fluxos e passar pela revisao.
- Definir PostgreSQL proprio do Conecta como persistencia de producao. SQLite atual permanece restrito a dados sinteticos de demonstracao; nao usar o banco academico nem o do Dashboard.
- Organizar por dominio: identity, professionals, documents, reviews, profile_versions, subscriptions, benefits, search e admin.
- O agregado em `professionals.py` concentra as regras de estado/publicacao. `app/services/` adiciona persistencia transacional para rascunhos, revisao humana e consulta publica; nao ha endpoint para submeter ou aprovar um perfil.

## Regra de publicacao

Um perfil pode ser publicado somente se houver uma versao aprovada pela equipe, situacao comercial `subscription_active` ou `exemption_active` e nenhuma suspensao. Uma versao submetida aguarda revisao sem substituir a ultima versao aprovada. Rejeitar uma atualizacao preserva o snapshot aprovado anterior. Suspensao interrompe a publicacao imediatamente.

A aprovacao exige ator humano, motivo e instante da decisao. Nenhuma funcao de IA deve poder criar essa decisao.

## Contratos ainda necessarios antes de ligar usuarios reais

- Identificador estavel e fluxo de identidade Student, sem associacao automatica por e-mail/CPF.
- Autenticacao, verificacao de e-mail, recuperacao de conta e papeis administrativos.
- Migracao Alembic e repositorio PostgreSQL com transacoes; a demonstracao SQLite nao e a persistencia de producao.
- Upload privado, varredura de arquivo, retencao e acesso administrativo auditavel.
- Catalogo configuravel de produtos elegiveis e regras de mensalidade/isencao.
- Entrega segura de frontend e backend, rate limits distribuidos, backups e resposta a incidentes.

Nao ativar cadastro real, upload documental, cobranca, SSO ou publicacao de profissionais ate que esses contratos e os controles correspondentes existam.

## Esquema persistente em preparacao

A primeira migracao Alembic cria tabelas para contas, identidades externas pelo par issuer/subject, perfis e versoes, decisoes humanas, documentos em quarentena, direitos comerciais, regras configuraveis, eventos de provedor deduplicados e auditoria. Nenhuma regra de beneficio e ativada ou recebe prazo/preco padrao. A migracao e apenas preparada; nao foi aplicada a nenhum banco.

A camada SQLAlchemy descreve o esquema. `app/services/profile_drafts.py` grava rascunhos; `app/services/professionals.py` implementa envio interno, revisao e leitura publica. A demonstracao continua usando o SQLite existente e contas ficticias. A API de produto aceita um engine PostgreSQL isolado e oferece cadastro/login e leitura/salvamento de rascunho, mas nao ha banco provisionado/migrado, adaptador de e-mail ou integracao de producao nesta branch.


## Frontend

A interface SvelteKit e uma aplicacao separada. Ela cobre busca demonstrativa, cadastro/login e edicao do rascunho, sem replicar autorizacao no navegador. A interface nunca e a fonte dos estados de aprovacao, direito comercial ou acesso a documentos. A nova API ainda nao esta integrada ao proxy/release do HML.

A primeira migracao foi validada em modo SQL offline do Alembic para PostgreSQL; ainda nao foi aplicada a um banco real. O arquivo de configuracao de conexao deve vir exclusivamente de `CONECTA_DATABASE_URL`; o SQLite de demonstracao e rejeitado pelo construtor do banco de produto.

## SvelteKit demo interface

O frontend `web/` usa SvelteKit 3, Svelte 5, TypeScript, Vite 8 e Tailwind 4. A busca usa o catalogo ficticio; as telas `/conta` e `/profissional/rascunho` usam `/api/v1` para autenticar e salvar rascunhos. O proxy Vite e exclusivo ao desenvolvimento local e nao representa a configuracao do reverse proxy do HML.

A versao atual do Node no host atende o requisito minimo (22.17). A auditoria npm registrou quatro alertas de severidade baixa em dependencias de desenvolvimento, originados por `deepmerge` carregado pelo plugin Svelte. Nao foi aplicado `npm audit fix --force`; deve-se revisar quando a cadeia upstream publicar correcao compatível.


## Contas locais de profissionais (primeira base)

A API de produto separada em `app/product_app.py` tem cadastro local com confirmação de e-mail, login por senha Scrypt, sessão opaca armazenada como hash, cookie de sessão HttpOnly, cookie CSRF separado e logout com validação CSRF. Contas Student podem ser pré-criadas com identidade pareada, sem credencial; o aluno define a senha por link de uso único enviado ao e-mail verificado. Respostas de login/cadastro não revelam se um e-mail existe.

A API não inicia em `APP_ENV=production`. Em staging exige origem HTTPS, cookie Secure e adaptador de e-mail. O adaptador existente ainda precisa implementar envio de link para definir senha. O limitador atual é de processo único e serve ao desenvolvimento/HML; antes de escalar workers precisa de limitador compartilhado. A integração ainda não está ativada nem publicada; faltam migrations no banco isolado HML, serviço de produto, proxy e monitoramento operacional.
