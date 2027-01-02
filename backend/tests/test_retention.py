"""Retention-job seam (ticket 09, ADR-0009): reservations 91 days past
cancellation — or past their reservation start when never cancelled — are
anonymized in ONE transaction (customer reference, customer note and manage
token cleared, anonymized_at stamped, dedicated customer row deleted, the
reservation row preserved); reservations within 90 days are untouched; expired
table notes are deleted while unexpired ones are kept; the job is idempotent
and rolls back entirely on failure.
"""

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import Customer, Reservation, TableNote
from app.services.retention import run_retention
from conftest import UTC, make_reservation

NOW = datetime(2027, 3, 15, 12, 0, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def _make(
    db, *, age_days: float, status: str = "active", note: str | None = None, source: str = "online"
) -> Reservation:
    """A reservation starting `age_days` before NOW, with a dedicated customer
    row, an optional customer note, and cancelled_at set when cancelled."""
    start = NOW - timedelta(days=age_days)
    reservation = make_reservation(db, [1], start, source=source)
    if note is not None:
        reservation.customer_note = note
    if status == "cancelled":
        reservation.status = "cancelled"
        reservation.cancelled_at = NOW - timedelta(days=age_days)
    db.commit()
    return reservation


def _get(db, reservation_id: int) -> Reservation:
    return db.scalar(select(Reservation).where(Reservation.id == reservation_id))


def test_cancelled_reservation_91_days_old_is_anonymized_in_one_run(seeded):
    db = seeded
    reservation = _make(db, age_days=91, status="cancelled", note="allergic to nuts")
    customer_id = reservation.customer_id

    report = run_retention(db, now=NOW)

    assert report.anonymized_reservations == 1
    assert report.deleted_customers == 1
    updated = _get(db, reservation.id)
    assert updated is not None  # reservation row preserved for statistics
    assert updated.customer_id is None
    assert updated.customer_note is None
    assert updated.manage_token is None
    assert updated.anonymized_at == NOW
    assert db.scalar(select(func.count(Customer.id)).where(Customer.id == customer_id)) == 0


def test_stale_reservation_91_days_past_start_is_anonymized(seeded):
    """Never-cancelled (completed/stale) reservations become due 90 days after the
    reservation start, not after cancellation."""
    db = seeded
    reservation = _make(db, age_days=91, status="active")

    report = run_retention(db, now=NOW)

    assert report.anonymized_reservations == 1
    updated = _get(db, reservation.id)
    assert updated.anonymized_at == NOW
    assert updated.customer_id is None


def test_reservation_exactly_90_days_old_is_due_but_89_days_is_not(seeded):
    db = seeded
    at_boundary = _make(db, age_days=90, status="cancelled")
    too_recent = _make(db, age_days=89, status="cancelled")

    report = run_retention(db, now=NOW)

    assert report.anonymized_reservations == 1
    assert _get(db, at_boundary.id).anonymized_at == NOW
    recent = _get(db, too_recent.id)
    assert recent.anonymized_at is None
    assert recent.customer_id is not None
    assert recent.manage_token is not None


def test_recently_cancelled_and_upcoming_reservations_are_untouched(seeded):
    db = seeded
    recent_cancel = _make(db, age_days=10, status="cancelled", note="keep me")
    future = _make(db, age_days=-5, status="active")  # starts in 5 days

    report = run_retention(db, now=NOW)

    assert report.anonymized_reservations == 0
    assert report.deleted_customers == 0
    for reservation_id in (recent_cancel.id, future.id):
        row = _get(db, reservation_id)
        assert row.anonymized_at is None
        assert row.customer_id is not None
        assert row.manage_token is not None
    assert _get(db, recent_cancel.id).customer_note == "keep me"


def test_expired_table_notes_deleted_unexpired_and_permanent_kept(seeded):
    db = seeded
    expired = TableNote(
        table_id=1, staff_id=1, content="expired",
        created_at=NOW - 10 * DAY, expires_at=NOW - 5 * DAY,
    )
    unexpired = TableNote(
        table_id=1, staff_id=1, content="still valid",
        created_at=NOW - 10 * DAY, expires_at=NOW + 5 * DAY,
    )
    permanent = TableNote(table_id=1, staff_id=1, content="no expiry", created_at=NOW - 10 * DAY)
    db.add_all([expired, unexpired, permanent])
    db.commit()

    report = run_retention(db, now=NOW)

    assert report.deleted_expired_notes == 1
    remaining = {n.content for n in db.scalars(select(TableNote)).all()}
    assert remaining == {"still valid", "no expiry"}


def test_retention_days_is_configurable(seeded):
    """The retention window is a parameter (default 90), not hardcoded behavior."""
    db = seeded
    reservation = _make(db, age_days=45, status="cancelled")

    assert run_retention(db, now=NOW, retention_days=90).anonymized_reservations == 0
    assert run_retention(db, now=NOW, retention_days=30).anonymized_reservations == 1
    assert _get(db, reservation.id).anonymized_at == NOW


@pytest.mark.parametrize("bad_days", [0, -1, -90])
def test_non_positive_retention_days_rejected_before_any_db_work(seeded, bad_days):
    """retention_days <= 0 is invalid input and must raise before touching the
    database — even a due reservation and a future one stay untouched."""
    db = seeded
    due = _make(db, age_days=91, status="cancelled")
    future = _make(db, age_days=-5, status="active")

    with pytest.raises(ValueError, match="retention_days"):
        run_retention(db, now=NOW, retention_days=bad_days)
    db.rollback()

    for reservation_id in (due.id, future.id):
        row = _get(db, reservation_id)
        assert row.anonymized_at is None
        assert row.customer_id is not None
        assert row.manage_token is not None


def test_run_twice_is_idempotent(seeded):
    db = seeded
    _make(db, age_days=91, status="cancelled")

    first = run_retention(db, now=NOW)
    second = run_retention(db, now=NOW + DAY)

    assert first.anonymized_reservations == 1
    assert second.anonymized_reservations == 0
    assert second.deleted_customers == 0


def test_failure_rolls_back_the_whole_transaction(seeded, monkeypatch):
    """If anything fails mid-run, no reservation is anonymized and no customer row
    is deleted — the job commits once at the end (single transaction)."""
    db = seeded
    reservation = _make(db, age_days=91, status="cancelled", note="secret")
    customer_id = reservation.customer_id

    def boom(db, now):
        raise RuntimeError("simulated failure mid-run")

    monkeypatch.setattr("app.services.retention.delete_expired_table_notes", boom)
    with pytest.raises(RuntimeError):
        run_retention(db, now=NOW)
    db.rollback()

    row = _get(db, reservation.id)
    assert row.anonymized_at is None
    assert row.customer_id == customer_id
    assert row.customer_note == "secret"
    assert row.manage_token is not None
    assert db.scalar(select(func.count(Customer.id)).where(Customer.id == customer_id)) == 1


def test_anonymized_reservation_no_longer_findable_by_manage_token(seeded):
    db = seeded
    reservation = _make(db, age_days=91, status="cancelled")
    token = reservation.manage_token

    run_retention(db, now=NOW)

    assert token is not None
    assert db.scalar(select(Reservation).where(Reservation.manage_token == token)) is None


def test_staff_reservation_is_anonymized_too(seeded):
    """Staff-created reservations also carry a customer row (name/phone) — the
    same PII rules apply (ADR-0007/0009)."""
    db = seeded
    reservation = _make(db, age_days=100, status="cancelled", source="phone")
    customer_id = reservation.customer_id

    report = run_retention(db, now=NOW)

    assert report.anonymized_reservations == 1
    row = _get(db, reservation.id)
    assert row.anonymized_at == NOW
    assert row.customer_id is None
    assert db.scalar(select(func.count(Customer.id)).where(Customer.id == customer_id)) == 0


def test_script_main_runs_standalone(seeded, capsys):
    """The cron/scheduled-job entry point (`python -m scripts.retention`) works
    against the configured DATABASE_URL and prints the report."""
    from scripts.retention import main

    # main() uses the real clock, so make the reservation due relative to now.
    start = datetime.now(UTC) - 91 * DAY
    reservation = make_reservation(seeded, [1], start, source="online")
    reservation.status = "cancelled"
    reservation.cancelled_at = start
    seeded.commit()
    main()

    out = capsys.readouterr().out
    assert "Retention OK" in out
    assert "anonymized 1 reservation(s)" in out
    assert seeded.scalar(select(func.count(Reservation.id))) == 1  # row kept
    assert seeded.scalar(select(func.count(Customer.id))) == 0  # customer row deleted
