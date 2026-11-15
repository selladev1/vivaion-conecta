# Arquitetura e decisões atuais do Vivaion Conecta

## Estado operacional — 15/11/2026

- O produto roda em HML isolado na release `f3b6dbc`, com API FastAPI, interface SvelteKit e PostgreSQL próprio `vivaion_conecta_hml` na migration `0019_checkout_attempts`.
- O produto não consulta o banco acadêmico `unyomdb`. A role de runtime tem acesso limitado ao banco Conecta HML.
- O Dashboard de administração está integrado como microfrontend `/admin-dashboard/` dentro do vhost HML, com autenticação da plataforma em HML e BFF separado. Release `d3f7853`; ainda não foi instalado no Dashboard de produção.
- Serviços de e-mail, varredura de documentos, avisos de vencimento e API/web do produto estão instalados no HML. `plataformaVivaion` permaneceu online e sem reinícios.

## Regras de domínio

Um perfil só aparece na busca após aprovação humana de uma versão, situação comercial regular/isenta e ausência de suspensão. Uma edição submetida não substitui o último snapshot aprovado; rejeição preserva o anterior. A decisão humana registra ator, motivo e horário.

A situação profissional e a situação comercial são independentes. Concessões de benefício têm origem e datas próprias. Estornos/revogação retiram o benefício associado à origem e recompõem a vigência; regras novas valem para eventos futuros. O livro de pontos é imutável e ajustes são lançamentos compensatórios auditados.

Student é a autoridade de identidade, consentimento e produtos acadêmicos. A integração deve enviar projeções mínimas por eventos assinados; Conecta mantém contas, perfis, documentos, decisões, direitos comerciais, selos e busca. Não há consulta direta ao `unyomdb`.

## Stack e limites

- Backend: Python/FastAPI e SQLAlchemy/Alembic.
- Interface do produto: SvelteKit, TypeScript e Tailwind.
- Área administrativa do Dashboard: React/TypeScript, servida como microfrontend no HML e com BFF Node separado.
- Persistência operacional do Conecta: PostgreSQL próprio por ambiente. Documentos permanecem em armazenamento privado e quarentena.

## Segurança e publicação

Autorização é conferida pelo servidor em cada recurso. Sessões usam cookies protegidos e CSRF. Documentos não ficam na área pública e só podem ser liberados após verificação e revisão autorizada. O gateway Appmax nunca recebe acesso do navegador a segredos; cartão é tokenizado pelo SDK do provedor. Resultado ambíguo permanece em conciliação e não concede acesso.

## Lacunas confirmadas

- As credenciais e identificadores Appmax de sandbox ainda não estão configurados no HML, portanto o fluxo de checkout não foi homologado de ponta a ponta.
- Pausa e retomada automática da assinatura durante benefício Student ainda não estão implementadas no gateway.
- Worker e outbox do Student continuam sem ativação; o gate independente de homologação Student deve ser concluído antes de qualquer sincronização.
- O modelo de profissão precisa incluir conselho, UF, registro e qualificações adicionais aplicáveis, com categorias documentais e processo humano por profissão.
- Produção ainda depende de revisão de privacidade/retensão, restauração de backups, monitoramento, operação de suporte e piloto aprovado.
