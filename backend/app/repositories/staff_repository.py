"""Read queries for staff users (ADR-0010)."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import StaffUser


def get_staff_by_email(db: Session, email: str) -> StaffUser | None:
    """Look up a staff user by email, case-insensitively."""
    normalized = email.strip().lower()
    return db.scalar(select(StaffUser).where(func.lower(StaffUser.email) == normalized))


def get_staff_by_id(db: Session, staff_id: int) -> StaffUser | None:
    """Look up a staff user by primary key."""
    return db.scalar(select(StaffUser).where(StaffUser.id == staff_id))
