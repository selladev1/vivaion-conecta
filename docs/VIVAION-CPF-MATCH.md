# Vinculação de CPF entre Vivaion Identity e Conecta

A integração OIDC requer `VIVAION_OIDC_CPF_MATCH_ENABLED=1` no Conecta e `cpf_match_enabled: true` no registro correspondente do Identity. O código recusa iniciar o OIDC se o gate local estiver desligado e pede o escopo explícito `vivaion_cpf_match`; o Identity só emite o HMAC depois de consentimento. Sem CPF verificado/fingerprint válido, a operação falha fechada.

O fluxo OIDC do Conecta solicita `openid email vivaion_cpf_match`. A tela de consentimento do Identity informa que o Conecta receberá um fingerprint HMAC para localizar uma conta Conecta existente. O CPF em texto puro não é incluído no ID token nem no userinfo.

## Chaves e configuração

- O cliente OIDC Conecta no Identity precisa de `cpf_match_enabled: true`; essa autorização limita a emissão da claim ao cliente registrado.
- A chave `fingerprint_key` do matcher `conecta` no Identity deve corresponder a `VIVAION_CPF_MATCH_HMAC_KEY` no Conecta. A chave é exclusiva do par Identity↔Conecta, diferente das chaves de Área e Student, e tem pelo menos 32 bytes aleatórios. Não reutilizar `IDENTITY_CPF_HMAC_KEY` nem `VIVAION_WEBHOOK_SECRET`.
- O fingerprint é HMAC-SHA256 do domínio `vivaion-cpf-match:v1:` seguido do CPF normalizado em 11 dígitos; cada produto usa um fingerprint diferente. A coluna `accounts.cpf_match_fingerprint` tem índice único e permite o vínculo sob transação e lock por subject/CPF. Se e-mail e fingerprint apontarem para contas diferentes, o callback falha fechado.
- Uma identidade aprovada pode provisionar uma conta Conecta vazia quando não houver conta correspondente, somente com `VIVAION_OIDC_AUTO_PROVISION_ENABLED=1`, `VIVAION_OIDC_CPF_MATCH_ENABLED=1`, `VIVAION_IDENTITY_CPF_MATCH_INDEX_READY=1` e a claim HMAC verificada. Se o índice não estiver pronto, o serviço recusa iniciar com auto-provisionamento ligado ou rejeita o cadastro sem gravar. O callback não cria perfil profissional nem concede benefício e não copia a senha do Identity; o acesso segue a sessão SSO.

## Contas Conecta anteriores

O fingerprint HMAC antigo do Conecta usa outra chave e separação de domínio; não é possível convertê-lo para o fingerprint de correspondência. Contas antigas devem iniciar a vinculação no painel da conta e autenticar a identidade Vivaion com consentimento. O callback vincula somente a conta local ainda autenticada e preenche o fingerprint pairwise a partir da claim assinada e verificada pelo Identity. O fingerprint legado usado em cobrança ou avaliação não prova titularidade do CPF e nunca pode ser convertido ou copiado para o índice pairwise a partir de um formulário local. O perfil profissional não pede CPF nem grava uma impressão enviada manualmente; quando o fluxo OIDC estiver indisponível, o painel informa isso e não cria vínculo.

A migration `0044_cpf_match_fingerprint` só adiciona uma coluna nullable e uma restrição unique. Não faz backfill, não muda contas e pode permanecer aplicada após rollback do código.


## Matcher privado do Conecta

O endpoint `POST /api/v1/internal/identity/cpf-match` aceita somente corpo HMAC assinado pelo Identity, com timestamp de até 60 segundos, issuer exato e fingerprint pairwise. Ele retorna somente um dos estados limitados pelo contrato e nunca cria vínculo: se encontrar uma conta existente, responde `requires_auth` para exigir sessão Conecta e aprovação explícita. Se alguma conta ativa com fingerprint legado ainda não tiver o índice pairwise, responde 503.

`VIVAION_IDENTITY_CPF_MATCH_INDEX_READY` permanece `0` até que a cobertura das contas existentes seja verificada. O segredo de assinatura `VIVAION_IDENTITY_CPF_MATCH_SECRET` é exclusivo da comunicação servidor-servidor Identity↔Conecta e é diferente da chave pairwise `VIVAION_CPF_MATCH_HMAC_KEY`. Não reutilize `VIVAION_WEBHOOK_SECRET` nem chaves de outros produtos.
