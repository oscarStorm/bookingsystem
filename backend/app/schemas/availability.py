"""DTOs for the availability endpoint (ADR-0001: Pydantic schemas live
separate from the ORM models)."""

from datetime import date, datetime

from pydantic import BaseModel


class AvailabilityResponse(BaseModel):
    """Sorted bookable start times (UTC) for a restaurant-local date."""

    date: date
    party_size: int
    timezone: str  # IANA name of the restaurant's timezone, e.g. Europe/Copenhagen
    slots: list[datetime]
