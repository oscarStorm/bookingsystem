# Ticket 01 — what was implemented (short version)

Ticket: `.scratch/restaurant-booking-mvp/issues/01-backend-bootstrap.md` (Status: done)

## In one sentence

A runnable FastAPI backend skeleton exists: it starts locally, answers `GET /health` with 200, reads all config from environment variables, and CI runs the test suite on every push.

## The pieces

- **`backend/app/`** — the layered skeleton: `api/` (HTTP endpoints), `config/` (settings), `schemas/` (Pydantic DTOs, separate from ORM per ADR-0001), `models/` (SQLAlchemy tables), `repositories/` (SQL queries), `services/` (business rules), `security/`, `database/` (engine + session factory, created lazily so `/health` works without a DB), `main.py` (builds the app, mounts routers).
- **`backend/app/config/settings.py`** — pydantic-settings reading **only env vars** (`.env` gitignored, `.env.example` committed): `DATABASE_URL`, `SECRET_KEY`, `RESEND_API_KEY`, `SEED_ADMIN_PASSWORD`. Missing required values fail fast; no secrets in git.
- **`backend/app/api/health.py`** — `GET /health` → `{"status": "ok"}` (used by Render health checks).
- **`backend/tests/`** — pytest infrastructure (`conftest.py` sets test env vars before imports; DB tests run against a `testdb` PostgreSQL). Tests cover the HTTP seam (`/health`), the config seam, and git hygiene (`.env` ignored, not tracked).
- **`.github/workflows/tests.yml`** — GitHub Actions: postgres:16 service + `pytest` on every PR and push to `main`.

## Verified

- `pytest`: green (8 tests at the time). mypy: clean. CI on `main`: green.
- The layering rule was later enforced strictly (ticket 03): `api → services → repositories → models/ORM → PostgreSQL`.
