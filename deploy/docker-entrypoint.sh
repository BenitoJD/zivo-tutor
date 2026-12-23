#!/bin/sh
# Drop to the unprivileged zivo user after fixing ownership of mounted volumes.
set -eu
if [ "$(id -u)" = "0" ]; then
  mkdir -p /data /app/harness/work /app/harness/agent 2>/dev/null || true
  chown -R zivo:zivo /data /app/harness/work /app/harness/agent 2>/dev/null || true
  exec setpriv --reuid="$(id -u zivo)" --regid="$(id -g zivo)" --clear-groups "$@"
fi
exec "$@"
