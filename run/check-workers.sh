#!/usr/bin/env bash
# Distributed mode: makes sure every worker answers before the test starts, so a dead
# worker fails fast instead of quietly giving you a smaller test than you asked for.
set -uo pipefail

bad=0
while IFS= read -r w; do
  [ -z "$w" ] && continue
  host="${w%%:*}"
  port="${w##*:}"
  [ "$port" = "$w" ] && port=1099
  if timeout 5 bash -c "exec 3<>/dev/tcp/$host/$port" 2> /dev/null; then
    echo "✓ $host:$port"
  else
    echo "::error::Can't reach JMeter worker $host:$port from this runner"
    bad=1
  fi
done < <(printf '%s\n' "$WORKERS" | tr ',' '\n' | tr -d ' \r\t')
exit $bad
