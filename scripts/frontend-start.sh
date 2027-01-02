#!/usr/bin/env bash
# Start the customer SPA dev server (Vite, hot reload) in the background.
# Vite serves the SPA on 127.0.0.1:$FRONTEND_PORT (default 5173) and proxies
# /api to the FastAPI backend on 127.0.0.1:$API_PORT (default 8000), so the
# app talks to the real backend with relative API paths — exactly how the
# production build is served same-origin by FastAPI.
#
# First run: `npm ci` installs the committed lockfile (run once manually or
# let this script do it when node_modules is missing).
#
# Usage: scripts/frontend-start.sh [port]     (default port: 5173, or $FRONTEND_PORT)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/scripts/db-common.sh"   # load_env (FRONTEND_PORT, API_PORT from .env)

PORT="${1:-${FRONTEND_PORT:-5173}}"
API_PORT="${API_PORT:-8000}"
PIDFILE="$ROOT/.frontend.pid"
LOG="$ROOT/.frontend.log"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Frontend dev server already running (pid $(cat "$PIDFILE")) at http://127.0.0.1:$PORT"
  exit 0
fi

cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  echo "Installing frontend dependencies (npm ci, committed lockfile)…"
  npm ci --no-audit --no-fund
fi

# Check for a port conflict up front with a clear message.
if curl -sf "http://127.0.0.1:$PORT/" >/dev/null 2>&1; then
  echo "Port $PORT is already in use by another process — stop it or pass another port: scripts/frontend-start.sh <port>" >&2
  exit 1
fi

# setsid detaches Vite from this terminal so it keeps running after exit.
setsid npm run dev -- --port "$PORT" --strictPort --host 127.0.0.1 \
  >"$LOG" 2>&1 < /dev/null &
echo $! > "$PIDFILE"

for _ in $(seq 1 60); do
  if curl -sf "http://127.0.0.1:$PORT/" >/dev/null 2>&1; then
    echo "Frontend dev server running at http://127.0.0.1:$PORT (pid $(cat "$PIDFILE"), log: $LOG, hot reload: on)"
    echo "API proxied to http://127.0.0.1:$API_PORT (start it with scripts/api-start.sh)"
    echo "Stop: scripts/frontend-stop.sh"
    exit 0
  fi
  if ! kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    echo "Frontend dev server exited during startup; see $LOG" >&2
    rm -f "$PIDFILE"
    exit 1
  fi
  sleep 0.25
done
echo "Frontend dev server did not become ready in time; see $LOG" >&2
exit 1
