# Homologação integrada e futura migração de domínio

Data: 20/11/2026. Escopo desta etapa: workspace isolado `chat-conecta-hml-0df1072`. Nenhum comando deste documento foi executado contra HML, produção ou dados reais nesta etapa. Os resultados locais efetivamente executados estão em `RELATORIO_CONTINUIDADE_CODEX.md`.

## 1. Retomar exatamente o código revisado

1. Conferir `workspace_git_status` e ler o relatório. Preservar alterações e o branch existente; não importar novamente uma release da VPS.
2. Conferir `git log -5 --oneline`, `git diff --stat` e `git diff --check`.
3. Reexecutar os gates locais caso o código mude:

```sh
./.wheel-env-check/bin/python -m pytest -q -p no:cacheprovider tests
./.wheel-env-check/bin/python -m compileall -q app tools
bash -n ops/deploy-product-hml.sh
```

No diretório `web/`, usando o Node exigido por `package.json`:

```sh
npm ci
npm run check
npm test
npm run build
npm run test:browser
```

O smoke de navegador usa API e SDK Appmax simulados, bloqueia tráfego fora do loopback e não é prova de integração financeira. O Node instalado nesta etapa fica em `/tmp/conecta-node-runtime/node-v22.23.5-linux-x64/bin`, dentro do container. Se o runtime efêmero não existir na retomada, reinstalar versão compatível a partir da distribuição oficial, verificando checksum.

4. O SHA Git deste workspace não comprova o SHA implantado em HML. Um operador autorizado deve comparar o manifesto da release ativa, o commit do artefato e `alembic current` na esteira oficial. Não inferir equivalência pelo nome do diretório.

## 2. Banco e migrações

Usar somente PostgreSQL efêmero/local para testes de migração. Nesta etapa, o teste foi feito em PostgreSQL 16, cluster dentro do container, socket local em `/tmp/conecta-pg-socket`, porta 55432, bancos sintéticos separados. As URLs e comandos exatos estão no relatório.

A versão esperada é descoberta pelos arquivos Alembic. O endpoint `GET /api/v1/readyz` retorna 200 somente quando o banco anuncia o único head da release; retorna 503 na ausência/divergência. `GET /api/v1/healthz` comprova apenas a resposta do banco. Readiness não valida SMTP, ClamAV, Appmax ou integridade física de todas as tabelas.

Foram corrigidos downgrades e re-upgrades de migrações antigas. O Codex deve revisar os diffs antes de empacotar uma release: modificar o arquivo de uma migração já aplicada não reexecuta seu upgrade nos bancos existentes. É necessário comparar o esquema e fazer ensaio em cópia sintética representativa. Os snapshots de requisitos e decisões não devem ser apagados para forçar rollback.

Não executar `downgrade base` em banco com dados de negócio. Reversões que removem estruturas de ledger são destrutivas e exigem restauração de backup ou plano próprio. Reversão da autenticação Dashboard com decisões existentes deve preservar a auditoria e falhar explicitamente se o esquema anterior não a comporta.

## 3. Student: contrato, autorização e entrega fora de ordem

O receptor aceita somente eventos assinados pelo emissor configurado. O HMAC é calculado sobre `timestamp + "." + corpo JSON original`; a janela é de cinco minutos. Cada `event_id` é UUID único e está vinculado ao hash do payload. Reutilizar o ID para outro corpo deve retornar 409.

Os eventos de conclusão usam `source_reference` estável, natureza, data real de conclusão, data da alteração na origem, curso e tópicos permitidos. Eles não concedem benefício de mensalidade. Datas antigas são válidas; eventos mais antigos que o registro atual não podem conceder novos pontos ou selos a partir de dados ultrapassados.

Requisitos para o emissor oficial:
- Verificar consentimento vigente e autorização específica do histórico antes do backfill.
- Resolver contas Student antigas somente com vínculos confiáveis; CPF válido, único por tenant e sem conflito se utilizado na resolução.
- Não enviar senha, documentos, prontuário, perfil profissional ou CPF em texto.
- Usar uma referência por aquisição/curso, e não uma nova concessão por parcela.
- Preservar a data acadêmica comprovada e diferenciar certificado, conclusão e liberação comercial.
- Entregar opt-in antes dos eventos que dependem do vínculo, com repetição idempotente e observabilidade própria.
- Validar revogação anterior ao vínculo, reentrega, reconciliação e retorno de autorização.

Uma conta Conecta já existente sem fingerprint confirmado não é associada por coincidência de e-mail. O titular deve usar o vínculo autenticado. Se o opt-in anterior ficou `ignored/existing_account_requires_explicit_link`, repetir o mesmo event-id continua sendo duplicata: emitir um novo evento oficial depois da vinculação, com a autorização legítima, ou implementar uma política explícita de reprocessamento restrito e auditado. Não alterar o ID de um evento antigo apenas para contornar a decisão.

