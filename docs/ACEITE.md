# Criterios de aceite da primeira demonstracao

## Validados localmente

### Busca automática e animação dos resultados — 06/11/2026

- A rota `/api/search` agora usa regras determinísticas primeiro e, com o consentimento único da página, consulta a IA local somente para texto sem correspondência confiável. A sugestão validada é aplicada na própria resposta; não existe confirmação posterior no cliente.
- Temas originados pela IA são apresentados como filtros removíveis. Removê-los desativa a IA para aquela consulta e preserva a busca por filtros.
- Os resultados de uma pesquisa submetida entram uma única vez na grade e são animados com Web Animations API: começam como cartas sobrepostas e inclinadas na base da caixa de busca, depois chegam às células finais. A animação é cancelada em uma nova busca, torna os cards inertes enquanto ocultos e respeita `prefers-reduced-motion`.
- Suite local: 80 testes aprovados; `node --check public/assets/app.js` e `git diff --check` aprovados. Validação em navegador local confirmou a busca determinística “Meu filho de 4 anos fala poucas palavras” com cinco perfis e a mensagem de tema correspondente.
- A demonstração HML permanece separada; a API oficial, HML próprio, DNS/TLS e publicação ainda não foram conectados. Não houve alteração no serviço demo.

### Estado de execução do produto Conecta — 12/11/2026

- A API de produto, as migrations Alembic 0001–0003 e a interface SvelteKit estão no worktree isolado conecta-cadastro-aprovacao.
- O banco vivaion_conecta_hml foi criado e migrado no cluster compartilhado, mas permanece vazio. A role da aplicação só consegue conectar nesse banco; o acesso ao unyomdb foi verificado como negado.
- Cadastro/login local, opt-in assinado, projeção de vínculo Student, regras de benefício acumuláveis, perfil privado, envio protegido de documentos, fila e decisão humana estão implementados no código isolado.
- Uploads são limitados a 8 MB e ficam privados. Como clamdscan não está disponível, os documentos ficam em quarentena e envio/aprovação são bloqueados.
- As telas de profissional e revisão passaram em svelte-check; build e 124 testes Python passaram.
- A conta SMTP dedicada ainda não foi provisionada. O adaptador de e-mail existe no código, mas não há credenciais/domínio dedicados configurados.
- A opção de adesão e revogação do aluno e seu outbox estão em uma árvore de trabalho separada e ainda não publicada. O emissor de mudanças de produtos/benefícios não está implementado; os eventos de compra não podem ser ativados.
- O site oficial não está publicado. HML ainda serve a demonstração com 40 perfis sintéticos. Nenhum registro foi inserido no banco oficial de Conecta e nada foi escrito em unyomdb.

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
