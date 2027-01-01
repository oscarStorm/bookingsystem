#!/usr/bin/env bash
# Open an interactive psql terminal against the local Compose database
# (uses the psql client inside the container — no host PostgreSQL needed).
# Usage: scripts/db-psql.sh [-d otherdb] [-- any psql args]
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/db-common.sh"

require_docker
if ! docker ps --format '{{.Names}}' --filter "name=^${DB_CONTAINER}$" 2>/dev/null | grep -q "^${DB_CONTAINER}$"; then
  echo "error: the database container is not running — start it first: scripts/db-start.sh" >&2
  exit 1
fi

exec "${COMPOSE[@]}" exec -T db psql -h 127.0.0.1 -p 5432 -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"
