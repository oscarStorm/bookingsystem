"""Public venue information (ticket 10): the single restaurant's display
name, timezone, booking horizon, online party-size limit, reservation duration
and per-weekday opening hours — all read live from the database so the customer
SPA never hardcodes sample data. Contact details come from env config
(VENUE_ADDRESS / VENUE_PHONE / VENUE_EMAIL, see .env.example)."""

from typing import NamedTuple

from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.repositories.restaurant_repository import (
    get_booking_rules,
    get_opening_hours_for_restaurant,
    get_restaurant,
)


class OpeningHoursDay(NamedTuple):
    """One weekday's hours in restaurant-local time (plain data — the API layer
    maps this onto its response DTO). Weekdays without an entry are closed."""

    day_of_week: int  # 0 = Monday … 6 = Sunday (Python date.weekday())
    open_time: str
    kitchen_close_time: str
    close_time: str


class VenueContact(NamedTuple):
    """Restaurant contact details shown to customers (env config; fields may
    be None, the SPA hides them)."""

    address: str | None
    phone: str | None
    email: str | None


class Venue(NamedTuple):
    """Service-level venue result; the API layer maps this onto its DTO."""

    name: str
    timezone: str
    booking_horizon_days: int
    max_online_party_size: int
    reservation_duration_minutes: int
    opening_hours: list[OpeningHoursDay]
    contact: VenueContact


def get_venue(db: Session) -> Venue | None:
    """The single configured restaurant (ADR-0011) plus its booking rules,
    or None when not configured (the API maps that to 404)."""
    restaurant = get_restaurant(db)
    if restaurant is None:
        return None
    rules = get_booking_rules(db, restaurant.id)
    if rules is None:
        return None
    settings = get_settings()
    return Venue(
        name=restaurant.name,
        timezone=restaurant.timezone,
        booking_horizon_days=restaurant.booking_horizon_days,
        max_online_party_size=rules.max_online_party_size,
        reservation_duration_minutes=rules.reservation_duration_minutes,
        opening_hours=[
            OpeningHoursDay(
                day_of_week=hours.day_of_week,
                open_time=hours.open_time.isoformat(),
                kitchen_close_time=hours.kitchen_close_time.isoformat(),
                close_time=hours.close_time.isoformat(),
            )
            for hours in get_opening_hours_for_restaurant(db, restaurant.id)
        ],
        contact=VenueContact(
            address=settings.venue_address,
            phone=settings.venue_phone,
            email=settings.venue_email,
        ),
    )
