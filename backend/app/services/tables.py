"""Staff table notes (ticket 07): create / list / delete notes on a table,
with optional expiry. Notes are staff-visible only and NEVER affect
availability or capacity — nothing in the availability/allocator path reads
them. All functions are scoped to the staff member's restaurant."""

from datetime import datetime, timezone
from typing import NamedTuple

from sqlalchemy.orm import Session

from app.models import TableNote
from app.repositories.table_repository import get_note, get_notes_for_table, get_table
from app.services.auth import StaffSession
from app.services.booking import BookingValidationError

class TableNotFoundError(Exception):
    """Unknown table, or a table of another restaurant -> HTTP 404."""


class NoteNotFoundError(Exception):
    """Unknown note, or a note of another restaurant -> HTTP 404."""


class TableNoteInfo(NamedTuple):
    """Service-level table note view."""

    id: int
    table_id: int
    staff_id: int
    content: str
    created_at: datetime
    expires_at: datetime | None


def _to_info(note: TableNote) -> TableNoteInfo:
    return TableNoteInfo(
        id=note.id,
        table_id=note.table_id,
        staff_id=note.staff_id,
        content=note.content,
        created_at=note.created_at,
        expires_at=note.expires_at,
    )


def _require_table(db: Session, staff: StaffSession, table_id: int) -> None:
    """The table must belong to the staff member's restaurant (else 404)."""
    if get_table(db, staff.restaurant_id, table_id) is None:
        raise TableNotFoundError("No table with this id")


def list_notes(db: Session, staff: StaffSession, table_id: int) -> list[TableNoteInfo]:
    """All notes on one of the staff member's restaurant's tables."""
    _require_table(db, staff, table_id)
    return [_to_info(note) for note in get_notes_for_table(db, table_id)]


def create_note(
    db: Session,
    staff: StaffSession,
    table_id: int,
    *,
    content: str,
    expires_at: datetime | None = None,
) -> TableNoteInfo:
    """Create a note on one of the staff member's restaurant's tables.
    The expiry is optional and must be in the future (the DB CHECK requires
    expires_at > created_at)."""
    _require_table(db, staff, table_id)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise BookingValidationError("The expiry must be in the future")
    note = TableNote(
        table_id=table_id,
        staff_id=staff.id,
        content=content,
        expires_at=expires_at,
    )
    db.add(note)
    db.commit()
    return _to_info(note)


def delete_note(db: Session, staff: StaffSession, note_id: int) -> None:
    """Delete a note (scoped to the staff member's restaurant). Idempotent-ish:
    deleting twice is a 404 the second time."""
    note = get_note(db, staff.restaurant_id, note_id)
    if note is None:
        raise NoteNotFoundError("No note with this id")
    db.delete(note)
    db.commit()
