# Criterios de aceite da primeira demonstracao

## Validados localmente

### Busca automática e animação dos resultados — 06/11/2026

- A rota `/api/search` agora usa regras determinísticas primeiro e, com o consentimento único da página, consulta a IA local somente para texto sem correspondência confiável. A sugestão validada é aplicada na própria resposta; não existe confirmação posterior no cliente.
- Temas originados pela IA são apresentados como filtros removíveis. Removê-los desativa a IA para aquela consulta e preserva a busca por filtros.
- Os resultados de uma pesquisa submetida entram uma única vez na grade e são animados com Web Animations API: começam como cartas sobrepostas e inclinadas na base da caixa de busca, depois chegam às células finais. A animação é cancelada em uma nova busca, torna os cards inertes enquanto ocultos e respeita `prefers-reduced-motion`.
- Suite local: 80 testes aprovados; `node --check public/assets/app.js` e `git diff --check` aprovados. Validação em navegador local confirmou a busca determinística “Meu filho de 4 anos fala poucas palavras” com cinco perfis e a mensagem de tema correspondente.
- A demonstração sintética é apenas uma referência histórica deste aceite. O HML público atual usa a API e o frontend do produto, com banco e serviços isolados; a rota local HTTPS de `conecta-hml.vivaion.com.br` respondeu 200 em 15/11/2026. Não houve alteração na plataforma Vivaion de produção.

### Estado operacional do produto Conecta — 15/11/2026

- Release do produto HML: `f3b6dbc`; API e frontend em serviços systemd isolados. PostgreSQL próprio `vivaion_conecta_hml`, migration `0019_checkout_attempts`; a role do produto não tem acesso ao banco `unyomdb`.
- A rota HML do produto e a área administrativa `/admin-dashboard/` respondem localmente por HTTPS. A área administrativa tem BFF próprio, conectado à autenticação da plataforma apenas no HML. Release administrativa atual: `d3f7853`.
- Uploads são privados, limitados a 8 MB e passam por quarentena. `clamdscan` está instalado, o daemon ClamAV e o scanner estão ativos; a liberação depende de resultado limpo.
- Remetente SMTP dedicado está configurado no arquivo protegido do serviço. O timer do outbox de e-mail está ativo; o timer de avisos de vencimento está habilitado para execução diária.
- Checkout Appmax sandbox está implementado e falha fechado, mas não está homologado: as cinco configurações específicas de sandbox ainda não estão presentes no ambiente HML. Não há cobrança real nem liberação automática por tentativa ambígua.
- A área Vivaion Conecta no Dashboard está publicada somente no HML como microfrontend sob `/admin-dashboard/`. O Dashboard de produção não foi alterado.
- A sincronização Student↔Conecta continua desativada: o worker e o outbox Student ainda não passaram pela homologação operacional independente. Nenhuma integração foi habilitada em produção.
- `plataformaVivaion` estava online com zero reinícios na conferência. Nenhuma alteração foi feita em `dashboard.vivaion.com.br` de produção.
- Lacunas de produto ainda abertas: homologar Appmax sandbox; concluir o gate e o ambiente Student HML; implementar pausa/retomada da assinatura no gateway durante benefício; completar cadastro de conselhos e categorias documentais por profissão; revisar retenção/privacidade e piloto controlado.

## Direção de UX da descoberta — 06/11/2026

- A página não carrega o diretório automaticamente: apresenta temas organizados para experimentar e o botão **Ver todos os profissionais**. O título, a grade e o refinamento só aparecem após uma busca, sugestão, filtro ou esse botão.
- Na primeira ação, a introdução visual e as sugestões se recolhem com transição; a caixa de pesquisa fica no foco e os cards têm animação de saída mais evidente, em forma de baralho, antes de alcançar a grade.
- Em 390 px, os cards usam uma coluna e surgem logo após a busca. Os controles de filtragem permanecem fechados no botão **Refinar filtros**, sem tomar a tela antes dos resultados.
- Browser smoke executado novamente em 1440×1040 e 390×844: aprovado, sem overflow horizontal ou erros JavaScript.

- 40 usuarios e 40 perfis sinteticos; seed idempotente e preservacao de edicoes.
- Distribuicao: 16 fono, 12 psicologia, 4 terapia ocupacional, 4 nutricao, 4 fisioterapia.
- Busca por temas, modalidade, local e idade; paginacao sem duplicatas.
- Nenhum contato real, numero de conselho, CPF ou certificado real.
- Sessao demo, edicao persistente apenas do proprio perfil, CSRF e logout.
- Rejeicao de categorias inexistentes, payload excessivo, origem indevida e padroes de PII.
- Nenhum texto da busca persistido no banco.
- IA desligada por padrao; cache, schema, falhas, timeout, consentimento e ocupacao com mocks.
- 72 testes automatizados aprovados.
- 15 cenarios de navegador offline + API ASGI real aprovados, desktop 1440 e mobile 390 px.
- Sem erro JavaScript ou overflow horizontal observado nesses dois tamanhos.
- 120 chamadas HTTP locais com 10 simultaneas: 120 respostas 200 e zero chamadas Ollama.

Os valores exatos de tamanho e latencia estao em benchmark-local.json. O RSS reportado e
uma amostra apos carga, nao pico nem compromisso de consumo. Nao extrapolar para a VPS.

## Ainda nao validado / nao implementado

- API oficial e frontend do produto ainda nao foram instalados como servico independente nem conectados a um vhost HML proprio.
- DNS, TLS e proxy publico do novo subdominio.
- Inferencia e concorrencia reais do Qwen na VPS.
- Deploy, integração ativa com Student, emissão de benefícios por produtos, email dedicado e antivírus para uploads.
- Verificacao profissional, consentimentos reais, SSO e registro de titulos reais.
- Contatos/agenda/pagamentos reais e aptidao regulamentar de teleatendimento.
- Pagamento/assinatura e automação comercial; multiprocessamento e Redis compartilhado.
- Auditoria clinica, juridica, acessibilidade completa e pentest independente.

Uma publicacao futura exige novo aceite do artefato servido. Testes locais ou um commit
no GitHub nao equivalem a homologacao da VPS, merge aprovado ou deploy.
