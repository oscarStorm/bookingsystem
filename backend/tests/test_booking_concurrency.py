"""Concurrency tests (ADR-0002): two simultaneous bookings for the same
table/slot -> exactly one succeeds and one conflicts; simultaneous cancels
of the same reservation are safe. Uses real threads with separate sessions
against the test database; table-row locks + the EXCLUDE constraint do the
serialization."""

import threading
from datetime import datetime, time

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import BookingRules, Reservation, ReservationTableAllocation, Restaurant
from app.services.availability import available_slots
from app.services.booking import (
    SlotConflictError,
    cancel_reservation_by_token,
    create_reservation,
)
from conftest import TZ, UTC, allocation_table_ids, local, make_restaurant, make_reservation, make_single_table_restaurant, next_weekday


@pytest.fixture()
def single_table(db_session, db_engine):
    restaurant, table = make_single_table_restaurant(
        db_session, duration_minutes=120, buffer_minutes=15
    )
    return db_engine, restaurant, table


def test_two_simultaneous_bookings_same_slot_exactly_one_wins(single_table):
    db_engine, restaurant, table = single_table
    evening = next_weekday(1)
    with Session(bind=db_engine) as s:
        rules = s.scalar(select(BookingRules))
        start = available_slots(s, restaurant, rules, evening, party_size=2)[0]

    results = []
    barrier = threading.Barrier(2)

    def book():
        with Session(bind=db_engine) as s:
            barrier.wait(timeout=10)  # start both at the same time
            try:
                r = create_reservation(
                    s, name="T", email="t@example.com", phone="1",
                    party_size=2, starts_at=start,
                )
                results.append(("ok", r.id))
            except SlotConflictError as exc:
                results.append(("conflict", len(exc.alternative_slots)))

    threads = [threading.Thread(target=book) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(r[0] for r in results) == ["conflict", "ok"]
    with Session(bind=db_engine) as s:
        assert s.scalar(select(func.count(Reservation.id))) == 1
        # exactly one active allocation on the table
        active = s.scalars(
            select(ReservationTableAllocation).where(ReservationTableAllocation.is_active.is_(True))
        ).all()
        assert len(active) == 1


def test_simultaneous_cancels_are_safe(single_table):
    db_engine, restaurant, table = single_table
    evening = next_weekday(1)
    with Session(bind=db_engine) as s:
        rules = s.scalar(select(BookingRules))
        start = available_slots(s, restaurant, rules, evening, party_size=2)[0]
        reservation = create_reservation(
            s, name="C", email="c@example.com", phone="1", party_size=2, starts_at=start
        )
        token = reservation.manage_token

    outcomes = []
    barrier = threading.Barrier(2)

    def cancel():
        with Session(bind=db_engine) as s:
            barrier.wait(timeout=10)
            try:
                r = cancel_reservation_by_token(s, token)
                outcomes.append(r.status)
            except Exception as exc:  # noqa: BLE001 - record any failure
                outcomes.append(f"error: {exc}")

    threads = [threading.Thread(target=cancel) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert outcomes == ["cancelled", "cancelled"]
    with Session(bind=db_engine) as s:
        reservation = s.scalar(select(Reservation))
        assert reservation.status == "cancelled"
        assert reservation.cancelled_at is not None
        active = s.scalars(
            select(ReservationTableAllocation).where(ReservationTableAllocation.is_active.is_(True))
        ).all()
        assert active == []  # capacity freed exactly once


def test_booking_while_reassignment_needed_exactly_one_winner(db_session, db_engine):
    # Floor plan: T1 cap 4; enclave {T2,T3} cap 2 each. Two movable party-2
    # reservations sit on T1 and T2 at the slot, so a party-4 booking needs a
    # reassignment plan. Two threads race for it: exactly one may win.
    restaurant = make_restaurant(db_session, [(1, 4, None, 1), (2, 2, 1, 20), (3, 2, 1, 21)])
    evening = next_weekday(1)
    with Session(bind=db_engine) as s:
        rules = s.scalar(select(BookingRules))
        start = available_slots(s, restaurant, rules, evening, party_size=2)[0]
        make_reservation(s, [1], local(evening, time(17, 30)), restaurant_id=restaurant.id)
        make_reservation(s, [2], local(evening, time(17, 30)), restaurant_id=restaurant.id)

    results = []
    barrier = threading.Barrier(2)

    def book():
        with Session(bind=db_engine) as s:
            barrier.wait(timeout=10)
            try:
                r = create_reservation(
                    s, name="R", email="r@example.com", phone="12345678",
                    party_size=4, starts_at=start,
                )
                results.append(("ok", r.id))
            except SlotConflictError:
                results.append(("conflict", None))

    threads = [threading.Thread(target=book) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(r[0] for r in results) == ["conflict", "ok"]
    with Session(bind=db_engine) as s:
        # the winner's reservation exists exactly once, on one candidate set
        assert s.scalar(select(func.count(Reservation.id)).where(Reservation.party_size == 4)) == 1


def test_cancel_paused_before_locks_races_reassignment_of_same_reservation(
    db_session, db_engine, monkeypatch
):
    # Deterministic regression for the StaleDataError race: cancellation is
    # paused right before it acquires table locks; meanwhile a booking commits
    # that REASSIGNS the very reservation being cancelled (its allocation rows
    # are deleted and re-inserted). Cancellation resumes and must re-read the
    # allocation rows under the locks — never use pre-lock reads.
    import app.services.booking as booking_mod

    restaurant = make_restaurant(db_session, [(1, 4, None, 1), (2, 2, None, 2)])
    evening = next_weekday(1)
    with Session(bind=db_engine) as s:
        rules = s.scalar(select(BookingRules))
        start = available_slots(s, restaurant, rules, evening, party_size=2)[0]
        # the victim holds the only cap-4 table, so the party-4 booking below
        # is FORCED to reassign the victim (T1 -> T2)
        victim = make_reservation(s, [1], local(evening, time(17, 30)), restaurant_id=restaurant.id)
        victim_token = victim.manage_token

    main_thread = threading.get_ident()
    cancel_at_lock = threading.Event()
    booking_done = threading.Event()
    orig_lock_tables = booking_mod.lock_restaurant_tables

    def hooked_lock_tables(db, restaurant_id):
        # only the CANCEL thread pauses (the booking runs on the main thread)
        if threading.get_ident() != main_thread:
            cancel_at_lock.set()          # paused after preliminary reads, before locks
            assert booking_done.wait(timeout=30)
        return orig_lock_tables(db, restaurant_id)

    monkeypatch.setattr(booking_mod, "lock_restaurant_tables", hooked_lock_tables)

    cancel_outcome = []

    def do_cancel():
        with Session(bind=db_engine) as s:
            try:
                r = cancel_reservation_by_token(s, victim_token)
                cancel_outcome.append(("ok", r.status))
            except Exception as exc:  # noqa: BLE001 - StaleDataError would land here
                cancel_outcome.append(("error", repr(exc)))

    t = threading.Thread(target=do_cancel)
    t.start()
    assert cancel_at_lock.wait(timeout=30)  # cancel thread is paused pre-lock

    # main thread: book party 4 at the slot -> only candidate is T1, held by
    # the victim, so the booking reassigns the victim to T2 (delete+re-insert
    # of its allocation row) while the cancellation is paused pre-lock
    with Session(bind=db_engine) as s:
        new = create_reservation(
            s, name="Racer", email="race@example.com", phone="12345678",
            party_size=4, starts_at=start,
        )
        assert allocation_table_ids(s, new.id) == {1}
        # the victim was reassigned by the booking
        assert allocation_table_ids(s, victim.id) == {2}
    booking_done.set()
    t.join(timeout=30)
    assert not t.is_alive(), "cancellation deadlocked"

    # cancellation succeeded despite the concurrent reassignment of the victim
    assert cancel_outcome == [("ok", "cancelled")], cancel_outcome

    with Session(bind=db_engine) as s:
        # the cancelled reservation's CURRENT allocation rows (on T3) are inactive
        v = s.scalar(select(Reservation).where(Reservation.manage_token == victim_token))
        assert v.status == "cancelled" and v.cancelled_at is not None
        rows = s.scalars(
            select(ReservationTableAllocation).where(ReservationTableAllocation.reservation_id == v.id)
        ).all()
        # fresh row (on T2, where the booking reassigned the victim) is inactive
        assert len(rows) == 1 and rows[0].table_id == 2 and rows[0].is_active is False
        # the new booking is intact and active
        new_rows = s.scalars(
            select(ReservationTableAllocation).where(ReservationTableAllocation.reservation_id == new.id)
        ).all()
        assert len(new_rows) == 1 and new_rows[0].table_id == 1 and new_rows[0].is_active is True
        # no overlapping ACTIVE protected intervals anywhere (EXCLUDE invariant)
        active = s.scalars(
            select(ReservationTableAllocation).where(ReservationTableAllocation.is_active.is_(True))
        ).all()
        by_table: dict[int, list] = {}
        for r in active:
            by_table.setdefault(r.table_id, []).append(r)
        for rows_on_table in by_table.values():
            ordered = sorted(rows_on_table, key=lambda r: r.protected_from)
            for a, b in zip(ordered, ordered[1:]):
                assert a.protected_until <= b.protected_from


def test_simultaneous_cancel_and_reassignment_no_deadlock(db_session, db_engine):
    # Regression: a booking that needs to reassign reservation A races a
    # cancellation of A. Lock order is tables -> reservations on both paths,
    # so this can never deadlock; whichever commits first, the final state is
    # consistent (EXCLUDE guarantees no overlapping active intervals).
    restaurant = make_restaurant(db_session, [(1, 4, None, 1), (2, 2, None, 2), (3, 2, None, 3)])
    evening = next_weekday(1)
    with Session(bind=db_engine) as s:
        rules = s.scalar(select(BookingRules))
        start = available_slots(s, restaurant, rules, evening, party_size=2)[0]
        res_on_1 = make_reservation(s, [1], local(evening, time(17, 30)), restaurant_id=restaurant.id)
        res_on_2 = make_reservation(s, [2], local(evening, time(17, 30)), restaurant_id=restaurant.id)
        victim_token = res_on_2.manage_token

    outcomes = []
    barrier = threading.Barrier(2)

    def book():
        with Session(bind=db_engine) as s:
            barrier.wait(timeout=10)
            try:
                r = create_reservation(
                    s, name="R", email="r@example.com", phone="12345678",
                    party_size=4, starts_at=start,
                )
                outcomes.append(("booked", r.id))
            except SlotConflictError:
                outcomes.append(("conflict", None))
            except Exception as exc:  # deadlock or lock error would land here
                outcomes.append(("error", str(exc)))

    def cancel():
        with Session(bind=db_engine) as s:
            barrier.wait(timeout=10)
            try:
                r = cancel_reservation_by_token(s, victim_token)
                outcomes.append(("cancelled", r.status))
            except Exception as exc:
                outcomes.append(("error", str(exc)))

    threads = [threading.Thread(target=book), threading.Thread(target=cancel)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "deadlock: a transaction did not finish"

    assert ("cancelled", "cancelled") in outcomes  # the cancel always succeeds
    assert any(o[0] == "booked" for o in outcomes)  # capacity is there either way
    assert not any(o[0] == "error" for o in outcomes)

    with Session(bind=db_engine) as s:
        # invariant: the cancelled reservation's allocation rows are inactive
        victim = s.scalar(select(Reservation).where(Reservation.manage_token == victim_token))
        assert victim.status == "cancelled"
        rows = s.scalars(
            select(ReservationTableAllocation).where(ReservationTableAllocation.reservation_id == victim.id)
        ).all()
        assert all(not r.is_active for r in rows)
        # invariant: no overlapping ACTIVE protected intervals anywhere (EXCLUDE)
        active_rows = s.scalars(
            select(ReservationTableAllocation).where(ReservationTableAllocation.is_active.is_(True))
        ).all()
        by_table: dict[int, list] = {}
        for r in active_rows:
            by_table.setdefault(r.table_id, []).append(r)
        for rows_on_table in by_table.values():
            ordered = sorted(rows_on_table, key=lambda r: r.protected_from)
            for a, b in zip(ordered, ordered[1:]):
                assert a.protected_until <= b.protected_from
