#!/usr/bin/env bash
# Start the FastAPI backend (uvicorn, hot reload) in the background for local
# development. The app runs on the HOST from backend/.venv; only PostgreSQL
# runs in Docker (scripts/db-start.sh).
#
# Reads .env at the repo root (POSTGRES_*, DATABASE_URL, SECRET_KEY, ...).
# DATABASE_URL defaults to the local Compose database built from POSTGRES_*.
#
# Usage: scripts/api-start.sh [port]     (default port: 8000, or $API_PORT)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/scripts/db-common.sh"   # load_env + compose_db_url (no docker calls)

PORT="${1:-${API_PORT:-8000}}"
PIDFILE="$ROOT/.api.pid"
LOG="$ROOT/.api.log"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Backend already running (pid $(cat "$PIDFILE")) at http://127.0.0.1:$PORT"
  exit 0
fi

export DATABASE_URL="${DATABASE_URL:-$(compose_db_url)}"
export SECRET_KEY="${SECRET_KEY:-dev-only-not-a-secret}"
# RESEND_API_KEY stays optional: without it, emails are skipped locally and
# reservations still succeed.

cd "$ROOT/backend"
# setsid detaches the server (and its reloader child) from this terminal so it
# keeps running after the script exits; --reload gives hot reload on code changes.
setsid .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --reload >"$LOG" 2>&1 < /dev/null &
echo $! > "$PIDFILE"

for _ in $(seq 1 60); do
  if curl -sf "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "Backend running at http://127.0.0.1:$PORT (pid $(cat "$PIDFILE"), log: $LOG, hot reload: on)"
    echo "Health:  curl -s http://127.0.0.1:$PORT/health"
    echo "Try it:  scripts/api-availability.sh"
    echo "Stop:    scripts/api-stop.sh"
    exit 0
  fi
  # bail out early if the process died (e.g. database not running)
  if ! kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    echo "Backend exited during startup; see $LOG" >&2
    rm -f "$PIDFILE"
    exit 1
  fi
  sleep 0.25
done
echo "Backend did not become healthy in time; see $LOG" >&2
exit 1