Revogações novas preservam sua data de origem no registro mínimo. Uma revogação anterior ao primeiro opt-in impede a criação tardia por aceite mais antigo. Um empate favorece a revogação. Revogações legadas sem data exigem revisão/reemissão oficial; não usar horário de recebimento como data de revogação. Preservar esses registros enquanto forem necessários para impedir reativação indevida.

O receptor não comprova o estado v4/backfill v7 do emissor. O Dashboard deve consultar a fonte Student conforme `CONTRATO_DASHBOARD_CONECTA.md`.

## 4. Appmax: configuração e bloqueio ainda relevante

O código usa somente endpoints sandbox. Não adicionar hosts de produção para fazer esta homologação.

Na configuração segura do ambiente autorizado, verificar a presença e procedência de:
- `APPMAX_SANDBOX_CLIENT_ID`, `APPMAX_SANDBOX_CLIENT_SECRET`;
- `APPMAX_SANDBOX_SITE_ID`, `APPMAX_SANDBOX_APP_ID`;
- `APPMAX_SANDBOX_EXTERNAL_ID` ou arquivo seguro previsto pela implementação;
- `APPMAX_SANDBOX_NUMERIC_APP_ID`, quando usado na validação da instalação;
- permissões reais de assinatura, pedido, callbacks e pausa/retomada;
- política comercial publicada e valor de R$ 9,90 conforme versão vinculada.

Manter `CONECTA_APPMAX_BENEFIT_SYNC_ENABLED` desligada até validar o comportamento abaixo. A presença de variáveis não comprova a configuração da loja nem a execução de uma cobrança.

Consultar as referências oficiais listadas ao final. Webhooks não são confiados pelo corpo; o Conecta confirma o estado na API autenticada. A chave dos eventos de cobrança usa evento, assinatura e pedido; mudanças cosméticas no envelope não podem abrir novo período. Pagamentos já liquidados, estornos e contestações ficam preservados; divergências exigem conciliação.

Eventos de assinatura ambíguos persistidos em `received` podem ser conciliados
pelo novo endpoint administrativo documentado em
`CONTRATO_DASHBOARD_CONECTA.md`. Ele permite registrar pagamento confirmado
sem inventar ciclo nem reativar assinatura, e reconhecer um fato já coerente
com o ledger. Não apagar eventos nem trocar IDs para forçar reprocessamento.
A interface correspondente ainda deve ser conectada no Dashboard institucional.

### Pendência de produto: preservar saldo já pago

Pausar e reativar recorrência não comprova a devolução dos dias de mensalidade que ainda não foram utilizados. O worker atual não possui uma garantia completa de contabilidade desse saldo e de sua aplicação à próxima cobrança.

Próximo passo, antes de ativar automação:
1. Obter a semântica da Appmax para pausa, fim do dia/fuso, retomada e próxima cobrança.
2. Definir e implementar ledger/snapshot local do período pago remanescente, sem reescrever o pagamento original.
3. Garantir acesso a esse saldo após a gratuidade e impedir cobrança antes do limite protegido.
4. Verificar a data efetiva retornada pela Appmax; encaminhar divergências à revisão.
5. Testar extensão/estorno de benefício, pausa manual, repetição e resposta perdida.
6. Cobrir a corrida em que `subscription_paused` chega antes da resposta da chamada de pausa. O código atual conserva a segurança e pode exigir revisão de uma pausa cuja origem não está comprovada.

Os documentos oficiais consultados descrevem pause/activate e alteração do dia recorrente, mas não garantem essa preservação de saldo. Não improvisar uma mudança de periodicidade ou dia fixo para representar compensação parcial.

### Matriz mínima de sandbox

Usar somente contas, pedidos e meios sintéticos autorizados pelo provedor:
- Checkout aprovado; checkout recusado; resultado ambíguo; consulta após timeout sem reenviar cobrança.
- Mesmo pedido entregue duas vezes e com envelope diferente.
- Pagamento válido seguido por falha tardia, estorno parcial/integral e chargeback.
- Pedido de outra conta/assinatura; valor divergente; data de ciclo ausente, passada ou em fuso não confirmado.
- Assinatura pausada manualmente permanece pausada.
- Benefício de 12/6/3 meses e soma de compras; alteração da regra não muda concessão passada.
- Pausa, extensão, encurtamento, saldo pago remanescente, retomada e ausência de cobrança duplicada.
- Reconciliação administrativa com MFA, motivo e auditoria.

## 5. Dashboard, e-mail e documentos

