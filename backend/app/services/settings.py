"""Admin settings service (ticket 12): staff-scoped management of the
restaurant's own configuration — the restaurant record (name, timezone,
booking horizon), booking rules, per-weekday opening hours, and tables.

Every function is scoped to the logged-in staff member's restaurant
(`staff.restaurant_id`, ADR-0010) and returns service-level NamedTuple DTOs —
the API layer only does HTTP and never touches ORM models.

Validation (all -> BookingValidationError / HTTP 400):
- opening hours: open_time must be strictly before kitchen_close_time
  (the DB CHECK enforces the same); close_time <= open_time means closing on
  the following day and is allowed (ADR-0004)
- booking rules: positive durations/intervals, non-negative buffer, and
  first_seating_start <= first_seating_last_start
- tables: the enclave must belong to the restaurant; a table may not be
  shrunk below the party size of its active future reservations (checking
  the total capacity of each such reservation's allocation), deactivated
  while it still has active future reservations, or deleted while any
  allocation history references it

The allocator and availability read every rule dynamically from these rows —
changing a value through this service changes availability with no code
change (proven by tests).
"""

from datetime import datetime, time, timezone
from typing import NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from psycopg.errors import UniqueViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import BookingRules, OpeningHours, Restaurant, RestaurantTable, TableEnclave
from app.repositories.reservation_repository import (
    count_allocations_on_table,
    get_active_future_reservations_on_table,
    get_allocation_rows,
)
from app.repositories.restaurant_repository import (
    get_booking_rules,
    get_opening_hours_for_restaurant,
    get_restaurant_by_id,
)
from app.repositories.table_repository import (
    get_enclave,
    get_table,
    get_table_by_number,
    get_tables,
    lock_all_restaurant_tables,
)
from app.services.auth import StaffSession
from app.services.booking import BookingValidationError

WEEKDAYS = tuple(range(7))  # 0 = Monday … 6 = Sunday

# Upper bounds: values beyond these either overflow date/timedelta arithmetic
# later (e.g. today + 10,000,000 days) or are operationally meaningless — reject
# them with a clear 400 before saving.
MAX_BOOKING_HORIZON_DAYS = 3650  # 10 years
MAX_DURATION_OR_BUFFER_MINUTES = 10080  # one week
MAX_SLOT_INTERVAL_MINUTES = 1440  # one day


def _require_local_time(value: time, field: str) -> time:
    """Times in settings are restaurant-local wall-clock times — a timezone
    suffix like 17:30:00Z is rejected (the restaurant's timezone is configured
    once on the restaurant record)."""
    if value.tzinfo is not None:
        raise BookingValidationError(f"{field} must be a restaurant-local time without a timezone")
    return value


def _day_seconds(t: time) -> float:
    """Full-precision seconds since local midnight, including seconds and
    microseconds (a 19:00:30 cutoff must not compare equal to a 19:00:00 close)."""
    return t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1_000_000


DAY_SECONDS = 24 * 3600


class SettingsNotFoundError(Exception):
    """Unknown table/hours/rules for this restaurant -> HTTP 404."""


class DuplicateTableNumberError(Exception):
    """The table number already exists in this restaurant -> HTTP 409."""


class RestaurantInfo(NamedTuple):
    id: int
    name: str
    timezone: str
    booking_horizon_days: int


class BookingRulesInfo(NamedTuple):
    id: int
    restaurant_id: int
    slot_interval_minutes: int
    reservation_duration_minutes: int
    buffer_minutes: int
    max_online_party_size: int
    first_seating_start: time
    first_seating_last_start: time
    max_seatings_per_table: int


class OpeningHoursDay(NamedTuple):
    """One weekday; all three times None means the day is closed."""

    day_of_week: int
    open_time: time | None
    kitchen_close_time: time | None
    close_time: time | None


class TableInfo(NamedTuple):
    id: int
    table_number: int
    capacity: int
    enclave_id: int | None
    allocation_priority: int
    is_active: bool


def _to_restaurant_info(r: Restaurant) -> RestaurantInfo:
    return RestaurantInfo(
        id=r.id, name=r.name, timezone=r.timezone, booking_horizon_days=r.booking_horizon_days
    )


