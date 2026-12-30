#!/bin/sh
# Run directly when already unprivileged (k8s runAsNonRoot + fsGroup).
# In Docker Compose as root, fix directory ownership when needed. A one-time
# recursive migration under /data upgrades volumes created by older images with
# a different zivo UID; steady-state restarts only check top-level directories.
set -eu
if [ "$(id -u)" = "0" ]; then
  zuid="$(id -u zivo)"
  zgid="$(id -g zivo)"
  marker="/data/.zivo-uid-${zuid}"
  migrate=0
  for d in /data /app/harness/work /app/harness/agent; do
    mkdir -p "$d" 2>/dev/null || true
    owner="$(stat -c '%u' "$d" 2>/dev/null || echo '')"
    if [ "$owner" != "$zuid" ]; then
      migrate=1
    fi
  done
  if [ ! -e "$marker" ]; then
    migrate=1
  fi
  if [ "$migrate" = "1" ]; then
    for d in /data /app/harness/work /app/harness/agent; do
      if [ -d "$d" ]; then
        chown -R "$zuid:$zgid" "$d" 2>/dev/null || true
      fi
    done
    if touch "$marker" 2>/dev/null; then
      chown "$zuid:$zgid" "$marker" 2>/dev/null || true
    fi
  fi
  exec setpriv --reuid="$zuid" --regid="$zgid" --clear-groups "$@"
fi
exec "$@"
