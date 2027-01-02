"""Public read-only venue endpoint (ticket 10): GET /api/venue returns the
restaurant's display configuration the customer SPA needs (name, timezone,
booking horizon, online party-size limit, duration, opening hours, contact)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.venue import OpeningHoursEntry, VenueContact, VenueResponse
from app.services.venue import get_venue

router = APIRouter(prefix="/api", tags=["venue"])


@router.get("/venue", response_model=VenueResponse)
def read_venue(db: Session = Depends(get_db)) -> VenueResponse:
    """Live venue configuration for the customer SPA. 404 when the restaurant
    or its booking rules are not configured. The service returns plain
    NamedTuples; only this API layer touches the response DTOs."""
    venue = get_venue(db)
    if venue is None:
        raise HTTPException(status_code=404, detail="Restaurant is not configured")
    return VenueResponse(
        name=venue.name,
        timezone=venue.timezone,
        booking_horizon_days=venue.booking_horizon_days,
        max_online_party_size=venue.max_online_party_size,
        reservation_duration_minutes=venue.reservation_duration_minutes,
        opening_hours=[
            OpeningHoursEntry(
                day_of_week=hours.day_of_week,
                open_time=hours.open_time,
                kitchen_close_time=hours.kitchen_close_time,
                close_time=hours.close_time,
            )
            for hours in venue.opening_hours
        ],
        contact=VenueContact(
            address=venue.contact.address,
            phone=venue.contact.phone,
            email=venue.contact.email,
        ),
    )
