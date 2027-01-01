#!/usr/bin/env bash
# Restore a custom-format dump (from scripts/db-export.sh) into a FRESH,
# isolated database — never into an existing populated one. The target database
# must NOT exist yet (the script refuses to overwrite it).
#
# Default target: a new database inside the local Compose instance, e.g.
#   scripts/db-restore.sh backups/x.dump --target-db restore_check
#
# Rehearsal on a different port (recommended before touching real data): start a
# throwaway PostgreSQL on 5434 (5433 is reserved for the legacy .pg server) and
# point at it:
#   docker run --rm -d --name pg-restore-rehearsal -p 127.0.0.1:5434:5432 \
#     -e POSTGRES_PASSWORD=postgres postgres:16
#   scripts/db-restore.sh backups/x.dump --target-db restore_check \
#     --host 127.0.0.1 --port 5434
#   docker rm -f pg-restore-rehearsal
#
# After restoring, apply pending migrations and verify (see docs/local-db-migration.md):
#   alembic current / row counts / a representative availability query.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/db-common.sh"

DUMP=""; TARGET=""; HOST=""; PORT=""; HOST_ARG=0; PORT_ARG=0
while [ $# -gt 0 ]; do
  case "$1" in
    --target-db) TARGET="${2:?--target-db needs a value}"; shift 2 ;;
    --host) HOST="${2:?--host needs a value}"; HOST_ARG=1; shift 2 ;;
    --port) PORT="${2:?--port needs a value}"; PORT_ARG=1; shift 2 ;;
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
case "$TARGET" in
  [A-Za-z_]*)
    case "$TARGET" in *[!A-Za-z0-9_]*) echo "error: invalid target db name '$TARGET'" >&2; exit 1 ;; esac
    ;;
  *) echo "error: invalid target db name '$TARGET'" >&2; exit 1 ;;
esac

# Verify the archive FIRST — abort before creating any database or extension
# (or contacting any target) if pg_restore --list rejects it (invalid or
# truncated archive).
if ! archive_is_valid "$DUMP"; then
  echo "error: archive verification failed — '$DUMP' is not a valid custom-format dump" >&2
  echo "       (pg_restore --list rejected it). Aborting BEFORE creating any database." >&2
  exit 1
fi
echo "Archive verified OK (pg_restore --list). First entries:"
list_dump "$DUMP"

HOST="${HOST:-$POSTGRES_HOST}"
PORT="${PORT:-$POSTGRES_PORT}"

if ! is_loopback_host "$HOST"; then
  echo "error: refusing to restore to non-loopback host '$HOST'." >&2
  echo "       Restores are for local verification only." >&2
  exit 1
fi
# When restoring into the Compose instance (no explicit --host/--port), make
# sure the configured port is really the one the Compose db container publishes
# — so a stray POSTGRES_PORT can never silently redirect the restore at another
# local PostgreSQL server.
if [ "$HOST_ARG" = "0" ] && [ "$PORT_ARG" = "0" ]; then
  require_compose_host
  if ! docker port "$DB_CONTAINER" 2>/dev/null | grep -qE "127\.0\.0\.1:${POSTGRES_PORT}( |$)"; then
    echo "error: POSTGRES_PORT=$POSTGRES_PORT is not the port published by the Compose db" >&2
    echo "       container '$DB_CONTAINER'. Refusing to restore against an unexpected target." >&2
    exit 1
  fi
fi

# A throwaway client container uses --network host (Linux), so the loopback
# $HOST refers to the host itself, where the target port is published.
USE_COMPOSE=0
if [ "$HOST" = "$POSTGRES_HOST" ] && [ "$PORT" = "$POSTGRES_PORT" ]; then
  USE_COMPOSE=1
fi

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
  echo "       Drop it manually first if it is disposable:  DROP DATABASE \"$TARGET\";" >&2
  exit 1
fi

echo "Creating fresh database '$TARGET' on $HOST:$PORT ..."
run_sql "CREATE DATABASE \"$TARGET\""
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
