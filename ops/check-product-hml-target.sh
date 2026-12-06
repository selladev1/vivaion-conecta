#!/usr/bin/env bash
set -Eeuo pipefail

DOMAIN="conecta-hml.vivaion.com.br"
ORIGIN="https://${DOMAIN}"

if [[ "$#" -ne 0 ]]; then
  echo "Usage: check-product-hml-target.sh" >&2
  exit 2
fi

probe_url() {
  local path=$1
  curl --silent --show-error --max-time 5 \
    --output /dev/null \
    --write-out '%{http_code}|%{url_effective}|%{redirect_url}' \
    --resolve "${DOMAIN}:443:127.0.0.1" \
    "${ORIGIN}${path}"
}

if ! probe="$(probe_url "/")"; then
  echo "HML preflight failed: local HTTPS vhost or TLS check failed." >&2
  exit 1
fi

IFS='|' read -r status effective_url redirect_url <<< "$probe"
if [[ "$effective_url" != "${ORIGIN}/" || \
      ( "$status" != "200" && ! ( "$status" == "302" && "$redirect_url" == "${ORIGIN}/Login" ) ) ]]; then
  printf 'HML preflight refused deployment (status=%s, destination=%s).\n' \
    "${status:-missing}" "${redirect_url:-${effective_url:-missing}}" >&2
  exit 1
fi

for path in "/Login" "/conecta/" "/api/v1/healthz" "/api/v1/readyz"; do
  if ! probe="$(probe_url "$path")"; then
    echo "HML preflight failed: local HTTPS route $path is unreachable." >&2
    exit 1
  fi
  IFS='|' read -r status effective_url redirect_url <<< "$probe"
  if [[ "$status" != "200" || "$effective_url" != "${ORIGIN}${path}" || -n "$redirect_url" ]]; then
    printf 'HML preflight refused deployment (path=%s, status=%s, destination=%s).\n' \
      "$path" "${status:-missing}" "${redirect_url:-${effective_url:-missing}}" >&2
    exit 1
  fi
done

printf 'HML preflight passed for %s (same-host login redirect; Area, Conecta and API routes healthy).\n' "$ORIGIN"
