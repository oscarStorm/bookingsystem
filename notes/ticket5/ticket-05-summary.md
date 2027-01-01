# Ticket 05 — what was implemented (short version)

Ticket: `.scratch/restaurant-booking-mvp/issues/05-automatic-reassignment.md` (Status: done)
Merged to `main` as merge commit **`eab3233`** ("Merge ticket 05: automatic reassignment of unlocked, unstarted reservations"), pushed to GitHub. CI on main @ `eab3233`: run 53166952626 — **success**.

## In one sentence

When a new booking has no free table, the system can now **move existing reservations to other tables** (allocation only — id, times, customer and manage token stay the same) so the new party still gets seated; locked or already-started reservations are never moved.

## The flow (how it fits together)

```
POST /api/reservations  (party that doesn't fit anywhere free)
  └─ create_reservation()                                  (app/services/booking.py)
       1-5. same as ticket 04: validate, lock ALL tables FOR UPDATE, re-read, try direct allocation
       6. no direct candidate fits  →  find_reassignment_plan()   (app/services/reassign.py)
            - collect all active reservations on the evening
            - movable = unlocked AND not yet started (locked/started are immovable)
            - backtracking search over "who sits where", supporting cascading moves
              (moving A frees a table for B) and max-seatings conflicts
            - score complete arrangements by the ADR-0005 preference order:
              valid → preserve useful enclave combinations → fewest moves →
              least unused capacity overall → lowest allocation_priority
            - bounded by SEARCH_NODE_BUDGET = 20 000 nodes (perf guard)
       7. plan re-validated INSIDE the locked transaction, then applied by
          rewriting only allocation rows (protected intervals unchanged)
       8. COMMIT → 201, same as before (409 only if even reassignment can't help)

GET /api/availability  →  may SIMULATE a plan per slot to show slots that only
                         exist thanks to reassignment — but never persists anything
                         (pure function; a GET changes no rows)
```

## The pieces

- **`app/services/reassign.py`** (new) — `ExistingReservation.movable`, `find_reassignment_plan()`: pure search, returns the best arrangement or None. No DB writes.
- **`app/services/booking.py`** — `create_reservation` falls back to a reassignment plan inside the locked transaction and applies it via `_apply_moves` (allocation rows only). `cancel_reservation_by_token` now re-reads allocation rows **after** acquiring the table locks — fixes a race where a concurrent reassignment could delete/replace rows between the preliminary read and the update (`StaleDataError`).
- **`app/services/availability.py`** — simulates plans on the read path so availability reflects reassignment possibilities without applying them.
- Locking strategy is consistent everywhere: lock tables sorted by id → reservations by id → allocation rows, all inside one transaction.

## Verified

- Merged: `ticket05` (`5df8b10`) merged into `main` as `eab3233`; `git diff main ticket05` is empty (main contains the complete implementation). Local `main` = `origin/main` = `eab3233`.
- CI: GitHub Actions run 53166952626 on push to `main` @ `eab3233` — completed, success.
- `pytest`: 116 passed — includes cascading-reassignment chains, full ADR-0005 preference order, max-seatings-driven moves, locked/started immovability, availability-simulation purity (no rows change on GET), and deterministic concurrency tests (booking race → exactly one 201 + one 409; cancellation paused before locks, racing a reassignment of the same reservation, then resumed → cancellation still succeeds, all its allocations inactive, no overlapping active allocations). mypy clean (30 files).
- Known MVP limitations (accepted): heuristic min-moves search and the 20 000-node budget mean the globally optimal plan is not guaranteed in pathological cases.
