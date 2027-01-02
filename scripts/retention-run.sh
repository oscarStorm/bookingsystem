#!/usr/bin/env bash
# Run the retention / anonymization job (ticket 09, ADR-0009) against the LOCAL
# Compose database only. Usage: scripts/retention-run.sh
#
# Safeguards (checked BEFORE anything is contacted or mutated):
#   - ENVIRONMENT=production is rejected (in production the job runs as a
#     scheduled job on the server: `python -m scripts.retention` with the
#     production DATABASE_URL — not through this local script)
#   - POSTGRES_HOST must be exactly 127.0.0.1 (the Compose-published address)
# The target URL is always derived from POSTGRES_HOST/PORT/USER/PASSWORD/DB —
# an inherited arbitrary DATABASE_URL is never used for the job.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/db-common.sh"

if [ "$ENVIRONMENT" = "production" ]; then
  echo "error: ENVIRONMENT=production — this local script only targets the local" >&2
  echo "       Compose database. In production run the job on the server itself:" >&2
  echo "       python -m scripts.retention   (with the production DATABASE_URL)" >&2
  exit 1
fi
# The host must be exactly the address the Compose db publishes on, so another
# local PostgreSQL instance (e.g. the legacy .pg server) can never be targeted.
require_compose_host
case "$POSTGRES_DB" in
  "" | postgres | template0 | template1)
    echo "error: POSTGRES_DB='$POSTGRES_DB' is not an expected local application database." >&2
    echo "       The retention job only targets the Compose app database" >&2
    echo "       (default 'bookingsystem'), never a maintenance database." >&2
    exit 1
    ;;
esac
# DATABASE_URL (used by the app) and POSTGRES_DB must name the same database —
# checked before Docker is started or anything is contacted.
require_database_url_db_consistency

require_docker
if ! docker_db_running; then
  echo "Database container is not running — starting it: scripts/db-start.sh"
  "$(dirname "${BASH_SOURCE[0]}")/db-start.sh"
fi
# The configured port must be the one the Compose db container actually
# publishes, so a stray POSTGRES_PORT can never silently redirect the job at
# another local PostgreSQL instance (e.g. the legacy .pg server).
if ! docker port "$DB_CONTAINER" 2>/dev/null | grep -qE "127\.0\.0\.1:${POSTGRES_PORT}( |$)"; then
  echo "error: POSTGRES_PORT=$POSTGRES_PORT is not published by the Compose db container" >&2
  echo "       '$DB_CONTAINER' (docker port $DB_CONTAINER). Refusing to touch an unexpected target." >&2
  exit 1
fi
wait_for_db 60

if [ ! -x "$ROOT/backend/.venv/bin/python" ]; then
  echo "Creating backend virtualenv and installing dependencies (one-time)..."
  python3 -m venv "$ROOT/backend/.venv"
  "$ROOT/backend/.venv/bin/pip" install -q -r "$ROOT/backend/requirements.txt"
fi

export DATABASE_URL="$(compose_db_url)"
export SECRET_KEY="${SECRET_KEY:-dev-only-not-a-secret}"

echo "Running retention job (90-day anonymization + expired table notes)..."
( cd "$ROOT/backend" && .venv/bin/python -m scripts.retention )
