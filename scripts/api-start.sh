#!/usr/bin/env bash
# Start the FastAPI backend (uvicorn) in the background for local development.
# Reads .env at the repo root (DATABASE_URL, SECRET_KEY, ...); the local dev
# database must be running first: scripts/db-start.sh
#
# Usage: scripts/api-start.sh [port]     (default port: 8000, or $API_PORT)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${API_PORT:-8000}}"
PIDFILE="$ROOT/.api.pid"
LOG="$ROOT/.api.log"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Backend already running (pid $(cat "$PIDFILE")) at http://127.0.0.1:$PORT"
  exit 0
fi

if [ -f "$ROOT/.env" ]; then set -a; . "$ROOT/.env"; set +a; fi
export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://postgres@localhost:5432/bookingsystem}"
export SECRET_KEY="${SECRET_KEY:-dev-only-not-a-secret}"

cd "$ROOT/backend"
# setsid detaches the server from this terminal so it keeps running after the script exits
setsid .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$PORT" >"$LOG" 2>&1 < /dev/null &
echo $! > "$PIDFILE"

for _ in $(seq 1 40); do
  if curl -sf "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "Backend running at http://127.0.0.1:$PORT (pid $(cat "$PIDFILE"), log: $LOG)"
    echo "Health:  curl -s http://127.0.0.1:$PORT/health"
    echo "Try it:  scripts/api-availability.sh"
    echo "Stop:    scripts/api-stop.sh"
    exit 0
  fi
  sleep 0.25
done
echo "Backend did not become healthy in time; see $LOG" >&2
exit 1
