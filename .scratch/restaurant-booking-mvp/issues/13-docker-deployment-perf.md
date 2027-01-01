# 13: Docker image, deployment wiring, and performance test

**What to build:** A multi-stage root Dockerfile (Node stage builds the Svelte SPA from the lockfile; Python stage installs runtime deps incl. Alembic/psycopg, dev deps separate) plus root `.dockerignore` (exclude secrets, .env, .pg, backups, logs, venvs, node_modules, git metadata). Executable startup script with bounded DB-readiness check that runs `alembic upgrade head` once per single-instance startup (replaces the paid Render pre-deploy step) and then execs Uvicorn with signal passthrough; abort on migration failure. The image serves the API and the built `dist/` via FastAPI StaticFiles on one service (client-route fallback to index.html, JSON errors for unknown API paths). Compose `app` service under the `full` profile using this image, healthy db dependency, HTTP health check on /health, no source mounts. Render free Docker web service (root context, root Dockerfile, /health, deploy from main after green checks, initial onrender.com URL) and separate Neon PostgreSQL 16 Frankfurt with `sslmode=require`; startup migrations in the image, never automatic seeding in prod. k6 scenario (50 VU, 5 measured minutes after warm-up, mixed availability + realistic booking attempts, disposable fixtures, valid dates, emails disabled, guard against production targets) asserting warm p95 < 1000 ms with documented command/dataset/results; distinguish cold starts. CI: pytest on PRs/pushes to main plus frontend checks, Docker build and full-stack smoke. Branch protection on `main` requiring green PRs where authorized.

**Blocked by:** 10, 11, 14.

**Status:** ready-for-agent

- [ ] `docker build -t bookingsystem:local .` succeeds; image contents inspected for accidental credentials; `docker compose --profile full up --build -d --wait` serves /health, /docs, the SPA at localhost:8000 and deep links surviving refresh; fresh unseeded stack has no demo rows; restart with existing data works; migration failure on a disposable DB makes the app exit before serving
- [ ] `./scripts/db-seed.sh` works in full-stack mode without host Python, after startup migrations finish
- [ ] The k6 script runs locally against a test database and reports warm p95 < 1 s
- [ ] CI is green on `main` with branch protection requiring green PRs
