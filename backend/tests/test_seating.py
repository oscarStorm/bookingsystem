"""Seating-model unit tests (pure, no database): slot grid generation, the
derived second seating window, and opening-hours validation (ADR-0003,
ADR-0004). Slots are computed on a fixed reference date in restaurant-local
time; the availability service combines them with a real date later.
"""

from datetime import time

from app.models import BookingRules, OpeningHours
from app.services.seating import generate_slots, seating_windows


def slot_times(slots) -> list[time]:
    return [s.time() for s in slots]


def make_rules(**overrides) -> BookingRules:
    defaults = dict(
        restaurant_id=1,
        slot_interval_minutes=15,
        reservation_duration_minutes=120,
        buffer_minutes=15,
        max_online_party_size=6,
        first_seating_start=time(17, 30),
        first_seating_last_start=time(18, 15),
        max_seatings_per_table=2,
    )
    return BookingRules(**(defaults | overrides))


def make_hours(
    open_t: time = time(17, 30),
    kitchen_close_t: time = time(21, 0),
    close_t: time = time(0, 0),
    day_of_week: int = 1,
) -> OpeningHours:
    return OpeningHours(
        restaurant_id=1,
        day_of_week=day_of_week,
        open_time=open_t,
        kitchen_close_time=kitchen_close_t,
        close_time=close_t,
    )


def test_first_window_slots_follow_the_slot_interval_grid():
    rules = make_rules()
    first, _ = seating_windows(rules)
    slots = generate_slots(rules, make_hours())
    first_window = [s for s in slots if first[0] <= s <= first[1]]
    assert slot_times(first_window) == [time(17, 30), time(17, 45), time(18, 0), time(18, 15)]


def test_first_window_is_the_configured_window_on_the_grid():
    rules = make_rules(first_seating_start=time(17, 30), first_seating_last_start=time(18, 15))
    first, _ = seating_windows(rules)
    assert (first[0].time(), first[1].time()) == (time(17, 30), time(18, 15))


def test_second_window_is_derived_as_first_plus_duration_plus_buffer():
    rules = make_rules()  # 120 min duration + 15 min buffer = 135 min shift
    _, second = seating_windows(rules)
    assert (second[0].time(), second[1].time()) == (time(19, 45), time(20, 30))


def test_generate_slots_returns_both_windows_sorted():
    slots = generate_slots(make_rules(), make_hours())
    assert slot_times(slots) == [
        time(17, 30), time(17, 45), time(18, 0), time(18, 15),
        time(19, 45), time(20, 0), time(20, 15), time(20, 30),
    ]
    assert slots == sorted(slots)


def test_kitchen_cutoff_excludes_starts_at_or_after_kitchen_close():
    # window extends past the kitchen cutoff: 21:00 must be excluded (strict <)
    rules = make_rules(first_seating_start=time(20, 0), first_seating_last_start=time(21, 0))
    slots = generate_slots(rules, make_hours(kitchen_close_t=time(21, 0)))
    assert time(21, 0) not in slot_times(slots)
    assert time(20, 45) in slot_times(slots)


def test_reservation_must_end_by_same_day_close():
    rules = make_rules()
    hours = make_hours(close_t=time(22, 0))  # closes 22:00 same day
    slots = generate_slots(rules, hours)
    # 20:30 + 120 min = 22:30 > 22:00 -> excluded; 20:00 + 120 = 22:00 <= 22:00 -> kept
    assert time(20, 30) not in slot_times(slots)
    assert time(20, 0) in slot_times(slots)


def test_close_at_midnight_means_next_day_closing():
    rules = make_rules()
    hours = make_hours(open_t=time(17, 30), close_t=time(0, 0))  # 00:00 = next midnight
    slots = generate_slots(rules, hours)
    # latest slot 20:30 ends 22:30, well before next midnight -> kept
    assert time(20, 30) in slot_times(slots)


def test_slots_before_opening_time_are_excluded():
    rules = make_rules(first_seating_start=time(16, 0), first_seating_last_start=time(18, 15))
    first, _ = seating_windows(rules)
    slots = generate_slots(rules, make_hours(open_t=time(17, 30)))
    first_window = [s for s in slots if first[0] <= s <= first[1]]
    assert slot_times(first_window) == [time(17, 30), time(17, 45), time(18, 0), time(18, 15)]


def test_slot_interval_comes_from_booking_rules():
    rules = make_rules(slot_interval_minutes=30, first_seating_last_start=time(18, 30))
    slots = generate_slots(rules, make_hours())
    first_window = [s for s in slots if s.time() < time(19, 0)]
    assert slot_times(first_window) == [time(17, 30), time(18, 0), time(18, 30)]


def test_slots_are_grid_points_anchored_at_midnight_not_window_start():
    # off-grid window start 17:20: slots must be the 15-minute grid points
    # inside the window, i.e. 17:30, 17:45, ... — never 17:20 or 17:35
    rules = make_rules(first_seating_start=time(17, 20), first_seating_last_start=time(18, 15))
    slots = generate_slots(rules, make_hours())
    assert slot_times(slots) == [
        time(17, 30), time(17, 45), time(18, 0), time(18, 15),
        time(19, 45), time(20, 0), time(20, 15), time(20, 30),
    ]
    assert time(17, 20) not in slot_times(slots)
