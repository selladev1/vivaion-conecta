# Auditoria do catálogo profissional do Vivaion Conecta

**Data da conferência:** 29/11/2026  
**Escopo:** fontes federais e conselhos oficiais para as categorias já cadastradas no HML.  
**Limite:** revisão técnica de fontes públicas, não parecer jurídico. A aprovação continua humana; não tratar selo do Conecta como licença, certificação ou validação de conselho.

## Conclusões para o fluxo

- Manter categorias de profissão regulamentada separadas de práticas/serviços e de especialidades anunciadas. Exigir documento e registro de conselho somente quando a categoria e o serviço realmente os exigirem.
- Aceitar foto ou anexo como evidência enviada pelo profissional, mas a análise automática deve limitar-se a integridade, formato, malware e legibilidade preliminar. Ela não confirma autenticidade nem habilitação. Aprovação/rejeição fica com a equipe.
- Para profissões com conselho, revisar número, jurisdição, situação ativa e compatibilidade entre profissão, oferta e documento no conselho competente. Para especialidade anunciada, conferir a prova específica (por exemplo, RQE médico) separadamente do registro profissional.
- Guardar a versão do requisito e as fontes congeladas no envio. Alterações de regra são novas versões, sem reescrever o requisito usado em avaliações anteriores.
- A vigência de leis e regras pode mudar. Fazer nova conferência antes do lançamento público e periodicamente; encaminhar ambiguidades para assessoria jurídica.

## Matriz do catálogo atual

| Código | Enquadramento a preservar no HML | Evidência/controle humano e observação |
|---|---|---|
| `psicologia` | Profissão regulamentada; CRP | Formação em Psicologia e inscrição ativa no CRP. Psicoterapia por psicólogo segue regras do CFP; não confundir com psicoterapia como atividade não exclusiva. |
| `medicina` (Psiquiatria) | Profissão regulamentada + especialidade anunciada | CRM ativo; exigir RQE separado para anunciar-se especialista em Psiquiatria. Pós-graduação não substitui RQE. |
| `enfermagem` (saúde mental) | Profissão regulamentada; COREN | Registro profissional ativo. Não exigir especialização em saúde mental universalmente; conferir título se for anunciado. |
| `assistente_social` | Profissão regulamentada; CRESS | Diploma e registro conforme Lei 8.662/1993. A plataforma não deve inferir habilitação para atos clínicos fora das atribuições legais. |
| `fono` | Profissão regulamentada; CRFa | Registro ativo. A especialidade em Saúde Mental criada em 2026 é uma informação distinta. A Resolução 833/2026 prevê RQE a partir de 01/01/2027; não aplicar essa exigência antes da vigência. |
| `fisio` | Profissão regulamentada; CREFITO | Registro profissional ativo; eventual especialidade deve ser conferida à parte. |
| `to` | Profissão regulamentada; CREFITO | Registro profissional ativo; eventual especialidade deve ser conferida à parte. |
| `nutri` | Profissão regulamentada; CRN | Registro profissional ativo. Considerar redação atualizada da legislação dos conselhos pela Lei 14.924/2024. |
| `sanitarista` | Profissão regulamentada; registro no órgão competente do SUS | Não modelar como conselho profissional. Conferir os requisitos legais de formação/experiência e o registro do art. 6º da Lei 14.725/2023, conforme Decreto 12.921/2026. |
| `psicomotricidade` | Profissão regulamentada por lei, sem conselho específico identificado na lei vigente | Conferir manualmente qual via legal de qualificação se aplica. A lei vetou a criação de conselhos; não exigir número de conselho inexistente. |
| `musicoterapia` | Profissão regulada pela Lei 14.842/2024; sem conselho específico identificado nessa lei | Conferir uma das vias de qualificação previstas na lei, incluindo a regra transitória e a data da atuação. Não inferir conselho nem aprovar só pela autodeclaração. |
| `psicopedagogia` | Atividade regulada pela Lei 15.519/2026; verificar texto vigente | A lei entrou em vigor em 23/09/2026; o art. 2º foi vetado. Não impor automaticamente o requisito de formação que constava do texto vetado nem presumir conselho/registro específico. Encaminhar qualquer política adicional de formação para validação jurídica. |
| `psicoterapia` | Atividade não privativa e sem profissão independente regulamentada na fonte CFP | Exigir identificação da formação de base e impedir alegação de título ou ato privativo sem habilitação. Quando realizada por psicólogo, aplicam-se as regras do CFP. |
| `psicanalise` | Atividade sem profissão regulamentada própria nas fontes consultadas | Informar formação real e não permitir uso de título de psicólogo nem atos privativos sem habilitação legal. Evitar que selo do Conecta pareça certificação estatal. |
| `arteterapia` | Prática integrativa (PNPIC), sem conselho específico decorrente da Portaria 849/2017 | Pedir evidência da formação específica; verificar profissão de base e seus limites se também anunciada. A inclusão na PNPIC não cria conselho ou autorização para atos privativos. |
| `terapia_comunitaria_integrativa` | Prática integrativa (PNPIC), sem conselho específico decorrente da Portaria 849/2017 | Pedir evidência da formação específica; verificar profissão de base e seus limites se também anunciada. A inclusão na PNPIC não cria conselho ou autorização para atos privativos. |

