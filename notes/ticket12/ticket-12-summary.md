# Ticket 12 — Admin settings API (tables, opening hours, booking rules)

## What was implemented

Staff-scoped settings endpoints under `/api/admin/settings/*` (all require the
staff session cookie, 401 otherwise; all scoped to the staff member's own
restaurant, 404 for other restaurants' rows). Layering unchanged:
`api/settings.py` (HTTP only) → `services/settings.py` (validation, DTO
NamedTuples) → repositories → models → PostgreSQL.

- **Restaurant record**: `GET/PATCH /api/admin/settings/restaurant` — name,
  IANA timezone (validated via `ZoneInfo`), `booking_horizon_days` (≥ 1).
- **Booking rules**: `GET/PUT /api/admin/settings/booking-rules` (partial
  update). Validated: positive duration/slot interval, non-negative buffer,
  caps ≥ 1, `first_seating_start <= first_seating_last_start`.
- **Opening hours**: `GET /api/admin/settings/opening-hours` (all 7 weekdays,
  closed day = null times), `PUT /…/{day_of_week}` (upsert;
  `open_time < kitchen_close_time` strictly, `close_time <= open_time` = next-day
  closing allowed per ADR-0004), `DELETE /…/{day_of_week}` (closes the day).
- **Tables**: `GET/POST /api/admin/settings/tables`,
  `PATCH/DELETE /…/tables/{id}` — number unique per restaurant, enclave must
  belong to the restaurant, and: a table cannot be shrunk below the total
  capacity its active future reservations need (per-reservation allocation sum),
  cannot be deactivated while it has upcoming reservations, and cannot be
  deleted while any allocation history references it (deactivate instead).

All mutations take the table locks first (`lock_all_restaurant_tables`, sorted
by id — same lock order as booking, ADR-0002), so settings changes serialize
safely against concurrent bookings.

**Dynamic rules**: availability/booking already read rules, hours and tables
from the database on every request — no rule value is hardcoded in the
reservation logic. Proven by tests: changing `first_seating_last_start` or
`slot_interval_minutes` via the API changes the public `/api/availability`
output immediately; changing opening hours (later open / closed day) and
deactivating a table likewise change availability.

## Hardening (review round 2)

- **Concurrent rule edits**: `update_booking_rules` now locks the tables (by id)
  and re-reads the booking-rules row `FOR UPDATE` with `populate_existing=True`
  before validating, so a conflicting concurrent edit is validated against the
  committed values and rejected (deterministic two-session regression test:
  17:30–18:15 → A sets start 18:00, B's last-start 17:45 is rejected; persisted
  window verified via a fresh session).
- **Combined tables**: changing/clearing a table's enclave is rejected (400)
  when an active future multi-table reservation would become invalid
  (party of six on tables 3+4+5, clearing table 3's enclave → 400, config and
  allocations intact).
- **Numeric limits**: horizon ≤ 3650 days, duration/buffer ≤ 10080 min, slot
  interval ≤ 1440 min (schema bounds + service checks → clear 400); 10,000,000
  values rejected, availability still works afterwards.
- **Restaurant-local times**: timezone-bearing inputs (17:30:00Z) rejected with
  400 across booking rules and opening hours (schema validator + service
  backstop); saved settings stay intact.
- **Kitchen cutoff vs closing**: `kitchen_close_time` later than `close_time`
  rejected (400), compared at full precision (seconds/microseconds included)
  with ADR-0004's complete `close_time <= open_time` next-day rule — a
  19:00:30 cutoff vs 19:00:00 closing is rejected, an exact match is allowed,
  and next-day midnight closing (17:00/21:00/00:00) stays valid; rejected
  updates leave the saved hours unchanged.

## Testing

`backend/tests/test_settings_api.py` (23 tests): 401 on every endpoint without
a session; seed values returned; rule-change → availability proof; invalid
rules/hours rejected with 400 (incl. open ≥ kitchen close); next-day closing
allowed; table CRUD + duplicate number + unknown enclave; shrink-below-
reservation and deactivate-with-reservations guards; delete-with-history
guard; deactivated table disappears from availability; duplicate table
number → 409 both via the pre-check and via the unique-constraint race backstop
(translated in the service with rollback, never in the API layer); restaurant
update + bad timezone/horizon; and restaurant scoping (a second restaurant's
staff sees only its own data, 404 on the seeded restaurant's tables).
