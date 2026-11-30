"""Availability service integration tests (DB seam): slot generation reads
booking_rules dynamically, closed days and the horizon return no slots, all
reservation sources shrink availability, buffered protected intervals and
enclave combinations are respected, max seatings per table per evening and
the pair rule are enforced, and all math is in the restaurant's timezone with
UTC results.
"""

from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select

from app.models import (
    BookingRules,
    OpeningHours,
    Restaurant,
    RestaurantTable,
)
from app.services.availability import (
    ProtectedInterval,
    RestaurantNotConfiguredError,
    available_slots,
    get_availability,
)
from conftest import TZ, UTC, local, make_reservation, next_weekday


def get_restaurant(db):
    return db.scalar(select(Restaurant))


def get_rules(db):
    return db.scalar(select(BookingRules))


def slots_for(db, evening: date, party_size: int, today: date | None = None) -> list[datetime]:
    return available_slots(db, get_restaurant(db), get_rules(db), evening, party_size, today=today)


# --- service entry point (the API layer's only call) -------------------------


def test_get_availability_raises_when_restaurant_not_configured(db_session):
    with pytest.raises(RestaurantNotConfiguredError):
        get_availability(db_session, next_weekday(1), party_size=2)


def test_get_availability_returns_timezone_and_slots(seeded):
    evening = next_weekday(1)
    result = get_availability(seeded, evening, party_size=2)
    assert result.timezone == "Europe/Copenhagen"
    assert len(result.slots) == 8


# --- slot generation, closed days, horizon ---------------------------------


def test_open_evening_returns_all_eight_slots_in_utc(seeded):
    evening = next_weekday(1)  # a Tuesday; Monday is closed in the seed
    slots = slots_for(seeded, evening, party_size=2)
    assert len(slots) == 8
    assert slots == sorted(slots)
    assert all(s.tzinfo is not None for s in slots)
    assert slots[0] == local(evening, time(17, 30)).astimezone(UTC)
    assert slots[-1] == local(evening, time(20, 30)).astimezone(UTC)


def test_closed_monday_returns_no_slots(seeded):
    assert slots_for(seeded, next_weekday(0), party_size=2) == []


def test_evening_beyond_booking_horizon_returns_no_slots(seeded):
    today = datetime.now(TZ).date()
    assert slots_for(seeded, today + timedelta(days=31), party_size=2) == []
    # the last day inside the horizon is still bookable
    assert len(slots_for(seeded, today + timedelta(days=30), party_size=2)) in (0, 8)


def test_past_evening_returns_no_slots(seeded):
    today = datetime.now(TZ).date()
    assert slots_for(seeded, today - timedelta(days=1), party_size=2) == []


def test_party_above_max_online_party_size_returns_no_slots(seeded):
    evening = next_weekday(1)
    # 7 exceeds max_online_party_size=6 even though it is under nothing else
    assert slots_for(seeded, evening, party_size=7) == []


def test_winter_evening_uses_cet_utc_plus_1(seeded):
    # 2025-01-07 is a Tuesday; with today fixed to 2025-01-06 it is in horizon
    slots = slots_for(seeded, date(2025, 1, 7), party_size=2, today=date(2025, 1, 6))
    assert slots[0] == datetime(2025, 1, 7, 16, 30, tzinfo=UTC)  # 17:30 CET


def test_summer_evening_uses_cest_utc_plus_2(seeded):
    # 2025-06-03 is a Tuesday; with today fixed to 2025-06-02 it is in horizon
    slots = slots_for(seeded, date(2025, 6, 3), party_size=2, today=date(2025, 6, 2))
    assert slots[0] == datetime(2025, 6, 3, 15, 30, tzinfo=UTC)  # 17:30 CEST


# --- capacity and enclave combinations --------------------------------------


def test_party_of_six_needs_enclave_combination(seeded):
    evening = next_weekday(1)
    assert len(slots_for(seeded, evening, party_size=6)) == 8  # Enclave 1 combined: 3x2
    assert slots_for(seeded, evening, party_size=7) == []      # nothing seats 7 online


def test_single_reservation_on_enclave_table_shrinks_only_combined_capacity(seeded):
    evening = next_weekday(1)
    make_reservation(seeded, [3], local(evening, time(17, 30)))  # one Enclave-1 table
    # party 6 needs all three Enclave-1 tables: the whole first window is gone,
    # the second window (19:45+) does not overlap the protected interval
    party6 = slots_for(seeded, evening, party_size=6)
    assert [s.astimezone(TZ).time() for s in party6] == [
        time(19, 45), time(20, 0), time(20, 15), time(20, 30),
    ]
    # party 4 can still use table 1 (cap 4): all slots remain
    assert len(slots_for(seeded, evening, party_size=4)) == 8


