# Ticket 04 — what was implemented (short version)

Ticket: `.scratch/restaurant-booking-mvp/issues/04-online-booking-self-cancel.md` (Status: done)

## In one sentence

Customers can now book online (`POST /api/reservations`) and cancel via a secret manage-token link — with double-booking made impossible by row locks plus the database EXCLUDE constraint.

## The flow (how it fits together)

```
POST /api/reservations {name,email,phone,party_size,starts_at,note?}   (app/api/reservations.py)
  └─ create_reservation()                                     (app/services/booking.py)
       1. load restaurant + booking_rules                     (repositories)
       2. validate: party <= max_online_party_size (else 400 "contact the restaurant")
                    starts_at must be one of the evening's valid slots
                    (grid, windows, kitchen cutoff, closing, horizon, closed day)
       3. BEGIN txn: lock ALL active table rows SELECT ... FOR UPDATE (sorted by id)
       4. re-read reservations under the lock, re-validate buffered availability + max-2
       5. allocator picks best candidate: min (unused capacity, summed allocation_priority)
          — single table preferred, same-enclave combination for big parties
       6. insert customer row + reservation (source=online, manage_token=uuid4)
          + allocation rows with protected interval [start, end+15min buffer)
       7. COMMIT  → 201 {reservation, tables, manage_token, cancellation_link}
          EXCLUDE violation → rollback → 409 {detail, alternative_slots}

GET  /api/reservations/cancel/{token}   → show reservation behind the link (200 / 404)
POST /api/reservations/cancel/{token}   → status=cancelled + allocations deactivated
                                            in one locked txn → capacity freed immediately; idempotent
```

Invalid input (bad email, party_size < 1, note > 1000 chars, missing fields) is a **400 with field errors** — a global handler maps FastAPI's validation errors to 400 (ticket-03 tests updated from 422 to 400).

## The pieces

- **`app/services/booking.py`** — `create_reservation`, `cancel_reservation_by_token`, `get_reservation_by_token`, exceptions (`BookingValidationError`→400, `SlotConflictError`→409, `ReservationNotFoundError`→404). Service returns a `ReservationResult`; the API maps it to the DTO (strict layering).
- **`app/schemas/reservation.py`** — `ReservationCreate` (EmailStr needs the `email-validator` package, added to requirements), `ReservationResponse`, `ConflictResponse`.
- **`app/api/reservations.py`** — the three endpoints; HTTP only, no repository/model imports.
- **`app/services/availability.py`** — refactored to expose a shared `EveningContext` (valid slots + per-table protected intervals + seating counts), so booking re-validates with exactly the same rules as availability.
- **`app/services/allocation.py`** — `CandidateAllocation` now also carries summed `allocation_priority` for the tie-breaker.

## Verified

- `pytest`: 104 passed (28 new) — integration (rows persisted, token cancel frees capacity, allocator picks table 1 for party 4 and Enclave 1 for party 6), HTTP seam (201/400/409/404, field errors), and thread-based concurrency (two bookings same slot → exactly one 201 + one 409; double-cancel safe). mypy clean.
- Live: `scripts/api-start.sh`, then `curl -X POST localhost:8000/api/reservations ...` → 201 with link; repeat → 409 with the 4 remaining slots; `curl -X POST .../cancel/{token}` → 200 cancelled and the slot is bookable again.
