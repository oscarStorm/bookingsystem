"""Deterministic concurrency regression for the staff lock path (ticket 06):
set_locked() reads the reservation before acquiring locks; if the row is
deleted in between, the post-lock re-read must yield a clean 404
(ReservationNotFoundError), never a StaleDataError or AssertionError."""

import threading
from datetime import time

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

import app.services.admin as admin_mod
from app.models import Reservation, ReservationTableAllocation
from app.services.admin import set_locked
from app.services.auth import StaffSession
from app.services.booking import ReservationNotFoundError
from conftest import local, make_reservation, make_restaurant, next_weekday


def test_set_locked_after_preliminary_read_handles_concurrent_delete(
    db_session, db_engine, monkeypatch
):
    restaurant = make_restaurant(db_session, [(1, 4, None, 1)])
    evening = next_weekday(1)
    with Session(bind=db_engine) as s:
        reservation = make_reservation(
            s, [1], local(evening, time(17, 30)), restaurant_id=restaurant.id
        )
        reservation_id = reservation.id
    staff = StaffSession(
        id=1, restaurant_id=restaurant.id, name="S", email="s@example.com", role="admin"
    )

    main_thread = threading.get_ident()
    paused = threading.Event()
    resume = threading.Event()
    orig_lock = admin_mod.lock_restaurant_tables

    def hooked_lock(db, restaurant_id):
        # only the lock thread pauses — after the preliminary read, before locks
        if threading.get_ident() != main_thread:
            paused.set()
            assert resume.wait(timeout=30)
        return orig_lock(db, restaurant_id)

    monkeypatch.setattr(admin_mod, "lock_restaurant_tables", hooked_lock)

    outcome = []

    def do_lock():
        with Session(bind=db_engine) as s:
            try:
                set_locked(s, staff, reservation_id, True)
                outcome.append("ok")
            except ReservationNotFoundError:
                outcome.append("not-found")
            except Exception as exc:  # StaleDataError, AssertionError, ...
                outcome.append(f"error:{type(exc).__name__}")

    thread = threading.Thread(target=do_lock)
    thread.start()
    assert paused.wait(timeout=30)
    # concurrently delete the reservation (allocations first, as a cascade would)
    with Session(bind=db_engine) as s:
        s.execute(
            delete(ReservationTableAllocation).where(
                ReservationTableAllocation.reservation_id == reservation_id
            )
        )
        s.execute(delete(Reservation).where(Reservation.id == reservation_id))
        s.commit()
    resume.set()
    thread.join(timeout=30)

    assert outcome == ["not-found"]
    # nothing was written
    with Session(bind=db_engine) as s:
        assert s.scalar(select(Reservation).where(Reservation.id == reservation_id)) is None


def test_set_locked_refreshes_state_under_lock_against_concurrent_lock(
    db_session, db_engine, monkeypatch
):
    # Reproduced race: reservation initially unlocked. Session A requests
    # unlock and pauses after its preliminary read. Session B locks and
    # commits. Session A resumes. Without populate_existing=True on the
    # FOR UPDATE re-read, A's identity-mapped object keeps the stale
    # is_locked=False, assigns False (no dirty flag -> no UPDATE), and
    # returns False while the database still says True.
    restaurant = make_restaurant(db_session, [(1, 4, None, 1)])
    evening = next_weekday(1)
    with Session(bind=db_engine) as s:
        reservation = make_reservation(
            s, [1], local(evening, time(17, 30)), restaurant_id=restaurant.id
        )
        reservation_id = reservation.id
    staff = StaffSession(
        id=1, restaurant_id=restaurant.id, name="S", email="s@example.com", role="admin"
    )

    main_thread = threading.get_ident()
    paused = threading.Event()
    resume = threading.Event()
    orig_lock = admin_mod.lock_restaurant_tables

    def hooked_lock(db, restaurant_id):
        # only session A's thread pauses — after the preliminary read, before locks
        if threading.get_ident() != main_thread:
            paused.set()
            assert resume.wait(timeout=30)
        return orig_lock(db, restaurant_id)

    monkeypatch.setattr(admin_mod, "lock_restaurant_tables", hooked_lock)

    outcome = []

    def do_unlock():
        with Session(bind=db_engine) as s:
            outcome.append(set_locked(s, staff, reservation_id, False))

    thread = threading.Thread(target=do_unlock)
    thread.start()
    assert paused.wait(timeout=30)
    # session B locks the reservation and commits while A is paused
    with Session(bind=db_engine) as s:
        locked_by_b = set_locked(s, staff, reservation_id, True)
        assert locked_by_b.is_locked is True
    resume.set()
    thread.join(timeout=30)

    # the returned state and the actually persisted state must agree
    assert len(outcome) == 1
    assert outcome[0].is_locked is False
    with Session(bind=db_engine) as s:  # independent session: what is really in the DB
        row = s.scalar(select(Reservation).where(Reservation.id == reservation_id))
        assert row is not None
        assert row.is_locked is False