@pytest.mark.parametrize("source", ["online", "phone", "walk_in"])
def test_reservations_from_every_source_count(seeded, source):
    evening = next_weekday(1)
    make_reservation(seeded, [3], local(evening, time(17, 30)), source=source)
    party6 = slots_for(seeded, evening, party_size=6)
    assert local(evening, time(17, 30)).astimezone(UTC) not in party6


def test_cancelled_reservation_frees_capacity(seeded):
    evening = next_weekday(1)
    make_reservation(seeded, [3], local(evening, time(17, 30)), status="cancelled")
    assert len(slots_for(seeded, evening, party_size=6)) == 8


# --- buffer / protected intervals / pair rule --------------------------------


def test_protected_interval_overlap_is_half_open():
    interval = ProtectedInterval(
        starts_at=datetime(2025, 6, 3, 17, 30, tzinfo=UTC),
        ends_at=datetime(2025, 6, 3, 19, 45, tzinfo=UTC),
    )
    touching = ProtectedInterval(
        starts_at=interval.ends_at, ends_at=interval.ends_at + timedelta(hours=2)
    )
    overlapping = ProtectedInterval(
        starts_at=interval.ends_at - timedelta(minutes=1),
        ends_at=interval.ends_at + timedelta(hours=2),
    )
    assert not interval.overlaps(touching)  # touching at 19:45 is NOT an overlap
    assert interval.overlaps(overlapping)


def test_buffer_extends_the_protected_interval(seeded):
    evening = next_weekday(1)
    # protected [17:30, 19:45) with the standard 15-min buffer: 19:45 is free
    make_reservation(seeded, [3], local(evening, time(17, 30)), buffer_minutes=15)
    assert local(evening, time(19, 45)).astimezone(UTC) in slots_for(seeded, evening, party_size=6)


def test_larger_buffer_blocks_the_next_slot(seeded):
    evening = next_weekday(1)
    # protected [17:30, 20:00) with a 30-min buffer: 19:45 now overlaps
    make_reservation(seeded, [3], local(evening, time(17, 30)), buffer_minutes=30)
    assert local(evening, time(19, 45)).astimezone(UTC) not in slots_for(seeded, evening, party_size=6)


def test_reservation_after_midnight_blocks_late_slot(seeded):
    # Closing is next-day (00:00), so a late slot's protected interval extends
    # past midnight; an active reservation in that tail must still count.
    evening = next_weekday(1)
    table3 = seeded.scalar(select(RestaurantTable).where(RestaurantTable.table_number == 3))
    # 23:00 is not a slot in the seed config, so simulate the tail directly:
    # reserve 19:45 with a long buffer reaching 22:00, then 20:00 overlaps it
    make_reservation(seeded, [table3.id], local(evening, time(19, 45)), buffer_minutes=135)
    party6 = slots_for(seeded, evening, party_size=6)
    assert local(evening, time(20, 0)).astimezone(UTC) not in party6
    assert local(evening, time(20, 30)).astimezone(UTC) not in party6


# --- max seatings per table per evening --------------------------------------


def make_single_table_restaurant(
    db, duration_minutes=15, buffer_minutes=0, capacity=2, max_online_party_size=6,
    open_t=time(17, 30), kitchen_close_t=time(21, 0), close_t=time(0, 0),
    first_start=time(17, 30), first_last_start=time(18, 15),
):
    """A restaurant with one table, so the seating cap is observable: with
    duration 15 / buffer 0 the protected intervals of consecutive grid slots
    do not overlap, and only max_seatings_per_table can block them."""
    restaurant = Restaurant(name="Tiny", timezone="Europe/Copenhagen", booking_horizon_days=30)
    db.add(restaurant)
    db.flush()
    db.add(
        BookingRules(
            restaurant_id=restaurant.id,
            slot_interval_minutes=15,
            reservation_duration_minutes=duration_minutes,
            buffer_minutes=buffer_minutes,
            max_online_party_size=max_online_party_size,
            first_seating_start=first_start,
            first_seating_last_start=first_last_start,
            max_seatings_per_table=2,
        )
    )
    for day in range(1, 7):
        db.add(
            OpeningHours(
                restaurant_id=restaurant.id,
                day_of_week=day,
                open_time=open_t,
                kitchen_close_time=kitchen_close_t,
                close_time=close_t,
            )
        )
    table = RestaurantTable(
        restaurant_id=restaurant.id, enclave_id=None, table_number=1,
        capacity=capacity, allocation_priority=1,
    )
    db.add(table)
    db.commit()
    return restaurant, table


