"""Customer write path (ticket 04): create online reservations and the public
manage-token cancellation endpoints. All real work happens in the service
layer — the API only does HTTP (params -> service -> DTO -> response)."""

import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.database.session import get_db, get_session_factory
from app.services.email import send_confirmation_if_due
from app.schemas.reservation import (
    AllocatedTable,
    ConflictResponse,
    ReservationCreate,
    ReservationResponse,
)
from app.services.availability import RestaurantNotConfiguredError
from app.services.booking import (
    BookingValidationError,
    ReservationNotFoundError,
    ReservationResult,
    SlotConflictError,
    cancel_reservation_by_token,
    create_reservation,
    get_reservation_by_token,
    reservation_result,
)

router = APIRouter(prefix="/api", tags=["reservations"])

logger = logging.getLogger(__name__)


def _send_confirmation_task(reservation_id: int, base_url: str) -> None:
    """Background task: send the confirmation email with an INDEPENDENT database
    session, after the response has been sent. The booking is already committed,
    so a slow/unavailable provider never delays the customer-facing confirmation.
    Any failure is logged and swallowed (ADR-0008)."""
    db = get_session_factory()()
    try:
        send_confirmation_if_due(db, reservation_id, base_url)
    except Exception:
        logger.exception("Confirmation email task failed for reservation %s", reservation_id)
    finally:
        db.close()


def _email_base_url(request: Request) -> str | None:
    """The base URL for cancellation links in emails. In production it MUST be
    the explicitly configured HTTPS PUBLIC_BASE_URL — never the incoming
    request host (trusted-link rule, ticket 08 hardening); when missing or not
    HTTPS, email is skipped (logged) and the booking still succeeds. In
    development/test, PUBLIC_BASE_URL is optional and the request base URL is
    used."""
    settings = get_settings()
    if settings.public_base_url:
        return settings.public_base_url
    if settings.environment == "production":
        logger.warning(
            "PUBLIC_BASE_URL is not configured — skipping confirmation email "
            "(production links require a trusted HTTPS base URL)"
        )
        return None
    return str(request.base_url)


def to_response(result: ReservationResult) -> ReservationResponse:
    """Map the service result onto the HTTP response DTO, adding the
    cancellation link (presentation concern, built here in the API layer)."""
    return ReservationResponse(
        id=result.id,
        starts_at=result.starts_at,
        ends_at=result.ends_at,
        party_size=result.party_size,
        status=result.status,
        source=result.source,
        customer_note=result.customer_note,
        tables=[
            AllocatedTable(table_id=t.table_id, table_number=t.table_number)
            for t in result.tables
        ],
        manage_token=result.manage_token,
        cancellation_link=(
            f"/api/reservations/cancel/{result.manage_token}"
            if result.manage_token is not None
            else None
        ),
    )


@router.post("/reservations", status_code=201, response_model=ReservationResponse)
def post_reservation(
    payload: ReservationCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Create an online reservation: 201 with the reservation, its tables and
    the manage-token cancellation link; 400 on invalid input (bad email, party
    size out of range, note too long, unbookable slot, party above the online
    maximum -> contact-the-restaurant message); 409 with alternative slots on
    conflict. After the commit, the single confirmation email is sent
    (ADR-0008) — email failure never changes the 201 or hides the link."""
    try:
        result = create_reservation(
            db,
            name=payload.name,
            email=payload.email,
            phone=payload.phone,
            party_size=payload.party_size,
            starts_at=payload.starts_at,
            customer_note=payload.customer_note,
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
    # Post-commit confirmation email (ADR-0008), decoupled from the response:
    # runs as a background task with its own DB session, only after the booking
    # committed. The service decides whether anything is due; any failure leaves
    # the booking valid and the link is still returned.
    base_url = _email_base_url(request)
    if base_url is not None:
        background_tasks.add_task(_send_confirmation_task, result.id, base_url)
    return to_response(result)


@router.get("/reservations/cancel/{token}", response_model=ReservationResponse)
def get_cancellable_reservation(token: uuid.UUID, db: Session = Depends(get_db)):
    """Public: show the reservation behind a cancellation link (the token is
    the capability). 404 for unknown tokens."""
    try:
        reservation = get_reservation_by_token(db, token)
    except ReservationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return to_response(reservation_result(db, reservation))


@router.post("/reservations/cancel/{token}", response_model=ReservationResponse)
def post_cancel_reservation(token: uuid.UUID, db: Session = Depends(get_db)):
    """Public self-service cancellation by manage token. Frees the capacity
    immediately; repeating the cancel is safe (idempotent). 404 unknown token."""
    try:
        result = cancel_reservation_by_token(db, token)
    except ReservationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return to_response(result)
