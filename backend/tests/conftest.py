"""Shared pytest fixtures.

Environment variables are set before any app module is imported so that
settings load from the environment, exactly as in production (where values
come from the process environment / Render dashboard, never from git).

Database-backed tests use the DATABASE_URL test database (a postgres:16
service in CI; any local PostgreSQL 16 works).
"""

import os
import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/testdb"
)
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-for-production")

from app.config.settings import get_settings  # noqa: E402
from app.models import (  # noqa: E402
    Base,
    BookingRules,
    Customer,
    OpeningHours,
    Reservation,
    ReservationTableAllocation,
    Restaurant,
    RestaurantTable,
    TableEnclave,
)

TZ = ZoneInfo("Europe/Copenhagen")  # the seeded restaurant's timezone
UTC = timezone.utc


def next_weekday(weekday: int) -> date:
    """The next occurrence of weekday (0=Monday) in restaurant-local time,
    today included — today is bookable."""
    today = datetime.now(TZ).date()
    return today + timedelta(days=(weekday - today.weekday()) % 7)


def local(day: date, t: time) -> datetime:
    """A restaurant-local wall-clock datetime."""
    return datetime.combine(day, t, tzinfo=TZ)


def make_reservation(
    db: Session,
    table_ids,
    start_local: datetime,
    duration_minutes: int = 120,
    buffer_minutes: int = 15,
    party_size: int = 2,
    source: str = "online",
    status: str = "active",
    is_locked: bool = False,
    restaurant_id: int = 1,
) -> Reservation:
    """Persist a reservation with explicit per-table protected intervals
    [start, end + buffer)."""
    start_utc = start_local.astimezone(UTC)
    end_utc = start_utc + timedelta(minutes=duration_minutes)
    customer = Customer(name="Test Customer", email="t@example.com", phone="123")
    db.add(customer)
    db.flush()
    reservation = Reservation(
        restaurant_id=restaurant_id,
        customer_id=customer.id,
        starts_at=start_utc,
        ends_at=end_utc,
        party_size=party_size,
        status=status,
        source=source,
        is_locked=is_locked,
        manage_token=uuid.uuid4() if source == "online" else None,
        created_by_staff_id=1 if source != "online" else None,
    )
    db.add(reservation)
    db.flush()
    for table_id in table_ids:
        db.add(
            ReservationTableAllocation(
                reservation_id=reservation.id,
                table_id=table_id,
                protected_from=start_utc,
                protected_until=end_utc + timedelta(minutes=buffer_minutes),
                is_active=status == "active",
            )
        )
    db.commit()
    return reservation


@pytest.fixture(scope="session")
def db_engine():
    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS btree_gist"))
        conn.commit()
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(db_engine):
    """A session against a freshly created schema, dropped after each test."""
    Base.metadata.drop_all(db_engine)
    Base.metadata.create_all(db_engine)
    session = Session(bind=db_engine, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(db_engine)


@pytest.fixture()
def seeded(db_session):
    """The demo seed dataset (idempotent seed script) in the test database."""
    from scripts.seed import seed

    seed(db_session, admin_password="test-admin-password")
    return db_session


def get_restaurant(db):
    from sqlalchemy import select

    return db.scalar(select(Restaurant))


def get_rules(db):
    from sqlalchemy import select

    return db.scalar(select(BookingRules))


def first_slot_utc(db, evening, party_size: int = 2) -> datetime:
    """The first bookable slot (UTC) on the given evening for a party size."""
    from app.services.availability import available_slots

    return available_slots(db, get_restaurant(db), get_rules(db), evening, party_size)[0]


def allocation_table_ids(db, reservation_id: int) -> set[int]:
    """The set of table ids allocated to a reservation."""
    from sqlalchemy import select

    return {
        a.table_id
        for a in db.scalars(
            select(ReservationTableAllocation).where(
                ReservationTableAllocation.reservation_id == reservation_id
            )
        )
    }


def make_restaurant(db, tables, duration_minutes=120, buffer_minutes=15, max_online_party_size=6):
    """A custom restaurant with the standard demo rules (Tue-Sun 17:30/21:00/00:00,
    15-min grid, 120/15, windows 17:30-18:15) and the given floor plan.
    `tables` is a list of (table_number, capacity, enclave_id, allocation_priority)."""
    restaurant = Restaurant(name="Custom", timezone="Europe/Copenhagen", booking_horizon_days=30)
    db.add(restaurant)
    db.flush()
    db.add(
        BookingRules(
            restaurant_id=restaurant.id,
            slot_interval_minutes=15,
            reservation_duration_minutes=duration_minutes,
            buffer_minutes=buffer_minutes,
            max_online_party_size=max_online_party_size,
            first_seating_start=time(17, 30),
            first_seating_last_start=time(18, 15),
            max_seatings_per_table=2,
        )
    )
    for day in range(1, 7):
        db.add(
            OpeningHours(
                restaurant_id=restaurant.id,
                day_of_week=day,
                open_time=time(17, 30),
                kitchen_close_time=time(21, 0),
                close_time=time(0, 0),
            )
        )
    for enclave_id in sorted({e for _, _, e, _ in tables if e is not None}):
        db.add(TableEnclave(restaurant_id=restaurant.id, name=f"Enclave {enclave_id}"))
    db.flush()
    enclave_id_map = {
        e.name: e.id for e in db.scalars(select(TableEnclave).where(TableEnclave.restaurant_id == restaurant.id))
    }
    for number, capacity, enclave_id, priority in tables:
        db.add(
            RestaurantTable(
                restaurant_id=restaurant.id,
                enclave_id=enclave_id_map[f"Enclave {enclave_id}"] if enclave_id is not None else None,
                table_number=number,
                capacity=capacity,
                allocation_priority=priority,
            )
        )
    db.commit()
    return restaurant


def make_single_table_restaurant(
    db, duration_minutes=15, buffer_minutes=0, capacity=2, max_online_party_size=6,
    open_t=time(17, 30), kitchen_close_t=time(21, 0), close_t=time(0, 0),
    first_start=time(17, 30), first_last_start=time(18, 15),
):
    """A restaurant with one table, so allocation/conflict behavior is
    observable in isolation (used by availability, booking, concurrency tests)."""
    restaurant = Restaurant(name="Tiny", timezone="Europe/Copenhagen", booking_horizon_days=30)
    db.add(restaurant)
    db.flush()
    db.add(
        BookingRules(
            restaurant_id=restaurant.id,
            slot_interval_minutes=15,
            reservation_duration_minutes=duration_minutes,
            buffer_minutes=buffer_minutes,
            max_online_party_size=max_online_party_size,
            first_seating_start=first_start,
            first_seating_last_start=first_last_start,
            max_seatings_per_table=2,
        )
    )
    for day in range(1, 7):
        db.add(
            OpeningHours(
                restaurant_id=restaurant.id,
                day_of_week=day,
                open_time=open_t,
                kitchen_close_time=kitchen_close_t,
                close_time=close_t,
            )
        )
    table = RestaurantTable(
        restaurant_id=restaurant.id, enclave_id=None, table_number=1,
        capacity=capacity, allocation_priority=1,
    )
    db.add(table)
    db.commit()
    return restaurant, table