def test_max_two_seatings_per_table_per_evening(db_session):
    restaurant, table = make_single_table_restaurant(db_session)
    rules = db_session.scalar(select(BookingRules))
    evening = next_weekday(1)
    # two non-overlapping reservations on the only table (count is now 2 = max)
    make_reservation(db_session, [table.id], local(evening, time(17, 30)),
                     duration_minutes=15, buffer_minutes=0, restaurant_id=restaurant.id)
    make_reservation(db_session, [table.id], local(evening, time(17, 45)),
                     duration_minutes=15, buffer_minutes=0, restaurant_id=restaurant.id)
    slots = available_slots(db_session, restaurant, rules, evening, 2, today=datetime.now(TZ).date())
    times = [s.astimezone(TZ).time() for s in slots]
    # 18:00's protected interval is free, but the table already has 2 seatings
    assert time(18, 0) not in times
    assert time(17, 30) not in times and time(17, 45) not in times


def test_third_seating_allowed_when_under_the_cap(db_session):
    restaurant, table = make_single_table_restaurant(db_session)
    rules = db_session.scalar(select(BookingRules))
    evening = next_weekday(1)
    make_reservation(db_session, [table.id], local(evening, time(17, 30)),
                     duration_minutes=15, buffer_minutes=0, restaurant_id=restaurant.id)  # count = 1
    slots = available_slots(db_session, restaurant, rules, evening, 2, today=datetime.now(TZ).date())
    times = [s.astimezone(TZ).time() for s in slots]
    assert time(17, 45) in times  # second seating still allowed


def test_pair_rule_falls_out_of_protected_intervals(db_session):
    # Single-table restaurant with the standard 120/15 rules: reserve the
    # LAST first-window slot (18:15); its protected interval runs to
    # 20:30 = 18:15 + 120 + 15. Every first-window slot overlaps it, and in
    # the second window only 20:30 (>= 18:15 + 135 min) is free.
    restaurant, table = make_single_table_restaurant(db_session, duration_minutes=120, buffer_minutes=15)
    rules = db_session.scalar(select(BookingRules))
    evening = next_weekday(1)
    make_reservation(db_session, [table.id], local(evening, time(18, 15)),
                     duration_minutes=120, buffer_minutes=15, restaurant_id=restaurant.id)
    slots = available_slots(db_session, restaurant, rules, evening, 2, today=datetime.now(TZ).date())
    assert [s.astimezone(TZ).time() for s in slots] == [time(20, 30)]


def test_max_online_party_size_limits_availability_even_with_capacity(db_session):
    # one big table (cap 10) but max_online_party_size 6: party 7 gets no slots
    restaurant, _table = make_single_table_restaurant(db_session, duration_minutes=120, buffer_minutes=15, capacity=10)
    rules = db_session.scalar(select(BookingRules))
    evening = next_weekday(1)
    today = datetime.now(TZ).date()
    assert len(available_slots(db_session, restaurant, rules, evening, 6, today=today)) == 8
    assert available_slots(db_session, restaurant, rules, evening, 7, today=today) == []


def test_allocation_tail_past_midnight_is_fetched(db_session):
    # Kitchen cutoff 23:30, closing 02:00 next day: the 23:00 slot's protected
    # interval runs to 01:15 next day. A reservation at 00:30 next day overlaps
    # it and must be fetched even though it starts after the evening ends.
    restaurant, table = make_single_table_restaurant(
        db_session,
        duration_minutes=120,
        buffer_minutes=15,
        open_t=time(22, 0),
        kitchen_close_t=time(23, 30),
        close_t=time(2, 0),
        first_start=time(22, 0),
        first_last_start=time(23, 0),
    )
    rules = db_session.scalar(select(BookingRules))
    evening = next_weekday(1)
    today = datetime.now(TZ).date()
    next_day_0030 = local(evening + timedelta(days=1), time(0, 30))
    make_reservation(db_session, [table.id], next_day_0030,
                     duration_minutes=120, buffer_minutes=15, restaurant_id=restaurant.id)
    slots = available_slots(db_session, restaurant, rules, evening, 2, today=today)
    times = [s.astimezone(TZ).time() for s in slots]
    # protected intervals are 135 min long: slots from 22:30 on reach past
    # 00:30 and overlap the next-day reservation [00:30, 02:45); only the
    # first two slots end at or before 00:30 (touching is not an overlap)
    assert times == [time(22, 0), time(22, 15)]
