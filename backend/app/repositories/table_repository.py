"""Read/write queries for tables and staff table notes (ticket 07)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import RestaurantTable, TableNote


def get_table(db: Session, restaurant_id: int, table_id: int) -> RestaurantTable | None:
    """One table, scoped to the staff member's restaurant (None -> 404)."""
    return db.scalar(
        select(RestaurantTable).where(
            RestaurantTable.id == table_id,
            RestaurantTable.restaurant_id == restaurant_id,
        )
    )


def get_notes_for_table(db: Session, table_id: int) -> list[TableNote]:
    """All notes on a table, oldest first. Expired notes are deleted by the
    retention job (ticket 09); until then they are listed with their expiry."""
    return list(
        db.scalars(
            select(TableNote)
            .where(TableNote.table_id == table_id)
            .order_by(TableNote.created_at, TableNote.id)
        ).all()
    )


def get_note(db: Session, restaurant_id: int, note_id: int) -> TableNote | None:
    """One note, scoped to the restaurant via its table (None -> 404)."""
    return db.scalar(
        select(TableNote)
        .join(RestaurantTable, TableNote.table_id == RestaurantTable.id)
        .where(TableNote.id == note_id, RestaurantTable.restaurant_id == restaurant_id)
    )
