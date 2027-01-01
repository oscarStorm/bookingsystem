"""Staff authentication endpoints (ticket 06, ADR-0010): login sets an
HTTP-only signed cookie session (no JWT), logout clears it, /me reports the
current staff user. The API layer only does HTTP — verification happens in
the auth service; session storage is Starlette's SessionMiddleware."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.auth import LoginRequest, StaffResponse
from app.security.auth import SESSION_STAFF_KEY, get_current_staff
from app.services.auth import (
    InvalidCredentialsError,
    StaffInactiveError,
    StaffSession,
    login,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def to_staff_response(staff: StaffSession) -> StaffResponse:
    return StaffResponse(
        id=staff.id,
        restaurant_id=staff.restaurant_id,
        name=staff.name,
        email=staff.email,
        role=staff.role,
    )


@router.post("/login", response_model=StaffResponse)
def post_login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """Log in with email + password. 200 sets the HTTP-only session cookie;
    401 for unknown email or wrong password; 403 for a deactivated account."""
    try:
        staff = login(db, payload.email, payload.password)
    except InvalidCredentialsError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except StaffInactiveError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    request.session[SESSION_STAFF_KEY] = staff.id
    return to_staff_response(staff)


@router.post("/logout", status_code=204)
def post_logout(request: Request):
    """Clear the session cookie (204, no body)."""
    request.session.clear()
    return None


@router.get("/me", response_model=StaffResponse)
def get_me(staff: StaffSession = Depends(get_current_staff)):
    """The currently logged-in staff user; 401 when there is no session."""
    return to_staff_response(staff)
