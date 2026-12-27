"""Booking service integration tests (DB seam): creating an online
reservation persists the reservation, its allocation rows and a dedicated
customer row; the allocator picks the best candidate (capacity efficiency,
then allocation_priority); invalid slots/parties are rejected; conflicts
raise with alternative slots; cancellation by manage token frees capacity.
"""

import uuid
from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import func, select

from app.models import (
    Customer,
    Reservation,
    ReservationTableAllocation,
    RestaurantTable,
)
from app.services.availability import available_slots
from app.services.booking import (
    BookingValidationError,
    ReservationNotFoundError,
    SlotConflictError,
    cancel_reservation_by_token,
    create_reservation,
)
from conftest import (
    TZ,
    UTC,
    allocation_table_ids,
    first_slot_utc,
    get_restaurant,
    get_rules,
    local,
    next_weekday,
)


def test_create_reservation_persists_reservation_allocations_and_customer(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    reservation = create_reservation(
        seeded,
        name="Jane Doe",
        email="jane@example.com",
        phone="+45 12 34 56 78",
        party_size=4,
        starts_at=start,
        customer_note="Window seat please",
    )

    assert reservation.id is not None
    assert reservation.source == "online"
    assert reservation.status == "active"
    assert reservation.manage_token is not None
    assert reservation.starts_at == start
    assert reservation.ends_at == start + timedelta(minutes=120)
    assert reservation.party_size == 4
    assert reservation.customer_note == "Window seat please"

    # one dedicated customer row per reservation (ADR-0007)
    customer = seeded.get(Customer, reservation.customer_id)
    assert (customer.name, customer.email, customer.phone) == (
        "Jane Doe", "jane@example.com", "+45 12 34 56 78",
    )

    # allocation rows carry the buffered protected interval
    allocations = seeded.scalars(
        select(ReservationTableAllocation).where(
            ReservationTableAllocation.reservation_id == reservation.id
        )
    ).all()
    assert len(allocations) == 1
    assert allocations[0].protected_from == start
    assert allocations[0].protected_until == start + timedelta(minutes=135)  # 120 + 15 buffer
    assert allocations[0].is_active is True


def test_allocator_prefers_single_table_by_capacity_then_priority(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    # party 4: table 1 (cap 4, priority 40) beats enclave pairs (cap 4, priority 61+)
    reservation = create_reservation(
        seeded, name="A", email="a@example.com", phone="1", party_size=4, starts_at=start
    )
    table1 = seeded.scalar(select(RestaurantTable).where(RestaurantTable.table_number == 1))
    assert allocation_table_ids(seeded, reservation.id) == {table1.id}


def test_allocator_combines_enclave_for_large_party(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    reservation = create_reservation(
        seeded, name="B", email="b@example.com", phone="1", party_size=6, starts_at=start
    )
    enclave1 = {
        t.id
        for t in seeded.scalars(select(RestaurantTable).where(RestaurantTable.enclave_id == 1))
    }
    assert allocation_table_ids(seeded, reservation.id) == enclave1  # all three combined


def test_booking_shrinks_availability(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    before = available_slots(seeded, get_restaurant(seeded), get_rules(seeded), evening, 6)
    assert start in before
    create_reservation(seeded, name="C", email="c@example.com", phone="1", party_size=6, starts_at=start)
    after = available_slots(seeded, get_restaurant(seeded), get_rules(seeded), evening, 6)
    assert start not in after
    assert len(after) == len(before) - 4  # the whole first window is blocked for party 6


def test_party_above_max_online_party_size_is_rejected_with_contact_message(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    with pytest.raises(BookingValidationError, match="contact the restaurant"):
        create_reservation(seeded, name="D", email="d@example.com", phone="1", party_size=7, starts_at=start)


@pytest.mark.parametrize(
    "bad_start",
    ["closed_monday", "off_grid", "beyond_horizon", "in_the_past"],
)
def test_invalid_start_times_are_rejected(seeded, bad_start):
    rules = get_rules(seeded)
    today = datetime.now(TZ).date()
    if bad_start == "closed_monday":
        evening = next_weekday(0)
        start = local(evening, time(17, 30)).astimezone(UTC)
    elif bad_start == "off_grid":
        evening = next_weekday(1)
        start = local(evening, time(17, 35)).astimezone(UTC)  # not on the 15-min grid
    elif bad_start == "beyond_horizon":
        evening = today + timedelta(days=31)
        start = local(evening, time(17, 30)).astimezone(UTC)
    else:
        evening = today - timedelta(days=1)
        start = local(evening, time(17, 30)).astimezone(UTC)
    with pytest.raises(BookingValidationError):
        create_reservation(seeded, name="E", email="e@example.com", phone="1", party_size=2, starts_at=start)
    assert rules is not None


def test_conflict_raises_with_alternative_slots(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    create_reservation(seeded, name="F", email="f@example.com", phone="1", party_size=6, starts_at=start)
    # all of Enclave 1 is taken at the first slot -> party 6 conflicts there
    with pytest.raises(SlotConflictError) as exc_info:
        create_reservation(
            seeded, name="G", email="g@example.com", phone="1", party_size=6, starts_at=start
        )
    alternatives = exc_info.value.alternative_slots
    assert start not in alternatives
    assert len(alternatives) == 4  # the second window remains


def test_cancel_by_token_frees_capacity(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    reservation = create_reservation(
        seeded, name="H", email="h@example.com", phone="1", party_size=6, starts_at=start
    )
    rules = get_rules(seeded)
    assert start not in available_slots(seeded, get_restaurant(seeded), rules, evening, 6)

    cancelled = cancel_reservation_by_token(seeded, reservation.manage_token)
    assert cancelled.status == "cancelled"
    assert cancelled.cancelled_at is not None
    allocations = seeded.scalars(
        select(ReservationTableAllocation).where(
            ReservationTableAllocation.reservation_id == reservation.id
        )
    ).all()
    assert all(a.is_active is False for a in allocations)
    # capacity is freed immediately
    assert start in available_slots(seeded, get_restaurant(seeded), rules, evening, 6)


def test_cancel_is_idempotent_and_safe_to_repeat(seeded):
    evening = next_weekday(1)
    start = first_slot_utc(seeded, evening)
    reservation = create_reservation(
        seeded, name="I", email="i@example.com", phone="1", party_size=2, starts_at=start
    )
    first = cancel_reservation_by_token(seeded, reservation.manage_token)
    second = cancel_reservation_by_token(seeded, reservation.manage_token)
    assert first.status == second.status == "cancelled"
    assert seeded.scalar(select(func.count(Reservation.id))) == 1


def test_cancel_unknown_token_raises_not_found(seeded):
    with pytest.raises(ReservationNotFoundError):
        cancel_reservation_by_token(seeded, uuid.uuid4())
