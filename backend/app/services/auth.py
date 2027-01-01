"""Staff authentication service (ticket 06, ADR-0010): email + password
login against Argon2id hashes. The session cookie itself is set by the API
layer; this service only verifies credentials and maps staff rows onto the
service-level StaffSession (so the API layer never touches ORM models)."""

from datetime import datetime, timezone
from typing import NamedTuple

from sqlalchemy.orm import Session

from app.models import StaffUser
from app.repositories.staff_repository import get_staff_by_id, get_staff_by_email
from app.security.passwords import verify_password


class StaffSession(NamedTuple):
    """Service-level view of the logged-in staff user (no password hash)."""

    id: int
    restaurant_id: int
    name: str
    email: str
    role: str


def _to_session(staff: StaffUser) -> StaffSession:
    return StaffSession(
        id=staff.id,
        restaurant_id=staff.restaurant_id,
        name=staff.name,
        email=staff.email,
        role=staff.role,
    )


class InvalidCredentialsError(Exception):
    """Unknown email or wrong password -> HTTP 401 (same message for both,
    so the endpoint does not leak which emails exist)."""


class StaffInactiveError(Exception):
    """The account exists but is deactivated -> HTTP 403."""


def login(db: Session, email: str, password: str) -> StaffSession:
    """Verify email + password and return the staff session, updating
    last_login_at. Raises InvalidCredentialsError or StaffInactiveError."""
    staff = get_staff_by_email(db, email)
    if staff is None or not verify_password(staff.password_hash, password):
        raise InvalidCredentialsError("Invalid email or password")
    if not staff.is_active:
        raise StaffInactiveError("This staff account is deactivated")
    staff.last_login_at = datetime.now(timezone.utc)
    db.commit()
    return _to_session(staff)


def get_session_staff(db: Session, staff_id: int) -> StaffSession | None:
    """Resolve a session staff id to a StaffSession; None when the account
    is gone or deactivated (the API maps that to 401)."""
    staff = get_staff_by_id(db, staff_id)
    if staff is None or not staff.is_active:
        return None
    return _to_session(staff)
