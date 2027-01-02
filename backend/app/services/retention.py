"""Retention / anonymization job (ticket 09, ADR-0009 — the concrete
implementation of NF-08 / GDPR).

A reservation becomes due 90 days after cancellation, or 90 days after its
reservation start when it was never cancelled (completed/stale). In ONE
transaction the job, per due reservation: clears the customer reference,
customer note and manage token, stamps anonymized_at, and deletes the
dedicated customer row. Reservation rows are preserved for future
statistics. Expired table notes are deleted in the same transaction.

The job is idempotent (already-anonymized reservations are skipped) and is run
standalone via `python -m scripts.retention` — as a cron job locally or a
Render scheduled job in production.
"""

from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from sqlalchemy.orm import Session

from app.repositories.retention_repository import (
    anonymize_reservation,
    delete_expired_table_notes,
    get_reservations_due_for_anonymization,
)

RETENTION_DAYS = 90


class RetentionReport(NamedTuple):
    """What one retention run did."""

    run_at: datetime
    cutoff: datetime
    anonymized_reservations: int
    deleted_customers: int
    deleted_expired_notes: int


def run_retention(
    db: Session, *, now: datetime | None = None, retention_days: int = RETENTION_DAYS
) -> RetentionReport:
    """Anonymize every due reservation and delete expired table notes, committing
    once at the end so a failure rolls the whole run back (single transaction).
    `now` is injectable for deterministic tests. `retention_days` must be
    positive — anything else is rejected before any database work."""
    if retention_days <= 0:
        raise ValueError(f"retention_days must be a positive number of days, got {retention_days}")
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now - timedelta(days=retention_days)

    due = get_reservations_due_for_anonymization(db, cutoff)
    deleted_customers = sum(1 for r in due if anonymize_reservation(db, r, now))
    deleted_notes = delete_expired_table_notes(db, now)

    db.commit()
    return RetentionReport(
        run_at=now,
        cutoff=cutoff,
        anonymized_reservations=len(due),
        deleted_customers=deleted_customers,
        deleted_expired_notes=deleted_notes,
    )