def _to_rules_info(rules: BookingRules) -> BookingRulesInfo:
    return BookingRulesInfo(
        id=rules.id,
        restaurant_id=rules.restaurant_id,
        slot_interval_minutes=rules.slot_interval_minutes,
        reservation_duration_minutes=rules.reservation_duration_minutes,
        buffer_minutes=rules.buffer_minutes,
        max_online_party_size=rules.max_online_party_size,
        first_seating_start=rules.first_seating_start,
        first_seating_last_start=rules.first_seating_last_start,
        max_seatings_per_table=rules.max_seatings_per_table,
    )


def _to_table_info(t: RestaurantTable) -> TableInfo:
    return TableInfo(
        id=t.id,
        table_number=t.table_number,
        capacity=t.capacity,
        enclave_id=t.enclave_id,
        allocation_priority=t.allocation_priority,
        is_active=t.is_active,
    )


def _require_restaurant(db: Session, staff: StaffSession) -> Restaurant:
    restaurant = get_restaurant_by_id(db, staff.restaurant_id)
    if restaurant is None:
        raise SettingsNotFoundError("Restaurant is not configured")
    return restaurant


def _require_rules(db: Session, restaurant_id: int) -> BookingRules:
    rules = get_booking_rules(db, restaurant_id)
    if rules is None:
        raise SettingsNotFoundError("Booking rules are not configured")
    return rules


# --- restaurant record --------------------------------------------------------


def get_restaurant_settings(db: Session, staff: StaffSession) -> RestaurantInfo:
    return _to_restaurant_info(_require_restaurant(db, staff))


