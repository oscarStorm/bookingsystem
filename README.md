# bookingsystem

Fullstack restaurant booking system (FastAPI + PostgreSQL 16). This project
explores developing software with agentic tools.

## Local development (Docker Compose + host Python)

Architecture: FastAPI runs on your machine from `backend/.venv` (uvicorn with
hot reload); PostgreSQL 16 runs in Docker Compose with a persistent named
volume. All entry points are shell scripts in `scripts/`.

```
your machine
├── FastAPI        backend/.venv, uvicorn --reload on 127.0.0.1:8000 — also serves
│                  the compiled customer SPA from frontend/dist on the same port
├── Svelte SPA     frontend/ (Vite): dev server on 127.0.0.1:5173 with /api proxied
│                  to FastAPI, or production build served by FastAPI same-origin
├── Docker Compose └── PostgreSQL 16 (postgres:16) on 127.0.0.1:$POSTGRES_PORT
│                     persistent volume: bookingsystem_pgdata
└── scripts/       db-*, api-*, frontend-*, retention-run.sh
```

### Prerequisites

- Docker Engine + Compose plugin, with your user in the `docker` group
  (`docker ps` must work without sudo).
- Python 3.12+ (`python3`), Node.js 20+ (`node`, `npm`), `curl`, `git`.
- One-time dependency install for the backend:
  ```bash
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install -r backend/requirements.txt
  ```
- One-time dependency install for the frontend (uses the committed lockfile):
  ```bash
  cd frontend && npm ci && cd ..
  ```
- Create the gitignored root `.env` from the template and set a seed admin
  password:
  ```bash
  cp .env.example .env   # then edit: at minimum SEED_ADMIN_PASSWORD
  ```
  Compose reads the same `.env` for the database credentials (`POSTGRES_*`).

### Everyday workflow

```bash
./scripts/db-start.sh            # start PostgreSQL (Docker), wait healthy, migrate
./scripts/db-seed.sh             # migrate + seed demo data (idempotent — run twice, no dupes)
./scripts/api-start.sh           # start FastAPI with hot reload on 127.0.0.1:8000
./scripts/frontend-start.sh      # start the SPA dev server on 127.0.0.1:5173 (proxies /api)
./scripts/api-availability.sh    # query the availability endpoint (defaults: next Tuesday, party 4)
# open http://127.0.0.1:5173/ for the customer booking UI (hot reload)
# or build once and open http://127.0.0.1:8000/ (FastAPI serves frontend/dist):
#   cd frontend && npm run build

./scripts/frontend-stop.sh       # stop the Vite dev server
./scripts/api-stop.sh            # stop FastAPI (and its reloader)
./scripts/db-stop.sh             # stop PostgreSQL — data persists in the volume
```

The customer flow (poster → date/party/slot → details → confirmation with
cancellation link → self-cancel via `/cancel/{manage_token}`) is served by the
SPA in both modes: Vite with an `/api` proxy in development, FastAPI
`StaticFiles` + SPA fallback in production. Deep links such as
`/cancel/{token}` survive refresh because non-API GET paths serve
`frontend/dist/index.html`; unknown `/api` paths keep JSON 404s. In
production (`ENVIRONMENT=production`) the app refuses to start without a
built `frontend/dist`.

Browse the database from your terminal:

```bash
./scripts/db-psql.sh                          # interactive psql
./scripts/db-psql.sh -c '\dt'                 # list tables
./scripts/db-psql.sh -c 'SELECT * FROM restaurants;'
```

### Configuration

Everything comes from the gitignored root `.env` (see `.env.example`):
`POSTGRES_PORT/USER/PASSWORD/DB/HOST`, `DATABASE_URL`, `SECRET_KEY`,
`SEED_ADMIN_PASSWORD`, optional `RESEND_API_KEY` (without it, emails are
skipped locally), `ENVIRONMENT` (development|test|production),
`API_PORT`, `FRONTEND_PORT`, and optional `VENUE_ADDRESS` / `VENUE_PHONE` /
`VENUE_EMAIL` (public contact details shown in the customer SPA via
`GET /api/venue`; unset fields are hidden).
Secrets are never committed; production values live in the Render dashboard.

### Retention job (90-day anonymization)

Reservations are anonymized 90 days after cancellation (or 90 days after the
reservation date when never cancelled): the customer reference, customer
note and manage token are cleared, `anonymized_at` is stamped and the
dedicated customer row is deleted in one transaction; the reservation row is
kept for statistics. Expired table notes are deleted in the same run
(ADR-0009). The job is idempotent.

```bash
./scripts/retention-run.sh     # local: runs against the Compose database only
# production / cron / Render scheduled job (uses the server's DATABASE_URL):
#   cd backend && python -m scripts.retention
```

### Seed safeguards

`scripts/db-seed.sh` refuses to run when `ENVIRONMENT=production`, when
`POSTGRES_HOST` is not a loopback address, or when `SEED_ADMIN_PASSWORD` is
unset — always before contacting any database. It always targets the local
Compose database derived from the `POSTGRES_*` variables, never an arbitrary
inherited `DATABASE_URL`.

### Tests

```bash
./scripts/db-start.sh
# create a disposable test database once:
./scripts/db-psql.sh -d postgres -c 'CREATE DATABASE testdb;'
./scripts/db-psql.sh -d testdb -c 'CREATE EXTENSION IF NOT EXISTS btree_gist;'
cd backend
DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/testdb .venv/bin/python -m pytest
.venv/bin/mypy app
```

CI runs the same suite against a `postgres:16` service on port 5433.

Frontend unit tests (vitest) run with:

```bash
cd frontend && npm test
```

### Migrating an existing `.pg/` database

The pre-Docker user-space database under `.pg/` is preserved. See
[docs/local-db-migration.md](docs/local-db-migration.md) for the opt-in
export (`scripts/db-export.sh`), restore-into-fresh-database
(`scripts/db-restore.sh`), verification and rollback procedure.

### Troubleshooting

- **Port 5432 already in use:** `scripts/db-start.sh` reports the conflicting
  process. Stop it (e.g. the legacy server:
  `.pg/pginstall/bin/pg_ctl -D .pg/data -m fast stop`) or set
  `POSTGRES_PORT=5433` in `.env`.
- **Docker daemon not reachable:** start it (`sudo systemctl start docker`) and
  make sure your user is in the `docker` group.
- **Backend can't connect:** make sure `./scripts/db-start.sh` ran first and
  `DATABASE_URL` in `.env` matches the `POSTGRES_*` values.
- **Logs:** `docker compose logs db` (database), `.api.log` (backend).
- **Never** run `docker compose down -v` unless you intend to delete the
  database volume.
