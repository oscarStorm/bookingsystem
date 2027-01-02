"""The staff admin path (ticket 06): per-date evening list, staff create
(phone/walk-in) with recorded overrides, staff cancel, and lock/unlock.

Every function is scoped to the logged-in staff member's restaurant
(`staff.restaurant_id`, ADR-0010) and returns the service-level
AdminReservationInfo — the API layer only does HTTP and never touches ORM
models.

Staff create may override the online-only policies — seating windows, the
slot grid, the duration, the online party-size limit, and the max-seatings-
per-table cap — but the deviation must be explained in `override_reason`.
Never overridable (ADR-0003/0004): the kitchen cutoff, closing time, table
capacity, the buffer, and conflicts with existing protected intervals.
Walk-ins may be anonymous: no customer row and no manage token.
"""

from datetime import date, datetime, time, timedelta, timezone
from typing import NamedTuple
from zoneinfo import ZoneInfo

from psycopg.errors import ExclusionViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Customer, Reservation, ReservationTableAllocation
from app.repositories.reservation_repository import (
    get_allocation_rows,
    get_allocations_for_reservation,
    get_reservation_by_id,
    get_reservations_for_evening,
    lock_active_reservations_overlapping,
)
from app.repositories.restaurant_repository import (
    get_booking_rules,
    get_opening_hours,
    get_restaurant_by_id,
)
from app.services.allocation import candidate_allocations
from app.services.auth import StaffSession
from app.services.availability import (
    ProtectedInterval,
    RestaurantNotConfiguredError,
    available_slots,
    load_evening_context,
)
from app.services.booking import (
    AllocatedTableInfo,
    BookingValidationError,
    ReservationNotFoundError,
    SlotConflictError,
    cancel_reservation,
    lock_restaurant_tables,
)
from app.services.seating import REFERENCE_DATE, slot_is_valid

STAFF_SOURCES = ("phone", "walk_in")


class CustomerInfo(NamedTuple):
    id: int
    name: str
    email: str
    phone: str


class AdminReservationInfo(NamedTuple):
    """Service-level reservation view for the admin per-date list and the
    staff action responses (create/cancel/lock/unlock)."""

    id: int
    starts_at: datetime
    ends_at: datetime
    party_size: int
    status: str
    source: str
    is_locked: bool
    customer_note: str | None
    override_reason: str | None
    customer: CustomerInfo | None
    tables: list[AllocatedTableInfo]
    created_at: datetime


def _to_info(db: Session, reservation: Reservation) -> AdminReservationInfo:
    """Assemble the service-level admin view of one reservation, including
    its customer contact (if any) and table allocation."""
    customer_row = (
        db.get(Customer, reservation.customer_id)
        if reservation.customer_id is not None
        else None
    )
    customer = (
        CustomerInfo(
            id=customer_row.id,
            name=customer_row.name,
            email=customer_row.email,
            phone=customer_row.phone,
        )
        if customer_row is not None
        else None
    )
    tables = [
        AllocatedTableInfo(allocation.table_id, table.table_number)
        for allocation, table in get_allocations_for_reservation(db, reservation.id)
    ]
    return AdminReservationInfo(
        id=reservation.id,
        starts_at=reservation.starts_at,
        ends_at=reservation.ends_at,
        party_size=reservation.party_size,
        status=reservation.status,
        source=reservation.source,
        is_locked=reservation.is_locked,
        customer_note=reservation.customer_note,
        override_reason=reservation.override_reason,
        customer=customer,
        tables=tables,
        created_at=reservation.created_at,
    )


def _evening_bounds(restaurant, evening: date) -> tuple[datetime, datetime]:
    """The UTC half-open range [start, next-day start) covering the
    restaurant-local `evening`."""
    tz = ZoneInfo(restaurant.timezone)
    evening_start_local = datetime.combine(evening, time.min, tz)
    return (
        evening_start_local.astimezone(timezone.utc),
        (evening_start_local + timedelta(days=1)).astimezone(timezone.utc),
    )


def _load_staff_restaurant(db: Session, staff: StaffSession):
    restaurant = get_restaurant_by_id(db, staff.restaurant_id)
    if restaurant is None:
        raise RestaurantNotConfiguredError("Restaurant is not configured")
    rules = get_booking_rules(db, restaurant.id)
    if rules is None:
        raise RestaurantNotConfiguredError("Booking rules are not configured")
    return restaurant, rules


