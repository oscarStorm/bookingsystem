#!/usr/bin/env bash
# Stop the local development database WITHOUT deleting persistent data.
# The named volume `bookingsystem_pgdata` survives; data is still there after
# the next scripts/db-start.sh. Usage: scripts/db-stop.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/db-common.sh"

require_docker

if docker ps --format '{{.Names}}' --filter "name=^${DB_CONTAINER}$" 2>/dev/null | grep -q "^${DB_CONTAINER}$"; then
  "${COMPOSE[@]}" stop db
  echo "PostgreSQL stopped. Data is preserved in the 'bookingsystem_pgdata' volume."
  echo "WARNING: 'docker compose down -v' would DELETE that data — do not use it accidentally."
else
  echo "Database container is not running — nothing to stop."
fi
