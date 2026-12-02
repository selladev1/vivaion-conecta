#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run this HML release command with sudo." >&2
  exit 2
fi
SOURCE_DIR="${1:-}"
if [[ -z "$SOURCE_DIR" ]]; then
  echo "Usage: deploy-product-hml.sh /srv/vivaion-dev/worktrees/<clean-branch>" >&2
  exit 2
fi
SOURCE_DIR="$(realpath "$SOURCE_DIR")"
case "$SOURCE_DIR" in
  /srv/vivaion-dev/worktrees/*) ;;
  *) echo "Source must be an isolated development worktree." >&2; exit 2 ;;
esac
REPO="/srv/vivaion-conecta/product-hml"
RELEASES="$REPO/releases"
CURRENT="$REPO/current"
SHORT_SHA="$(sudo -u vscdev git -C "$SOURCE_DIR" rev-parse --short=7 HEAD)"
FULL_SHA="$(sudo -u vscdev git -C "$SOURCE_DIR" rev-parse HEAD)"
if [[ -n "$(sudo -u vscdev git -C "$SOURCE_DIR" status --porcelain)" ]]; then
  echo "Source worktree must be clean before release." >&2
  exit 2
fi
# Refuse an HML vhost that is unavailable, has invalid TLS, or redirects elsewhere.
# This must precede frontend builds, source-tree changes, staging, migrations and unit installs.
"$SOURCE_DIR/ops/check-product-hml-target.sh"
TARGET="$RELEASES/$SHORT_SHA"
if [[ -e "$TARGET" ]]; then
  echo "Release directory already exists: $SHORT_SHA" >&2
  exit 2
fi
PREVIOUS="$(readlink -f "$CURRENT")"
if [[ ! -x "$PREVIOUS/venv/bin/python" ]]; then
  echo "Current HML release has no usable Python environment." >&2
  exit 2
fi
NODE_DEPS="/srv/vivaion-dev/repositories/vivaion-conecta-product/web/node_modules"
MATCHING_LOCK="/srv/vivaion-dev/repositories/vivaion-conecta-product/web/package-lock.json"
if [[ ! -d "$NODE_DEPS" ]] || ! cmp -s "$SOURCE_DIR/web/package-lock.json" "$MATCHING_LOCK"; then
  NODE_DEPS="/srv/vivaion-dev/worktrees/v2/conecta-release-chat-20261121/web/node_modules"
  MATCHING_LOCK="/srv/vivaion-dev/worktrees/v2/conecta-release-chat-20261121/web/package-lock.json"
fi
LINKED_DEPS=0
if [[ ! -e "$SOURCE_DIR/web/node_modules" ]]; then
  if [[ ! -d "$NODE_DEPS" ]] || ! cmp -s "$SOURCE_DIR/web/package-lock.json" "$MATCHING_LOCK"; then
    echo "No matching offline frontend dependencies are available." >&2
    exit 2
  fi
  sudo -u vscdev ln -s "$NODE_DEPS" "$SOURCE_DIR/web/node_modules"
  LINKED_DEPS=1
fi
STAGING="$RELEASES/.staging-$SHORT_SHA-$$"
SWITCHED=0
RELEASE_CREATED=0
cleanup() {
  status=$?
  if [[ "$LINKED_DEPS" -eq 1 ]]; then sudo -u vscdev rm -f "$SOURCE_DIR/web/node_modules" || true; fi
  if [[ -d "$STAGING" ]]; then rm -rf "$STAGING"; fi
  if [[ "$status" -ne 0 && "$SWITCHED" -eq 1 ]]; then
    trap - ERR
    systemctl disable --now conecta-product-hml-email-outbox.timer conecta-product-hml-benefit-reminders.timer conecta-product-hml-subscription-sync.timer >/dev/null 2>&1 || true
    ln -s "$PREVIOUS" "$REPO/current.rollback"
    mv -Tf "$REPO/current.rollback" "$CURRENT"
    systemctl restart vivaion-conecta-product-hml-api.service vivaion-conecta-product-hml-web.service || true
    echo "HML activation rolled back to $(basename "$PREVIOUS")." >&2
  elif [[ "$status" -ne 0 && "$RELEASE_CREATED" -eq 1 ]]; then
    rm -rf "$TARGET"
  fi
  exit "$status"
}
trap cleanup EXIT
sudo -u vscdev bash -lc "cd '$SOURCE_DIR/web' && npm run check && npm run build"
sudo -u vscdev "$PREVIOUS/venv/bin/python" "$SOURCE_DIR/tools/stamp_frontend_build.py" "$FULL_SHA"
mkdir -m 0755 "$STAGING"
sudo -u vscdev git -C "$SOURCE_DIR" archive --format=tar HEAD | tar -xf - -C "$STAGING"
STAMP="$SOURCE_DIR/web/build/deployment-stamp.json"
if ! python3 - "$STAMP" "$FULL_SHA" <<'PYSTAMP'
import hashlib, json, pathlib, sys
stamp_path, expected = pathlib.Path(sys.argv[1]), sys.argv[2]
data = json.loads(stamp_path.read_text())
entry = stamp_path.parent / "index.js"
if data.get("source_commit") != expected or data.get("entry_sha256") != hashlib.sha256(entry.read_bytes()).hexdigest():
    raise SystemExit(1)
PYSTAMP
then
  echo "Frontend build stamp does not match source commit." >&2
  exit 2
fi
mkdir -p "$STAGING/web/build"
cp -a "$SOURCE_DIR/web/build/." "$STAGING/web/build/"
ln -s "$(readlink -f "$PREVIOUS/venv")" "$STAGING/venv"
if [[ ! -s "$STAGING/web/build/index.js" || ! -f "$STAGING/alembic/versions/0013_account_benefit_notifications.py" || ! -f "$STAGING/ops/conecta-product-hml-benefit-reminders.service" || ! -f "$STAGING/ops/conecta-product-hml-benefit-reminders.timer" || ! -f "$STAGING/ops/conecta-product-hml-subscription-sync.service" || ! -f "$STAGING/ops/conecta-product-hml-subscription-sync.timer" ]]; then
  echo "Release payload is incomplete." >&2
  exit 2
fi
python3 - "$STAGING" "$FULL_SHA" <<'PYMANIFEST'
import hashlib, json, pathlib, sys
root, commit = pathlib.Path(sys.argv[1]), sys.argv[2]
files = []
for path in sorted(root.rglob("*")):
    if path.is_file() and path.name != "release-manifest.json":
        files.append({"path": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
(root / "release-manifest.json").write_text(json.dumps({"schema_version": 1, "source_commit": commit, "files": files}, sort_keys=True) + "\n")
PYMANIFEST
chown -R root:root "$STAGING"
find "$STAGING" -type d -exec chmod 755 {} +
find "$STAGING" -type f -exec chmod 644 {} +
mv "$STAGING" "$TARGET"
RELEASE_CREATED=1
# Migrations run as the database owner on an explicitly named isolated HML database.
sudo -u postgres env CONECTA_DATABASE_URL='postgresql+psycopg:///vivaion_conecta_hml?host=/var/run/postgresql' \
  bash -c "cd \"$TARGET\" && ./venv/bin/alembic -c alembic.ini upgrade head"
install -o root -g root -m 0644 "$TARGET/ops/conecta-product-hml-email-outbox.service" /etc/systemd/system/conecta-product-hml-email-outbox.service
install -o root -g root -m 0644 "$TARGET/ops/conecta-product-hml-email-outbox.timer" /etc/systemd/system/conecta-product-hml-email-outbox.timer
install -o root -g root -m 0644 "$TARGET/ops/conecta-product-hml-benefit-reminders.service" /etc/systemd/system/conecta-product-hml-benefit-reminders.service
install -o root -g root -m 0644 "$TARGET/ops/conecta-product-hml-benefit-reminders.timer" /etc/systemd/system/conecta-product-hml-benefit-reminders.timer
install -o root -g root -m 0644 "$TARGET/ops/conecta-product-hml-subscription-sync.service" /etc/systemd/system/conecta-product-hml-subscription-sync.service
install -o root -g root -m 0644 "$TARGET/ops/conecta-product-hml-subscription-sync.timer" /etc/systemd/system/conecta-product-hml-subscription-sync.timer
install -o root -g root -m 0644 "$TARGET/ops/vivaion-conecta-product-hml-eduzz-egress.service" /etc/systemd/system/vivaion-conecta-product-hml-eduzz-egress.service
install -o root -g root -m 0644 "$TARGET/ops/vivaion-conecta-product-hml-eduzz-egress.timer" /etc/systemd/system/vivaion-conecta-product-hml-eduzz-egress.timer
systemctl daemon-reload
ln -s "$TARGET" "$REPO/current.next"
mv -Tf "$REPO/current.next" "$CURRENT"
SWITCHED=1
systemctl enable --now vivaion-conecta-product-hml-eduzz-egress.timer
systemctl start vivaion-conecta-product-hml-eduzz-egress.service
systemctl restart vivaion-conecta-product-hml-api.service vivaion-conecta-product-hml-web.service
systemctl enable --now conecta-product-hml-email-outbox.timer conecta-product-hml-benefit-reminders.timer conecta-product-hml-subscription-sync.timer
for attempt in $(seq 1 30); do
  api="$(curl --max-time 3 -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8089/api/v1/healthz || true)"
  ready="$(curl --max-time 3 -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8089/api/v1/readyz || true)"
  web="$(curl --max-time 3 -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8087/ || true)"
  protected="$(curl --max-time 3 -sS -o /dev/null -w '%{http_code}' http://127.0.0.1:8089/api/v1/professionals/status || true)"
  vhost="$(curl --max-time 3 -k -sS --resolve conecta-hml.vivaion.com.br:443:127.0.0.1 -o /dev/null -w '%{http_code}' https://conecta-hml.vivaion.com.br/ || true)"
  if [[ "$api" == 200 && "$ready" == 200 && "$web" == 200 && "$protected" == 401 && "$vhost" == 200 ]]; then break; fi
  sleep 1
done
if [[ "${api:-}" != 200 || "${ready:-}" != 200 || "${web:-}" != 200 || "${protected:-}" != 401 || "${vhost:-}" != 200 ]]; then
  echo "HML health check failed (api=$api ready=$ready web=$web protected=$protected vhost=$vhost)." >&2
  exit 1
fi
systemctl start conecta-product-hml-email-outbox.service
systemctl is-active --quiet vivaion-conecta-product-hml-api.service
systemctl is-active --quiet vivaion-conecta-product-hml-web.service
systemctl is-active --quiet vivaion-conecta-product-hml-eduzz-egress.timer
printf 'HML release %s active; migration and health checks passed.\n' "$SHORT_SHA"
trap - EXIT
if [[ "$LINKED_DEPS" -eq 1 ]]; then sudo -u vscdev rm -f "$SOURCE_DIR/web/node_modules"; fi
