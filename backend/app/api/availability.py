"""Read-only availability endpoint (ticket 03):
GET /api/availability?date&party_size -> sorted bookable start times (UTC)."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.repositories.restaurant_repository import get_booking_rules, get_restaurant
from app.schemas.availability import AvailabilityResponse
from app.services.availability import available_slots

router = APIRouter(prefix="/api", tags=["availability"])


@router.get("/availability", response_model=AvailabilityResponse)
def get_availability(
    day: date = Query(..., alias="date"),
    party_size: int = Query(..., ge=1),
    db: Session = Depends(get_db),
) -> AvailabilityResponse:
    """Sorted bookable start times (UTC) for a restaurant-local `date` and
    `party_size`. Closed days and dates outside the booking horizon return
    an empty slot list; bad input is a 422."""
    restaurant = get_restaurant(db)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant is not configured")
    rules = get_booking_rules(db, restaurant.id)
    if rules is None:
        raise HTTPException(status_code=404, detail="Booking rules are not configured")
    slots = available_slots(db, restaurant, rules, evening=day, party_size=party_size)
    return AvailabilityResponse(
        date=day, party_size=party_size, timezone=restaurant.timezone, slots=slots
    )
