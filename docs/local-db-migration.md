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
# KEEP the legacy server running on 5433 for now — the verification commands in
# step 3 query it. Stop it only after cutover (step 4).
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
#    (uses a dynamically calculated future bookable date — next Tuesday, since
#     Monday is closed in the seed; if that is beyond the booking horizon the
#     app returns no slots, so fall back to the first Tuesday within 30 days)
(cd backend && DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5434/restore_check \
  .venv/bin/python -c "
from datetime import date, timedelta
from app.database.session import get_session_factory
from app.repositories.restaurant_repository import get_booking_rules, get_restaurant
from app.services.availability import available_slots
db = get_session_factory()()
r = get_restaurant(db)
rules = get_booking_rules(db, r.id)
today = date.today()
d = today + timedelta(days=(1 - today.weekday()) % 7 or 7)  # next Tuesday
slots = available_slots(db, r, rules, d, 4)
print(f'slots for party 4 on {d}:', len(slots))
assert slots, 'expected bookable slots on the restored copy'
db.close()")

# d) if the source was behind on migrations, apply pending migrations to the copy
(cd backend && DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5434/restore_check \
  .venv/bin/alembic upgrade head)
```

## 4. Cutover and rollback

**Cutover (after the rehearsal verified clean):**

```bash
# 1. restore the verified archive into a FRESH database inside the Compose
#    instance (db-restore.sh refuses existing targets, so use a new name)
./scripts/db-restore.sh backups/legacy-*.dump --target-db bookingsystem_migrated

# 2. verify the migrated copy as in step 3 (use 127.0.0.1:5432, db bookingsystem_migrated)

# 3. swap names atomically — both renames in ONE psql invocation inside ONE
#    explicit transaction (verified on PostgreSQL 16), no drop+recreate and no
#    contradictory restore target:
./scripts/db-psql.sh -d postgres -c 'BEGIN; ALTER DATABASE bookingsystem RENAME TO bookingsystem_old; ALTER DATABASE bookingsystem_migrated RENAME TO bookingsystem; COMMIT;'

# 4. keep .env consistent: DATABASE_URL and POSTGRES_DB must name the SAME
#    database after cutover (db-seed.sh refuses to run if they disagree):
#      POSTGRES_DB=bookingsystem
#      DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/bookingsystem

# 5. run the idempotent seed (fills demo rows only if missing; never duplicates)
#    and smoke-test the API:
./scripts/db-seed.sh
./scripts/api-start.sh && ./scripts/api-availability.sh && ./scripts/api-stop.sh

# 6. only now stop the legacy server (its .pg/data stays intact for rollback):
.pg/pginstall/bin/pg_ctl -D .pg/data -m fast stop
```

**Rollback:** the original `.pg/data` directory, the backup archive, and the
pre-cutover `bookingsystem_old` database are all kept, so rollback =

```bash
# both renames in ONE psql invocation inside ONE explicit transaction:
./scripts/db-psql.sh -d postgres -c 'BEGIN; ALTER DATABASE bookingsystem RENAME TO bookingsystem_new; ALTER DATABASE bookingsystem_old RENAME TO bookingsystem; COMMIT;'
# .env still says bookingsystem — no change needed; restart the legacy server on
# 5432 only if you also want to go back to .pg entirely:
#   .pg/pginstall/bin/pg_ctl -D .pg/data -o "-p 5432 -k .pg/run" -l .pg/postgres.log -w start
```

**Beware of writes after cutover:** any reservation created in the Compose db
after switching is NOT in the legacy copy — export again (`db-export.sh`) before
rolling back, or those writes are lost. Drop `bookingsystem_old` / `bookingsystem_new`
only after the migration is confirmed good.

**Never** delete `.pg/`, the `backups/` archive, or the `bookingsystem_pgdata`
volume (`docker compose down -v`) until the migration is confirmed good.

## Port conflicts

If `scripts/db-start.sh` reports that `127.0.0.1:$POSTGRES_PORT` is in use by
another process, either stop that process (e.g. the legacy server:
`.pg/pginstall/bin/pg_ctl -D .pg/data -m fast stop`) or set `POSTGRES_PORT=5435`
in `.env`. The scripts never silently stop another server or reuse its data
directory.