O microfrontend/BFF institucional está em outro repositório. Aplicar e testar o contrato deste workspace na esteira oficial, sem substituí-lo por um painel com login paralelo.

Para SMTP, usar destinatário sintético autorizado e testar envio, recusa temporária, retry e descarte. Lembretes 30/7/1 devem respeitar São Paulo e não ser enviados fora da janela. Não enviar convite cujo token foi substituído.

Para documentos, testar ClamAV disponível/indisponível, quarentena, rejeição, reanálise autorizada, download íntegro e bloqueio de aprovação. Os testes locais simulam o scanner em vários cenários; isso não prova o daemon do ambiente. A validação de tipo usa assinatura de conteúdo e não constitui validação profissional automática nem sanitização completa de imagem/metadados.

## 6. Gate de HML e rollback

Somente após revisão dos diffs e autorização da esteira:
1. Registrar release anterior, migração atual, configuração efetiva e backup restaurável do banco/arquivos privados.
2. Ensaiar migração sobre cópia sintética representativa; confirmar compatibilidade da release anterior com o esquema novo.
3. Construir artefato a partir de commit limpo, comparar hashes do manifesto e stamp frontend.
4. Publicar pela esteira oficial. O script HML foi editado nesta etapa para exigir `readyz`, mas **não foi executado**.
5. Verificar TLS, rotas públicas, cookies seguros, autenticação, 401/403, readyz, jobs e matriz integrada.
6. Se falhar, parar os workers que possam agravar inconsistência e voltar ao artefato anterior somente se compatível com o esquema. Reverter binários não reverte banco, unidades ou configuração. Se necessário, restaurar backup sob janela controlada; não apagar ledger.
7. Registrar os resultados reais no relatório e manter produção separada.

`tools/build_release.py` agora produz um pacote imutável do produto com API, build
SvelteKit carimbado para o commit, migrações, operações HML, lockfiles e
wheelhouse Python verificado. Antes de empacotar, gerar `web/build` com as
dependências correspondentes ao `web/package-lock.json` e carimbá-lo para o
`HEAD` limpo. Construir em diretório novo e verificar com
`python3 tools/verify_release.py <release-dir>`; o manifesto schema 3 lista o
SHA-256 e tamanho de cada arquivo e o SHA Git completo da origem.

Este artefato ainda não é entrada da operação HML: `ops/deploy-product-hml.sh`
aceita um worktree-fonte em `/srv/vivaion-dev/worktrees/*`, faz seu próprio
build/staging, backup, migração e ativação. Não copiar o pacote para HML nem
declarar deployável até a esteira oficial consumir/verificar este manifesto e
um operador confirmar o rollback compatível com o esquema. O script atual de
rollback restaura backup HML criado pelo deploy; a existência dos scripts não
substitui essa confirmação operacional.

O preflight local aceita somente o redirect observado da raiz para
`https://conecta-hml.vivaion.com.br/Login`, após confirmar `/Login` com HTTP
200 e sem outro redirect. Redirects para qualquer outro destino continuam
recusados. Isso não torna o publisher atual compatível com o HML integrado:
`ops/deploy-product-hml.sh` opera os units/portas 8089/8087 e o banco
`vivaion_conecta_hml`, enquanto o runtime HML registrado serve API/Web em
19637/19635 com `conecta_integration_r82`. Ele também arquiva o Git HEAD em
manifesto schema 1 e não consome o pacote schema 3. Não usar esse publisher ou
seu rollback para trocar o HML integrado até existir um operador que instale o
artefato verificado e restaure os releases e banco efetivamente ativos antes
da troca.

O banco Product isolado está na revisão `0044_cpf_match_fingerprint`; o arquivo
de migration 0044 no código-fonte deve ser o mesmo migration já aplicado. O
runtime local pretendido usa `conecta-product-api-hml-local.service`, o release
root `/var/lib/vivaion-conecta-c09-hml`, API em `127.0.0.1:19527`, Web em
`127.0.0.1:19526` e Product DB `conecta_integration_r82` em
`127.0.0.1:55432`.

`ops/publish_product_sandbox.py` valida um manifesto schema 3 e a cabeça
`0044_cpf_match_fingerprint`, mas ainda não é operador de apply. A configuração
efetiva da API contém um drop-in C09 que fixa o venv pelo SHA do release; o
preflight atual recusa drop-ins e o código mantém apply/rollback desligados
porque não preserva nem restaura esse contrato de runtime. Os testes atuais
cobrem somente fixtures; nenhum apply, rollback, restart de systemd, migration
ou escrita em banco foi executado. Não usar o script até que o ensaio de
recuperação cubra o drop-in efetivo, o venv por release, API e Web, além do
snapshot do banco.

## 7. Futura migração para conecta.vivaion.com.br

