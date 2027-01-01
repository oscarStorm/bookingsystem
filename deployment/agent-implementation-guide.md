# Implement local development and single-container hosting

Build one Svelte/Vite SPA and FastAPI application image. Run it locally and on one free Render web service at its initial `onrender.com` URL. Keep PostgreSQL 16 separate. Use Docker Compose locally and Neon in Frankfurt for production. Preserve SQLAlchemy 2.x, Alembic, existing business rules, API contracts and the demo seed.

This is an implementation brief. The commands below describe the workflows to deliver and verify. They assume the repository root as the working directory.

## 1. Plan the tickets before editing code

Read [AGENTS.md](../AGENTS.md), the [issue tracker conventions](../docs/agents/issue-tracker.md), [ADR 0012](../docs/adr/0012-deployment-render-neon-ci.md) and the [deployment plan](deployment-plan.md). Check the current branch, working tree and [MVP issues](../.scratch/restaurant-booking-mvp/issues/). Preserve work in progress.

- Create a separate next-numbered ticket for local PostgreSQL, script compatibility and data migration if none covers it. This work can proceed independently of the SPA.
- Keep the customer and staff flows in tickets [10](../.scratch/restaurant-booking-mvp/issues/10-customer-spa.md) and [11](../.scratch/restaurant-booking-mvp/issues/11-admin-spa.md). Respect their blockers. Share one frontend project. The first SPA ticket to land establishes the Vite setup and development scripts.
- Amend [ticket 13](../.scratch/restaurant-booking-mvp/issues/13-docker-deployment-perf.md) to depend on both frontend tickets and the local infrastructure ticket. Add full-stack Compose, startup migrations, routing and the verification criteria below. Replace the paid pre-deploy step.
- Start each implementation ticket from current main on its own `ticket/NN-<slug>` branch. Review with `git diff main...HEAD`. Use PRs and green CI. Never commit directly to main. Record unresolved dependencies and keep working on independent tickets.

Done when each change has an owner ticket and its prerequisites are explicit.

## 2. Preserve local data before changing scripts

Inspect `scripts/db-*.sh`, `scripts/api-*.sh`, `backend/scripts/seed.py`, settings and migrations. The old server uses `.pg/data` and normally occupies port 5432. A new named volume starts empty. Seeding cannot recover existing bookings.

1. Provide a documented, opt-in export and restore path while the legacy tools still work. Check the source database, port and server identity without printing credentials. Keep a working way to stop and restart the old server after switching scripts.
2. Use PostgreSQL 16 tools to create a custom-format logical dump outside Git and the build context. Verify the archive with `pg_restore --list`. Restore into a fresh isolated database on a different port, with appropriate ownership and extension permissions. Restore before applying pending migrations.
3. Compare migration revisions, key row counts and a representative availability query. Check `btree_gist`. Rehearse on disposable data. Keep the original data directory and backup intact. Document rollback to the old connection and server, including how to avoid losing writes after cutover.
4. Detect port conflicts and report the process or port and recovery steps. Never silently stop another server, reuse its data directory in Docker, overwrite a populated database or delete volumes during normal shutdown.

Done when a developer can choose a fresh demo database or migrate existing data, and can revert safely.

## 3. Deliver database-only Compose and host development

Create root `docker-compose.yml`. Start `db` by default with `postgres:16`, a named volume, local credentials from the environment, a configurable loopback port and a `pg_isready` health check. Reserve the `full` profile for the app. Use the same development volume across modes. Keep automated tests and load tests isolated from it.

| Setting | Host development | Full local stack | Render |
|---|---|---|---|
| Database host | 127.0.0.1 and mapped port | db:5432 | Neon endpoint with TLS |
| Application | Vite 5173 and Uvicorn 8000 | App on localhost:8000 | Uvicorn on Render's PORT |
| Browser API | Vite proxy to FastAPI | Same origin | Same origin |
| Demo data | Explicit seed | Explicit seed | Never automatic |

Update `.env.example` with safe placeholders and explain how to create a gitignored root `.env`. Preserve `DATABASE_URL`, `SECRET_KEY`, `SEED_ADMIN_PASSWORD`, optional `RESEND_API_KEY` and `ENVIRONMENT`. Document local database variables and port overrides. Build consistent psycopg URLs with correctly encoded credentials. Use the Compose service address inside containers. Keep production credentials out of local defaults. Disable real mail locally by default.

Keep the shell entry points executable and usable from a fresh checkout. Share setup logic. Supply a documented, repeatable dependency installation step for Python and Node. Avoid reinstalling dependencies on every seed.

| Command under scripts/ | Required behavior |
|---|---|
| db-start.sh | Start Compose db, wait with a timeout, apply Alembic to head for host development and surface errors |
| db-stop.sh | Stop the local database without deleting its volume |
| db-psql.sh | Open psql against the configured Compose database |
| db-seed.sh | Validate the target before any migration or write, wait for readiness, migrate if needed and invoke the existing Python seed |
| api-start.sh / api-stop.sh | Preserve port, logging and process management. Enable local reload and stop the reloader and its children |
| api-availability.sh | Exercise the current API in either mode |
| frontend-start.sh / frontend-stop.sh | Start and stop Vite with hot reload, clear port errors and useful logs |

