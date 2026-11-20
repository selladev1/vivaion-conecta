# Arquitetura e decisões atuais do Vivaion Conecta

> Registro de uma etapa anterior. As referências a releases, contadores e HML abaixo não foram revalidadas em 20/11/2026. Para continuar, use [o roteiro atual](../HOMOLOGACAO_E_MIGRACAO_CONECTA.md) e o relatório do workspace.

## Estado operacional — 15/11/2026

- Produto HML release `ab32747`, FastAPI/SvelteKit, PostgreSQL próprio `vivaion_conecta_hml`, migration `0020_professional_docs`.
- Administração HML em `/admin-dashboard/`, release `a7e7d28`, servida por microfrontend e BFF separados com autorização da plataforma. O painel contém revisão profissional e de atendimento, suspensão de perfis, benefícios, assinaturas, integrações, auditoria e estúdio de selos/pontos.
- Student HML isolado está ativo. O Conecta recebeu eventos assinados: 5 processados e 1 ignorado; 1 opt-in, 2 concessões e 2 revogações processadas. Student produção continua desligado.
- `plataformaVivaion` segue online, sem reinícios. Nenhuma escrita foi feita no Dashboard ou Student de produção.

## Regras de domínio e dados

Só publicar perfil com versão aprovada por pessoa autorizada, estado comercial regular/isento e sem suspensão. Nova versão aguardando revisão não substitui o snapshot aprovado. Decisão guarda ator, motivo e horário.

Benefício, selo de vínculo, acesso a curso, conclusão e avaliação são fatos separados. Estornos revogam a concessão da origem e recompõem o período proporcionalmente. Pontos já entregues são imutáveis; correção é novo lançamento compensatório auditado.

Student é a fonte de identidade, consentimento e estado de produtos. Eventos mínimos assinados chegam à API Conecta; Conecta não consulta `unyomdb` nem recebe CPF em texto. O worker HML opera em banco/tenant sintético isolado.

Os dados de registro profissional ficam no conteúdo privado da versão em análise, com conselho, número, UF e qualificação adicional. Documentos têm categoria, verificação antivírus e acesso restrito. Esses campos não fazem verificação automática nem são adicionados à projeção pública.

## Stack e segurança

- Produto: Python/FastAPI, SQLAlchemy/Alembic, SvelteKit, TypeScript e PostgreSQL separado por ambiente.
- Administração: React/TypeScript como microfrontend no HML, com BFF Node que encaminha requisições assinadas ao serviço Conecta.
- Sessões protegidas, CSRF, autorização no servidor por recurso, MFA recente para decisões administrativas sensíveis, arquivos privados em quarentena e trilha de auditoria.
- Checkout usa tokenização Appmax no navegador; segredos permanecem no serviço. Estados ambíguos não ativam acesso.

## Lacunas atuais

- Appmax sandbox sem credenciais/identificadores e sem homologação ponta a ponta.
- Pausa/retomada automática da assinatura durante isenção Student ainda não integrada ao gateway.
- Catálogo regulatório ainda não prescreve requisitos de conselho/documento por profissão; os campos atuais apoiam revisão humana.
- Evento de conclusão acadêmica ainda não foi validado no stack Student HML, embora opt-in, concessão e revogação estejam processados.
- Ativação de Student produção, cobrança real e publicação comercial requerem aceite operacional e rollout próprios.
