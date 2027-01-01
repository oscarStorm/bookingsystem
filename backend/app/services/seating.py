"""Seating model: seating windows, the slot grid, and slot validation
(ADR-0003, ADR-0004).

All slot math happens on a fixed reference date in restaurant-local time
(naive datetimes). The availability service combines these reference
datetimes with a concrete local date and converts to UTC for storage and
comparison, so windows that cross midnight need no special casing here.
"""

from datetime import date, datetime, time, timedelta

from app.models import BookingRules, OpeningHours

# Arbitrary fixed reference date; slots are offsets from its midnight.
REFERENCE_DATE = date(2000, 1, 3)
REFERENCE_MIDNIGHT = datetime.combine(REFERENCE_DATE, time.min)

MINUTES_PER_DAY = 24 * 60
SECONDS_PER_DAY = 24 * 60 * 60


def minutes_since_midnight(moment: datetime) -> int:
    """Minutes since local midnight of the reference date; may exceed 1440
    when a window crosses midnight."""
    return int((moment - REFERENCE_MIDNIGHT).total_seconds() // 60)


def seating_windows(rules: BookingRules) -> tuple[tuple[datetime, datetime], tuple[datetime, datetime]]:
    """The first seating window as configured, and the second window derived
    as first window + (duration + buffer) on both ends (ADR-0003)."""
    first_start = datetime.combine(REFERENCE_DATE, rules.first_seating_start)
    first_last_start = datetime.combine(REFERENCE_DATE, rules.first_seating_last_start)
    shift = timedelta(minutes=rules.reservation_duration_minutes + rules.buffer_minutes)
    return (
        (first_start, first_last_start),
        (first_start + shift, first_last_start + shift),
    )


def slot_is_valid(
    rules: BookingRules, hours: OpeningHours, start: datetime, duration_minutes: int | None = None
) -> bool:
    """ADR-0004: the start must be at or after opening, strictly before the
    kitchen cutoff (applies to all sources), and the reservation's end must
    not pass closing. close_time <= open_time means closing is on the
    following calendar day (00:00 = next midnight).

    `duration_minutes` overrides the configured duration — used by the staff
    create path, which may override the duration but never the kitchen
    cutoff or closing time (ticket 06).

    The comparison runs at second precision: a staff start like 20:45:30
    must not slip past closing through minute truncation (ADR-0004)."""
    start_s = (start - REFERENCE_MIDNIGHT).total_seconds()
    duration = rules.reservation_duration_minutes if duration_minutes is None else duration_minutes
    end_s = start_s + duration * 60
    open_s = (datetime.combine(REFERENCE_DATE, hours.open_time) - REFERENCE_MIDNIGHT).total_seconds()
    kitchen_close_s = (
        datetime.combine(REFERENCE_DATE, hours.kitchen_close_time) - REFERENCE_MIDNIGHT
    ).total_seconds()
    close_s = (datetime.combine(REFERENCE_DATE, hours.close_time) - REFERENCE_MIDNIGHT).total_seconds()
    if close_s <= open_s:
        close_s += SECONDS_PER_DAY
    return open_s <= start_s < kitchen_close_s and start_s < end_s <= close_s


def generate_slots(rules: BookingRules, hours: OpeningHours) -> list[datetime]:
    """Every bookable start time (reference-date, restaurant-local) on the
    slot-interval grid inside both seating windows that passes validation.
    The grid is anchored at local midnight (GLOSSARY: a slot is a point on
    the slot-interval grid inside a seating window), so an off-grid window
    start yields the first grid point at or after it."""
    slots: list[datetime] = []
    interval_m = rules.slot_interval_minutes
    for window_start, window_last_start in seating_windows(rules):
        start_m = minutes_since_midnight(window_start)
        last_start_m = minutes_since_midnight(window_last_start)
        slot_m = -(-start_m // interval_m) * interval_m  # ceil to the grid
        while slot_m <= last_start_m:
            slot = REFERENCE_MIDNIGHT + timedelta(minutes=slot_m)
            if slot_is_valid(rules, hours, slot):
                slots.append(slot)
            slot_m += interval_m
    # A start time can fall in both windows; the bookable start times are unique.
    return sorted(set(slots))
