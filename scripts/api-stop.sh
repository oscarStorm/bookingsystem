#!/usr/bin/env bash
# Stop the backend started by scripts/api-start.sh. Usage: scripts/api-stop.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIDFILE="$ROOT/.api.pid"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  kill "$(cat "$PIDFILE")"
  echo "Backend stopped (pid $(cat "$PIDFILE"))."
else
  echo "Backend was not running."
fi
rm -f "$PIDFILE"
