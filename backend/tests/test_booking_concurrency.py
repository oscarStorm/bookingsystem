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
from conftest import TZ, UTC, local, make_restaurant, make_reservation, make_single_table_restaurant, next_weekday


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
