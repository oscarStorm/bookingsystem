#!/usr/bin/env bash
# Stop the backend started by scripts/api-start.sh — including the uvicorn
# reloader child process (we kill the whole process group created by setsid).
# Usage: scripts/api-stop.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIDFILE="$ROOT/.api.pid"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  PID="$(cat "$PIDFILE")"
  # setsid made $PID a process-group leader, so -PID hits uvicorn + reloader child.
  kill -- "-$PID" 2>/dev/null || kill "$PID"
  for _ in $(seq 1 20); do
    kill -0 "$PID" 2>/dev/null || break
    sleep 0.25
  done
  if kill -0 "$PID" 2>/dev/null; then
    kill -9 -- "-$PID" 2>/dev/null || kill -9 "$PID" 2>/dev/null || true
  fi
  echo "Backend stopped (pid $PID and its reloader children)."
else
  echo "Backend was not running."
fi
rm -f "$PIDFILE"
