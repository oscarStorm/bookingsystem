"""DTO for the public venue endpoint (ticket 10): everything the customer SPA
needs to render the venue and constrain the booking flow without hardcoding
sample data — restaurant name, timezone, booking horizon, online party-size
limit, reservation duration, per-weekday opening hours and contact details."""

from datetime import time

from pydantic import BaseModel


class OpeningHoursEntry(BaseModel):
    """One weekday's hours in restaurant-local time. Weekdays without an entry
    are closed. close_time <= open_time means closing on the following day."""

    day_of_week: int  # 0 = Monday … 6 = Sunday (Python date.weekday())
    open_time: time
    kitchen_close_time: time
    close_time: time


class VenueContact(BaseModel):
    """Restaurant contact details shown to customers (from env config;
    individual fields may be unset, the SPA hides them)."""

    address: str | None
    phone: str | None
    email: str | None


class VenueResponse(BaseModel):
    name: str
    timezone: str  # IANA name, e.g. Europe/Copenhagen
    booking_horizon_days: int
    max_online_party_size: int
    reservation_duration_minutes: int
    opening_hours: list[OpeningHoursEntry]
    contact: VenueContact