Restrict the local seed wrapper to the expected local Compose database. Reject production environments, unexpected hosts or databases and missing admin passwords before mutation. Prefer executing with a known local connection over inheriting an arbitrary URL. Test rejection using dummy values without contacting production. Keep any production bootstrap separate and manual.

Exercise the following after first-run setup and once the frontend exists.

```bash
./scripts/db-start.sh
./scripts/db-seed.sh
./scripts/db-seed.sh
./scripts/api-start.sh
./scripts/frontend-start.sh
./scripts/api-availability.sh
```

Check the demo restaurant, Copenhagen schedule, rules, two enclaves, seven tables and one admin on a fresh database. Confirm the second seed creates no duplicates. Verify hot reload in both processes and persistence after stop and restart. Local runtime must work without Render, Neon or Resend credentials.

## 4. Integrate customer and staff routes into one SPA

Use root `frontend/` with Svelte, Vite, a committed lockfile and reproducible build scripts. Use relative API paths and proxy API requests during development. Verify staff cookie sessions through the proxy. Reuse ticket 10 and 11 acceptance flows, including direct navigation to cancellation links and protected admin pages.

In `backend/app/main.py`, register API, health and documentation routes before frontend handling. Serve compiled assets with FastAPI StaticFiles. Serve index.html for valid client routes on navigation and refresh. Preserve JSON errors for unknown API paths, missing asset 404s and method errors. Keep backend-only tests and development usable without dist. Fail clearly if the packaged runtime lacks its frontend.

Done when customer booking through cancellation and staff login through reservation management work in-browser, including refreshes, and routing regression tests pass.

## 5. Package and test the production image locally

Create a root `Dockerfile` and `.dockerignore`. Use the repository root as Docker build context.

- Build frontend/dist in a Node stage using the lockfile. In a Python stage install runtime dependencies, including Alembic and psycopg. Separate pytest, mypy and other development dependencies and update CI installation accordingly.
- Copy the application, migration configuration, migration files and compiled assets to predictable locations. Include the seed module if the local wrapper runs inside the image. Exclude secrets, .env files, .pg, backups, logs, virtual environments, node_modules, Git metadata and unrelated workspace files. Inspect image contents and build history for accidental credentials.
- Run from the directory containing alembic.ini. Use an executable startup script with bounded database readiness handling. Run migrations once per single-instance startup, including cold starts. Abort on failure and pass signals to Uvicorn.

```sh
#!/bin/sh
set -eu
# Perform the bounded database readiness check here.
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
```

Add an `app` service under Compose profile `full` using this Dockerfile, healthy db dependency and an HTTP health check on /health. Use the production entrypoint without source mounts or dev servers. Make db-seed.sh work in this mode without host Python, including when the app is already running. Wait until startup migrations finish before seeding.

```bash
./scripts/frontend-stop.sh
./scripts/api-stop.sh
docker compose config --quiet
docker build -t bookingsystem:local .
docker compose --profile full up --build -d --wait
./scripts/db-seed.sh
curl -fsS http://localhost:8000/health
./scripts/api-availability.sh
docker compose --profile full down
```

Verify /health returns {"status":"ok"}, /docs loads, the SPA works at localhost:8000 and a deep link survives refresh. Repeat startup with existing data. Verify a fresh unseeded stack has no demo rows. Simulate migration failure on a disposable database and confirm the app exits before serving traffic.

## 6. Configure delivery and measure performance

- Keep GitHub Actions pytest against PostgreSQL 16 on PRs and pushes to main. Review backend/tests/conftest.py before running tests. Set an explicit disposable test URL. Add frontend checks, Docker build and full-stack smoke coverage. Verify required checks and branch protection where authorized.
- Document or configure one free Render Docker web service with repository root context, root Dockerfile, /health and deploys from main after passing checks. Use the initial Render URL. Keep migrations in startup. The single-instance assumption needs revisiting before scaling. Use backward-compatible migrations while an older deployment may still serve requests.
- Configure separate Neon PostgreSQL 16 in Frankfurt with a SQLAlchemy psycopg URL and sslmode=require. Set production environment, session secret and Resend key through Render. Supply the admin password only to an explicit bootstrap operation if required. Verify that missing mail credentials in development skip delivery without blocking bookings.
- Document accepted free-tier cold starts separately from warm results. Implement a k6 scenario with 50 virtual users for five measured minutes after warm-up, mixing availability and realistic booking attempts. Use disposable fixtures, valid dates and disabled emails. Guard against production targets. Require warm p95 below 1000 ms. Check response correctness and report expected conflicts, unexpected errors, throughput and latency by operation. A run of fast failures cannot pass.
- Record the actual target, command, dataset and results. Distinguish local results from hosted measurements. If hosting access is unavailable, supply exact dashboard steps and identify unverified settings. Never report a live deployment or passing benchmark without evidence.

## 7. Close out each ticket

Update README.md, .env.example, the deployment plan, ADR 0012 or a superseding ADR, conflicting PRD sections and relevant issue checklists. Preserve decision history. Remove stale backend-only build context, separate frontend hosting and paid pre-deploy instructions from the active runbook.

Include prerequisites, first-run setup, both workflows, mode switching, port troubleshooting, migration and restore instructions, seed safeguards, logs, shutdown, testing and deployment verification. Check commands on a clean disposable environment and a populated restart.

Hand back the branch and ticket, changed files, commands actually run, test outcomes, unresolved blockers and any external configuration still pending. Keep incomplete acceptance items open.