def update_restaurant_settings(
    db: Session,
    staff: StaffSession,
    *,
    name: str | None = None,
    timezone_name: str | None = None,
    booking_horizon_days: int | None = None,
) -> RestaurantInfo:
    """Update name / IANA timezone / booking horizon of the staff member's
    restaurant. The timezone must be a valid IANA name; the horizon must be
    positive."""
    restaurant = _require_restaurant(db, staff)
    # Lock the restaurant row itself (this endpoint mutates no table rows).
    db.scalar(
        select(Restaurant)
        .where(Restaurant.id == restaurant.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if timezone_name is not None:
        try:
            ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise BookingValidationError(f"Unknown IANA timezone: {timezone_name!r}") from exc
        restaurant.timezone = timezone_name
    if name is not None:
        restaurant.name = name
    if booking_horizon_days is not None:
        if booking_horizon_days < 1:
            raise BookingValidationError("booking_horizon_days must be at least 1")
        if booking_horizon_days > MAX_BOOKING_HORIZON_DAYS:
            raise BookingValidationError(
                f"booking_horizon_days must be at most {MAX_BOOKING_HORIZON_DAYS}"
            )
        restaurant.booking_horizon_days = booking_horizon_days
    db.commit()
    return _to_restaurant_info(restaurant)


# --- booking rules ------------------------------------------------------------


def get_booking_rules_settings(db: Session, staff: StaffSession) -> BookingRulesInfo:
    return _to_rules_info(_require_rules(db, _require_restaurant(db, staff).id))


def update_booking_rules(
    db: Session,
    staff: StaffSession,
    *,
    slot_interval_minutes: int | None = None,
    reservation_duration_minutes: int | None = None,
    buffer_minutes: int | None = None,
    max_online_party_size: int | None = None,
    first_seating_start: time | None = None,
    first_seating_last_start: time | None = None,
    max_seatings_per_table: int | None = None,
) -> BookingRulesInfo:
    """Update booking rules (all fields optional). The new values are read
    dynamically by availability/booking from the next request on."""
    restaurant = _require_restaurant(db, staff)
    # Consistent lock order (ADR-0002): tables by id first, then the rules row.
    # The rules row is re-read FOR UPDATE with populate_existing=True so a
    # concurrent rule edit that committed after our preliminary read cannot
    # be overwritten from stale in-memory state — the merged values are
    # validated from the freshly locked row.
    lock_all_restaurant_tables(db, restaurant.id)
    preliminary = _require_rules(db, restaurant.id)
    locked_rules = db.scalar(
        select(BookingRules)
        .where(BookingRules.id == preliminary.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert locked_rules is not None  # the row exists and is now locked
    rules = locked_rules

    if first_seating_start is not None:
        first_seating_start = _require_local_time(first_seating_start, "first_seating_start")
    if first_seating_last_start is not None:
        first_seating_last_start = _require_local_time(
            first_seating_last_start, "first_seating_last_start"
        )
    values = {
        "slot_interval_minutes": slot_interval_minutes,
        "reservation_duration_minutes": reservation_duration_minutes,
        "buffer_minutes": buffer_minutes,
        "max_online_party_size": max_online_party_size,
        "first_seating_start": first_seating_start,
        "first_seating_last_start": first_seating_last_start,
        "max_seatings_per_table": max_seatings_per_table,
    }
    for field, value in values.items():
        if value is not None:
            setattr(rules, field, value)
    minimums = {
        "slot_interval_minutes": 1,
        "reservation_duration_minutes": 1,
        "buffer_minutes": 0,
        "max_online_party_size": 1,
        "max_seatings_per_table": 1,
    }
    for field, minimum in minimums.items():
        if getattr(rules, field) < minimum:
            raise BookingValidationError(f"{field} must be at least {minimum}")
    maxima = {
        "slot_interval_minutes": MAX_SLOT_INTERVAL_MINUTES,
        "reservation_duration_minutes": MAX_DURATION_OR_BUFFER_MINUTES,
        "buffer_minutes": MAX_DURATION_OR_BUFFER_MINUTES,
    }
    for field, maximum in maxima.items():
        if getattr(rules, field) > maximum:
            raise BookingValidationError(f"{field} must be at most {maximum}")
    if rules.first_seating_start > rules.first_seating_last_start:
        raise BookingValidationError(
            "first_seating_start must not be after first_seating_last_start"
        )
    db.commit()
    return _to_rules_info(rules)


# --- opening hours ------------------------------------------------------------


def list_opening_hours(db: Session, staff: StaffSession) -> list[OpeningHoursDay]:
    """All seven weekdays; a weekday without a row is closed (all times None)."""
    restaurant = _require_restaurant(db, staff)
    by_day = {h.day_of_week: h for h in get_opening_hours_for_restaurant(db, restaurant.id)}
    return [
        OpeningHoursDay(
            day_of_week=day,
            open_time=by_day[day].open_time if day in by_day else None,
            kitchen_close_time=by_day[day].kitchen_close_time if day in by_day else None,
            close_time=by_day[day].close_time if day in by_day else None,
        )
        for day in WEEKDAYS
    ]


def set_opening_hours(
    db: Session,
    staff: StaffSession,
    day_of_week: int,
    *,
    open_time: time,
    kitchen_close_time: time,
    close_time: time,
) -> OpeningHoursDay:
    """Upsert one weekday's opening hours. open_time must be strictly before
    kitchen_close_time (ADR-0004); close_time <= open_time means closing on
    the following day (00:00 = next midnight) and is allowed."""
    if not 0 <= day_of_week <= 6:
        raise BookingValidationError("day_of_week must be 0 (Monday) … 6 (Sunday)")
    open_time = _require_local_time(open_time, "open_time")
    kitchen_close_time = _require_local_time(kitchen_close_time, "kitchen_close_time")
    close_time = _require_local_time(close_time, "close_time")
    if open_time >= kitchen_close_time:
        raise BookingValidationError(
            "open_time must be strictly before kitchen_close_time"
        )
    # The kitchen must close by restaurant closing, compared at full precision
    # (seconds and microseconds included). ADR-0004's next-day rule uses the
    # complete times: close_time <= open_time means closing on the FOLLOWING
    # day, so a next-day 00:00 close is a full day after opening.
    open_s = _day_seconds(open_time)
    close_s = _day_seconds(close_time)
    close_abs = close_s + DAY_SECONDS if close_s <= open_s else close_s
    if _day_seconds(kitchen_close_time) > close_abs:
        raise BookingValidationError(
            "kitchen_close_time must not be later than close_time "
            "(with next-day closing, 00:00 = midnight after opening)"
        )
    restaurant = _require_restaurant(db, staff)
    lock_all_restaurant_tables(db, restaurant.id)  # consistent lock order (ADR-0002)
    hours = next(
        (h for h in get_opening_hours_for_restaurant(db, restaurant.id) if h.day_of_week == day_of_week),
        None,
    )
    if hours is None:
        hours = OpeningHours(restaurant_id=restaurant.id, day_of_week=day_of_week)
        db.add(hours)
    hours.open_time = open_time
    hours.kitchen_close_time = kitchen_close_time
    hours.close_time = close_time
    db.commit()
    return OpeningHoursDay(
        day_of_week=day_of_week,
        open_time=hours.open_time,
        kitchen_close_time=hours.kitchen_close_time,
        close_time=hours.close_time,
    )


def delete_opening_hours(db: Session, staff: StaffSession, day_of_week: int) -> None:
    """Close a weekday: the opening-hours row is removed (no row = closed)."""
    if not 0 <= day_of_week <= 6:
        raise BookingValidationError("day_of_week must be 0 (Monday) … 6 (Sunday)")
    restaurant = _require_restaurant(db, staff)
    lock_all_restaurant_tables(db, restaurant.id)
    hours = next(
        (h for h in get_opening_hours_for_restaurant(db, restaurant.id) if h.day_of_week == day_of_week),
        None,
    )
    if hours is None:
        raise SettingsNotFoundError("That weekday is already closed")
    db.delete(hours)
    db.commit()


# --- tables -------------------------------------------------------------------


def list_tables(db: Session, staff: StaffSession) -> list[TableInfo]:
    restaurant = _require_restaurant(db, staff)
    return [_to_table_info(t) for t in get_tables(db, restaurant.id)]


def _require_enclave(db: Session, restaurant_id: int, enclave_id: int | None) -> None:
    """enclave_id NULL is fine (table cannot be combined); otherwise the
    enclave must belong to this restaurant."""
    if enclave_id is not None and get_enclave(db, restaurant_id, enclave_id) is None:
        raise BookingValidationError("Unknown table enclave for this restaurant")


def create_table(
    db: Session,
    staff: StaffSession,
    *,
    table_number: int,
    capacity: int,
    enclave_id: int | None = None,
    allocation_priority: int = 0,
    is_active: bool = True,
) -> TableInfo:
    restaurant = _require_restaurant(db, staff)
    lock_all_restaurant_tables(db, restaurant.id)  # consistent lock order (ADR-0002)
    if capacity < 1:
        raise BookingValidationError("capacity must be at least 1")
    if table_number < 1:
        raise BookingValidationError("table_number must be at least 1")
    _require_enclave(db, restaurant.id, enclave_id)
    if get_table_by_number(db, restaurant.id, table_number) is not None:
        raise DuplicateTableNumberError(f"Table number {table_number} already exists")
    table = RestaurantTable(
        restaurant_id=restaurant.id,
        table_number=table_number,
        capacity=capacity,
        enclave_id=enclave_id,
        allocation_priority=allocation_priority,
        is_active=is_active,
    )
    db.add(table)
    try:
        db.commit()
    except IntegrityError as exc:
        # Race backstop: the pre-check above can be overtaken by a concurrent
        # create — the unique constraint is the hard guarantee. DB errors are
        # translated here, never in the API layer.
        if not isinstance(exc.orig, UniqueViolation):
            raise
        db.rollback()
        raise DuplicateTableNumberError(f"Table number {table_number} already exists") from exc
    return _to_table_info(table)


def _check_enclave_change(
    db: Session,
    table: RestaurantTable,
    new_enclave_id: int | None,
    tables_by_id: dict[int, RestaurantTable],
) -> None:
    """Reject changing/clearing a table's enclave when that would invalidate an
    active future multi-table reservation: a combined allocation is only valid
    while all its tables share one non-null enclave."""
    now = datetime.now(timezone.utc)
    for reservation in get_active_future_reservations_on_table(db, table.id, now):
        allocated = {row.table_id for row in get_allocation_rows(db, reservation.id)}
        if len(allocated) < 2:
            continue  # single-table reservations do not depend on the enclave
        enclaves = {
            (new_enclave_id if tid == table.id else tables_by_id[tid].enclave_id)
            for tid in allocated
        }
        if len(enclaves) > 1 or None in enclaves:
            raise BookingValidationError(
                f"Changing the enclave of table {table.table_number} would invalidate "
                f"reservation #{reservation.id}, which combines multiple tables"
            )


def _check_capacity_against_reservations(
    db: Session, table: RestaurantTable, new_capacity: int, tables_by_id: dict[int, RestaurantTable]
) -> None:
    """Refuse to shrink a table below what its active future reservations
    need: for each such reservation, the total capacity of its whole
    allocation (with this table's proposed capacity) must still fit the party."""
    now = datetime.now(timezone.utc)
    for reservation in get_active_future_reservations_on_table(db, table.id, now):
        allocated = {row.table_id for row in get_allocation_rows(db, reservation.id)}
        total = sum(
            (new_capacity if tid == table.id else tables_by_id[tid].capacity) for tid in allocated
        )
        if total < reservation.party_size:
            raise BookingValidationError(
                f"Cannot shrink table {table.table_number} to {new_capacity}: reservation "
                f"#{reservation.id} (party of {reservation.party_size}) is allocated to it"
            )


def update_table(
    db: Session,
    staff: StaffSession,
    table_id: int,
    *,
    table_number: int | None = None,
    capacity: int | None = None,
    enclave_id: int | None = None,
    clear_enclave: bool = False,
    allocation_priority: int | None = None,
    is_active: bool | None = None,
) -> TableInfo:
    """Update a table of the staff member's restaurant. Validations: the
    enclave must belong to the restaurant, the number must stay unique, the
    capacity may not drop below active future reservations' needs, and the
    table may not be deactivated while it still has active future
    reservations."""
    restaurant = _require_restaurant(db, staff)
    tables = {t.id: t for t in lock_all_restaurant_tables(db, restaurant.id)}
    table = tables.get(table_id)
    if table is None or table.restaurant_id != restaurant.id:
        raise SettingsNotFoundError("No table with this id")

    if enclave_id is not None or clear_enclave:
        new_enclave = None if clear_enclave else enclave_id
        _require_enclave(db, restaurant.id, new_enclave)
        if new_enclave != table.enclave_id:
            _check_enclave_change(db, table, new_enclave, tables)
        table.enclave_id = new_enclave
    if table_number is not None:
        if table_number < 1:
            raise BookingValidationError("table_number must be at least 1")
        if table_number != table.table_number and get_table_by_number(db, restaurant.id, table_number):
            raise DuplicateTableNumberError(f"Table number {table_number} already exists")
        table.table_number = table_number
    if capacity is not None:
        if capacity < 1:
            raise BookingValidationError("capacity must be at least 1")
        _check_capacity_against_reservations(db, table, capacity, tables)
        table.capacity = capacity
    if allocation_priority is not None:
        table.allocation_priority = allocation_priority
    if is_active is not None and not is_active:
        now = datetime.now(timezone.utc)
        if get_active_future_reservations_on_table(db, table.id, now):
            raise BookingValidationError(
                "The table has upcoming reservations and cannot be deactivated"
            )
        table.is_active = False
    elif is_active:
        table.is_active = True
    try:
        db.commit()
    except IntegrityError as exc:
        if not isinstance(exc.orig, UniqueViolation):
            raise
        db.rollback()
        raise DuplicateTableNumberError(f"Table number {table.table_number} already exists") from exc
    return _to_table_info(table)


def delete_table(db: Session, staff: StaffSession, table_id: int) -> None:
    """Delete a table. Refused while any allocation history references it —
    deactivate it instead (reservations keep their allocation rows)."""
    restaurant = _require_restaurant(db, staff)
    lock_all_restaurant_tables(db, restaurant.id)
    table = get_table(db, restaurant.id, table_id)
    if table is None:
        raise SettingsNotFoundError("No table with this id")
    if count_allocations_on_table(db, table_id) > 0:
        raise BookingValidationError(
            "The table has reservations in its history and cannot be deleted — deactivate it instead"
        )
    db.delete(table)
    db.commit()
