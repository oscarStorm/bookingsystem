# Ticket 07 — Manual table move and staff table notes

## What was implemented

**Staff move (ADR-0006)** — `POST /api/admin/reservations/{id}/move` with
`{table_ids: [...]}`:

- Atomic in-place allocation change inside one locked transaction (all active
  tables `FOR UPDATE` by id, then the reservation row `FOR UPDATE` with
  `populate_existing=True` — the ticket-06 hardening pattern). Old allocation
  rows are deleted and new ones inserted with the **same protected
  interval**, one commit; the EXCLUDE constraint is the backstop (→ 409).
- The reservation's **id, times, party size, customer and manage token are
  untouched** — only allocation rows change (test asserts the full row state
  before/after).
- Rejections: locked, already started, or cancelled → **409**; unknown id
  or other restaurant's reservation → **404**; invalid target (unknown
  table, mixed enclaves, capacity < party, target table at max seatings)
  → **400**; target busy for the protected interval → **409**.

**Table notes** — staff-only CRUD, scoped to the staff member's restaurant:

- `POST /api/admin/tables/{table_id}/notes` {content, expires_at?} → 201
  (expiry optional, must be future)
- `GET /api/admin/tables/{table_id}/notes` → list
- `DELETE /api/admin/notes/{note_id}` → 204
- Notes are staff-visible only and **never affect availability or capacity**
  (nothing in the availability/allocator path reads them — tested: identical
  bookable slots with notes present). Expired notes are listed until the
  ticket-09 retention job deletes them.

All endpoints require a staff session (401 otherwise).

## Flow

`api/admin.py` (HTTP only) → `services/admin.py::move_reservation` /
`services/tables.py` → `repositories/` → models → PostgreSQL.

## Testing

- 13 new HTTP seam tests (`test_admin_move_notes.py`): move preserves
  identity + changes only allocations, enclave-combination move, locked /
  started / cancelled / unknown rejections, invalid targets, conflict 409,
  max-seatings rejection, restaurant scoping, 401; notes create/list/delete
  with and without expiry, past-expiry 400, scoping, 401, availability
  unaffected.
- Full suite: **186 passed, 1 skipped**; `mypy app` clean (41 files).
- Live smoke test on a disposable seeded DB: login → create reservation →
  move to table 1 → note create/list → unauthenticated 401.

## Try it from the terminal

```bash
./scripts/db-start.sh && ./scripts/db-seed.sh && ./scripts/api-start.sh
curl -s -c /tmp/ck -X POST localhost:8000/api/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"admin@demo-restaurant.example","password":"$SEED_ADMIN_PASSWORD"}'
# create an online reservation, then move it to table 1:
curl -s -b /tmp/ck -X POST localhost:8000/api/admin/reservations/1/move \
  -H 'Content-Type: application/json' -d '{"table_ids":[1]}'
curl -s -b /tmp/ck -X POST localhost:8000/api/admin/tables/1/notes \
  -H 'Content-Type: application/json' -d '{"content":"Wobbly leg"}'
curl -s -b /tmp/ck localhost:8000/api/admin/tables/1/notes
./scripts/api-stop.sh && ./scripts/db-stop.sh
```
