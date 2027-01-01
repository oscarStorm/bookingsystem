"""The customer write path (ticket 04): create online reservations with
automatic table allocation, and self-service cancellation by manage token.

Booking transaction discipline per ADR-0002: in one transaction, lock the
affected table rows with SELECT ... FOR UPDATE in sorted order, re-read and
re-validate everything (slot grid/windows, kitchen cutoff, closing, horizon,
capacity, enclave, buffered availability, max-2 seatings), then insert the
reservation + allocation rows and commit. A PostgreSQL EXCLUDE violation
maps to a 409 with alternative slots. Cancellation runs in the same kind of
locked transaction and frees capacity by deactivating the allocation rows.
"""

import uuid
from datetime import datetime, time, timedelta, timezone
from typing import NamedTuple
from zoneinfo import ZoneInfo

from psycopg.errors import ExclusionViolation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Customer,
    Reservation,
    ReservationTableAllocation,
    RestaurantTable,
)
from app.repositories.reservation_repository import (
    get_allocation_rows,
    get_allocations_for_reservation,
    lock_active_reservations_overlapping,
)
from app.repositories.restaurant_repository import (
    get_booking_rules,
    get_restaurant,
)
from app.services.allocation import CandidateAllocation, candidate_allocations
from app.services.availability import (
    RestaurantNotConfiguredError,
    available_slots,
    load_evening_context,
)


class AllocatedTableInfo(NamedTuple):
    table_id: int
    table_number: int


class ReservationResult(NamedTuple):
    """Service-level reservation result; the API layer maps this onto its
    response DTO (same pattern as Availability in services/availability.py)."""

    id: int
    customer_id: int | None
    starts_at: datetime
    ends_at: datetime
    party_size: int
    status: str
    source: str
    customer_note: str | None
    cancelled_at: datetime | None
    tables: list[AllocatedTableInfo]
    manage_token: uuid.UUID | None


def reservation_result(db: Session, reservation: Reservation) -> ReservationResult:
    """Assemble the service-level result, including the table allocation."""
    allocations = get_allocations_for_reservation(db, reservation.id)
    return ReservationResult(
        id=reservation.id,
        customer_id=reservation.customer_id,
        starts_at=reservation.starts_at,
        ends_at=reservation.ends_at,
        party_size=reservation.party_size,
        status=reservation.status,
        source=reservation.source,
        customer_note=reservation.customer_note,
        cancelled_at=reservation.cancelled_at,
        tables=[
            AllocatedTableInfo(allocation.table_id, table.table_number)
            for allocation, table in allocations
        ],
        manage_token=reservation.manage_token,
    )


class BookingValidationError(Exception):
    """Invalid booking input (bad slot, party too large online, ...) -> HTTP 400."""


class SlotConflictError(Exception):
    """No table combination fits the requested slot anymore -> HTTP 409."""

    def __init__(self, alternative_slots: list[datetime]):
        super().__init__("The requested start time is no longer available")
        self.alternative_slots = alternative_slots


class ReservationNotFoundError(Exception):
    """Unknown manage token -> HTTP 404."""


def _load_restaurant_and_rules(db: Session):
    restaurant = get_restaurant(db)
    if restaurant is None:
        raise RestaurantNotConfiguredError("Restaurant is not configured")
    rules = get_booking_rules(db, restaurant.id)
    if rules is None:
        raise RestaurantNotConfiguredError("Booking rules are not configured")
    return restaurant, rules


def lock_restaurant_tables(db: Session, restaurant_id: int) -> list[RestaurantTable]:
    """Lock all active table rows FOR UPDATE in sorted id order (ADR-0002),
    so concurrent bookings serialize on the same lock order and never deadlock."""
    return list(
        db.scalars(
            select(RestaurantTable)
            .where(
                RestaurantTable.restaurant_id == restaurant_id,
                RestaurantTable.is_active.is_(True),
            )
            .order_by(RestaurantTable.id)
            .with_for_update()
        ).all()
    )


