# Ticket 06 — Staff authentication and admin reservation management

## What was implemented

**Staff auth (ADR-0010)** — no JWT, cookie session:

- `POST /api/auth/login` — email + password checked against the Argon2id hash
  (`app/security/passwords.py`); on success the staff id is stored in an
  HTTP-only signed cookie (Starlette `SessionMiddleware`, signed with
  `SECRET_KEY`). 401 for unknown email / wrong password, 403 for a deactivated
  account. `last_login_at` is updated.
- `POST /api/auth/logout` — clears the session (204).
- `GET /api/auth/me` — current staff user, 401 without a session.
- Every admin endpoint uses the `get_current_staff` dependency (401 without a
  valid session) and is **scoped to the staff member's own `restaurant_id`**.

**Admin reservation API** (`/api/admin/...`, all staff-only):

- `GET /api/admin/reservations?date=YYYY-MM-DD` — the evening list: time, party
  size, customer contact, note, source, table allocation, lock status, override
  reason (cancelled ones included, marked).
- `POST /api/admin/reservations` — staff create (`phone` / `walk_in`).
  May override seating windows, the 15-min grid, the duration, the online
  party-size limit and the two-seatings cap — but only with an
  `override_reason`, which is then persisted and shows in the list.
  **Never overridable** (400/409): kitchen cutoff, closing time, capacity,
  the buffer, conflicts. Walk-ins may be anonymous: no customer row, no
  manage token. Contact is all-or-nothing (partial contact → 400).
- `POST /api/admin/reservations/{id}/cancel` — frees capacity in the same
  locked transaction (shared cancel core with the public token path, fresh
  allocation reads under the locks per ADR-0002). Idempotent.
- `POST /api/admin/reservations/{id}/lock` / `unlock` — `is_locked` is writable
  only here; locked reservations are never moved by the allocator.

## How it fits together

`api/auth.py`, `api/admin.py` (HTTP only) → `services/auth.py`,
`services/admin.py` (rules + transactions) → `repositories/` → models →
PostgreSQL. The API layer never imports models or repositories; services
return DTO-like NamedTuples (`StaffSession`, `AdminReservationInfo`).

## Testing

- 23 new HTTP seam tests (`test_auth_api.py`, `test_admin_api.py`): cookie
  login/logout/me, 401s, restaurant scoping, list fields, phone/walk-in create,
  anonymous walk-ins, override reason required + persisted, every
  non-overridable rule rejected, buffer respected, staff cancel, and a
  lock-blocks-reassignment / unlock-restores-it scenario.
- Full suite: **166 passed, 1 skipped**; `mypy app` clean (39 files).
- Live smoke test against a disposable seeded database: login sets the
  httponly cookie, admin list/create work, unauthenticated requests get 401.

## Try it from the terminal

```bash
./scripts/db-start.sh && ./scripts/db-seed.sh && ./scripts/api-start.sh
TOKEN=$(curl -s -c /tmp/ck -X POST localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"admin@demo-restaurant.example","password":"$SEED_ADMIN_PASSWORD"}')
curl -s -b /tmp/ck "localhost:8000/api/admin/reservations?date=$(date -d 'next tuesday' +%F)"
./scripts/api-stop.sh && ./scripts/db-stop.sh
```

## Limitations (accepted for the MVP)

- Staff create does not trigger automatic reassignment — on conflict it
  returns 409 (staff can cancel/move manually; manual move is ticket 07).
- `move` and table-notes CRUD are ticket 07, not here.
- One role only; no password reset flow.
