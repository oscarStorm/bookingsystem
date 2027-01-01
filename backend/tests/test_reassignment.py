"""Reassignment tests (ticket 05, ADR-0005): when no conflict-free candidate
exists, the allocator may move unlocked, unstarted reservations (allocation
only — id, times, customer, manage token preserved). Locked or started
reservations are never moved. Availability simulates plans without persisting
them. Preference order: minimize reassignments, then unused capacity, then
allocation_priority.
"""

import uuid
from datetime import datetime, time, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models import Reservation, ReservationTableAllocation, RestaurantTable
from app.services.availability import available_slots
from app.services.booking import (
    SlotConflictError,
    create_reservation,
)
from conftest import (
    UTC,
    allocation_table_ids,
    first_slot_utc,
    get_restaurant,
    get_rules,
    local,
    make_restaurant,
    make_reservation,
    next_weekday,
)


def test_booking_succeeds_by_reassigning_unlocked_unstarted_reservations(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)  # 17:30 UTC-equivalent
    # two party-2 reservations occupy two of the three Enclave-1 tables at the slot
    res_a = make_reservation(seeded, [3], local(evening, time(17, 30)))
    res_b = make_reservation(seeded, [4], local(evening, time(17, 30)))
    token_a, token_b = res_a.manage_token, res_b.manage_token
    customer_a, customer_b = res_a.customer_id, res_b.customer_id

    # party 6 needs all of Enclave 1 (tables 3,4,5) -> res_a and res_b must move
    new = create_reservation(
        seeded, name="New", email="new@example.com", phone="12345678",
        party_size=6, starts_at=start,
    )
    enclave1 = {
        t.id for t in seeded.scalars(select(RestaurantTable).where(RestaurantTable.enclave_id == 1))
    }
    assert allocation_table_ids(seeded, new.id) == enclave1

    # moved reservations keep id, times, customer and token; only tables changed
    seeded.expire_all()
    a = seeded.get(Reservation, res_a.id)
    b = seeded.get(Reservation, res_b.id)
    assert (a.manage_token, a.customer_id, a.starts_at) == (token_a, customer_a, res_a.starts_at)
    assert (b.manage_token, b.customer_id, b.starts_at) == (token_b, customer_b, res_b.starts_at)
    moved_tables = allocation_table_ids(seeded, a.id) | allocation_table_ids(seeded, b.id)
    assert moved_tables.isdisjoint(enclave1)  # moved out of the enclave
    assert len(moved_tables) == 2
    # protected interval preserved on the new rows
    for rid in (a.id, b.id):
        rows = seeded.scalars(
            select(ReservationTableAllocation).where(ReservationTableAllocation.reservation_id == rid)
        ).all()
        assert all(r.protected_from == res_a.starts_at for r in rows)


def test_locked_reservation_is_never_reassigned(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    make_reservation(seeded, [3], local(evening, time(17, 30)), is_locked=True)
    make_reservation(seeded, [4], local(evening, time(17, 30)))
    before = allocation_table_ids(seeded, 1)
    with pytest.raises(SlotConflictError):
        create_reservation(
            seeded, name="X", email="x@example.com", phone="12345678",
            party_size=6, starts_at=start,
        )
    assert allocation_table_ids(seeded, 1) == before  # untouched


def test_started_reservation_is_never_reassigned(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    now = datetime.now(UTC)
    # a reservation that already started (starts_at in the past) but whose
    # protected interval still covers the target slot
    started = make_reservation(
        seeded, [3], local(evening, time(17, 30)),
    )
    seeded.execute(
        Reservation.__table__.update()
        .where(Reservation.id == started.id)
        .values(starts_at=now - timedelta(hours=2))
    )
    seeded.commit()
    seeded.expire_all()  # the Core UPDATE bypassed the session cache
    make_reservation(seeded, [4], local(evening, time(17, 30)))
    with pytest.raises(SlotConflictError):
        create_reservation(
            seeded, name="Y", email="y@example.com", phone="12345678",
            party_size=6, starts_at=start,
        )
    assert allocation_table_ids(seeded, started.id) == {3}


def test_availability_simulates_reassignment_without_persisting(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    make_reservation(seeded, [3], local(evening, time(17, 30)))
    make_reservation(seeded, [4], local(evening, time(17, 30)))
    alloc_count_before = seeded.scalar(select(func.count(ReservationTableAllocation.reservation_id)))

    rules = get_rules(seeded)
    slots = available_slots(seeded, get_restaurant(seeded), rules, evening, party_size=6)
    # simulated reassignment makes the first-window slot bookable again...
    assert start in slots
    # ...but nothing was persisted: a GET changed no allocation rows
    assert seeded.scalar(select(func.count(ReservationTableAllocation.reservation_id))) == alloc_count_before
    assert allocation_table_ids(seeded, 1) == {3}
    assert allocation_table_ids(seeded, 2) == {4}


def test_preference_minimizes_moves_before_capacity_efficiency(db_session):
    # Floor plan: T1 cap 4 (prio 1); enclave E={T2,T3} cap 2 each (prio 20,21);
    # singles T4,T5 cap 2. New party 4 has two reassignment plans:
    #   C={T1}:     move the reservation on T1 away            -> 1 move
    #   C={T2,T3}:  move the reservations on T2 and T3 away      -> 2 moves
    # Minimize-reassignments must win over capacity/priority.
    restaurant = make_restaurant(
        db_session,
        [(1, 4, None, 1), (2, 2, 1, 20), (3, 2, 1, 21), (4, 2, None, 30), (5, 2, None, 31)],
    )
    evening = next_weekday(1)
    start = first_slot_utc(db_session, evening)
    res_on_1 = make_reservation(db_session, [1], local(evening, time(17, 30)), restaurant_id=restaurant.id)
    res_on_2 = make_reservation(db_session, [2], local(evening, time(17, 30)), restaurant_id=restaurant.id)
    res_on_3 = make_reservation(db_session, [3], local(evening, time(17, 30)), restaurant_id=restaurant.id)

    new = create_reservation(
        db_session, name="P", email="p@example.com", phone="12345678",
        party_size=4, starts_at=start,
    )
    # the 1-move plan wins: new reservation on T1, only res_on_1 moved
    assert allocation_table_ids(db_session, new.id) == {1}
    assert allocation_table_ids(db_session, res_on_1.id) in ({4}, {5})
    assert allocation_table_ids(db_session, res_on_2.id) == {2}
    assert allocation_table_ids(db_session, res_on_3.id) == {3}
