#!/usr/bin/env bash
# Stop the Vite dev server started by scripts/frontend-start.sh (the whole
# process group created by setsid, so child processes are stopped too).
# Usage: scripts/frontend-stop.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIDFILE="$ROOT/.frontend.pid"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  PID="$(cat "$PIDFILE")"
  kill -- "-$PID" 2>/dev/null || kill "$PID"
  for _ in $(seq 1 20); do
    kill -0 "$PID" 2>/dev/null || break
    sleep 0.25
  done
  if kill -0 "$PID" 2>/dev/null; then
    kill -9 -- "-$PID" 2>/dev/null || kill -9 "$PID" 2>/dev/null || true
  fi
  echo "Frontend dev server stopped (pid $PID and its children)."
else
  echo "Frontend dev server was not running."
fi
rm -f "$PIDFILE"
