# Migrating an existing `.pg/` database to the Docker Compose database

Ticket 14 replaced the user-space PostgreSQL under `.pg/` with a Docker Compose
`postgres:16` service and a named volume (`bookingsystem_pgdata`). **Nothing in
`.pg/` is deleted or modified** by the new scripts. If you have existing
reservations in `.pg/data` and want to move them into the Compose database, use
the opt-in procedure below. Every step has been rehearsed on disposable
databases — never run it against production.

Port plan (all loopback, no conflicts):

| Port | Used by |
|---|---|
| 5432 | Docker Compose database (`POSTGRES_PORT`, the new default) |
| 5433 | Legacy `.pg/` server, started only for the export step |
| 5434 | Throwaway PostgreSQL used only for the restore rehearsal |

## 1. Export the legacy database (opt-in)

Start the legacy server on **5433** so it can run next to the Compose db on
5432 (the Compose db keeps running; do not stop it):

```bash
.pg/pginstall/bin/pg_ctl -D .pg/data -o "-p 5433 -k .pg/run" -l .pg/postgres-5433.log -w start
./scripts/db-export.sh backups/legacy-$(date +%Y%m%d).dump --legacy
# stop the legacy server again afterwards (data directory untouched):
.pg/pginstall/bin/pg_ctl -D .pg/data -m fast stop
```

`db-export.sh --legacy` reads `LEGACY_PORT` (default 5433), writes a
custom-format archive to `backups/` (gitignored, outside the Docker build
context), verifies it with `pg_restore --list`, and **deletes the archive and
exits nonzero if verification fails** — a failed export is never reported as
verified.

## 2. Restore into a FRESH isolated database on a different port (rehearsal)

Start a throwaway PostgreSQL on **5434** and restore there — never into a
populated database:

```bash
docker run --rm -d --name pg-restore-rehearsal -p 127.0.0.1:5434:5432 \
  -e POSTGRES_PASSWORD=postgres postgres:16
docker exec pg-restore-rehearsal pg_isready -U postgres   # wait until "accepting connections"
./scripts/db-restore.sh backups/legacy-*.dump --target-db restore_check \
  --host 127.0.0.1 --port 5434
```

`db-restore.sh` verifies the archive FIRST and aborts **before creating any
database or extension** if `pg_restore --list` rejects it (invalid/truncated
archive). It then refuses to overwrite an existing target database, creates the
fresh target, installs the `btree_gist` extension (required by the EXCLUDE
constraint), and restores with `--no-owner --no-privileges`.

## 3. Verify the restored copy

Run these complete commands from the repo root (they use the rehearsal instance
on 5434; replace with the real source/target when doing the actual cutover):

```bash
# a) migration revision matches the source
(cd backend && DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5433/bookingsystem \
  .venv/bin/alembic current)   # legacy source
(cd backend && DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5434/restore_check \
  .venv/bin/alembic current)   # restored copy — must print the same revision, e.g. 0001 (head)

# b) key row counts match
docker run --rm --network host -e PGPASSWORD=postgres postgres:16 \
  psql -h 127.0.0.1 -p 5433 -U postgres -d bookingsystem -tAc \
  'SELECT (SELECT count(*) FROM restaurants), (SELECT count(*) FROM restaurant_tables), (SELECT count(*) FROM table_enclaves), (SELECT count(*) FROM staff_users), (SELECT count(*) FROM reservations)'
docker run --rm --network host -e PGPASSWORD=postgres postgres:16 \
  psql -h 127.0.0.1 -p 5434 -U postgres -d restore_check -tAc \
  'SELECT (SELECT count(*) FROM restaurants), (SELECT count(*) FROM restaurant_tables), (SELECT count(*) FROM table_enclaves), (SELECT count(*) FROM staff_users), (SELECT count(*) FROM reservations)'
# the two outputs must be identical

# c) a representative availability query works on the restored copy
(cd backend && DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5434/restore_check \
  .venv/bin/python -c "
from datetime import date
from app.database.session import get_session_factory
from app.repositories.restaurant_repository import get_booking_rules, get_restaurant
from app.services.availability import available_slots
db = get_session_factory()()
r, rules = get_restaurant(db), get_booking_rules(db, 1)
print('slots for party 4 on next Tuesday:', len(available_slots(db, r, rules, date(2027, 1, 5), 4)))
db.close()")

# d) if the source was behind on migrations, apply pending migrations to the copy
(cd backend && DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5434/restore_check \
  .venv/bin/alembic upgrade head)
```

## 4. Cutover and rollback

**Cutover (after the rehearsal verified clean):**

```bash
# restore the verified archive into a fresh database INSIDE the Compose instance
./scripts/db-restore.sh backups/legacy-*.dump --target-db bookingsystem_migrated
# verify as in step 3 (use 127.0.0.1:5432 and db bookingsystem_migrated)
# then either point .env DATABASE_URL at bookingsystem_migrated, or drop + recreate
# the empty 'bookingsystem' db and restore into it:
./scripts/db-psql.sh -d postgres -c 'DROP DATABASE bookingsystem;'   # only if it is empty/unneeded
./scripts/db-psql.sh -d postgres -c 'CREATE DATABASE bookingsystem;'
./scripts/db-restore.sh backups/legacy-*.dump --target-db bookingsystem
./scripts/db-seed.sh   # idempotent — fills in demo rows only if missing; never duplicates
```

**Rollback:** the original `.pg/data` directory and the backup archive are kept
intact, so rollback = stop the Compose db (`./scripts/db-stop.sh`), restart the
legacy server on its old port (`.pg/pginstall/bin/pg_ctl -D .pg/data -o "-p 5432 -k .pg/run" -l .pg/postgres.log -w start`),
and point `.env` back at it. **Beware of writes after cutover:** any reservation
created in the Compose db after switching is NOT in the legacy copy — export
again (`db-export.sh`) before rolling back, or those writes are lost.

**Never** delete `.pg/`, the `backups/` archive, or the `bookingsystem_pgdata`
volume (`docker compose down -v`) until the migration is confirmed good.

## Port conflicts

If `scripts/db-start.sh` reports that `127.0.0.1:$POSTGRES_PORT` is in use by
another process, either stop that process (e.g. the legacy server:
`.pg/pginstall/bin/pg_ctl -D .pg/data -m fast stop`) or set `POSTGRES_PORT=5435`
in `.env`. The scripts never silently stop another server or reuse its data
directory.
