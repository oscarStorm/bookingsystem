"""Reservation/allocation read queries shared by the availability and booking
paths."""

from datetime import datetime

from sqlalchemy import select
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
