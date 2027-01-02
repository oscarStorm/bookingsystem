"""Read queries for restaurant configuration (ADR-0011: single-restaurant
MVP — the restaurant is simply the first row)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BookingRules, OpeningHours, Restaurant, RestaurantTable


def get_restaurant(db: Session) -> Restaurant | None:
    """The single restaurant of the MVP — simply the first row (ADR-0011)."""
    return db.scalar(select(Restaurant).order_by(Restaurant.id))


def get_restaurant_by_id(db: Session, restaurant_id: int) -> Restaurant | None:
    """One restaurant by id — used on the staff path, where the restaurant
    comes from the logged-in staff member (staff are scoped to their own
    restaurant, ADR-0010)."""
    return db.scalar(select(Restaurant).where(Restaurant.id == restaurant_id))


def get_booking_rules(db: Session, restaurant_id: int) -> BookingRules | None:
    """The restaurant's booking rules row (windows, duration, buffer, caps)."""
    return db.scalar(select(BookingRules).where(BookingRules.restaurant_id == restaurant_id))


def get_opening_hours(db: Session, restaurant_id: int, day_of_week: int) -> OpeningHours | None:
    """Opening hours for one weekday (0 = Monday … 6 = Sunday).
    No row means the weekday is closed."""
    return db.scalar(
        select(OpeningHours).where(
            OpeningHours.restaurant_id == restaurant_id,
            OpeningHours.day_of_week == day_of_week,
        )
    )


def get_active_tables(db: Session, restaurant_id: int) -> list[RestaurantTable]:
    """All tables that can currently be allocated (is_active = true)."""
    return list(
        db.scalars(
            select(RestaurantTable).where(
                RestaurantTable.restaurant_id == restaurant_id,
                RestaurantTable.is_active.is_(True),
            )
        ).all()
    )


def get_opening_hours_for_restaurant(db: Session, restaurant_id: int) -> list[OpeningHours]:
    """All opening-hours rows of the restaurant, ordered by weekday
    (0 = Monday … 6 = Sunday). Weekdays without a row are closed."""
    return list(
        db.scalars(
            select(OpeningHours)
            .where(OpeningHours.restaurant_id == restaurant_id)
            .order_by(OpeningHours.day_of_week)
        ).all()
    )
