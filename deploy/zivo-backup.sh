#!/usr/bin/env bash
# Daily logical PostgreSQL + Pi-session backup for the Zivo stack (run as root via cron).
set -euo pipefail
umask 077
ENV_FILE="${ZIVO_ENV_FILE:-/opt/zivo/.env}"
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi
BACKUP_DIR="${ZIVO_BACKUP_DIR:-/opt/zivo/backups}"
POSTGRES_USER="${POSTGRES_USER:-zivo}"
POSTGRES_DB="${POSTGRES_DB:-zivo_tutor}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
TMP_DB="$(mktemp "$BACKUP_DIR/.zivo-$STAMP-db.XXXXXX")"
TMP_WORK="$(mktemp "$BACKUP_DIR/.zivo-$STAMP-work.XXXXXX")"
cleanup() { rm -f "$TMP_DB" "$TMP_WORK"; }
trap cleanup EXIT
docker exec zivo-postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$TMP_DB"
# Pi session transcripts and work state live in the app's zivo_work volume.
# A deploy can briefly leave zivo-app created but not running; skip the work tar
# in that state instead of failing the database backup.
if [ "$(docker inspect -f '{{.State.Running}}' zivo-app 2>/dev/null || true)" = "true" ]; then
  docker exec zivo-app tar -C /app/harness/work -czf - . > "$TMP_WORK"
else
  : > "$TMP_WORK"
fi
mv "$TMP_DB" "$BACKUP_DIR/zivo-$STAMP.dump"
mv "$TMP_WORK" "$BACKUP_DIR/zivo-$STAMP.work.tgz"
trap - EXIT
find "$BACKUP_DIR" -type f \( -name 'zivo-*.dump' -o -name 'zivo-*.work.tgz' \) -mtime +14 -delete
echo "zivo backup ok: $BACKUP_DIR/zivo-$STAMP.dump (+ work.tgz)"
