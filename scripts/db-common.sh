#!/usr/bin/env bash
# Shared configuration for the local dev-database scripts (Docker Compose
# PostgreSQL 16). Sourced by the other scripts, not executed directly.
#
# All values come from the environment or the gitignored root `.env`
# (see .env.example). Real environment variables always win over `.env`.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Load the env file without overriding variables already present in the
# environment (so CI / tests can inject dummy values safely). The env file
# location defaults to the root .env; tests may point BOOKINGSYSTEM_ENV_FILE
# elsewhere to stay hermetic.
load_env() {
  local envfile="${BOOKINGSYSTEM_ENV_FILE:-$ROOT/.env}" line key
  [ -f "$envfile" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in '' | \#*) continue ;; esac
    key="${line%%=*}"
    case "$key" in '' | *[!A-Za-z0-9_]*) continue ;; esac
    if [ -z "${!key:-}" ]; then
      export "$key=${line#*=}"
    fi
  done < "$envfile"
}

load_env

# --- Compose / database configuration -------------------------------------
POSTGRES_HOST="${POSTGRES_HOST:-127.0.0.1}"          # loopback only for local dev
POSTGRES_PORT="${POSTGRES_PORT:-5432}"                # configurable host port
POSTGRES_USER="${POSTGRES_USER:-postgres}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-postgres}"
POSTGRES_DB="${POSTGRES_DB:-bookingsystem}"
ENVIRONMENT="${ENVIRONMENT:-development}"

COMPOSE=(docker compose -f "$ROOT/docker-compose.yml")
DB_CONTAINER="bookingsystem-db"

# --- helpers ---------------------------------------------------------------

# URL-encode a credential for use inside a psycopg URL (handles @ / : etc.).
url_encode() {
  python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"
}

# The known local Compose database URL, built from POSTGRES_* — with correctly
# encoded credentials. Scripts prefer this over inheriting an arbitrary
# DATABASE_URL, so a stray env var can never point a mutation at another server.
compose_db_url() {
  local u p
  u="$(url_encode "$POSTGRES_USER")"
  p="$(url_encode "$POSTGRES_PASSWORD")"
  echo "postgresql+psycopg://${u}:${p}@${POSTGRES_HOST}:${POSTGRES_PORT}/${POSTGRES_DB}"
}

# Strict loopback check: 127.0.0.0/8 (numeric only), localhost, ::1.
# `127.*` globbing is NOT enough — 127.example.org must be rejected.
is_loopback_host() {
  local h="$1" a b c
  case "$h" in
    localhost | ip6-localhost | ip6-loopback | ::1) return 0 ;;
  esac
  if [[ "$h" =~ ^127\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]]; then
    a="${BASH_REMATCH[1]}" b="${BASH_REMATCH[2]}" c="${BASH_REMATCH[3]}"
    (( a <= 255 && b <= 255 && c <= 255 )) && return 0
  fi
  return 1
}

# Guard for any script that may run migrations or seed mutations: the configured
# database host must be loopback, otherwise abort BEFORE contacting anything.
require_loopback_config() {
  if ! is_loopback_host "$POSTGRES_HOST"; then
    echo "error: POSTGRES_HOST='$POSTGRES_HOST' is not a strict loopback address" >&2
    echo "       (127.0.0.0/8, localhost, ::1). Local dev scripts never target remote hosts." >&2
    exit 1
  fi
}

# DATABASE_URL (used by the app) and POSTGRES_DB (used by the scripts) must name
# the same database — after a cutover they must point at the same database.
# Aborts on mismatch, before anything is contacted. No-op when DATABASE_URL is
# unset (the scripts then derive it from POSTGRES_* themselves).
require_database_url_db_consistency() {
  if [ -z "${DATABASE_URL:-}" ]; then
    return 0
  fi
  local url_db
  url_db="$(python3 -c '
import sys, urllib.parse
u = urllib.parse.urlparse(sys.argv[1].replace("postgresql+psycopg://", "postgres://"))
print((u.path or "/").lstrip("/"))' "$DATABASE_URL")"
  if [ "$url_db" != "$POSTGRES_DB" ]; then
    echo "error: DATABASE_URL points at database '$url_db' but POSTGRES_DB='$POSTGRES_DB'." >&2
    echo "       Keep them consistent (see .env.example) — refusing." >&2
    exit 1
  fi
}

# Stricter guard for mutation scripts (db-start migrations, db-seed): the host
# must be exactly the address the Compose db publishes on (127.0.0.1), so an
# alternative loopback address (127.0.0.2, localhost->::1, ...) can never
# silently select another local PostgreSQL server.
require_compose_host() {
  require_loopback_config
  if [ "$POSTGRES_HOST" != "127.0.0.1" ]; then
    echo "error: POSTGRES_HOST must be exactly 127.0.0.1 — the address the Compose db" >&2
    echo "       publishes on. Got '$POSTGRES_HOST'; other loopback addresses could" >&2
    echo "       silently target a different local PostgreSQL server." >&2
    exit 1
  fi
}

