"""Staff session dependency per ADR-0010: an HTTP-only signed cookie
(Starlette SessionMiddleware) carrying the staff user's id — no JWT.

`get_current_staff` is the dependency every admin endpoint uses: it maps a
missing/invalid session to HTTP 401 and enforces that the staff account is
still active. The lookup goes through the auth service, keeping the
api/security -> services -> repositories layering. Scoping to the staff
member's restaurant happens in the admin service, which always filters by
`staff.restaurant_id`.
"""

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.services.auth import StaffSession, get_session_staff

SESSION_STAFF_KEY = "staff_id"


def get_current_staff(request: Request, db: Session = Depends(get_db)) -> StaffSession:
    """Resolve the logged-in staff user from the session cookie, or raise 401."""
    staff_id = request.session.get(SESSION_STAFF_KEY)
    if staff_id is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    staff = get_session_staff(db, staff_id)
    if staff is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return staff
