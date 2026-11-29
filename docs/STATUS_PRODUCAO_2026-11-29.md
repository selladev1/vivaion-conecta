# Vivaion Conecta — estado da preparação de produção

Data: 29/11/2026 UTC. Objetivo: lançar `https://conecta.vivaion.com.br` sem misturar os dados, integrações ou serviços do HML e da Plataforma Vivaion.

## Estado efetivo na VPS

- O DNS A do domínio oficial resolve para `186.194.49.174`; não há AAAA publicado.
- O certificado Let's Encrypt para `conecta.vivaion.com.br` foi emitido e a validação TLS local passou.
- O Apache possui VirtualHosts exclusivos do domínio oficial. HTTP redireciona para HTTPS. Enquanto os gates abaixo não forem atendidos, HTTPS responde `503` com página `noindex`; o domínio não encaminha ao HML nem ao site padrão de outro produto.
- Foi criado um PostgreSQL exclusivo `vivaion_conecta_prod`, com role própria, sem copiar contas, perfis, pagamentos, eventos ou documentos de HML.
- O schema de produção está na revisão `0041_profile_document_reuse`. O catálogo e as configurações iniciais foram criados pelas migrações: 24 versões de requisitos profissionais, 8 regras de benefício, 8 configurações de gamificação e política inicial de R$ 9,90/mês com 60 dias de carência. Contas, perfis, documentos, pagamentos e assinaturas estão vazios.
- Serviços próprios `vivaion-conecta-product-prod-api.service` (loopback 8090) e `vivaion-conecta-product-prod-web.service` (loopback 8088) estão ativos. Eles não estão expostos pelo VirtualHost público.
- Diretório privado de documentos e ambiente root-only foram criados. Os segredos não são registrados neste documento.
- ClamAV está ativo, respondeu `PONG` e tem base de assinaturas atualizada em 29/11/2026; a unidade de produção mantém acesso ao scanner local.
- Um teste de conexão SMTP STARTTLS, executado com a mesma restrição de saída de rede do serviço, concluiu com sucesso. Nenhum e-mail foi enviado neste teste.
- Backup PostgreSQL diário root-only foi configurado, com retenção local de 30 dias. Uma restauração em banco temporário validou a revisão `0041`. O backup fica no mesmo disco da aplicação; falta um destino criptografado fora desta VPS para recuperação de desastre. Não há documentos de usuários para backup.
- A HML permanece em seu VirtualHost, banco e serviços atuais; os health checks locais continuaram respondendo.

## Validações executadas

- API de produção em loopback: `/healthz` e `/readyz` retornam sucesso; acesso anônimo a `/auth/me` retorna 401.
- Aplicação web em loopback responde 200.
- Apache: configuração válida; HTTP oficial redireciona 301; TLS local válido. A resposta HTTPS pública permanece intencionalmente 503.
- Backend: `332 passed, 2 skipped`; compilação Python concluída.
- Frontend: Svelte check sem erros/avisos; testes Node `4/4`; build concluído; testes Playwright `9/9` usando o Chrome instalado.
- Não houve compra, envio de cadastro real, aprovação de profissional nem alteração dos serviços da Plataforma Vivaion.

## Gates restantes antes de remover a manutenção

1. **Dashboard de produção:** o BFF atualmente ligado à aba do Dashboard é explicitamente HML-only, valida o upstream HML e usa o caminho global `/api/conecta/admin/`. O VirtualHost de Dashboard aponta esse caminho para o BFF HML na porta 8093. É necessária uma implementação/release da Plataforma que crie o caminho de administração de produção com autenticação da sessão institucional, HMAC próprio e roteamento distinto, preservando a aba HML. O checkout local `/var/www/dashboard.vivaion.com.br` é o repositório Unyom e está sujo/desatualizado; não foi alterado. A release BFF implantada informa como origem `selladev1/plataforma-vivaion`, mas o SSH desta VPS não possui chave GitHub autorizada para esse repositório. Não reutilizar o BFF HML nem alterar a rota atual para apontar à produção.
2. **Eduzz produção:** o receptor do Conecta exige `X-Signature` HMAC e a relay atualmente instalada encaminha somente à API HML. Criar caminho/relay de produção ou fanout explicitamente testado, preservando o webhook atual. A credencial OAuth de leitura Eduzz usada por HML não deve ser compartilhada: o cliente implementa cache de um token ativo por aplicação e proíbe compartilhar o app entre HML e produção. Criar/autorizar uma aplicação OAuth de leitura exclusiva para produção. Não habilitar checkout nem fazer outra cobrança real até validar a rota de eventos e a conciliação.
3. **Student produção:** ligar a origem Student de produção somente com emissor, versão de consentimento, autorização do titular e backfill verificados no próprio Student. O sidecar HML não é origem de produção; não copiar dados acadêmicos para esta base sem consentimento e evento oficial assinado.
4. **Armazenamento e recuperação:** configurar cópia criptografada externa para banco e documentos privados, testar restauração completa e definir monitoração de espaço. A partição raiz estava em 90% de uso durante a preparação.
5. **Teste integrado final:** com as integrações anteriores ativas, testar conta sintética autorizada, e-mail, fluxo de perfil/documentos em quarentena, revisão humana via Dashboard produção, pagamento/webhook/reembolso e confirmação de ledger. A compra real já feita na HML não deve ser repetida.
6. **Corte:** só depois de os gates passarem, trocar o VirtualHost de `503` para os dois serviços de produção; validar externamente DNS/TLS, cookies, buscas, uploads, retorno do email, operações administrativas e rollback. O HML continua isolado.

## Segurança operacional

- `APP_ENV=production` aceita somente a origem HTTPS oficial; cookies Secure são obrigatórios e o mailer precisa estar configurado.
- O checkout Eduzz permanece fechado e nenhuma secret OAuth de escrita/retomada foi instalada. Pausa de assinatura continua assistida/manualmente confirmada.
- O `RequestLimiter` atual é por processo; a unidade de API usa um worker. Não escalar horizontalmente sem limiter compartilhado.
- Manter a página `503` até concluir os gates, para não receber cadastros reais sem revisão administrativa e conciliação financeira em produção.
