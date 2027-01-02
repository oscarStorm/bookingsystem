"""Staff admin settings endpoints (ticket 12): manage the restaurant's own
configuration — restaurant record, booking rules, opening hours, tables.

All endpoints require a valid staff session (401 otherwise) and are scoped to
the staff member's restaurant (unknown ids -> 404). The API layer only does
HTTP (params -> service -> DTO -> response); all validation lives in the
settings service."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.settings import (
    BookingRulesResponse,
    BookingRulesUpdate,
    OpeningHoursResponse,
    OpeningHoursUpsert,
    RestaurantSettingsResponse,
    RestaurantSettingsUpdate,
    TableCreate,
    TableResponse,
    TableUpdate,
)
from app.security.auth import get_current_staff
from app.services.auth import StaffSession
from app.services.booking import BookingValidationError
from app.services.settings import (
    BookingRulesInfo,
    DuplicateTableNumberError,
    OpeningHoursDay,
    RestaurantInfo,
    SettingsNotFoundError,
    TableInfo,
    create_table,
    delete_opening_hours,
    delete_table,
    get_booking_rules_settings,
    get_restaurant_settings,
    list_opening_hours,
    list_tables,
    set_opening_hours,
    update_booking_rules,
    update_restaurant_settings,
    update_table,
)

router = APIRouter(prefix="/api/admin/settings", tags=["admin-settings"])


def _restaurant_response(info: RestaurantInfo) -> RestaurantSettingsResponse:
    return RestaurantSettingsResponse(
        id=info.id,
        name=info.name,
        timezone=info.timezone,
        booking_horizon_days=info.booking_horizon_days,
    )


def _rules_response(info: BookingRulesInfo) -> BookingRulesResponse:
    return BookingRulesResponse(
        id=info.id,
        restaurant_id=info.restaurant_id,
        slot_interval_minutes=info.slot_interval_minutes,
        reservation_duration_minutes=info.reservation_duration_minutes,
        buffer_minutes=info.buffer_minutes,
        max_online_party_size=info.max_online_party_size,
        first_seating_start=info.first_seating_start,
        first_seating_last_start=info.first_seating_last_start,
        max_seatings_per_table=info.max_seatings_per_table,
    )


def _hours_response(day: OpeningHoursDay) -> OpeningHoursResponse:
    return OpeningHoursResponse(
        day_of_week=day.day_of_week,
        open_time=day.open_time,
        kitchen_close_time=day.kitchen_close_time,
        close_time=day.close_time,
    )


def _table_response(info: TableInfo) -> TableResponse:
    return TableResponse(
        id=info.id,
        table_number=info.table_number,
        capacity=info.capacity,
        enclave_id=info.enclave_id,
        allocation_priority=info.allocation_priority,
        is_active=info.is_active,
    )


@router.get("/restaurant", response_model=RestaurantSettingsResponse)
def get_restaurant(
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """The staff member's restaurant: name, IANA timezone, booking horizon."""
    try:
        return _restaurant_response(get_restaurant_settings(db, staff))
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/restaurant", response_model=RestaurantSettingsResponse)
def patch_restaurant(
    payload: RestaurantSettingsUpdate,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Update name / timezone / booking horizon (partial update)."""
    try:
        info = update_restaurant_settings(
            db,
            staff,
            name=payload.name,
            timezone_name=payload.timezone,
            booking_horizon_days=payload.booking_horizon_days,
        )
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _restaurant_response(info)


@router.get("/booking-rules", response_model=BookingRulesResponse)
def get_rules(
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """The restaurant's booking rules (seating windows, duration, buffer, slot
    interval, party-size cap, max seatings per table)."""
    try:
        return _rules_response(get_booking_rules_settings(db, staff))
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/booking-rules", response_model=BookingRulesResponse)
def put_rules(
    payload: BookingRulesUpdate,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Update booking rules (partial update). Availability and booking read
    these values dynamically — the change applies with no code change."""
    try:
        info = update_booking_rules(
            db,
            staff,
            slot_interval_minutes=payload.slot_interval_minutes,
            reservation_duration_minutes=payload.reservation_duration_minutes,
            buffer_minutes=payload.buffer_minutes,
            max_online_party_size=payload.max_online_party_size,
            first_seating_start=payload.first_seating_start,
            first_seating_last_start=payload.first_seating_last_start,
            max_seatings_per_table=payload.max_seatings_per_table,
        )
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _rules_response(info)


@router.get("/opening-hours", response_model=list[OpeningHoursResponse])
def get_opening_hours(
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """All seven weekdays (0 = Monday … 6 = Sunday); a closed day has null times."""
    try:
        return [_hours_response(d) for d in list_opening_hours(db, staff)]
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/opening-hours/{day_of_week}", response_model=OpeningHoursResponse)
def put_opening_hours(
    day_of_week: int,
    payload: OpeningHoursUpsert,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Set one weekday's hours (upsert). open_time must be strictly before
    kitchen_close_time; close_time <= open_time closes on the next day."""
    try:
        day = set_opening_hours(
            db,
            staff,
            day_of_week,
            open_time=payload.open_time,
            kitchen_close_time=payload.kitchen_close_time,
            close_time=payload.close_time,
        )
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _hours_response(day)


@router.delete("/opening-hours/{day_of_week}", status_code=204)
def delete_opening_hours_route(
    day_of_week: int,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Close a weekday (its opening-hours row is removed)."""
    try:
        delete_opening_hours(db, staff, day_of_week)
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return None


@router.get("/tables", response_model=list[TableResponse])
def get_tables(
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """All tables of the staff member's restaurant (active and inactive)."""
    try:
        return [_table_response(t) for t in list_tables(db, staff)]
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/tables", status_code=201, response_model=TableResponse)
def post_table(
    payload: TableCreate,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Create a table (number unique per restaurant, capacity >= 1, enclave
    must belong to the restaurant or be null)."""
    try:
        info = create_table(
            db,
            staff,
            table_number=payload.table_number,
            capacity=payload.capacity,
            enclave_id=payload.enclave_id,
            allocation_priority=payload.allocation_priority,
            is_active=payload.is_active,
        )
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DuplicateTableNumberError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _table_response(info)


@router.patch("/tables/{table_id}", response_model=TableResponse)
def patch_table(
    table_id: int,
    payload: TableUpdate,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Update a table. Refused (400) when the new capacity drops below an
    active future reservation's needs or the table is deactivated while it
    still has upcoming reservations."""
    try:
        info = update_table(
            db,
            staff,
            table_id,
            table_number=payload.table_number,
            capacity=payload.capacity,
            enclave_id=payload.enclave_id,
            clear_enclave=payload.clear_enclave,
            allocation_priority=payload.allocation_priority,
            is_active=payload.is_active,
        )
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DuplicateTableNumberError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _table_response(info)


@router.delete("/tables/{table_id}", status_code=204)
def delete_table_route(
    table_id: int,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Delete a table — refused while it has any reservation history
    (deactivate it instead)."""
    try:
        delete_table(db, staff, table_id)
    except SettingsNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return None