def _best_candidate(
    ctx, tables: list[RestaurantTable], party_size: int, protected
) -> CandidateAllocation | None:
    """The best feasible candidate allocation (ADR-0005): every table free for
    the buffered protected interval, enough capacity; prefer minimal unused
    capacity (capacity efficiency), then lowest summed allocation_priority."""
    feasible = [
        candidate
        for candidate in candidate_allocations(tables)
        if candidate.capacity >= party_size
        and all(ctx.table_free(table_id, protected) for table_id in candidate.table_ids)
    ]
    if not feasible:
        return None
    return min(feasible, key=lambda c: (c.capacity - party_size, c.priority))


def create_reservation(
    db: Session,
    *,
    name: str,
    email: str,
    phone: str,
    party_size: int,
    starts_at: datetime,
    customer_note: str | None = None,
) -> ReservationResult:
    """Create an online reservation with auto-allocated tables. Raises
    BookingValidationError (400), SlotConflictError (409), or
    RestaurantNotConfiguredError (404)."""
    restaurant, rules = _load_restaurant_and_rules(db)

    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=timezone.utc)  # treat naive input as UTC
    starts_at = starts_at.astimezone(timezone.utc)

    if party_size > rules.max_online_party_size:
        raise BookingValidationError(
            f"Online reservations are limited to {rules.max_online_party_size} guests — "
            "please contact the restaurant by phone or email for larger parties."
        )

    tz = ZoneInfo(restaurant.timezone)
    evening = starts_at.astimezone(tz).date()
    ctx = load_evening_context(db, restaurant, rules, evening)
    if ctx is None or starts_at not in ctx.slots_utc:
        raise BookingValidationError(
            "The chosen start time is not bookable (closed day, outside the booking "
            "horizon, or not on the slot grid)."
        )

    try:
        tables = lock_restaurant_tables(db, restaurant.id)
        # Consistent lock order (ADR-0002): tables by id, then the evening's
        # active reservations by id — the same order cancellation uses, so
        # booking vs. cancel/reassignment can never deadlock.
        evening_start_local = datetime.combine(evening, time.min, tz)
        lock_active_reservations_overlapping(
            db,
            restaurant.id,
            evening_start_local.astimezone(timezone.utc),
            (evening_start_local + timedelta(days=1)).astimezone(timezone.utc),
        )
        # Re-read usage after acquiring the locks, then re-validate everything.
        ctx = load_evening_context(db, restaurant, rules, evening)
        assert ctx is not None  # validated above; reloaded under lock
        protected = ctx.protected_interval_for(starts_at)
        best = _best_candidate(ctx, tables, party_size, protected)
        plan = None
        if best is None:
            # No conflict-free candidate: try a reassignment plan (ADR-0005).
            # Still inside the locked transaction, so the plan is re-validated
            # against the freshest state before anything is applied.
            from app.services.reassign import find_reassignment_plan

            plan = find_reassignment_plan(
                ctx, tables, party_size, protected, datetime.now(timezone.utc)
            )
            if plan is None:
                db.rollback()
                raise SlotConflictError(
                    available_slots(db, restaurant, rules, evening, party_size)
                )
            new_table_ids = plan.new_table_ids
        else:
            new_table_ids = best.table_ids

        if plan is not None:
            _apply_moves(db, plan.moves)

        ends_at = starts_at + ctx.duration
        customer = Customer(name=name, email=email, phone=phone)
        db.add(customer)
        db.flush()
        reservation = Reservation(
            restaurant_id=restaurant.id,
            customer_id=customer.id,
            starts_at=starts_at,
            ends_at=ends_at,
            party_size=party_size,
            status="active",
            source="online",
            customer_note=customer_note,
            manage_token=uuid.uuid4(),
        )
        db.add(reservation)
        db.flush()
        for table_id in sorted(new_table_ids):
            db.add(
                ReservationTableAllocation(
                    reservation_id=reservation.id,
                    table_id=table_id,
                    protected_from=starts_at,
                    protected_until=ends_at + ctx.buffer,
                    is_active=True,
                )
            )
        db.commit()
        return reservation_result(db, reservation)
    except IntegrityError as exc:
        # EXCLUDE constraint: overlapping active protected interval (ADR-0002).
        # Any other integrity error is a real bug — do not mask it as a 409.
        if not isinstance(exc.orig, ExclusionViolation):
            raise
        db.rollback()
        raise SlotConflictError(available_slots(db, restaurant, rules, evening, party_size))


