"""Read-only availability computation (ticket 03): which start times on a
restaurant-local evening can still be booked for a party size.

A slot is bookable when at least one candidate allocation (single table or
same-enclave combination, ADR-0005) has enough combined capacity and every
table in it is free for the slot's buffered protected interval
[start, start + duration + buffer) and still below the max-seatings-per-table
cap for that evening. All active reservations from every source count, and
parties above max_online_party_size are not bookable online. The pair rule
(second start >= first start + duration + buffer) falls out of the protected
intervals on the same table. All slot math happens in the restaurant's local
timezone; results are UTC (timestamptz storage).
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import NamedTuple
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models import BookingRules, Restaurant
from app.repositories.reservation_repository import get_active_allocations_overlapping
from app.repositories.restaurant_repository import (
    get_active_tables,
    get_booking_rules,
    get_opening_hours,
    get_restaurant,
)
from app.services.allocation import candidate_allocations
from app.services.seating import REFERENCE_MIDNIGHT, generate_slots


class RestaurantNotConfiguredError(Exception):
    """Raised when the single restaurant or its booking rules are missing
    (ADR-0011). The API layer maps this to HTTP 404."""


class Availability(NamedTuple):
    """Service-level result: the restaurant's timezone plus the bookable
    start times (UTC). The API layer maps this onto its response DTO."""

    timezone: str
    slots: list[datetime]


def get_availability(
    db: Session, evening: date, party_size: int, today: date | None = None
) -> Availability:
    """Load the restaurant config and compute bookable slots. This is the
    service entry point the API layer calls — the API never touches
    repositories directly."""
    restaurant = get_restaurant(db)
    if restaurant is None:
        raise RestaurantNotConfiguredError("Restaurant is not configured")
    rules = get_booking_rules(db, restaurant.id)
    if rules is None:
        raise RestaurantNotConfiguredError("Booking rules are not configured")
    slots = available_slots(db, restaurant, rules, evening, party_size, today=today)
    return Availability(timezone=restaurant.timezone, slots=slots)


@dataclass(frozen=True)
class ProtectedInterval:
    """The per-table interval [start, end + buffer) during which the table is
    unavailable (GLOSSARY). Half-open: touching intervals do not overlap."""

    starts_at: datetime
    ends_at: datetime

    def overlaps(self, other: "ProtectedInterval") -> bool:
        """True when the two half-open intervals share time; touching
        (one starts exactly when the other ends) is NOT an overlap."""
        return self.starts_at < other.ends_at and self.ends_at > other.starts_at


def available_slots(
    db: Session,
    restaurant: Restaurant,
    rules: BookingRules,
    evening: date,
    party_size: int,
    today: date | None = None,
) -> list[datetime]:
    """Sorted bookable start times (UTC, tz-aware) for the restaurant-local
    evening `evening`. `today` is injectable for tests; defaults to the
    restaurant's current local date."""
    tz = ZoneInfo(restaurant.timezone)
    if today is None:
        today = datetime.now(tz).date()
    # Booking horizon, in restaurant-local time; past dates are not bookable.
    if evening < today or evening > today + timedelta(days=restaurant.booking_horizon_days):
        return []
    # Online parties above the configured maximum are not bookable online.
    if party_size > rules.max_online_party_size:
        return []

    hours = get_opening_hours(db, restaurant.id, evening.weekday())
    if hours is None:
        return []  # closed weekday: no opening_hours row

    slots_ref = generate_slots(rules, hours)
    if not slots_ref:
        return []

    tables = get_active_tables(db, restaurant.id)
    candidates = [
        candidate
        for candidate in candidate_allocations(tables)
        if candidate.capacity >= party_size
    ]
    if not candidates:
        return []

    duration = timedelta(minutes=rules.reservation_duration_minutes)
    buffer = timedelta(minutes=rules.buffer_minutes)

    evening_start_local = datetime.combine(evening, time.min, tzinfo=tz)
    # Fetch active allocations far enough out to cover every slot's buffered
    # protected interval, which can extend past midnight when closing is on
    # the following day (ADR-0004).
    last_slot_ref = slots_ref[-1]
    query_until_local = (
        evening_start_local + (last_slot_ref - REFERENCE_MIDNIGHT) + duration + buffer
    )
    rows = get_active_allocations_overlapping(
        db,
        restaurant.id,
        evening_start_local.astimezone(timezone.utc),
        query_until_local.astimezone(timezone.utc),
    )
    protected_by_table: dict[int, list[ProtectedInterval]] = {}
    seatings_by_table: dict[int, int] = {}
    for allocation, reservation in rows:
        protected_by_table.setdefault(allocation.table_id, []).append(
            ProtectedInterval(allocation.protected_from, allocation.protected_until)
        )
        if reservation.starts_at.astimezone(tz).date() == evening:
            seatings_by_table[allocation.table_id] = seatings_by_table.get(allocation.table_id, 0) + 1

    def table_free(table_id: int, protected: ProtectedInterval) -> bool:
        """True when the table can take this slot: it still has seatings
        left this evening AND no active protected interval overlaps the
        slot's own protected interval."""
        if seatings_by_table.get(table_id, 0) >= rules.max_seatings_per_table:
            return False
        return all(
            not protected.overlaps(existing)
            for existing in protected_by_table.get(table_id, [])
        )

    result: list[datetime] = []
    for slot_ref in slots_ref:
        # A slot is bookable when at least one candidate allocation has
        # enough capacity and every table in it is free for this slot.
        start_local = evening_start_local + (slot_ref - REFERENCE_MIDNIGHT)
        protected = ProtectedInterval(
            starts_at=start_local.astimezone(timezone.utc),
            ends_at=start_local.astimezone(timezone.utc) + duration + buffer,
        )
        if any(
            all(table_free(table_id, protected) for table_id in candidate.table_ids)
            for candidate in candidates
        ):
            result.append(protected.starts_at)
    return result
