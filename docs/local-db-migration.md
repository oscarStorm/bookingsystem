# Migrating an existing `.pg/` database to the Docker Compose database

Ticket 14 replaced the user-space PostgreSQL under `.pg/` with a Docker Compose
`postgres:16` service and a named volume (`bookingsystem_pgdata`). **Nothing in
`.pg/` is deleted or modified** by the new scripts. If you have existing
reservations in `.pg/data` and want to move them into the Compose database, use the
opt-in export/restore procedure below. It is rehearsed on disposable data —
never run it against production.

## Overview

```
legacy .pg server (port 5433) ──pg_dump──> backups/*.dump (custom format, gitignored)
                                                   │  verify: pg_restore --list
                                                   ▼
throwaway PostgreSQL (port 5433 or a fresh db) <──pg_restore── fresh isolated target db
                                                   │  verify: alembic current, row counts,
                                                   │  representative availability query
                                                   ▼
swap .env POSTGRES_PORT / restart with the restored data in the Compose volume
```

## 1. Export the legacy database (opt-in)

Start the legacy server on port **5433** so it can run next to the Compose db
on 5432 (do NOT stop the Compose db for this):

```bash
.pg/pginstall/bin/pg_ctl -D .pg/data -o "-p 5433 -k .pg/run" -l .pg/postgres-5433.log -w start
./scripts/db-export.sh backups/legacy-$(date +%Y%m%d).dump --legacy   # LEGACY_PORT=5433 by default
```

The export writes a custom-format archive to `backups/` (gitignored, outside
the Docker build context) and verifies it with `pg_restore --list`.

## 2. Restore into a FRESH isolated database on a different port

Start a throwaway PostgreSQL and restore there — never into a populated db:

```bash
docker run --rm -d --name pg-restore-rehearsal -p 127.0.0.1:5433:5432 \
  -e POSTGRES_PASSWORD=postgres postgres:16
./scripts/db-restore.sh backups/legacy-*.dump --target-db restore_check \
  --host 127.0.0.1 --port 5433
```

`db-restore.sh` refuses to overwrite an existing database, creates the
`btree_gist` extension (required by the EXCLUDE constraint), and restores with
`--no-owner --no-privileges`.

## 3. Verify the restored copy

```bash
# a) migration revision matches the source
DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5433/restore_check \
  (cd backend && .venv/bin/alembic current)     # compare with `alembic current` on the source

# b) key row counts match
psql .../restore_check -c 'SELECT (SELECT count(*) FROM restaurants),
  (SELECT count(*) FROM restaurant_tables), (SELECT count(*) FROM reservations);'

# c) a representative availability query works
DATABASE_URL=.../restore_check python3 -c "..."   # or run the API against it and
                                                   # call scripts/api-availability.sh

# d) apply pending migrations on the restored copy if the source was behind
docker exec pg-restore-rehearsal ... # or set DATABASE_URL and run alembic upgrade head
```

## 4. Cutover and rollback

- **Cutover:** once verified, repeat the restore into the Compose database
  (or a fresh database inside it), point `.env` at it, and run
  `./scripts/db-seed.sh` only if the copy lacks the demo rows.
- **Rollback:** the original `.pg/data` directory and the backup archive are
  kept intact, so rollback = stop Compose db, restart the legacy server on its
  old port, point `.env` back. **Beware of writes after cutover:** any reservation
  created in the Compose db after switching is NOT in the legacy copy — export
  again before rolling back, or those writes are lost.
- **Never** delete `.pg/`, the `backups/` archive, or the `bookingsystem_pgdata`
  volume (`docker compose down -v`) until the migration is confirmed good.

## Port conflicts

If `scripts/db-start.sh` reports that `127.0.0.1:$POSTGRES_PORT` is in use by
another process, either stop that process (e.g. the legacy server:
`.pg/pginstall/bin/pg_ctl -D .pg/data -m fast stop`) or set `POSTGRES_PORT=5433`
in `.env`. The scripts never silently stop another server or reuse its data
directory.
