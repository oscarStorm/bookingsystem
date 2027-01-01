# 05: Automatic reassignment of unlocked, unstarted reservations

**What to build:** The allocator's reassignment capability per ADR-0005: when no conflict-free candidate exists without moving existing reservations, unlocked and not-yet-started reservations may be reassigned — allocations only, with id, times, customer, and manage_token preserved; started or locked reservations are never moved; customers are never notified. Preference order: validity → preserve useful table combinations → minimize reassignments → minimize unused seating capacity → allocation_priority (lower first). Availability queries may simulate reassignment plans but never apply them; every plan is re-validated inside the booking transaction before commit.

**Blocked by:** 04.

**Status:** done

- [x] A booking succeeds by reassigning an unlocked, unstarted reservation; the moved reservation keeps id, times, customer, and token
- [x] Locked or already-started reservations are never reassigned (integration test)
- [x] Availability reflects simulated reassignment without persisting it — no allocation rows change on a GET
- [x] Concurrency test: booking while a reassignment plan is needed → exactly one winner, 409 for the loser

## Comments

Implemented on branch `ticket05`: new `services/reassign.py` (ExistingReservation.movable = unlocked AND not started; find_reassignment_plan = pure backtracking search scored by (moves, unused capacity, allocation_priority), non-conflicting reservations stay put). `services/booking.py` create_reservation now falls back to a reassignment plan inside the locked transaction (re-validated after FOR UPDATE + ctx reload) and applies moves via allocation rows only (`_apply_moves` copies protected_from/until unchanged). `services/availability.py` simulates plans per slot on the read path without persisting. 7 new tests (111 total), mypy clean; ticket-03/04 tests that intend a reservation to block a slot now use is_locked=True. Code review: no hard violations; spec-conformant.
