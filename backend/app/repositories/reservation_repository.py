"""Reservation/allocation read queries shared by the availability and booking
paths."""

from datetime import datetime

from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import Reservation, ReservationTableAllocation, RestaurantTable


def get_active_allocations_overlapping(
    db: Session, restaurant_id: int, from_utc: datetime, until_utc: datetime
) -> list[tuple[ReservationTableAllocation, Reservation]]:
    """Active allocation rows (with their reservation) whose protected interval
    overlaps the half-open range [from_utc, until_utc). Only active
    reservations of any source are returned."""
    stmt = (
        select(ReservationTableAllocation, Reservation)
        .join(Reservation, ReservationTableAllocation.reservation_id == Reservation.id)
        .where(
            Reservation.restaurant_id == restaurant_id,
            Reservation.status == "active",
            ReservationTableAllocation.is_active.is_(True),
            ReservationTableAllocation.protected_from < until_utc,
            ReservationTableAllocation.protected_until > from_utc,
        )
    )
    return list(db.execute(stmt).all())


def lock_active_reservations_overlapping(
    db: Session, restaurant_id: int, from_utc: datetime, until_utc: datetime
) -> list[Reservation]:
    """Lock all active reservations with an allocation overlapping
    [from_utc, until_utc), FOR UPDATE, sorted by id. Lock order everywhere is
    tables (by id) -> reservations (by id) -> allocation rows, so concurrent
    bookings/cancels/moves can never deadlock (ADR-0002)."""
    stmt = (
        select(Reservation)
        .join(
            ReservationTableAllocation,
            ReservationTableAllocation.reservation_id == Reservation.id,
        )
        .where(
            Reservation.restaurant_id == restaurant_id,
            Reservation.status == "active",
            ReservationTableAllocation.is_active.is_(True),
            ReservationTableAllocation.protected_from < until_utc,
            ReservationTableAllocation.protected_until > from_utc,
        )
        .order_by(Reservation.id)
        .with_for_update()
    )
    # FOR UPDATE forbids DISTINCT; a reservation with several allocation rows
    # appears multiple times — locking the same row twice is harmless.
    seen: set[int] = set()
    result: list[Reservation] = []
    for reservation in db.scalars(stmt).all():
        if reservation.id not in seen:
            seen.add(reservation.id)
            result.append(reservation)
    return result


def get_allocation_rows(db: Session, reservation_id: int) -> list[ReservationTableAllocation]:
    """A reservation's raw allocation rows (for applying reassignment moves)."""
    return list(
        db.scalars(
            select(ReservationTableAllocation).where(
                ReservationTableAllocation.reservation_id == reservation_id
            )
        ).all()
    )


def get_allocations_for_reservation(
    db: Session, reservation_id: int
) -> list[tuple[ReservationTableAllocation, RestaurantTable]]:
    """A reservation's allocation rows joined with their tables (for responses)."""
    stmt = (
        select(ReservationTableAllocation, RestaurantTable)
        .join(RestaurantTable, ReservationTableAllocation.table_id == RestaurantTable.id)
        .where(ReservationTableAllocation.reservation_id == reservation_id)
        .order_by(RestaurantTable.table_number)
    )
    return list(db.execute(stmt).all())


def get_reservations_for_evening(
    db: Session, restaurant_id: int, from_utc: datetime, until_utc: datetime
) -> list[Reservation]:
    """All reservations (any status, any source) of one restaurant whose start
    falls in the half-open UTC range [from_utc, until_utc) — i.e. one
    restaurant-local evening. Ordered by start time, then id (admin list)."""
    return list(
        db.scalars(
            select(Reservation)
            .where(
                Reservation.restaurant_id == restaurant_id,
                Reservation.starts_at >= from_utc,
                Reservation.starts_at < until_utc,
            )
            .order_by(Reservation.starts_at, Reservation.id)
        ).all()
    )


def get_reservation_by_id(db: Session, restaurant_id: int, reservation_id: int) -> Reservation | None:
    """One reservation, scoped to the staff member's restaurant (staff of
    another restaurant get None -> the API maps that to 404)."""
    return db.scalar(
        select(Reservation).where(
            Reservation.id == reservation_id,
            Reservation.restaurant_id == restaurant_id,
        )
    )


def get_reservation(db: Session, reservation_id: int) -> Reservation | None:
    """One reservation by id (no restaurant scoping — used by the email path)."""
    return db.scalar(select(Reservation).where(Reservation.id == reservation_id))


def get_active_future_reservations_on_table(
    db: Session, table_id: int, now: datetime
) -> list[Reservation]:
    """Active reservations starting after `now` that have an allocation row on
    `table_id` — the ones whose party still needs the table's capacity
    (settings validation, ticket 12)."""
    stmt = (
        select(Reservation)
        .join(
            ReservationTableAllocation,
            ReservationTableAllocation.reservation_id == Reservation.id,
        )
        .where(
            ReservationTableAllocation.table_id == table_id,
            Reservation.status == "active",
            ReservationTableAllocation.is_active.is_(True),
            Reservation.starts_at > now,
        )
        .order_by(Reservation.id)
    )
    seen: set[int] = set()
    result: list[Reservation] = []
    for reservation in db.scalars(stmt).all():
        if reservation.id not in seen:
            seen.add(reservation.id)
            result.append(reservation)
    return result


def count_allocations_on_table(db: Session, table_id: int) -> int:
    """How many allocation rows (any reservation, any status) reference the
    table — a table with history cannot be deleted (settings, ticket 12)."""
    return db.scalar(
        select(func.count())
        .select_from(ReservationTableAllocation)
        .where(ReservationTableAllocation.table_id == table_id)
    ) or 0


def mark_confirmation_email_sent(db: Session, reservation_id: int, sent_at: datetime) -> bool:
    """Set email_sent_at only when still NULL (conditional update): a concurrent
    cancellation or anonymization must never have its state overwritten.
    Returns True when this call performed the mark."""
    from sqlalchemy.engine import CursorResult
    from typing import cast

    result = cast(
        CursorResult,
        db.execute(
            update(Reservation)
            .where(Reservation.id == reservation_id, Reservation.email_sent_at.is_(None))
            .values(email_sent_at=sent_at)
        ),
    )
    return result.rowcount == 1
