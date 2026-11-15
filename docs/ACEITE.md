# Criterios de aceite da primeira demonstracao

## Validados localmente

### Busca automática e animação dos resultados — 06/11/2026

- A rota `/api/search` agora usa regras determinísticas primeiro e, com o consentimento único da página, consulta a IA local somente para texto sem correspondência confiável. A sugestão validada é aplicada na própria resposta; não existe confirmação posterior no cliente.
- Temas originados pela IA são apresentados como filtros removíveis. Removê-los desativa a IA para aquela consulta e preserva a busca por filtros.
- Os resultados de uma pesquisa submetida entram uma única vez na grade e são animados com Web Animations API: começam como cartas sobrepostas e inclinadas na base da caixa de busca, depois chegam às células finais. A animação é cancelada em uma nova busca, torna os cards inertes enquanto ocultos e respeita `prefers-reduced-motion`.
- Suite local: 80 testes aprovados; `node --check public/assets/app.js` e `git diff --check` aprovados. Validação em navegador local confirmou a busca determinística “Meu filho de 4 anos fala poucas palavras” com cinco perfis e a mensagem de tema correspondente.
- A demonstração sintética é apenas uma referência histórica deste aceite. O HML público atual usa a API e o frontend do produto, com banco e serviços isolados; a rota local HTTPS de `conecta-hml.vivaion.com.br` respondeu 200 em 15/11/2026. Não houve alteração na plataforma Vivaion de produção.

### Estado operacional do produto Conecta — 15/11/2026

- Produto HML release `fa6cbbb`; API FastAPI e frontend SvelteKit ativos. Banco PostgreSQL isolado `vivaion_conecta_hml`, migration `0021_subscription_ops`; a role de runtime não acessa `unyomdb`.
- A área administrativa HML está em `/admin-dashboard/`, com BFF separado e acesso autenticado pela plataforma. Release atual `37af418`; tem abas para revisão profissional e de atendimento, perfis publicados, benefícios, assinaturas, selos/pontos, integrações e auditoria. A aba comercial também expõe fila de pausa/retomada de assinatura por benefício Student.
- Perfil profissional agora aceita dados informados de conselho/registro e qualificação. O candidato classifica cada upload como diploma, registro profissional, título/habilitação ou outro. A equipe vê esses dados na fila privada; isso não faz validação automática nem aparece no perfil público.
- Documentos permanecem privados, limitados a 8 MB e em quarentena até a verificação do ClamAV. SMTP dedicado, outbox de e-mail e timer de avisos estão ativos no HML.
- Student HML está ativo em stack Docker isolado. Configuração HML do worker e segredo estão presentes; o Conecta registrou 5 eventos `vivaion_student` processados e 1 ignorado. Eventos agregados: 1 opt-in, 2 concessões e 2 revogações processadas; 1 concessão foi ignorada. Isso comprova integração HML, não autorização para sincronizar a produção Student.
- Checkout Appmax sandbox está implementado e falha fechado, mas aguarda configuração dos identificadores e credenciais de sandbox; não foi homologado ponta a ponta.
- A plataforma de produção não foi alterada: `plataformaVivaion` estava online com zero reinícios. A sincronização Student de produção permanece desligada.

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

## Lacunas que ainda impedem o aceite completo

- Concluir checkout Appmax sandbox com credenciais válidas, pedido pago de teste, criação de assinatura e reconciliação do webhook; homologar pausa/retomada durante benefício Student no Appmax sandbox; a rotina está instalada e desativada até credenciais/escopos e confirmação dos casos de extensão, estorno e expiração.
- Validar o evento de conclusão acadêmica no stack Student HML; até aqui foram confirmados opt-in, concessão e revogação.
- Tornar o catálogo regulatório específico por profissão: conselho/UF, registro, título adicional, documentos exigidos e fonte oficial de validação. Os campos atuais apenas capturam informação para conferência humana.
- Confirmar acesso da equipe avaliadora, procedimento operacional de decisões e retenção documental; revisar política jurídica/privacidade e recuperação de backup.
- Pilotar o site com perfis reais aprovados e conta comercial regular. Não há profissionais fictícios na busca oficial do HML.
- A publicação em produção, ativação do worker Student de produção e cobrança real continuam fora desta release HML.

Os testes locais da demonstração antiga e os commits não substituem a validação dos fluxos reais descritos acima.
