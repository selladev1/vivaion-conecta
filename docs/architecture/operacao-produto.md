# Operação do produto Conecta

## Ambientes e dados

A plataforma de produção e o Conecta HML são separados. Produto HML está na release `ab32747`, banco `vivaion_conecta_hml`, migration `0020_professional_docs`. A role de runtime permanece sem acesso a `unyomdb`. Administração HML está na release `a7e7d28` em `/admin-dashboard/`, com BFF separado. O processo `plataformaVivaion` foi conferido online, com zero reinícios.

Student HML está em stack Docker, tenant e banco sintéticos dedicados; worker habilitado somente nesse stack. Student e Dashboard de produção não foram alterados nem receberam flag de sincronização.

## Contas, e-mail e documentos

SMTP dedicado e outbox durável estão configurados; timer de envio e timer diário de avisos estão habilitados. Segredos, tokens e dados pessoais não devem aparecer em logs.

Uploads têm limite de 8 MB, ficam privados e em quarentena. `clamdscan` e ClamAV estão ativos. Cada arquivo tem uma categoria (diploma, registro profissional, título/habilitação ou outro). O candidato pode informar conselho, número, UF e qualificação; a equipe autorizada confere a documentação. A ferramenta não valida o conselho automaticamente nem publica perfil.

## Integração Student

A origem Student envia eventos mínimos assinados e deduplicáveis. Em HML, o worker está ligado com URL/segredo HML; no banco Conecta há 5 eventos Student processados e 1 ignorado (1 opt-in, 2 concessões, 2 revogações processadas, 1 concessão ignorada). Nenhum desses dados autoriza ligar o worker de produção. O evento de conclusão ainda precisa de validação de ponta a ponta.

## Cobrança

Checkout Appmax mensal de R$ 9,90 está implementado para sandbox, com tokenização do cartão no browser, tentativa vinculada à conta e reconciliação fail-closed. Faltam credenciais/identificadores sandbox; sem homologação não ativar cobrança real.

Carência comercial definida: 60 dias. Pausa/retomada da assinatura na Appmax durante os períodos gratuitos Student permanece por implementar. Eventos de chargeback, estorno e pedido ambíguo não devem conceder acesso.

## Evidência atual e limites

Em 15/11/2026: serviços HML de produto e painel ativos; rotas HTTPS locais `/`, `/profissional/rascunho`, `/admin-dashboard/` e `/admin-dashboard/conecta` retornaram 200; health do BFF respondeu `ok`; sem sessão, APIs protegidas recusam acesso. Migração 0020 aplicada. Não foram feitos testes com cartão real nem ativação comercial.

Antes de produção: concluir checkout sandbox, pausa/retomada, conclusão Student, matriz oficial de conselhos/documentos, revisão de privacidade e retenção, restauração de backups, monitoramento, suporte e piloto aprovado.
