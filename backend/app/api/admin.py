"""Staff admin reservation endpoints (ticket 06). All endpoints require a
valid staff session (401 otherwise) and operate only on the staff member's
own restaurant. The API layer only does HTTP (params -> service -> DTO ->
response); all rules live in the admin service."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.admin import (
    AdminReservationCreate,
    AdminReservationResponse,
    CustomerContact,
    MoveRequest,
    TableNoteCreate,
    TableNoteResponse,
)
from app.schemas.reservation import AllocatedTable, ConflictResponse
from app.security.auth import get_current_staff
from app.services.admin import (
    AdminReservationInfo,
    MoveNotAllowedError,
    cancel_reservation_by_staff,
    create_staff_reservation,
    list_evening_reservations,
    move_reservation,
    set_locked,
)
from app.services.auth import StaffSession
from app.services.availability import RestaurantNotConfiguredError
from app.services.booking import BookingValidationError, ReservationNotFoundError, SlotConflictError
from app.services.tables import (
    NoteNotFoundError,
    TableNoteInfo,
    TableNotFoundError,
    create_note,
    delete_note,
    list_notes,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])


def to_note_response(n: TableNoteInfo) -> TableNoteResponse:
    """Map the service-level table note onto the HTTP response DTO."""
    return TableNoteResponse(
        id=n.id,
        table_id=n.table_id,
        staff_id=n.staff_id,
        content=n.content,
        created_at=n.created_at,
        expires_at=n.expires_at,
    )


def to_response(item: AdminReservationInfo) -> AdminReservationResponse:
    """Map the service-level admin view onto the HTTP response DTO."""
    return AdminReservationResponse(
        id=item.id,
        starts_at=item.starts_at,
        ends_at=item.ends_at,
        party_size=item.party_size,
        status=item.status,
        source=item.source,
        is_locked=item.is_locked,
        customer_note=item.customer_note,
        override_reason=item.override_reason,
        customer=(
            CustomerContact(
                id=item.customer.id,
                name=item.customer.name,
                email=item.customer.email,
                phone=item.customer.phone,
            )
            if item.customer is not None
            else None
        ),
        tables=[
            AllocatedTable(table_id=t.table_id, table_number=t.table_number)
            for t in item.tables
        ],
        created_at=item.created_at,
    )


@router.get("/reservations", response_model=list[AdminReservationResponse])
def get_reservations(
    day: date = Query(..., alias="date"),
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """The staff member's per-date list: every reservation starting on the
    restaurant-local `date`, with time, party size, customer contact, note,
    source, table allocation, lock status and override reason."""
    try:
        items = list_evening_reservations(db, staff, day)
    except RestaurantNotConfiguredError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return [to_response(item) for item in items]


@router.post("/reservations", status_code=201, response_model=AdminReservationResponse)
def post_reservation(
    payload: AdminReservationCreate,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Staff create (phone/walk-in). May override seating windows, slot grid,
    duration, party-size limit and the two-seatings limit when override_reason
    is given (400 otherwise); never overrides kitchen cutoff, closing time,
    capacity, buffer or conflicts (400/409). 201 with the reservation."""
    try:
        item = create_staff_reservation(
            db,
            staff,
            source=payload.source,
            starts_at=payload.starts_at,
            party_size=payload.party_size,
            duration_minutes=payload.duration_minutes,
            name=payload.name,
            email=payload.email,
            phone=payload.phone,
            customer_note=payload.customer_note,
            override_reason=payload.override_reason,
        )
    except RestaurantNotConfiguredError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SlotConflictError as exc:
        return JSONResponse(
            status_code=409,
            content=ConflictResponse(
                detail=str(exc), alternative_slots=exc.alternative_slots
            ).model_dump(mode="json"),
        )
    return to_response(item)


@router.post("/reservations/{reservation_id}/cancel", response_model=AdminReservationResponse)
def post_cancel_reservation(
    reservation_id: int,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Staff cancel: frees the table capacity in the same transaction.
    Idempotent; 404 for unknown ids or other restaurants' reservations."""
    try:
        item = cancel_reservation_by_staff(db, staff, reservation_id)
    except ReservationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return to_response(item)


@router.post("/reservations/{reservation_id}/lock", response_model=AdminReservationResponse)
def post_lock_reservation(
    reservation_id: int,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Lock a reservation: the allocator will never reassign it (ADR-0005).
    is_locked is writable only through staff endpoints (ADR-0010)."""
    return _set_locked(reservation_id, True, staff, db)


@router.post("/reservations/{reservation_id}/unlock", response_model=AdminReservationResponse)
def post_unlock_reservation(
    reservation_id: int,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Unlock a reservation: reassignment may move it again (if unstarted)."""
    return _set_locked(reservation_id, False, staff, db)


def _set_locked(reservation_id: int, locked: bool, staff: StaffSession, db: Session):
    try:
        item = set_locked(db, staff, reservation_id, locked)
    except ReservationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return to_response(item)


@router.post("/reservations/{reservation_id}/move", response_model=AdminReservationResponse)
def post_move_reservation(
    reservation_id: int,
    payload: MoveRequest,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Staff move (ADR-0006): atomic in-place allocation change for an unlocked,
    unstarted, active reservation — id, times, customer and manage token are
    preserved. 404 unknown id; 409 locked/started/cancelled or target tables
    busy; 400 invalid target allocation (unknown table, mixed enclaves,
    insufficient capacity, seating limit)."""
    try:
        item = move_reservation(db, staff, reservation_id, payload.table_ids)
    except ReservationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MoveNotAllowedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SlotConflictError as exc:
        return JSONResponse(
            status_code=409,
            content=ConflictResponse(
                detail="The target tables are not available for this reservation's "
                "protected interval",
                alternative_slots=exc.alternative_slots,
            ).model_dump(mode="json"),
        )
    return to_response(item)


@router.get("/tables/{table_id}/notes", response_model=list[TableNoteResponse])
def get_table_notes(
    table_id: int,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """List the staff notes on one of the staff member's restaurant's tables."""
    try:
        notes = list_notes(db, staff, table_id)
    except TableNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return [to_note_response(n) for n in notes]


@router.post("/tables/{table_id}/notes", status_code=201, response_model=TableNoteResponse)
def post_table_note(
    table_id: int,
    payload: TableNoteCreate,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Create a staff note on a table (optional future expiry). Notes never
    affect availability or capacity."""
    try:
        note = create_note(db, staff, table_id, content=payload.content, expires_at=payload.expires_at)
    except TableNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BookingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return to_note_response(note)


@router.delete("/notes/{note_id}", status_code=204)
def delete_table_note(
    note_id: int,
    staff: StaffSession = Depends(get_current_staff),
    db: Session = Depends(get_db),
):
    """Delete a staff note (scoped to the staff member's restaurant)."""
    try:
        delete_note(db, staff, note_id)
    except NoteNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return None
