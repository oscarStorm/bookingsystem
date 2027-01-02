"""Public venue information (ticket 10): the single restaurant's display
name, timezone, booking horizon, online party-size limit, reservation duration
and per-weekday opening hours — all read live from the database so the customer
SPA never hardcodes sample data. Contact details come from env config
(VENUE_ADDRESS / VENUE_PHONE / VENUE_EMAIL, see .env.example)."""

from typing import NamedTuple

from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models import OpeningHours
from app.repositories.restaurant_repository import (
    get_booking_rules,
    get_opening_hours_for_restaurant,
    get_restaurant,
)
from app.schemas.venue import VenueContact


class Venue(NamedTuple):
    """Service-level venue result; the API layer maps this onto its DTO."""

    name: str
    timezone: str
    booking_horizon_days: int
    max_online_party_size: int
    reservation_duration_minutes: int
    opening_hours: list[OpeningHours]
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
        opening_hours=get_opening_hours_for_restaurant(db, restaurant.id),
        contact=VenueContact(
            address=settings.venue_address,
            phone=settings.venue_phone,
            email=settings.venue_email,
        ),
    )
