# Ticket 14 — what was implemented (short version)

Ticket: `.scratch/restaurant-booking-mvp/issues/14-local-compose-db-scripts-migration.md` (Status: done)
Branch: `ticket/14-local-docker-development` (PR pending — do not merge without approval)

## In one sentence

Local development now runs PostgreSQL 16 in Docker Compose (persistent named volume, env-based credentials, configurable port, healthcheck) while FastAPI keeps running on the host from `backend/.venv` — all through the same `scripts/*.sh` entry points as before.

## The new flow (how it fits together)

```
./scripts/db-start.sh     → docker compose up -d --wait db   (postgres:16, volume bookingsystem_pgdata,
                            │                             127.0.0.1:$POSTGRES_PORT, pg_isready healthcheck)
                            → wait healthy → alembic upgrade head (if backend/.venv exists)
./scripts/db-seed.sh      → guards FIRST (reject ENVIRONMENT=production, non-loopback host,
                            │            maintenance db names, missing SEED_ADMIN_PASSWORD — before
                            │            any contact) → wait ready → alembic → python -m scripts.seed
                            → target URL is always built from POSTGRES_* (URL-encoded), never an
                              inherited arbitrary DATABASE_URL
./scripts/api-start.sh    → uvicorn app.main:app --reload on 127.0.0.1:$API_PORT (setsid + .api.pid + .api.log)
./scripts/api-availability.sh → GET /api/availability (BASE_URL works in host-dev and full-stack modes)
./scripts/api-stop.sh     → kills the whole process group (uvicorn + reloader child)
./scripts/db-stop.sh      → docker compose stop db — volume and data survive
./scripts/db-psql.sh      → psql inside the container (no host PostgreSQL needed)
```

## The pieces

- **`docker-compose.yml`** (root) — `db` service only; the `full` profile (app container) is reserved for ticket 13. Inside that profile the app will use host `db:5432`.
- **`scripts/db-common.sh`** — shared config: loads gitignored root `.env` (real env wins), builds the psycopg URL with encoded credentials, `require_docker`, `check_port_conflict` (reports the conflicting process/port + recovery steps, never silently stops it), `wait_for_db`, `docker_db_running`, `verify_dump`.
- **`scripts/db-export.sh` / `db-restore.sh`** — opt-in migration path for the legacy `.pg/` database: custom-format `pg_dump` to gitignored `backups/` (outside git and the Docker build context), `pg_restore --list` verification, restore only into a FRESH isolated database (refuses to overwrite; rehearsed on a throwaway instance on port 5433). Runbook with verification (alembic revision, row counts, availability query) and rollback: **`docs/local-db-migration.md`**. The legacy `.pg/` data is preserved untouched.
- **`.env.example`** — `POSTGRES_HOST/PORT/USER/PASSWORD/DB`, `API_PORT`, `DATABASE_URL`, `SECRET_KEY`, optional `RESEND_API_KEY` (empty = mail skipped locally), `SEED_ADMIN_PASSWORD`, `ENVIRONMENT`. Secrets never committed; **`.dockerignore`** keeps `.pg/`, `backups/`, `.env`, venvs out of any future build context.
- **README.md** — prerequisites, one-time dependency install, the everyday workflow, psql browsing, tests, seed safeguards, migration pointer, troubleshooting (port conflicts, logs, `down -v` warning).
- **`backend/tests/test_scripts_seed_guard.py`** — 7 tests: seed guards reject production env / non-loopback host / maintenance db / missing password using dummy values WITHOUT contacting anything, plus credential URL-encoding and loopback classification. They run without Docker.

## Verified (all against the real Docker daemon)

- `docker compose config --quiet` OK; container healthy; `alembic upgrade head` on a fresh volume OK
- Seed twice → still 1 restaurant / 7 tables / 2 enclaves / 1 staff / 6 opening-hours rows (idempotent)
- `db-stop.sh` → volume survives → `db-start.sh` → data intact
- API: healthy, availability returns 8 slots, POST reservation → 201, cancel by manage token → cancelled; hot reload confirmed via watchfiles log; `api-stop.sh` leaves no processes
- Port conflict: dummy listener on a spare port → clear error with pid/port + recovery, exit 1, other process untouched
- Export/restore rehearsal end-to-end on disposable data (throwaway instance on port **5434**; **5433** reserved for legacy export, **5432** Compose): strict verification, restore OK, overwrite refused, alembic `0001 (head)` matches source, row counts identical, availability query returns 8 slots on the restored copy
- Review round 2 hardening: `archive_is_valid` never masks `pg_restore --list` failures — invalid/truncated archives abort `db-restore.sh` **before any database/extension is created** (verified via `pg_database` unchanged); failed `db-export.sh` deletes the invalid archive and exits nonzero; strict loopback validation rejects `127.example.org`; `db-start.sh` refuses non-loopback `POSTGRES_HOST` before docker; `db-seed.sh` refuses a `POSTGRES_PORT` not published by the Compose container
- Review round 3 hardening: `archive_is_valid` now ALSO does a complete read (`pg_restore --file=/dev/null`) besides `--list` — reproduced the reported bug (valid dump minus its last 128 bytes: `--list` rc=0, full read rc=1) and confirmed the truncated dump is rejected with NO target database created; mutation scripts require `POSTGRES_HOST` to be exactly `127.0.0.1` (the Compose-published address; `127.0.0.2` rejected); `db-seed.sh` refuses a `DATABASE_URL` whose database differs from `POSTGRES_DB`; migration guide fixed (legacy server stays up through verification, atomic rename-based cutover instead of the drop+recreate/restore contradiction, dynamic next-Tuesday availability date, DATABASE_URL/POSTGRES_DB consistency step)
- `pytest`: **143 passed** (+1 environment-dependent) against Docker PostgreSQL (testdb) — incl. 21 new safeguard tests (loopback matrix, host guards, invalid/truncated archives, tail-truncated valid dump with no-target-created assertion, URL/DB consistency); `mypy`: clean (30 files); all scripts `bash -n` clean
- Code review (standards + spec axes): findings fixed in a follow-up commit (glossary wording, deduped helpers, maintenance-db guard, arg parsing, SQL quoting)

## Manual step for you

Your existing `.pg/` data is untouched. To move it into the Compose database, follow `docs/local-db-migration.md` (start the legacy server on port 5433, `db-export.sh --legacy`, restore into a fresh db, verify, cut over). To use the new setup day-to-day, update your root `.env` from the new `.env.example` (add the `POSTGRES_*` vars and a password-bearing `DATABASE_URL`) — the old trust-auth URL no longer works against the container.

## Known limitations

- `db-restore.sh` to a non-Compose target uses `--network host` client containers (Linux); on Docker Desktop use the Compose-instance path instead.
- The `full` Compose profile / app container is intentionally not implemented (ticket 13).
