#!/usr/bin/env bash
# Export a database to a custom-format pg_dump archive stored OUTSIDE git and
# outside the Docker build context (backups/ is gitignored — see .gitignore and
# .dockerignore). The archive is verified afterwards with `pg_restore --list`.
#
# Usage:
#   scripts/db-export.sh [output-file]            # export the local Compose db
#   scripts/db-export.sh [output-file] --legacy   # export the legacy .pg server
#
# --legacy uses the bundled user-space binaries in .pg/ and expects the legacy
# server on 127.0.0.1:$LEGACY_PORT (default 5433, so it can run while the
# Compose db owns 5432). See docs/local-db-migration.md.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/db-common.sh"

OUT=""; LEGACY=0
for arg in "$@"; do
  case "$arg" in
    --legacy) LEGACY=1 ;;
    -*) echo "error: unknown option: $arg" >&2; exit 1 ;;
    *) OUT="$arg" ;;
  esac
done
if [ -z "$OUT" ]; then
  mkdir -p "$ROOT/backups"
  OUT="$ROOT/backups/bookingsystem-$(date +%Y%m%d-%H%M%S).dump"
fi
mkdir -p "$(dirname "$OUT")"

if [ "$LEGACY" = "1" ]; then
  LEGACY_PORT="${LEGACY_PORT:-5433}"
  PG_BIN="$ROOT/.pg/pginstall/bin"
  if [ ! -x "$PG_BIN/pg_dump" ]; then
    echo "error: legacy binaries not found at $PG_BIN (run the old scripts/db-start.sh once first)." >&2
    exit 1
  fi
  echo "Exporting legacy .pg database (127.0.0.1:$LEGACY_PORT/$POSTGRES_DB) -> $OUT"
  "$PG_BIN/pg_dump" -h 127.0.0.1 -p "$LEGACY_PORT" -U "$POSTGRES_USER" -Fc --no-owner \
    -d "$POSTGRES_DB" -f "$OUT"
  if ! "$PG_BIN/pg_restore" --list "$OUT" >/dev/null 2>&1; then
    echo "error: exported archive FAILED verification (pg_restore --list rejected it)." >&2
    echo "       Deleting the invalid archive: $OUT" >&2
    rm -f "$OUT"
    exit 1
  fi
  echo "Verifying archive with pg_restore --list:"
  "$PG_BIN/pg_restore" --list "$OUT" | head -5
  echo "  ... ($( "$PG_BIN/pg_restore" --list "$OUT" | wc -l) entries total)"
else
  require_docker
  if ! docker_db_running; then
    echo "error: the database container is not running — start it first: scripts/db-start.sh" >&2
    exit 1
  fi
  echo "Exporting Compose database ($POSTGRES_DB on 127.0.0.1:$POSTGRES_PORT) -> $OUT"
  "${COMPOSE[@]}" exec -T db pg_dump -U "$POSTGRES_USER" -Fc --no-owner -d "$POSTGRES_DB" \
    | cat > "$OUT"
  echo "Verifying archive with pg_restore --list..."
  if ! archive_is_valid "$OUT"; then
    echo "error: exported archive FAILED verification (pg_restore --list rejected it)." >&2
    echo "       Deleting the invalid archive: $OUT" >&2
    rm -f "$OUT"
    exit 1
  fi
  list_dump "$OUT"
fi

echo
echo "Export OK: $OUT ($(du -h "$OUT" | cut -f1))"
echo "Keep it outside git (backups/ is gitignored). Restore with: scripts/db-restore.sh"
