# Ticket 03 — what was implemented (short version)

Ticket: `.scratch/restaurant-booking-mvp/issues/03-seating-model-availability-api.md` (Status: done)

## In one sentence

The backend can now answer "which start times can still be booked on this date for this party size?" via `GET /api/availability?date=2025-06-03&party_size=4`, computed live from the database rules and existing reservations.

## The overall flow (how it fits together)

```
Browser/SPA ──HTTP──> GET /api/availability?date&party_size        (app/api/availability.py)
                              │
                              ▼
              available_slots()                                   (app/services/availability.py)
                              │
              ┌───────────────┼──────────────────┐
              ▼               ▼                  ▼
     seating.py      allocation.py      reservation_repository.py
     "which start   "which table       "which active reservations
      times exist    groups can        + protected intervals exist
      at all?"       seat them?"       on this evening?"
              └───────────────┴──────────────────┘
                              │
                              ▼
              a slot is bookable if SOME table group has enough
              capacity AND every table in it is free for
              [start, end + 15 min buffer) AND the table has
              fewer than 2 seatings that evening
                              │
                              ▼
              sorted start times (UTC) in the JSON response
```

All time math happens in the restaurant's timezone (Europe/Copenhagen from the DB); results are returned in UTC. Example: on a summer Tuesday, party of 2, empty restaurant → 8 slots: 17:30, 17:45, 18:00, 18:15 (first seating window) and 19:45, 20:00, 20:15, 20:30 (second window, derived as first + 120 min duration + 15 min buffer).

## The pieces

- **`app/services/seating.py`** — pure time logic, no database: the two seating windows, the 15-minute slot grid (anchored at midnight), and the opening-hours rules (start ≥ open, start < kitchen close, end ≤ close; close 00:00 = next midnight; no opening-hours row = closed day, e.g. Monday).
- **`app/services/allocation.py`** — candidate table groups: every single table, plus combinations within one enclave (tables with no enclave are never joined). Each candidate carries its combined capacity.
- **`app/services/availability.py`** — combines the two: horizon check (past dates and > 30 days out → no slots), party size ≤ `max_online_party_size`, then per slot checks buffered protected intervals of all active reservations (online, phone, walk-in all count) and the max-2-seatings-per-table-per-evening rule. Cancelled reservations free their tables again.
- **`app/repositories/`** — the actual SQL queries (restaurant config, active tables, active reservations with their protected intervals).
- **`app/api/availability.py` + `app/schemas/availability.py`** — the HTTP endpoint and its response shape: `{date, party_size, timezone, slots: [...]}`. 422 on bad input, 404 if no restaurant is configured, empty `slots` for closed/beyond-horizon days.

## Verified

- `pytest`: 74 passed (44 new — unit tests for the slot grid/windows/validation, DB integration tests for enclave combinations, buffers, pair rule, max-2 seatings, CET vs CEST, and HTTP tests for the endpoint). mypy: clean.
- Try it locally: `scripts/db-start.sh && scripts/db-seed.sh`, then `curl 'http://localhost:8000/api/availability?date=<next-Tuesday>&party_size=6'` with `uvicorn app.main:app` running from `backend/` — party 6 works (Enclave 1 combined), party 7 returns no slots.
