#!/bin/sh
# Run directly when already unprivileged (k8s runAsNonRoot + fsGroup).
# In Docker Compose as root, fix top-level directory ownership only when needed
# (avoid slow recursive chown -R on every restart as media/backups grow).
set -eu
if [ "$(id -u)" = "0" ]; then
  zuid="$(id -u zivo)"
  zgid="$(id -g zivo)"
  for d in /data /app/harness/work /app/harness/agent; do
    mkdir -p "$d" 2>/dev/null || true
    owner="$(stat -c '%u' "$d" 2>/dev/null || echo '')"
    if [ "$owner" != "$zuid" ]; then
      chown "$zuid:$zgid" "$d" 2>/dev/null || true
    fi
  done
  exec setpriv --reuid="$zuid" --regid="$zgid" --clear-groups "$@"
fi
exec "$@"
