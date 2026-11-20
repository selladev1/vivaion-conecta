# Operação do produto Conecta

> Registro de uma etapa anterior. As referências a releases, contadores e HML abaixo não foram revalidadas em 20/11/2026. Para continuar, use [o roteiro atual](../HOMOLOGACAO_E_MIGRACAO_CONECTA.md) e o relatório do workspace.

## Ambientes e dados

A plataforma de produção e o Conecta HML são separados. Produto HML está na release `fa6cbbb`, banco `vivaion_conecta_hml`, migration `0021_subscription_ops`. A role de runtime permanece sem acesso a `unyomdb`. Administração HML está na release `37af418` em `/admin-dashboard/`, com BFF separado e fila administrativa de sincronização de assinaturas. O processo `plataformaVivaion` foi conferido online, com zero reinícios.

Student HML está em stack Docker, tenant e banco sintéticos dedicados; worker habilitado somente nesse stack. Student e Dashboard de produção não foram alterados nem receberam flag de sincronização.

## Contas, e-mail e documentos

SMTP dedicado e outbox durável estão configurados; timer de envio e timer diário de avisos estão habilitados. Segredos, tokens e dados pessoais não devem aparecer em logs.

Uploads têm limite de 8 MB, ficam privados e em quarentena. `clamdscan` e ClamAV estão ativos. Cada arquivo tem uma categoria (diploma, registro profissional, título/habilitação ou outro). O candidato pode informar conselho, número, UF e qualificação; a equipe autorizada confere a documentação. A ferramenta não valida o conselho automaticamente nem publica perfil.

## Integração Student

A origem Student envia eventos mínimos assinados e deduplicáveis. Em HML, o worker está ligado com URL/segredo HML; no banco Conecta há 5 eventos Student processados e 1 ignorado (1 opt-in, 2 concessões, 2 revogações processadas, 1 concessão ignorada). Nenhum desses dados autoriza ligar o worker de produção. O evento de conclusão ainda precisa de validação de ponta a ponta.

## Cobrança

Checkout Appmax mensal de R$ 9,90 está implementado para sandbox, com tokenização do cartão no browser, tentativa vinculada à conta e reconciliação fail-closed. Faltam credenciais/identificadores sandbox; sem homologação não ativar cobrança real.

Carência comercial definida: 60 dias. A fila transacional e o timer de pausa/retomada durante os períodos gratuitos Student estão instalados. A chamada ao provedor está desativada até receber credenciais e escopos sandbox e homologar a pausa, extensão, retomada e falhas. Eventos de chargeback, estorno e pedido ambíguo não devem conceder acesso.

## Evidência atual e limites

Em 15/11/2026: serviços HML de produto e painel ativos; rotas HTTPS locais `/`, `/profissional/rascunho`, `/admin-dashboard/` e `/admin-dashboard/conecta` retornaram 200; health do BFF respondeu `ok`; sem sessão, APIs protegidas recusam acesso. Migração 0021 aplicada. Não foram feitos testes com cartão real nem ativação comercial.

Antes de produção: concluir checkout sandbox, homologar a pausa/retomada já instalada, validar conclusão Student, matriz oficial de conselhos/documentos, revisão de privacidade e retenção, restauração de backups, monitoramento, suporte e piloto aprovado.
