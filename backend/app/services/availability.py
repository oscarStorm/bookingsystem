"""Read-only availability computation (ticket 03) plus the shared
evening context that the booking path (ticket 04) re-validates against.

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

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, NamedTuple
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from app.services.reassign import ExistingReservation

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


@dataclass
class EveningContext:
    """Everything needed to judge slots on one restaurant-local evening:
    the valid slot starts (UTC), and per-table usage from active reservations."""

    tz: ZoneInfo
    evening: date
    rules: BookingRules
    slots_utc: list[datetime] = field(default_factory=list)
    protected_by_table: dict[int, list[ProtectedInterval]] = field(default_factory=dict)
    seatings_by_table: dict[int, int] = field(default_factory=dict)
    existing_reservations: list["ExistingReservation"] = field(default_factory=list)

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=self.rules.reservation_duration_minutes)

    @property
    def buffer(self) -> timedelta:
        return timedelta(minutes=self.rules.buffer_minutes)

    def protected_interval_for(self, start_utc: datetime) -> ProtectedInterval:
        """The buffered protected interval a reservation starting at `start_utc`
        would occupy on each of its tables."""
        return ProtectedInterval(starts_at=start_utc, ends_at=start_utc + self.duration + self.buffer)

    def table_free(self, table_id: int, protected: ProtectedInterval) -> bool:
        """True when the table can take this slot: it still has seatings
        left this evening AND no active protected interval overlaps the
        slot's own protected interval."""
        if self.seatings_by_table.get(table_id, 0) >= self.rules.max_seatings_per_table:
            return False
        return all(
            not protected.overlaps(existing)
            for existing in self.protected_by_table.get(table_id, [])
        )


def load_evening_context(
    db: Session,
    restaurant: Restaurant,
    rules: BookingRules,
    evening: date,
    today: date | None = None,
) -> EveningContext | None:
    """Build the EveningContext for a restaurant-local date, or None when the
    evening is in the past, beyond the booking horizon, or a closed weekday."""
    tz = ZoneInfo(restaurant.timezone)
    if today is None:
        today = datetime.now(tz).date()
    if evening < today or evening > today + timedelta(days=restaurant.booking_horizon_days):
        return None

    hours = get_opening_hours(db, restaurant.id, evening.weekday())
    if hours is None:
        return None  # closed weekday: no opening_hours row

    ctx = EveningContext(tz=tz, evening=evening, rules=rules)

    evening_start_local = datetime.combine(evening, time.min, tzinfo=tz)
    slots_ref = generate_slots(rules, hours)
    ctx.slots_utc = [
        (evening_start_local + (slot_ref - REFERENCE_MIDNIGHT)).astimezone(timezone.utc)
        for slot_ref in slots_ref
    ]

    # Fetch active allocations far enough out to cover every slot's buffered
    # protected interval, which can extend past midnight when closing is on
    # the following day (ADR-0004).
    if slots_ref:
        query_until_local = (
            evening_start_local + (slots_ref[-1] - REFERENCE_MIDNIGHT)
            + ctx.duration + ctx.buffer
        )
    else:
        query_until_local = evening_start_local + timedelta(days=1)
    # Staff-created reservations may start later than the last online slot
    # (approved overrides), so the usage query must cover the whole
    # restaurant-local evening — the max() keeps any longer buffered interval
    # that extends past midnight.
    query_until_local = max(query_until_local, evening_start_local + timedelta(days=1))
    rows = get_active_allocations_overlapping(
        db,
        restaurant.id,
        evening_start_local.astimezone(timezone.utc),
        query_until_local.astimezone(timezone.utc),
    )
    for allocation, reservation in rows:
        ctx.protected_by_table.setdefault(allocation.table_id, []).append(
            ProtectedInterval(allocation.protected_from, allocation.protected_until)
        )
        if reservation.starts_at.astimezone(tz).date() == evening:
            ctx.seatings_by_table[allocation.table_id] = (
                ctx.seatings_by_table.get(allocation.table_id, 0) + 1
            )
    # local import: reassign.py imports ProtectedInterval/EveningContext from here
    from app.services.reassign import build_existing_reservations

    ctx.existing_reservations = build_existing_reservations(rows, evening, tz)
    return ctx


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
    if party_size > rules.max_online_party_size:
        return []  # not bookable online
    ctx = load_evening_context(db, restaurant, rules, evening, today=today)
    if ctx is None:
        return []

    tables = get_active_tables(db, restaurant.id)
    candidates = [
        candidate
        for candidate in candidate_allocations(tables)
        if candidate.capacity >= party_size
    ]
    if not candidates:
        return []

    result: list[datetime] = []
    now = datetime.now(timezone.utc)
    for start_utc in ctx.slots_utc:
        # A slot is bookable when at least one candidate allocation has
        # enough capacity and every table in it is free for this slot.
        protected = ctx.protected_interval_for(start_utc)
        if any(
            all(ctx.table_free(table_id, protected) for table_id in candidate.table_ids)
            for candidate in candidates
        ):
            result.append(start_utc)
            continue
        # Otherwise simulate a reassignment plan (ADR-0005): may report the
        # slot bookable, but never applies anything — this is a read path.
        from app.services.reassign import find_reassignment_plan

        if find_reassignment_plan(ctx, tables, party_size, protected, now) is not None:
            result.append(start_utc)
    return result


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
