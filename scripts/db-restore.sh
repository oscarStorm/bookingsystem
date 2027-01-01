#!/usr/bin/env bash
# Restore a custom-format dump (from scripts/db-export.sh) into a FRESH,
# isolated database — never into an existing populated one. The target database
# must NOT exist yet (the script refuses to overwrite it).
#
# Default target: a new database inside the local Compose instance, e.g.
#   scripts/db-restore.sh backups/x.dump --target-db restore_check
#
# Rehearsal on a different port (recommended before touching real data): start a
# throwaway PostgreSQL on 5433 and point at it:
#   docker run --rm -d --name pg-restore-rehearsal -p 127.0.0.1:5433:5432 \
#     -e POSTGRES_PASSWORD=postgres postgres:16
#   scripts/db-restore.sh backups/x.dump --target-db restore_check \
#     --host 127.0.0.1 --port 5433
#   docker rm -f pg-restore-rehearsal
#
# After restoring, apply pending migrations and verify (see docs/local-db-migration.md):
#   alembic current / row counts / a representative availability query.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/db-common.sh"

DUMP=""; TARGET=""; HOST=""; PORT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --target-db) TARGET="${2:?--target-db needs a value}"; shift 2 ;;
    --host) HOST="${2:?--host needs a value}"; shift 2 ;;
    --port) PORT="${2:?--port needs a value}"; shift 2 ;;
    *) DUMP="$1"; shift ;;
  esac
done

if [ -z "$DUMP" ] || [ -z "$TARGET" ]; then
  echo "usage: scripts/db-restore.sh <dumpfile> --target-db NAME [--host H] [--port P]" >&2
  exit 1
fi
if [ ! -f "$DUMP" ]; then
  echo "error: dump file not found: $DUMP" >&2
  exit 1
fi

HOST="${HOST:-$POSTGRES_HOST}"
PORT="${PORT:-$POSTGRES_PORT}"

if ! is_loopback_host "$HOST"; then
  echo "error: refusing to restore to non-loopback host '$HOST'." >&2
  echo "       Restores are for local verification only." >&2
  exit 1
fi

# A throwaway client container uses --network host (Linux), so the loopback
# $HOST refers to the host itself, where the target port is published.
USE_COMPOSE=0
if [ "$HOST" = "$POSTGRES_HOST" ] && [ "$PORT" = "$POSTGRES_PORT" ]; then
  USE_COMPOSE=1
fi

echo "Verifying archive with pg_restore --list (first entries):"
cat "$DUMP" | "${COMPOSE[@]}" exec -T db sh -c 'cat > /tmp/verify.dump && pg_restore --list /tmp/verify.dump | head -5 && rm -f /tmp/verify.dump' 2>/dev/null \
  || docker run --rm -i postgres:16 sh -c 'cat > /tmp/verify.dump && pg_restore --list /tmp/verify.dump | head -5 && rm -f /tmp/verify.dump' < "$DUMP"

run_sql() {  # run_sql <sql> — inside compose, or via a throwaway client container
  if [ "$USE_COMPOSE" = "1" ]; then
    compose_psql -d postgres -c "$1"
  else
    docker run --rm -i --network host \
      -e PGHOST="$HOST" -e PGPORT="$PORT" -e PGUSER="$POSTGRES_USER" -e PGPASSWORD="$POSTGRES_PASSWORD" \
      postgres:16 psql -h "$HOST" -p "$PORT" -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -c "$1"
  fi
}

restore_dump() {  # restore_dump — reads the dump from stdin
  if [ "$USE_COMPOSE" = "1" ]; then
    "${COMPOSE[@]}" exec -T db sh -c 'cat > /tmp/restore.dump && pg_restore --no-owner --no-privileges -U "$1" -d "$2" /tmp/restore.dump && rm -f /tmp/restore.dump' _ "$POSTGRES_USER" "$TARGET"
  else
    docker run --rm -i --network host \
      -e PGHOST="$HOST" -e PGPORT="$PORT" -e PGUSER="$POSTGRES_USER" -e PGPASSWORD="$POSTGRES_PASSWORD" \
      postgres:16 sh -c 'cat > /tmp/restore.dump && pg_restore --no-owner --no-privileges -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "'"$TARGET"'" /tmp/restore.dump && rm -f /tmp/restore.dump'
  fi
}

# Refuse to overwrite: the target database must not exist.
if run_sql "SELECT 1 FROM pg_database WHERE datname = '$TARGET'" | grep -q 1; then
  echo "error: database '$TARGET' already exists on $HOST:$PORT — refusing to overwrite it." >&2
  echo "       Drop it manually first if it is disposable:  DROP DATABASE $TARGET;" >&2
  exit 1
fi

echo "Creating fresh database '$TARGET' on $HOST:$PORT ..."
run_sql "CREATE DATABASE $TARGET"
run_sql "CREATE EXTENSION IF NOT EXISTS btree_gist" >/dev/null 2>&1 || true  # per-db below
if [ "$USE_COMPOSE" = "1" ]; then
  compose_psql -d "$TARGET" -c "CREATE EXTENSION IF NOT EXISTS btree_gist"
else
  docker run --rm --network host \
    -e PGHOST="$HOST" -e PGPORT="$PORT" -e PGUSER="$POSTGRES_USER" -e PGPASSWORD="$POSTGRES_PASSWORD" \
    postgres:16 psql -h "$HOST" -p "$PORT" -U "$POSTGRES_USER" -d "$TARGET" -c "CREATE EXTENSION IF NOT EXISTS btree_gist"
fi

echo "Restoring $DUMP into '$TARGET' ..."
cat "$DUMP" | restore_dump

echo
echo "Restore complete: '$TARGET' on $HOST:$PORT"
echo "Next: apply pending migrations and verify — see docs/local-db-migration.md"
