# Identity pilot HML configuration

The R195 source snapshot is the base for this candidate. Keep this overlay
disabled until an operator has created the exact issuer+subject link for the
synthetic pilot account and recorded its rollback procedure.

```dotenv
VIVAION_OIDC_ENABLED=1
VIVAION_IDENTITY_ISSUER=https://conecta-hml.vivaion.com.br/identity
VIVAION_OIDC_REDIRECT_URI=https://conecta-hml.vivaion.com.br/api/v1/auth/vivaion/callback
VIVAION_OIDC_POST_LOGOUT_REDIRECT_URI=https://conecta-hml.vivaion.com.br/api/v1/auth/vivaion/logout-callback
VIVAION_OIDC_CPF_MATCH_ENABLED=0
VIVAION_OIDC_AUTO_PROVISION_ENABLED=0
```

Supply `VIVAION_OIDC_CLIENT_ID`, `VIVAION_OIDC_CLIENT_SECRET`, and
`VIVAION_OIDC_FLOW_SECRET` from the protected HML service configuration; never
put those values in this file. With these flags, login succeeds only for an
existing exact `(issuer, subject)` link, after validated issuer, audience,
verified email, and explicit OIDC consent. No CPF claim is required for that
exact link. An unlinked identity is rejected without database writes. Account
creation requires both flags to be explicitly enabled and a verified
issuer-signed CPF-match fingerprint; raw CPF is not accepted or stored.

This is an example only. It does not configure or activate HML services.