## Fontes oficiais consultadas

- Psicologia: [Lei 4.119/1962](https://www.planalto.gov.br/ccivil_03/leis/1950-1969/l4119.htm), [Lei 5.766/1971](https://www.planalto.gov.br/ccivil_03/leis/l5766.htm), [CFP: consulta de registro profissional](https://site.cfp.org.br/fale-conosco/outras-questoes/como-saber-se-uma-pessoa-e-psicologo/) e [CFP: psicoterapia e regulamentação](https://site.cfp.org.br/psicoterapia-no-caminho-da-regulamentacao/).
- Medicina: [Lei 3.268/1957](https://www.planalto.gov.br/ccivil_03/leis/l3268.htm), [CFM: RQE](https://portal.cfm.org.br/?page_id=156910) e [Resolução CFM 2.330/2023](https://sistemas.cfm.org.br/normas/visualizar/resolucoes/BR/2023/2330).
- Enfermagem: [Lei 7.498/1986](https://www.planalto.gov.br/ccivil_03/leis/l7498.htm) e [Resolução COFEN 678/2021](https://www.cofen.gov.br/resolucao-cofen-no-678-2021/).
- Serviço Social: [Lei 8.662/1993](https://www.planalto.gov.br/ccivil_03/leis/l8662.htm) e [CFESS: registro profissional](https://www.cfess.org.br/visualizar/menu/local/registro-profissional).
- Fonoaudiologia: [Lei 6.965/1981](https://www.planalto.gov.br/ccivil_03/leis/l6965.htm), [Resolução CFFa 830/2026](https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_830_26.htm), [Resolução CFFa 833/2026](https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_833_26.htm) e [Resolução CFFa 861/2026](https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_861_26.htm).
- Fisioterapia e Terapia Ocupacional: [Lei 6.316/1975](https://www.planalto.gov.br/ccivil_03/leis/1970-1979/l6316.htm).
- Nutrição: [Lei 8.234/1991](https://www.planalto.gov.br/ccivil_03/leis/1989_1994/l8234.htm), [Lei 6.583/1978, texto atualizado](https://www.planalto.gov.br/ccivil_03/leis/1970-1979/l6583.htm) e [Lei 14.924/2024](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2024/lei/l14924.htm).
- Sanitarista: [Lei 14.725/2023](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2023/lei/l14725.htm) e [Decreto 12.921/2026](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2026/decreto/d12921.htm).
- Psicomotricidade: [Lei 13.794/2019](https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2019/lei/l13794.htm) e [Mensagem de veto 8/2019](https://planalto.gov.br/ccivil_03/_ato2019-2022/2019/msg/vep/vep-8.htm).
- Musicoterapia: [Lei 14.842/2024](https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2024/lei/l14842.htm).
- Psicopedagogia: [Lei 15.519/2026 e texto publicado](https://legis.senado.leg.br/norma/43999260/publicacao/44001333) e [Mensagem de Veto Parcial 774/2026](https://legis.senado.leg.br/norma/43999260).
- Arteterapia e Terapia Comunitária Integrativa: [Portaria GM/MS 849/2017](https://bvsms.saude.gov.br/bvs/saudelegis/gm/2017/prt0849_28_03_2017.html).
- Distinção de psicoterapia/psicanálise: [CFP, Código de Ética e orientação pública](https://transparencia.cfp.org.br/wp-content/uploads/sites/29/2025/04/CodigoDeEtica_2025_Digital.pdf).

## Pendências de implementação/homologação

1. O catálogo HML já está versionado, aceita evidência documental e conserva snapshot no envio. Esta revisão não alterou regras ativas nem aprovou perfis.
2. Antes do lançamento, a equipe Vivaion deve conferir as fontes e requisitos da jurisdição/atividade de cada perfil; o Conecta não faz validação automática de autenticidade nem consulta em tempo real a todos os conselhos.
3. Confirmar com assessoria jurídica o tratamento de categorias sem conselho próprio, em especial psicopedagogia após os vetos de 2026, e a política de formação aceita pelo Conecta. Não traduzir ausência de conselho em ausência de qualquer requisito.
4. Revisar imediatamente a fonte/URL de cada profissão dentro do painel e preencher `sources_checked_on` e `source_jurisdiction` em cada versão administrativa. A data deste documento registra a auditoria documental, mas não substitui o registro individual de fonte no painel.
5. Confirmar a vigência exata das resoluções CFFa 833/2026 e 861/2026 antes de ativar qualquer requisito de RQE/título correspondente.

