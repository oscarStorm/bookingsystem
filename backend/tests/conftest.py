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
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/testdb"
)
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-for-production")

from app.config.settings import get_settings  # noqa: E402
from app.models import Base, Customer, Reservation, ReservationTableAllocation  # noqa: E402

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
