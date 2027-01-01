#!/usr/bin/env bash
# Apply migrations and run the idempotent demo seed against the LOCAL Compose
# database only. Usage: scripts/db-seed.sh
#
# Safeguards (checked BEFORE anything is contacted or mutated):
#   - ENVIRONMENT=production is rejected outright
#   - a non-loopback POSTGRES_HOST is rejected (no seeding remote servers)
#   - SEED_ADMIN_PASSWORD must be set (never hardcoded; read from env/.env)
# The target URL is always derived from POSTGRES_HOST/PORT/USER/PASSWORD/DB —
# an inherited arbitrary DATABASE_URL is never used for seeding.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/db-common.sh"

# --- safeguards: reject before contacting anything --------------------------
if [ "$ENVIRONMENT" = "production" ]; then
  echo "error: ENVIRONMENT=production — the local seed script refuses to run against" >&2
  echo "       a production environment. Production bootstrap is a separate manual step." >&2
  exit 1
fi
if ! is_loopback_host "$POSTGRES_HOST"; then
  echo "error: POSTGRES_HOST='$POSTGRES_HOST' is not a loopback address." >&2
  echo "       The local seed script only targets the local Compose database" >&2
  echo "       (127.0.0.1 / localhost). Refusing to touch an unexpected host." >&2
  exit 1
fi
case "$POSTGRES_DB" in
  "" | postgres | template0 | template1)
    echo "error: POSTGRES_DB='$POSTGRES_DB' is not an expected local application database." >&2
    echo "       The local seed script only targets the Compose app database" >&2
    echo "       (default 'bookingsystem'), never a maintenance database." >&2
    exit 1
    ;;
esac
if [ -z "${SEED_ADMIN_PASSWORD:-}" ]; then
  echo "error: SEED_ADMIN_PASSWORD is not set." >&2
  echo "       Set it in the environment or in the gitignored root .env (see .env.example)." >&2
  echo "       The seed refuses to run without it — before any database is contacted." >&2
  exit 1
fi

# --- from here on we may talk to the local database -------------------------
require_docker
if ! docker_db_running; then
  echo "Database container is not running — starting it: scripts/db-start.sh"
  "$(dirname "${BASH_SOURCE[0]}")/db-start.sh"
fi
wait_for_db 60

if [ ! -x "$ROOT/backend/.venv/bin/python" ]; then
  echo "Creating backend virtualenv and installing dependencies (one-time)..."
  python3 -m venv "$ROOT/backend/.venv"
  "$ROOT/backend/.venv/bin/pip" install -q -r "$ROOT/backend/requirements.txt"
fi

export DATABASE_URL="$(compose_db_url)"
export SECRET_KEY="${SECRET_KEY:-dev-only-not-a-secret}"

echo "Applying migrations (alembic upgrade head)..."
( cd "$ROOT/backend" && .venv/bin/alembic upgrade head )

echo "Seeding demo data (idempotent — safe to run repeatedly)..."
( cd "$ROOT/backend" && .venv/bin/python -m scripts.seed )

echo
echo "Seed complete. Verify with:"
echo "  scripts/db-psql.sh -c 'SELECT count(*) FROM restaurants;'   # expect 1"
echo "  scripts/db-psql.sh -c 'SELECT count(*) FROM restaurant_tables;'  # expect 7"