Esta etapa não autoriza a migração e não removeu o bloqueio de `APP_ENV=production`. A liberação de produção exige mudança de código/configuração revisada após os gates anteriores; mudar somente DNS ou chamar produção de staging não resolve esse bloqueio.

Ordem recomendada para a esteira de lançamento:
1. Aprovar requisitos funcionais, política profissional, privacidade/retenção, suporte e piloto. Fechar a preservação de saldo pago.
2. Preparar banco, armazenamento privado, backups e credenciais próprios de produção, sem reutilizar banco/segredos HML.
3. Preparar host, certificado TLS e proxy com acesso interno aos serviços; confirmar rotas de auth/API, limites de upload e headers.
4. Configurar origens exatas, URLs de links de e-mail/retorno, cookies, callbacks e emissor Student de produção. Nunca copiar credenciais sandbox.
5. Testar o novo host antes do corte e manter os consumidores externos desabilitados até aprovação.
6. Registrar DNS anterior, TTL e plano de retorno; realizar corte controlado com monitoramento.
7. Conferir autenticação, busca, contato, revisão, filas, callbacks e conciliação.
8. No retorno, restaurar DNS/proxy/artefato compatível e controlar workers/callbacks para não duplicar cobranças ou eventos. Reconciliar eventos recebidos durante a janela.

## Referências externas consultadas em 20/11/2026

- Webhooks e idempotência: https://docs.appmax.com.br/guides/webhooks
- Pausa: https://docs.appmax.com.br/api-reference/subscriptions/pausar-assinatura
- Retomada: https://docs.appmax.com.br/api-reference/subscriptions/reativar-assinatura
- Dia de cobrança: https://docs.appmax.com.br/api-reference/subscriptions/alterar-dia-cobranca

Essas referências descrevem o provedor; os testes locais com respostas simuladas não confirmam sua operação real.


## Adendo — saldo pago preservado (20/11/2026)

O P0 ganhou **implementação local verificável**, descrita em
[`SALDO_PAGO_APPMAX.md`](SALDO_PAGO_APPMAX.md), com nova migração incremental `0033`,
snapshot único por pedido e ledger append-only. O saldo já pago continua
**sem homologação real Appmax**. A ativação da flag
`CONECTA_APPMAX_BALANCE_RELEASE_HOMOLOGATED` depende de provas verificáveis
sobre a próxima cobrança após o consumo de saldo; não a habilite por suposição.

Não incluir `paused_until` com uma data arbitrária para forçar a cobrança.
O worker pausa sem data de auto-retomada, verifica ownership, congela o saldo
após confirmação e mantém a retomada bloqueada quando há crédito anterior e o
gate de homologação não foi aceito. O callback da Appmax não tem HMAC nativo;
a segurança depende de reconsulta da API autenticada e análise de divergências.

O checkout não inventa mais 31 dias quando a API não comprova período futuro
com fuso; a operação segue para conciliação, sem segunda cobrança automática.

## Gates adicionais desta revisão local

- Credenciais Appmax não concedem automaticamente liberação da recorrência; verifique também FIFO de múltiplos créditos e `paid_credit_sources_require_review` em Dashboard.
- HMAC institucional para decisões de perfil profissional e moderação de avaliações agora inclui a identidade Conecta verificada do operador na linha `reviewer_conecta_account=...`. Leia o contrato atualizado; coordene a atualização do BFF **antes** da implantação do receptor. Sem o novo cabeçalho, decisões assinadas serão recusadas.
- Consentimento Student retirado deve revogar cada produto e criar seu ledger antes de revogar o vínculo, sem apagar conclusões acadêmicas. Um novo aceite não reativa créditos antigos.
- No PostgreSQL local e isolado, exercite `tests/test_paid_balance_postgres_concurrency.py` com URL explicitamente sintética; não transportar a variável do teste para HML.

### Evidências locais adicionais desta etapa (20/11/2026)

Em PostgreSQL 16.15 **estritamente local**, dois workers concorrentes capturaram um único snapshot por pedido e dois reconciliadores concorrentes não duplicaram o evento de agenda serial: `2 passed`. O ciclo Alembic em DB vazio `base → head 0033 → 0032 → 0033` passou; o downgrade para 0032 num banco sintético com créditos foi **recusado** pela proteção de histórico e a revisão permaneceu `0033`. Isso não demonstra instalação em HML.

No receptor Student, uma retirada de autorização assinada revoga produtos **antes** da associação ser inativada. Um opt-in futuro não reativa meses antigos sem novos eventos oficiais. A rotina trata explicitamente compras cuja mudança de origem seja posterior ao timestamp de revogação, preservando o histórico e recusando inferência de acesso. O teste usa dados fictícios; autorização e backfill v4/v7 dependem do emissor Student real e do titular.