def list_evening_reservations(
    db: Session, staff: StaffSession, evening: date
) -> list[AdminReservationInfo]:
    """All reservations starting on the restaurant-local `evening` (any
    status, any source), ordered by start time — the admin overview."""
    restaurant, _rules = _load_staff_restaurant(db, staff)
    from_utc, until_utc = _evening_bounds(restaurant, evening)
    reservations = get_reservations_for_evening(db, restaurant.id, from_utc, until_utc)
    return [_to_info(db, reservation) for reservation in reservations]


def create_staff_reservation(
    db: Session,
    staff: StaffSession,
    *,
    source: str,
    starts_at: datetime,
    party_size: int,
    duration_minutes: int | None = None,
    name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    customer_note: str | None = None,
    override_reason: str | None = None,
) -> AdminReservationInfo:
    """Create a phone/walk-in reservation. Overridable (with a recorded
    override_reason): seating windows, slot grid, duration, online party-size
    limit, max-seatings cap. Never overridable: kitchen cutoff, closing time,
    capacity, buffer, conflicts. Raises BookingValidationError (400),
    SlotConflictError (409), RestaurantNotConfiguredError (404)."""
    if source not in STAFF_SOURCES:
        raise BookingValidationError(f"source must be one of {STAFF_SOURCES}")
    restaurant, rules = _load_staff_restaurant(db, staff)

    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=timezone.utc)  # treat naive input as UTC
    starts_at = starts_at.astimezone(timezone.utc)

    # Contact rules: all-or-nothing. Phone reservations always carry contact
    # details; walk-ins may be anonymous (no customer row, no manage token),
    # but partial contact is rejected rather than silently discarded.
    provided = (name is not None, email is not None, phone is not None)
    if any(provided) and not all(provided):
        raise BookingValidationError(
            "Provide all contact details (name, email, phone) or none for an anonymous walk-in"
        )
    has_contact = all(provided)
    if source == "phone" and not has_contact:
        raise BookingValidationError(
            "Phone reservations need the customer's name, email and phone number"
        )

    tz = ZoneInfo(restaurant.timezone)
    evening = starts_at.astimezone(tz).date()
    today = datetime.now(tz).date()
    if evening < today or evening > today + timedelta(days=restaurant.booking_horizon_days):
        raise BookingValidationError(
            "The date is in the past or outside the booking horizon"
        )
    hours = get_opening_hours(db, restaurant.id, evening.weekday())
    if hours is None:
        raise BookingValidationError("The restaurant is closed on this day")

    duration = duration_minutes if duration_minutes is not None else rules.reservation_duration_minutes
    # Hard rules (never overridable): opening, kitchen cutoff, closing — with
    # the possibly-overridden duration for the closing check (ADR-0004).
    start_local = starts_at.astimezone(tz)
    reference_start = datetime.combine(REFERENCE_DATE, start_local.timetz().replace(tzinfo=None))
    if not slot_is_valid(rules, hours, reference_start, duration_minutes=duration):
        raise BookingValidationError(
            "The start time is outside opening hours or past the kitchen cutoff, "
            "or the reservation would end after closing — these cannot be overridden"
        )

    try:
        tables = lock_restaurant_tables(db, restaurant.id)
        # Same consistent lock order as booking (ADR-0002): tables by id,
        # then the evening's active reservations by id.
        from_utc, until_utc = _evening_bounds(restaurant, evening)
        lock_active_reservations_overlapping(db, restaurant.id, from_utc, until_utc)
        # Re-read usage under the locks, then re-validate everything.
        ctx = load_evening_context(db, restaurant, rules, evening)
        if ctx is None:  # the day was validated above; defensive re-check under lock
            db.rollback()
            raise BookingValidationError("The restaurant is closed on this day or it is outside the booking horizon")
        buffer = ctx.buffer
        ends_at = starts_at + timedelta(minutes=duration)
        protected = ProtectedInterval(starts_at=starts_at, ends_at=ends_at + buffer)

        # Allocation: capacity must fit and every table must be conflict-free
        # for the buffered protected interval. Candidates that also satisfy
        # the max-seatings cap are preferred; a cap-exceeding candidate is
        # used only when nothing compliant fits (that case requires an
        # override_reason below).
        feasible = [
            candidate
            for candidate in candidate_allocations(tables)
            if candidate.capacity >= party_size
            and all(
                not protected.overlaps(existing)
                for table_id in candidate.table_ids
                for existing in ctx.protected_by_table.get(table_id, [])
            )
        ]
        if not feasible:
            db.rollback()
            raise SlotConflictError(
                available_slots(db, restaurant, rules, evening, party_size)
            )
        compliant = [
            candidate
            for candidate in feasible
            if all(
                ctx.seatings_by_table.get(table_id, 0) < rules.max_seatings_per_table
                for table_id in candidate.table_ids
            )
        ]
        best = min(compliant or feasible, key=lambda c: (c.capacity - party_size, c.priority))

        # Which online policies does this reservation depart from?
        overrides = (
            starts_at not in ctx.slots_utc  # off the seating windows / slot grid
            or duration != rules.reservation_duration_minutes
            or party_size > rules.max_online_party_size
            or any(
                ctx.seatings_by_table.get(table_id, 0) >= rules.max_seatings_per_table
                for table_id in best.table_ids
            )
        )
        if overrides and not (override_reason and override_reason.strip()):
            db.rollback()
            raise BookingValidationError(
                "This reservation departs from the standard booking rules — "
                "an override_reason is required"
            )
        # The reason is recorded only when an override actually applies.
        recorded_reason = override_reason if overrides else None

        customer_id = None
        if has_contact:
            customer = Customer(name=name, email=email, phone=phone)
            db.add(customer)
            db.flush()
            customer_id = customer.id
        reservation = Reservation(
            restaurant_id=restaurant.id,
            customer_id=customer_id,
            created_by_staff_id=staff.id,
            starts_at=starts_at,
            ends_at=ends_at,
            party_size=party_size,
            status="active",
            source=source,
            customer_note=customer_note,
            override_reason=recorded_reason,
            manage_token=None,  # staff-created reservations have no self-cancel token
        )
        db.add(reservation)
        db.flush()
        for table_id in sorted(best.table_ids):
            db.add(
                ReservationTableAllocation(
                    reservation_id=reservation.id,
                    table_id=table_id,
                    protected_from=starts_at,
                    protected_until=ends_at + buffer,  # the buffer is never overridden
                    is_active=True,
                )
            )
        db.commit()
        return _to_info(db, reservation)
    except IntegrityError as exc:
        # EXCLUDE constraint: overlapping active protected interval (ADR-0002).
        if not isinstance(exc.orig, ExclusionViolation):
            raise
        db.rollback()
        raise SlotConflictError(available_slots(db, restaurant, rules, evening, party_size))


