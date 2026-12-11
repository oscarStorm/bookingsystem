"""Read-only availability endpoint (ticket 03):
GET /api/availability?date&party_size -> sorted bookable start times (UTC)."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.availability import AvailabilityResponse
from app.services.availability import (
    RestaurantNotConfiguredError,
    get_availability,
)

router = APIRouter(prefix="/api", tags=["availability"])


@router.get("/availability", response_model=AvailabilityResponse)
def read_availability(
    day: date = Query(..., alias="date"),
    party_size: int = Query(..., ge=1),
    db: Session = Depends(get_db),
) -> AvailabilityResponse:
    """Sorted bookable start times (UTC) for a restaurant-local `date` and
    `party_size`. Closed days and dates outside the booking horizon return
    an empty slot list; invalid input is a 400 (with field errors); no
    configured restaurant is a 404. All real work happens in the service
    layer — the API only does HTTP."""
    try:
        result = get_availability(db, evening=day, party_size=party_size)
    except RestaurantNotConfiguredError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AvailabilityResponse(
        date=day, party_size=party_size, timezone=result.timezone, slots=result.slots
    )
