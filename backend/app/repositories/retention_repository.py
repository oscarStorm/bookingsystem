"""Retention-job queries (ticket 09, ADR-0009): find reservations due for
anonymization, clear their PII, and delete expired table notes."""

from datetime import datetime
from typing import cast

from sqlalchemy import delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models import Customer, Reservation, TableNote


def get_reservations_due_for_anonymization(db: Session, cutoff: datetime) -> list[Reservation]:
    """Reservations not yet anonymized whose retention period has expired:
    cancelled reservations become due at `cutoff` after cancellation, all
    others (completed/stale) at `cutoff` after the reservation start.
    Locked FOR UPDATE, ordered by id — the same lock order the booking paths
    use (ADR-0002), so the job never deadlocks against a concurrent booking,
    cancellation or move."""
    stmt = (
        select(Reservation)
        .where(
            Reservation.anonymized_at.is_(None),
            (Reservation.cancelled_at.is_not(None) & (Reservation.cancelled_at <= cutoff))
            | (Reservation.cancelled_at.is_(None) & (Reservation.starts_at <= cutoff)),
        )
        .order_by(Reservation.id)
        .with_for_update()
    )
    return list(db.scalars(stmt).all())


def anonymize_reservation(db: Session, reservation: Reservation, anonymized_at: datetime) -> bool:
    """Clear the personal data on one reservation (customer reference, customer
    note, manage token), stamp anonymized_at, and delete the reservation's
    dedicated customer row. The reservation row itself is preserved for
    statistics. The customer_id FK is ON DELETE SET NULL, but we null it
    explicitly first so the update does not depend on FK behaviour.
    Returns True when a customer row was deleted."""
    customer_id = reservation.customer_id
    reservation.customer_id = None
    reservation.customer_note = None
    reservation.manage_token = None
    reservation.anonymized_at = anonymized_at
    if customer_id is None:
        return False
    # Autoflush persists the reservation update before this delete runs.
    db.execute(delete(Customer).where(Customer.id == customer_id))
    return True


def delete_expired_table_notes(db: Session, now: datetime) -> int:
    """Delete table notes whose expiry has passed (expires_at <= now).
    Notes without an expiry never expire. Returns the deleted row count."""
    result = cast(
        CursorResult,
        db.execute(
            delete(TableNote).where(TableNote.expires_at.is_not(None), TableNote.expires_at <= now)
        ),
    )
    return result.rowcount
