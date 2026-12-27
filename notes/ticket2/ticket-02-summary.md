# Ticket 02 — what was implemented (short version)

Ticket: `.scratch/restaurant-booking-mvp/issues/02-schema-migrations-seed.md` (Status: done)

## In one sentence

The database schema (all 10 tables + their rules) now exists as code, can be built on any fresh PostgreSQL with one command, and can be filled with the demo restaurant data with one script.

## The pieces

- **`backend/app/models/`** — the 10 database tables as Python classes (SQLAlchemy 2.x), one file per area: `restaurant.py`, `tables.py`, `staff.py`, `customer.py`, `reservation.py`. Includes all the rules from the ER diagram: unique constraints, CHECK constraints, and the EXCLUDE constraint that makes double-booking impossible at the database level.
- **`backend/migrations/`** — Alembic. `0001_initial_schema.py` builds the whole schema (plus the `btree_gist` extension the EXCLUDE constraint needs). Run with `alembic upgrade head`; undo with `alembic downgrade base`. Migrations = structure only.
- **`backend/scripts/seed.py`** — fills in the demo data (Demo Restaurant, booking rules, opening hours Tue–Sun, 2 enclaves, 7 tables, 1 admin user). Idempotent: running it twice changes nothing. The admin password comes from the `SEED_ADMIN_PASSWORD` env var and is stored only as an Argon2id hash.
- **`backend/tests/`** — 30 tests total: the database itself rejects bad data (overlapping bookings, invalid status, duplicate emails/tokens...), the migration creates/drops the full schema on a scratch database, and the seed produces exactly the approved dataset.
- **`scripts/db-start.sh` / `db-stop.sh` / `db-seed.sh` / `db-psql.sh`** — start/stop the local PostgreSQL (a user-space install in gitignored `.pg/`), run migrations, seed, and open `psql`.

## Verified

- `scripts/db-start.sh` → `scripts/db-seed.sh` → `psql -h localhost -U postgres -d bookingsystem` shows all tables and the seeded rows.
- `pytest`: 30 passed. mypy: clean. CI on `main`: green.
