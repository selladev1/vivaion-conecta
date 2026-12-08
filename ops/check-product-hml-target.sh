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

# The HML vhost intentionally sends anonymous root requests to its local login
# page. Accept only that exact same-host HTTPS redirect, then verify the target
# itself. Keep every other redirect (especially cross-host redirects) fail-closed.
if [[ "$status" == "302" && "$effective_url" == "${ORIGIN}/" && "$redirect_url" == "${ORIGIN}/Login" ]]; then
  if ! login_probe="$(curl --silent --show-error --max-time 5 \
    --output /dev/null \
    --write-out '%{http_code}|%{url_effective}|%{redirect_url}' \
    --resolve "${DOMAIN}:443:127.0.0.1" \
    "${ORIGIN}/Login")"; then
    echo "HML preflight failed: local HTTPS login route or TLS check failed." >&2
    exit 1
  fi
  IFS='|' read -r login_status login_effective_url login_redirect_url <<< "$login_probe"
  if [[ "$login_status" != "200" || "$login_effective_url" != "${ORIGIN}/Login" || -n "$login_redirect_url" ]]; then
    printf 'HML preflight refused deployment (login status=%s, destination=%s).\n' \
      "${login_status:-missing}" "${login_redirect_url:-${login_effective_url:-missing}}" >&2
    exit 1
  fi
elif [[ "$status" != "200" || "$effective_url" != "${ORIGIN}/" || -n "$redirect_url" ]]; then
  printf 'HML preflight refused deployment (status=%s, destination=%s).\n' \
    "${status:-missing}" "${redirect_url:-${effective_url:-missing}}" >&2
  exit 1
fi

printf 'HML preflight passed for %s.\n' "$ORIGIN"
