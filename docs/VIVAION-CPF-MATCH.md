# Vinculação de CPF entre Vivaion Identity e Conecta

O fluxo OIDC do Conecta solicita `openid email vivaion_cpf_match`. A tela de consentimento do Identity informa que o Conecta receberá um fingerprint HMAC para localizar uma conta Conecta existente. O CPF em texto puro não é incluído no ID token nem no userinfo.

## Chaves e configuração

- O cliente OIDC Conecta no Identity precisa de `cpf_match_enabled: true`; essa autorização limita a emissão da claim ao cliente registrado.
- `IDENTITY_CPF_MATCH_HMAC_KEY` no Identity e `VIVAION_CPF_MATCH_HMAC_KEY` no Conecta devem conter o mesmo valor dedicado de HMAC e ter pelo menos 32 caracteres. Não reutilizar `IDENTITY_CPF_HMAC_KEY` nem `VIVAION_WEBHOOK_SECRET`.
- O fingerprint é HMAC-SHA256 do CPF normalizado em 11 dígitos. A coluna `accounts.cpf_match_fingerprint` tem índice único e permite o vínculo sob transação e lock por subject/CPF. Se e-mail e fingerprint apontarem para contas diferentes, o callback falha fechado.
- Uma identidade aprovada pode provisionar uma conta Conecta vazia quando não houver conta correspondente. O callback não cria perfil profissional e não copia a senha do Identity; o acesso segue a sessão SSO.

## Contas Conecta anteriores

O fingerprint HMAC antigo do Conecta usa outra chave e separação de domínio; não é possível convertê-lo para o fingerprint de correspondência. Contas antigas devem iniciar a vinculação no painel da conta e autenticar a identidade Vivaion com consentimento. O perfil profissional não pede CPF nem grava uma impressão enviada manualmente; quando o fluxo OIDC estiver indisponível, o painel informa isso e não cria vínculo.

A migration `0044_cpf_match_fingerprint` só adiciona uma coluna nullable e uma restrição unique. Não faz backfill, não muda contas e pode permanecer aplicada após rollback do código.
