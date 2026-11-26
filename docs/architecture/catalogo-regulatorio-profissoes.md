# Catálogo regulatório para profissionais do Conecta

**Pesquisa registrada em 15/11/2026.** Este documento orienta a configuração do produto, não substitui análise jurídica nem decisão de habilitação. Não existe uma lista federal única que defina todas as profissões de saúde mental nem que converta todas as formações em autorização para o mesmo tipo de atendimento. O Conecta deve distinguir profissão de base, atividade/área de atendimento, conselho e título de especialista.

## Matriz inicial de validação humana

| Categoria do perfil | Conselho / regra a conferir | Evidência privada mínima para revisão | Regra de publicação |
|---|---|---|---|
| Psicologia | CRP da jurisdição; inscrição profissional ativa. Registro de especialista deve ficar separado da habilitação básica e só deve ser exibido como título reconhecido quando comprovado. | Documento de formação; comprovante/CIP/consulta do CRP; documento de especialidade quando o perfil a anunciar. | Sem aprovação humana do CRP/documentos não publicar como psicólogo. |
| Medicina — Psiquiatria | CRM ativo para exercício como médico. RQE de Psiquiatria se o perfil anunciar-se como especialista/psiquiatra. | Diploma/registro médico; comprovante CRM; consulta/certidão ou documento do RQE para anunciar especialidade. | Não exibir especialidade médica sem RQE validado pela equipe. |
| Terapia Ocupacional | CREFITO ativo. Para usar título de especialista em Saúde Mental, conferir título/registro aplicável do Sistema COFFITO/CREFITOs. | Diploma; registro profissional; título de especialista quando anunciado. | A profissão e o título de especialista são verificações distintas. |
| Serviço Social | CRESS ativo na jurisdição de atuação; inscrição principal/secundária conforme a situação. | Diploma/certidão de formação e documento/certidão de inscrição CRESS. | Não anunciar como assistente social sem registro profissional conferido. |
| Enfermagem | COREN ativo. Especialização/título em Saúde Mental é qualificação separada; a norma de atuação fala em preferência por pós-graduação para atuação em equipe, não como requisito universal de licença. | Diploma; registro COREN; certificado e registro de especialidade quando anunciado. | Não converter “preferencial” em requisito legal geral; credenciais de especialidade ficam distintas. |
| Fonoaudiologia | CRFa ativo na jurisdição. Título de especialista/RQE é separado do registro profissional básico e precisa ser conferido se anunciado. | Diploma; CRFa; título/RQE quando o perfil anunciar especialidade. | Não exibir título de especialista sem conferência. |
| Psicopedagogia | Lei nº 15.519/2026 lista atividades e dever de sigilo; o art. 2º com requisitos de formação foi vetado. Em 15/11/2026, o VET 54/2026 consta como não apreciado no Congresso. Não atribuir conselho profissional inexistente nem inventar requisito legal de formação. | Formação, experiência, escopo de serviço e documentos que a política de qualidade do Conecta vier a exigir; aprovação humana. | Categoria e escopo devem ser descritos como psicopedagogia, sem sugerir registro de Psicologia, diagnóstico médico ou título de psicólogo. Rever quando o veto for apreciado. |
| Psicomotricidade | Lei nº 13.794/2019; conferir uma das vias do art. 2º. O prazo transitório de 48 meses para a via de especialização já terminou; essa via só serve para quem concluiu no prazo. | Diploma ou prova documental da via legal invocada; revisão humana. | Exigir documentação da via aplicável. A lei vetou dispositivos sobre conselhos; não pedir registro em conselho específico. |
| Musicoterapia | Lei nº 14.842/2024; conferir formação reconhecida, revalidação estrangeira ou via transitória aplicável conforme art. 3º e texto vigente após vetos. | Diploma ou prova documental da via legal invocada; revisão humana. | Conferir a regra vigente na data da análise e não inferir registro de conselho. |
| Psicanálise / psicoterapia | CFP informa que psicanálise e psicoterapia não são profissões regulamentadas; psicoterapia é uma prática, e o uso do título “psicólogo” e atos privativos da Psicologia continuam reservados. | Formação declarada, entidade formadora, escopo, experiência e revisão humana segundo política interna. | Rotular como atividade/abordagem, nunca como conselho ou profissão regulada. Não usar “psicólogo” sem CRP. |

Fisioterapia, Nutrição, Pedagogia e outras formações podem participar de serviços multiprofissionais ou de apoio relacionados a aspectos de saúde mental/aprendizagem. Elas devem entrar como categorias separadas somente com escopo de serviço permitido, órgão competente quando houver, evidência adequada e regra de anúncio revisada. O catálogo não deve inferir autorização de atendimento psicológico, diagnóstico médico ou especialidade a partir de uma formação adjacente.

## Requisitos técnicos para o catálogo administrável

1. Manter `profession_code`, nome público e status de categoria em catálogo versionado; referências a conselhos, normas e fontes devem ter URL, data de verificação, jurisdição e versão da regra.
2. Separar `base_profession`, `service_scope` e `specialty_claim`; cada um tem seus próprios documentos e estado de revisão.
3. Configurar por categoria: conselho aplicável (opcional), número/UF, se o registro ativo é essencial para publicar, documentos de diploma/registro/título, validade/revisão periódica e alertas de atualização da fonte.
4. Não automatizar aprovação nem consulta de registro sem API oficial. O sistema pode organizar documentos e apresentar dados; a decisão e autenticidade ficam registradas por avaliador humano.
5. Guardar documentos fora da área pública, com acesso mínimo, ClamAV/quarentena, registro de acesso e retenção definida; o perfil público mostra apenas credenciais explicitamente aprovadas.
6. Toda alteração em profissão, escopo ou título cria versão pendente de revisão; uma nova versão não substitui a versão aprovada até a decisão humana.
7. Busca e selos usam códigos de categoria e evidência aprovada; “Aluno Vivaion”, selo educacional e status profissional nunca substituem validação de conselho.