def get_reservation_by_token(db: Session, token: uuid.UUID) -> Reservation:
    """Look up a reservation by its manage token. The token is a globally
    unique secret capability (uq_reservation_manage_token), so no
    restaurant_id filter is needed. Raises ReservationNotFoundError."""
    reservation = db.scalar(select(Reservation).where(Reservation.manage_token == token))
    if reservation is None:
        raise ReservationNotFoundError("No reservation found for this cancellation link")
    return reservation


def cancel_reservation(db: Session, reservation: Reservation) -> ReservationResult:
    """Cancel an already-loaded reservation (public token path or staff
    path). Frees the table capacity in the same transaction; repeating the
    cancel is safe (idempotent).

    Locking strategy (consistent with booking, ADR-0002): lock ALL active
    restaurant tables by id first, then the reservation row FOR UPDATE, and
    only THEN read the allocation rows — fresh, under the locks. Reading them
    earlier would race a concurrent reassignment that deletes/re-inserts those
    rows (StaleDataError)."""
    # lock all active tables of the restaurant, sorted by id (same as booking)
    lock_restaurant_tables(db, reservation.restaurant_id)
    # then the reservation row itself, re-read under the lock — fresh state;
    # it may have been deleted between the preliminary read and the lock.
    # populate_existing=True refreshes the identity-mapped object that the
    # preliminary read loaded (expire_on_commit=False would otherwise keep
    # the stale state and a concurrent change could be silently overwritten).
    locked = db.scalar(
        select(Reservation)
        .where(Reservation.id == reservation.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        db.rollback()
        raise ReservationNotFoundError("No reservation with this id")
    # fresh allocation rows, read under the locks — never cached from before
    allocation_rows = get_allocation_rows(db, locked.id)

    if locked.status != "cancelled":
        locked.status = "cancelled"
        locked.cancelled_at = datetime.now(timezone.utc)
        for allocation in allocation_rows:
            allocation.is_active = False  # frees the table (EXCLUDE ignores inactive rows)
    db.commit()
    return reservation_result(db, locked)


def cancel_reservation_by_token(db: Session, token: uuid.UUID) -> ReservationResult:
    """Cancel a reservation by its manage token (public, no account).
    Raises ReservationNotFoundError for unknown tokens."""
    # plain read to find the reservation (and its restaurant) — no locks yet
    preliminary = db.scalar(select(Reservation).where(Reservation.manage_token == token))
    if preliminary is None:
        raise ReservationNotFoundError("No reservation found for this cancellation link")
    return cancel_reservation(db, preliminary)


def _apply_moves(db: Session, moves: dict[int, frozenset[int]]) -> None:
    """Apply a reassignment plan: allocation rows only. The reservation's id,
    times, customer and manage token are preserved (ADR-0005/0006); the
    protected interval is copied unchanged from its existing rows."""
    for reservation_id, new_table_ids in moves.items():
        old_rows = get_allocation_rows(db, reservation_id)
        protected_from = old_rows[0].protected_from
        protected_until = old_rows[0].protected_until
        for row in old_rows:
            db.delete(row)
        db.flush()
        for table_id in sorted(new_table_ids):
            db.add(
                ReservationTableAllocation(
                    reservation_id=reservation_id,
                    table_id=table_id,
                    protected_from=protected_from,
                    protected_until=protected_until,
                    is_active=True,
                )
            )
    db.flush()
