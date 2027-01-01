#!/usr/bin/env bash
# Start the local development database: Docker Compose PostgreSQL 16, wait for
# readiness, then apply Alembic migrations to head when the backend venv exists.
#
# Data persists in the named volume `bookingsystem_pgdata` — stopping or
# recreating the container does NOT delete it. Usage: scripts/db-start.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/db-common.sh"

# Migrations run against POSTGRES_HOST:PORT — must be the exact Compose-published
# address, never a remote or alternative-loopback host.
require_compose_host
require_docker
check_port_conflict

echo "Starting PostgreSQL 16 (docker compose: service 'db', port $POSTGRES_PORT)..."
# --wait blocks until the pg_isready healthcheck passes (bounded by timeout).
if ! timeout 180 "${COMPOSE[@]}" up -d --wait db; then
  echo "error: 'docker compose up --wait' failed; inspect with: docker compose logs db" >&2
  exit 1
fi
wait_for_db 60

if [ -x "$ROOT/backend/.venv/bin/alembic" ]; then
  export DATABASE_URL="$(compose_db_url)"
  echo "Applying Alembic migrations (alembic upgrade head)..."
  ( cd "$ROOT/backend" && .venv/bin/alembic upgrade head )
else
  echo "note: backend/.venv not found — skipping migrations."
  echo "      Create it with:  python3 -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements.txt"
fi

echo
echo "PostgreSQL is running:"
echo "  host 127.0.0.1  port $POSTGRES_PORT  db $POSTGRES_DB  user $POSTGRES_USER"
echo "  Browse from your terminal:  scripts/db-psql.sh"
echo "  Seed demo data:             scripts/db-seed.sh"
echo "  Stop (keeps data):          scripts/db-stop.sh"