## Fontes oficiais consultadas

- [CFP — inscrição no CRP e documentos de inscrição](https://site.cfp.org.br/fale-conosco/administrativo-e-financeiro/duvidas-sobre-inscricao-no-crp/)
- [CFP — registro de especialista em Psicologia](https://site.cfp.org.br/servicos/titulo-de-especialista/)
- [CFM — RQE e anúncio de especialidade médica](https://portal.cfm.org.br/?page_id=156910)
- [COFFITO — Especialidade de Terapia Ocupacional em Saúde Mental](https://www.coffito.gov.br/nsite/?p=1636)
- [CFESS — Resolução 1.014/2022 de inscrição no CRESS](https://www.cfess.org.br/uploads/legislacao/5789/Resoluc%CC%A7a%CC%83o%201014-2022%20COMPILADA%2806.05.2026%29.pdf)
- [COFEN — Lei 7.498/1986, registro no COREN](https://www.cofen.gov.br/lei-n-749886-de-25-de-junho-de-1986/)
- [COFEN — Resolução 678/2021, equipe de saúde mental e psiquiatria](https://www.cofen.gov.br/resolucao-cofen-no-678-2021/)
- [CFFa — Resolução 830/2026, registro profissional](https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_830_26.htm)
- [CFFa — Resolução 833/2026, RQE de Fonoaudiologia](https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_833_26.htm)
- [CFP — Código de Ética 2025, situação de psicanálise e psicoterapia](https://transparencia.cfp.org.br/wp-content/uploads/sites/29/2025/04/CodigoDeEtica_2025_Digital.pdf)
- [Lei 15.519/2026 — texto publicado](https://anvisalegis.datalegis.net/action/ActionDatalegis.php?acao=abrirTextoAto&cod_menu=9387&cod_modulo=630&link=S&numeroAto=00015519&orgao=NI&seqAto=000&tipo=LEI&valorAno=2026)
- [Congresso Nacional — VET 54/2026, veto à formação obrigatória em Psicopedagogia](https://www.congressonacional.leg.br/materias/vetos/-/veto/detalhe/18749)
- [Lei nº 13.794/2019 — Psicomotricidade](https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2019/lei/L13794.htm)
- [Lei nº 14.842/2024 — Musicoterapia](https://normas.leg.br/?urn=urn%3Alex%3Abr%3Afederal%3Alei%3A2024-04-11%3B14842)

## Próxima implementação

Transformar esta matriz num catálogo configurável no painel Vivaion Conecta, com versão e trilha de auditoria, e migrar a lista fixa atual somente após revisão da equipe responsável. O ponto em aberto é a política interna de evidência mínima para categorias sem conselho e a aprovação da lista inicial de escopos que aparecerão na busca.


## Atualização de fontes oficiais — 21/11/2026

Esta conferência atualiza o estado das fontes, sem substituir análise jurídica ou a aprovação da equipe responsável:

- Psicopedagogia: a Lei nº 15.519/2026 entrou em vigor; o art. 2º aparece vetado no texto promulgado. O Congresso Nacional lista o VET 54/2026 como “Não Apreciado” nesta consulta. Não presumir conselho profissional nem impor requisitos de formação que constavam do dispositivo vetado; manter evidências internas de formação, experiência e escopo, sujeitas à política aprovada pela Vivaion.
- Musicoterapia: a Lei nº 14.842/2024, art. 3º, descreve vias de qualificação (graduação reconhecida no Brasil, diploma estrangeiro revalidado, pós-graduação lato sensu concluída no prazo de transição legal ou comprovação de atuação anterior pelo prazo previsto). O art. 4º está vetado. A revisão deve registrar qual via documental sustenta cada perfil.
- Psicomotricidade: a Lei nº 13.794/2019, art. 2º, contém vias de qualificação, incluindo formação superior, especialização transitória concluída no prazo legal, atuação anterior comprovada e diploma estrangeiro revalidado. O art. 2º, inciso I, e os arts. 4º a 8º aparecem vetados; não exigir inscrição em conselho de psicomotricidade.
- Psicologia: a Lei nº 4.119/1962 regulamenta a profissão de psicólogo; exigir a inscrição aplicável no CRP para publicar como psicólogo e manter títulos de especialista como alegações distintas, verificadas separadamente.
- Psicoterapia: o CFP continua descrevendo-a como não sendo profissão regulamentada nem prática privativa; o catálogo deve apresentar a abordagem/atividade declarada sem inferir título de psicólogo ou conselho.
- Decisão operacional: estas fontes não aprovam automaticamente profissionais. A equipe ainda precisa validar autenticidade documental, conselho/jurisdição e escopo individual antes da publicação; mudanças nos critérios devem ser versionadas no painel e não reescrever concessões ou decisões históricas.

Fontes primárias conferidas:
- Planalto, Lei 15.519/2026: https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2026/lei/l15519.htm
- Congresso Nacional, VET 54/2026: https://www.congressonacional.leg.br/pt_BR/materias/vetos/-/veto/detalhe/18749
- Planalto, Lei 14.842/2024: https://www.planalto.gov.br/ccivil_03/_ato2023-2026/2024/lei/l14842.htm
- Planalto, Lei 13.794/2019: https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2019/lei/l13794.htm
- Planalto, Lei 4.119/1962: https://www.planalto.gov.br/ccivil_03/leis/1950-1969/l4119.htm
- Conselho Federal de Psicologia, posição sobre psicoterapia: https://site.cfp.org.br/psicoterapia-no-caminho-da-regulamentacao/
