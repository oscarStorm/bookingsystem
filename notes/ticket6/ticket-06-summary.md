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

- 29 new HTTP seam tests (`test_auth_api.py`, `test_admin_api.py`,
  `test_admin_concurrency.py`, `test_session_cookie.py`): cookie
  login/logout/me, 401s, restaurant scoping, list fields, phone/walk-in create,
  anonymous walk-ins, override reason required + persisted, every
  non-overridable rule rejected (incl. second-precision closing), buffer
  respected, seating-compliant allocation preference, staff cancel, a
  lock-blocks-reassignment / unlock-restores-it scenario, a deterministic
  lock-race 404 test, and Secure-cookie environment tests.
- Full suite: **172 passed, 1 skipped**; `mypy app` clean (39 files).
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

## Hardening round (independent review findings, all fixed + regression-tested)

1. **Closing-time precision**: `slot_is_valid` now compares at second
   precision (was minute-truncated). 20:45:30 + 195 min → ends 00:00:30 →
   400; ending exactly at 00:00 closing → 201 (ADR-0004 preserved).
2. **Seating-compliant allocation**: staff create prefers candidates that
   satisfy the max-seatings cap; a cap-exceeding table is used only when
   nothing compliant fits (then `override_reason` is required). A party of 2
   now gets the free 4-top instead of a 400 when the 2-top is at its limit.
3. **Lock races**: `set_locked`/`cancel_reservation` re-read the reservation
   `FOR UPDATE` after the table locks with `populate_existing=True`, so the
   identity-mapped object from the preliminary read is refreshed under the
   lock (with `expire_on_commit=False` it would otherwise stay stale and a
   concurrent lock/unlock could be silently overwritten). A deleted row
   yields a clean 404 (no assert/StaleDataError). Two deterministic threaded
   regression tests: concurrent delete → 404, and concurrent lock while an
   unlock is paused after its preliminary read → returned and persisted
   state agree (verified to fail without the fix).
4. **Production cookies**: the session cookie is `Secure` automatically when
   `ENVIRONMENT=production`; development/test stay on plain HTTP. Tested both.

## Item 5 — staff reassignment (investigation, recommendation only)

Allowing staff create to trigger ticket 05's automatic reassignment is
*technically consistent* — the allocator only moves unlocked, unstarted
reservations and never overrides the new reservation's own conflict — but it
would move **online customers' reservations without any notification** as a
side effect of a phone booking, and staff currently have no move UI to see or
undo the result.

**Recommendation: keep 409-on-conflict for staff create in the MVP** and
revisit after ticket 07 (manual move), when staff have visibility and
control. No conflict with existing requirements either way: ADR-0005 governs
the allocator, ticket 06 says staff never override conflicts (reassignment
resolves them by moving *others*, which is a different mechanism), so both
readings are defensible — deferring is the lower-risk one. Not implemented.

## Limitations (accepted for the MVP)

- Staff create does not trigger automatic reassignment — on conflict it
  returns 409 (staff can cancel/move manually; manual move is ticket 07).
- `move` and table-notes CRUD are ticket 07, not here.
- One role only; no password reset flow.
