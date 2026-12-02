#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run this HML rollback command with sudo." >&2
  exit 2
fi
BACKUP_ID="${1:-}"
if [[ ! "$BACKUP_ID" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Usage: rollback-product-hml.sh <full-release-commit>" >&2
  exit 2
fi
REPO="/srv/vivaion-conecta/product-hml"
BACKUP_DIR="$REPO/rollback/$BACKUP_ID"
CURRENT="$REPO/current"
MANIFEST="$BACKUP_DIR/rollback-manifest.json"
DUMP="$BACKUP_DIR/database.dump"
if [[ ! -f "$MANIFEST" || ! -f "$DUMP" ]]; then
  echo "Verified HML rollback backup not found: $BACKUP_ID" >&2
  exit 2
fi
readarray -t META < <(python3 - "$MANIFEST" "$BACKUP_ID" <<'PYMETA'
import hashlib, json, pathlib, sys
path, expected = pathlib.Path(sys.argv[1]), sys.argv[2]
data = json.loads(path.read_text())
dump = path.parent / "database.dump"
if data.get("source_commit") != expected or data.get("database") != "vivaion_conecta_hml": raise SystemExit("rollback manifest target mismatch")
if data.get("dump_sha256") != hashlib.sha256(dump.read_bytes()).hexdigest(): raise SystemExit("rollback database checksum mismatch")
previous = pathlib.Path(data.get("previous_release", ""))
root = pathlib.Path("/srv/vivaion-conecta/product-hml/releases")
if not previous.is_absolute() or previous.parent != root or not previous.is_dir() or not __import__("re").fullmatch(r"[0-9a-f]{7}", previous.name): raise SystemExit("previous HML release path rejected")
print(previous)
print("1" if data.get("api_was_active") else "0")
print("1" if data.get("web_was_active") else "0")
PYMETA
)
PREVIOUS="${META[0]:-}"
API_WAS_ACTIVE="${META[1]:-}"
WEB_WAS_ACTIVE="${META[2]:-}"
if [[ -z "$PREVIOUS" || ! "$API_WAS_ACTIVE" =~ ^[01]$ || ! "$WEB_WAS_ACTIVE" =~ ^[01]$ ]]; then echo "Rollback manifest is invalid." >&2; exit 2; fi
systemctl stop vivaion-conecta-product-hml-api.service vivaion-conecta-product-hml-web.service || true
sudo -u postgres psql -d postgres -v ON_ERROR_STOP=1 -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='vivaion_conecta_hml' AND pid <> pg_backend_pid()" >/dev/null
sudo -u postgres pg_restore --clean --if-exists --create --exit-on-error --dbname=postgres "$DUMP"
ln -s "$PREVIOUS" "$REPO/current.rollback"
mv -Tf "$REPO/current.rollback" "$CURRENT"
if [[ "$API_WAS_ACTIVE" -eq 1 ]]; then systemctl start vivaion-conecta-product-hml-api.service; fi
if [[ "$WEB_WAS_ACTIVE" -eq 1 ]]; then systemctl start vivaion-conecta-product-hml-web.service; fi
sudo -u postgres psql -d vivaion_conecta_hml -v ON_ERROR_STOP=1 -Atc 'SELECT 1' >/dev/null
if [[ "$API_WAS_ACTIVE" -eq 1 || "$WEB_WAS_ACTIVE" -eq 1 ]]; then
  for attempt in $(seq 1 30); do
    api=skipped; ready=skipped; web=skipped
    if [[ "$API_WAS_ACTIVE" -eq 1 ]]; then
      api="$(curl --max-time 3 -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8089/api/v1/healthz || true)"
      ready="$(curl --max-time 3 -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8089/api/v1/readyz || true)"
    fi
    if [[ "$WEB_WAS_ACTIVE" -eq 1 ]]; then
      web="$(curl --max-time 3 -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8087/ || true)"
    fi
    if { [[ "$API_WAS_ACTIVE" -eq 0 ]] || [[ "$api" == 200 && "$ready" == 200 ]]; } && { [[ "$WEB_WAS_ACTIVE" -eq 0 ]] || [[ "$web" == 200 ]]; }; then break; fi
    sleep 1
  done
  if { [[ "$API_WAS_ACTIVE" -eq 1 ]] && [[ "$api" != 200 || "$ready" != 200 ]]; } || { [[ "$WEB_WAS_ACTIVE" -eq 1 ]] && [[ "$web" != 200 ]]; }; then
    echo "Rollback restored files/database, but HML health failed (api=$api ready=$ready web=$web)." >&2
    exit 1
  fi
fi
printf 'HML rollback complete: release=%s database=vivaion_conecta_hml backup=%s. HML scheduler/egress timers were not enabled.\n' "$(basename "$PREVIOUS")" "$BACKUP_ID"
