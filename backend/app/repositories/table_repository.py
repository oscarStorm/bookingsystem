"""Read/write queries for tables and staff table notes (ticket 07)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import RestaurantTable, TableEnclave, TableNote


def get_table(db: Session, restaurant_id: int, table_id: int) -> RestaurantTable | None:
    """One table, scoped to the staff member's restaurant (None -> 404)."""
    return db.scalar(
        select(RestaurantTable).where(
            RestaurantTable.id == table_id,
            RestaurantTable.restaurant_id == restaurant_id,
        )
    )


def get_tables(db: Session, restaurant_id: int) -> list[RestaurantTable]:
    """All tables of the restaurant (active and inactive), by table number —
    the settings list (ticket 12)."""
    return list(
        db.scalars(
            select(RestaurantTable)
            .where(RestaurantTable.restaurant_id == restaurant_id)
            .order_by(RestaurantTable.table_number)
        ).all()
    )


def get_table_by_number(db: Session, restaurant_id: int, table_number: int) -> RestaurantTable | None:
    """One table by its number within the restaurant (uniqueness check)."""
    return db.scalar(
        select(RestaurantTable).where(
            RestaurantTable.restaurant_id == restaurant_id,
            RestaurantTable.table_number == table_number,
        )
    )


def get_enclave(db: Session, restaurant_id: int, enclave_id: int) -> TableEnclave | None:
    """One enclave, scoped to the restaurant (None -> invalid for this restaurant)."""
    return db.scalar(
        select(TableEnclave).where(
            TableEnclave.id == enclave_id,
            TableEnclave.restaurant_id == restaurant_id,
        )
    )


def lock_all_restaurant_tables(db: Session, restaurant_id: int) -> list[RestaurantTable]:
    """Lock ALL table rows of the restaurant (active and inactive) FOR UPDATE in
    sorted id order — the settings path (ticket 12) mutates table rows too,
    so it locks the same table set, in the same order, as the booking paths
    (ADR-0002) to stay deadlock-free against concurrent bookings."""
    return list(
        db.scalars(
            select(RestaurantTable)
            .where(RestaurantTable.restaurant_id == restaurant_id)
            .order_by(RestaurantTable.id)
            .with_for_update()
        ).all()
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