def cancel_reservation_by_staff(
    db: Session, staff: StaffSession, reservation_id: int
) -> AdminReservationInfo:
    """Staff cancel by reservation id, scoped to the staff member's
    restaurant (404 for other restaurants' reservations). Frees capacity in
    the same locked transaction, exactly like the public token cancel."""
    reservation = get_reservation_by_id(db, staff.restaurant_id, reservation_id)
    if reservation is None:
        raise ReservationNotFoundError("No reservation with this id")
    cancel_reservation(db, reservation)
    fresh = db.scalar(select(Reservation).where(Reservation.id == reservation_id))
    if fresh is None:  # cannot happen: cancel_reservation re-reads under lock
        raise ReservationNotFoundError("No reservation with this id")
    return _to_info(db, fresh)


class MoveNotAllowedError(Exception):
    """The reservation is locked, already started, or cancelled — a staff
    move is not allowed (ADR-0006) -> HTTP 409."""


def move_reservation(
    db: Session, staff: StaffSession, reservation_id: int, table_ids: list[int]
) -> AdminReservationInfo:
    """Staff move (ADR-0006): an atomic in-place allocation change for an
    unlocked, unstarted, active reservation. The reservation's id, times,
    customer and manage token are preserved; only the allocation rows
    change, old and new in one transaction. The target set must be a valid
    candidate (single table or same-enclave combination), fit the party,
    respect the max-seatings cap, and be free of the reservation's own
    protected interval. Raises ReservationNotFoundError (404),
    MoveNotAllowedError (409), BookingValidationError (400), or
    SlotConflictError (409)."""
    reservation = get_reservation_by_id(db, staff.restaurant_id, reservation_id)
    if reservation is None:
        raise ReservationNotFoundError("No reservation with this id")

    # Consistent lock order (ADR-0002): all active tables by id, then the
    # reservation row FOR UPDATE with populate_existing=True (the preliminary
    # read already identity-mapped it — refresh it under the lock).
    tables = {t.id: t for t in lock_restaurant_tables(db, reservation.restaurant_id)}
    locked = db.scalar(
        select(Reservation)
        .where(Reservation.id == reservation_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        db.rollback()
        raise ReservationNotFoundError("No reservation with this id")

    try:
        now = datetime.now(timezone.utc)
        if locked.is_locked:
            raise MoveNotAllowedError("Locked reservations cannot be moved — unlock it first")
        if locked.starts_at <= now:
            raise MoveNotAllowedError("The reservation has already started and cannot be moved")
        if locked.status != "active":
            raise MoveNotAllowedError("Only active reservations can be moved")

        # Target set: known active tables of this restaurant, unique, non-empty
        unique_ids = sorted(set(table_ids))
        if not unique_ids or any(table_id not in tables for table_id in unique_ids):
            raise BookingValidationError("Unknown or inactive table in the target allocation")
        # Must be a valid candidate: single table or one same-enclave combination
        candidates = {c.table_ids for c in candidate_allocations(list(tables.values()))}
        if frozenset(unique_ids) not in candidates:
            raise BookingValidationError(
                "The target is not a valid allocation (single table or tables of one enclave)"
            )
        capacity = sum(tables[t].capacity for t in unique_ids)
        if capacity < locked.party_size:
            raise BookingValidationError(
                f"The target allocation seats {capacity}, the party is {locked.party_size}"
            )

        # The protected interval is copied unchanged from the existing rows.
        old_rows = get_allocation_rows(db, locked.id)
        if not old_rows:
            raise BookingValidationError("The reservation has no allocation to move")
        protected = ProtectedInterval(
            starts_at=old_rows[0].protected_from, ends_at=old_rows[0].protected_until
        )

        restaurant, rules = _load_staff_restaurant(db, staff)
        tz = ZoneInfo(restaurant.timezone)
        evening = locked.starts_at.astimezone(tz).date()
        ctx = load_evening_context(db, restaurant, rules, evening)
        if ctx is None:
            raise BookingValidationError("The evening is closed or outside the booking horizon")

        # Max-seatings cap on the target tables (excluding this reservation's
        # own current seatings, which move away with it).
        current_ids = {row.table_id for row in old_rows}
        for table_id in unique_ids:
            others = ctx.seatings_by_table.get(table_id, 0) - (1 if table_id in current_ids else 0)
            if others >= rules.max_seatings_per_table:
                raise BookingValidationError(
                    f"Table {tables[table_id].table_number} already has the maximum number "
                    "of seatings this evening"
                )

        # Conflict check: on any target table that is NOT part of the current
        # allocation, no other active protected interval may overlap (the
        # EXCLUDE constraint is the hard backstop under the locks).
        for table_id in unique_ids:
            if table_id in current_ids:
                continue  # its own interval is being replaced
            for existing in ctx.protected_by_table.get(table_id, []):
                if protected.overlaps(existing):
                    raise SlotConflictError([])

        # Apply atomically: delete old allocation rows, insert the new ones.
        for row in old_rows:
            db.delete(row)
        db.flush()
        for table_id in unique_ids:
            db.add(
                ReservationTableAllocation(
                    reservation_id=locked.id,
                    table_id=table_id,
                    protected_from=protected.starts_at,
                    protected_until=protected.ends_at,
                    is_active=True,
                )
            )
        db.commit()
        return _to_info(db, locked)
    except IntegrityError as exc:
        if not isinstance(exc.orig, ExclusionViolation):
            raise
        db.rollback()
        raise SlotConflictError([])


def set_locked(
    db: Session, staff: StaffSession, reservation_id: int, locked: bool
) -> AdminReservationInfo:
    """Lock/unlock a reservation. is_locked is writable ONLY through staff
    endpoints (ADR-0010); a locked reservation is never reassigned by the
    allocator (ADR-0005). Scoped to the staff member's restaurant."""
    reservation = get_reservation_by_id(db, staff.restaurant_id, reservation_id)
    if reservation is None:
        raise ReservationNotFoundError("No reservation with this id")
    # Consistent lock order (ADR-0002): tables by id, then the reservation row.
    lock_restaurant_tables(db, reservation.restaurant_id)
    # Re-read under the lock — the row may have been deleted between the
    # preliminary read and the lock, in which case there is nothing to lock.
    # populate_existing=True is essential: the preliminary read already put
    # this row in the session identity map, and without it the FOR UPDATE
    # result would NOT refresh the stale in-memory state (expire_on_commit=
    # False), so a concurrent lock/unlock could be overwritten silently.
    locked_row = db.scalar(
        select(Reservation)
        .where(Reservation.id == reservation.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_row is None:
        db.rollback()
        raise ReservationNotFoundError("No reservation with this id")
    locked_row.is_locked = locked
    db.commit()
    return _to_info(db, locked_row)