require_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "error: docker is not installed. Install Docker (Engine + Compose plugin)" >&2
    echo "       and add your user to the docker group, then re-run this script." >&2
    exit 1
  fi
  if ! docker info >/dev/null 2>&1; then
    echo "error: the Docker daemon is not reachable (docker info failed)." >&2
    echo "       Start it with your service manager, e.g.:  sudo systemctl start docker" >&2
    echo "       or make sure your user is in the docker group and re-login." >&2
    exit 1
  fi
}

# Fail with a clear report if the configured host port is already used by a
# process that is NOT our own compose db container. We never silently stop
# another server or reuse its data directory.
check_port_conflict() {
  local port="$POSTGRES_PORT" line
  command -v ss >/dev/null 2>&1 || return 0   # no ss -> skip the check
  # Our own container publishing the port is fine.
  if docker ps --format '{{.Ports}}' --filter "name=^${DB_CONTAINER}$" 2>/dev/null \
       | grep -qE "127\.0\.0\.1:${port}(,| |$)"; then
    return 0
  fi
  line="$(ss -ltnp 2>/dev/null | awk -v p=":${port}$" '$4 ~ p {print; exit}')"
  if [ -n "$line" ]; then
    echo "error: 127.0.0.1:${port} is already in use by another process:" >&2
    echo "  $line" >&2
    echo "" >&2
    echo "       Recovery options:" >&2
    echo "       1. Stop the other server (e.g. the legacy user-space PostgreSQL:" >&2
    echo "            .pg/pginstall/bin/pg_ctl -D .pg/data -m fast stop )" >&2
    echo "       2. Or choose another host port: set POSTGRES_PORT=5433 in .env" >&2
    echo "          and restart with scripts/db-start.sh" >&2
    return 1
  fi
  return 0
}

# Wait until the compose db answers pg_isready (bounded by $1 seconds).
wait_for_db() {
  local timeout="${1:-60}" i
  for ((i = 0; i < timeout * 2; i++)); do
    if "${COMPOSE[@]}" exec -T db pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
         >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.5
  done
  echo "error: database did not become ready within ${timeout}s." >&2
  echo "       Inspect it with:  docker compose logs db" >&2
  return 1
}

# Run psql inside the compose db container (host psql not required).
compose_psql() {
  "${COMPOSE[@]}" exec -T db psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" "$@"
}

# True if the compose db container is currently running.
docker_db_running() {
  docker ps --format '{{.Names}}' --filter "name=^${DB_CONTAINER}$" 2>/dev/null | grep -q "^${DB_CONTAINER}$"
}

# Strict archive check: returns 0 only if the archive passes BOTH
#   1. pg_restore --list            (valid TOC/header)
#   2. pg_restore --file=/dev/null  (complete read of the whole archive —
#      catches dumps truncated near the end of their DATA, which --list alone
#      accepts because it never reads the data blocks)
# No output pipes in the checks, so pg_restore's exit status is never masked.
# Uses the compose container when running, a local pg_restore if present,
# otherwise a throwaway postgres:16 container.
archive_is_valid() {  # archive_is_valid <dumpfile>
  local f="$1"
  if docker_db_running 2>/dev/null; then
    cat "$f" | "${COMPOSE[@]}" exec -T db sh -c \
      'cat > /tmp/v.dump; pg_restore --list /tmp/v.dump >/dev/null 2>&1 && pg_restore --file=/dev/null /tmp/v.dump >/dev/null 2>&1; rc=$?; rm -f /tmp/v.dump; exit $rc'
  elif command -v pg_restore >/dev/null 2>&1; then
    pg_restore --list "$f" >/dev/null 2>&1 && pg_restore --file=/dev/null "$f" >/dev/null 2>&1
  else
    docker run --rm -i postgres:16 sh -c \
      'cat > /tmp/v.dump; pg_restore --list /tmp/v.dump >/dev/null 2>&1 && pg_restore --file=/dev/null /tmp/v.dump >/dev/null 2>&1; rc=$?; rm -f /tmp/v.dump; exit $rc' < "$f"
  fi
}

# Human-readable TOC listing for display AFTER archive_is_valid passed.
list_dump() {  # list_dump <dumpfile>
  local f="$1"
  if docker_db_running 2>/dev/null; then
    cat "$f" | "${COMPOSE[@]}" exec -T db sh -c \
      'cat > /tmp/v.dump; pg_restore --list /tmp/v.dump > /tmp/v.list; rc=$?; head -5 /tmp/v.list; echo "  ... ($(wc -l < /tmp/v.list) entries total)"; rm -f /tmp/v.dump /tmp/v.list; exit $rc'
  else
    pg_restore --list "$f" 2>/dev/null | head -5
    echo "  ... ($(pg_restore --list "$f" 2>/dev/null | wc -l) entries total)"
  fi
}
