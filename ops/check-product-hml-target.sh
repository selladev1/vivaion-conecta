#!/usr/bin/env bash
set -Eeuo pipefail

DOMAIN="conecta-hml.vivaion.com.br"
ORIGIN="https://${DOMAIN}"

if [[ "$#" -ne 0 ]]; then
  echo "Usage: check-product-hml-target.sh" >&2
  exit 2
fi

if ! probe="$(curl --silent --show-error --max-time 5 \
  --output /dev/null \
  --write-out '%{http_code}|%{url_effective}|%{redirect_url}' \
  --resolve "${DOMAIN}:443:127.0.0.1" \
  "${ORIGIN}/")"; then
  echo "HML preflight failed: local HTTPS vhost or TLS check failed." >&2
  exit 1
fi

IFS='|' read -r status effective_url redirect_url <<< "$probe"
if [[ "$status" != "200" || "$effective_url" != "${ORIGIN}/" || -n "$redirect_url" ]]; then
  printf 'HML preflight refused deployment (status=%s, destination=%s).\n' \
    "${status:-missing}" "${redirect_url:-${effective_url:-missing}}" >&2
  exit 1
fi

printf 'HML preflight passed for %s.\n' "$ORIGIN"
