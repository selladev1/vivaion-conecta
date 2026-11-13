# Operacao e crescimento

## Contrato do ambiente de homologacao

Configurar pelo operador, fora do Git:

- APP_ENV=staging
- APP_ORIGINS com a origem HTTPS exata do novo subdominio, sem wildcard ou caminho.
- DATABASE_PATH em diretorio proprio e local, nunca no banco da plataforma academica.
- OLLAMA_ENABLED=false inicialmente.

A pagina de demonstracao fica acessivel sem a barreira HTTP Basic. A sessao interna de perfil ficticio continua exigindo a acao de entrar na conta de demonstracao. Todos os perfis permanecem ficticios.
Staging exige origem HTTPS exata e identidade imutavel do release.

O template systemd usa loopback na porta 8088, DynamicUser, um worker, cota inicial de 1 CPU,
MemoryHigh de 192 MiB e limite de 384 MiB. Sao limites PROPOSTOS, nao recursos ja alocados.
Confirmar disponibilidade de porta e compatibilidade do sistema antes de instalar.
O proxy Apache deve ser NOVO e independente. Nao editar os VirtualHosts academicos.

Publicar artefato imutavel, verificar hash/commit e guardar versao anterior para rollback.
Validar a URL real sem barreira HTTP Basic, TLS, cookies Secure, CSRF, ausencia de indexacao, filtros,
entrada nas contas ficticias, edicao e logout antes de informar que o site esta online.

## Privacidade e seguranca

A demo rejeita padroes comuns de documento, telefone e e-mail em consultas; isso nao garante
anonimizacao. O uso de dados reais e proibido, inclusive no texto livre do painel.
Buscas nao sao gravadas no banco, localStorage, URLs ou analytics. Nao registrar corpos de requisicao.
A configuracao de proxy limita logs a rota, metodo, status e tempo; revisar logs globais do host.
Cookies de sessao: HttpOnly, SameSite=Strict, Secure em staging, uma hora de duracao.
Tokens de sessao sao armazenados por hash. Edicoes exigem sessao, origem exata e token CSRF.
Rate limits volateis: 180 chamadas API/minuto/IP, 15 criacoes de sessao/minuto/IP e 6 pedidos IA/minuto/IP.
Esses limites sao por processo; usar somente um worker. NAT compartilhado pode precisar de ajuste.
Nenhuma conta demo e prova de identidade, registro profissional, habilitacao ou vinculo academico.

## Quando ampliar

Medir latencia p50/p95, erros, taxa de bloqueio, CPU, RAM, consultas/minuto e filas.
Nao dimensionar por numero de visitantes isoladamente. Uma meta inicial de busca sem IA
p95 <300 ms na VPS e uma META de aceite, nao resultado ja medido.

Antes de contas reais: PostgreSQL isolado com migracoes e backup/restauracao testados,
autenticacao real (OIDC quando houver contrato de identidade), autorizacao explicita para
vincular conta de aluno, verificacao de e-mail, revisao de credenciais, fluxo de moderacao,
tratamento de exclusao/retencao e revisao juridica/clinica. CPF e documentos exigem desenho
especifico de minimizacao, acesso, criptografia e armazenamento privado; nao usar campos
publicos nem reaproveitar o banco demo para isso.

Quando houver multiplos workers/replicas: estado compartilhado para sessoes, rate limiting,
cache e limitador GLOBAL do Ollama. Adicionar Redis apenas nessa fase ou quando a medicao justificar.
Separar a IA em servico dedicado/GPU se benchmarks reais mostrarem que e necessario.
Nao aumentar paralelismo do Ollama apenas porque existe RAM livre.

## Referencias tecnicas

- https://www.sqlite.org/whentouse.html
- https://www.sqlite.org/wal.html
- https://fastapi.tiangolo.com/deployment/manually/
- https://docs.ollama.com/capabilities/structured-outputs
- https://docs.ollama.com/api/chat
