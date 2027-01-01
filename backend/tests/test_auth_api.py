"""HTTP seam tests for staff authentication (ticket 06, ADR-0010): login
sets an HTTP-only cookie session, logout clears it, /me reports the current
staff user, admin endpoints reject unauthenticated requests, and staff are
scoped to their own restaurant."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.session import get_db
from app.main import app
from app.models import BookingRules, Reservation, Restaurant, StaffUser
from app.security.passwords import hash_password
from conftest import UTC, local, make_reservation, next_weekday
from datetime import time

ADMIN_EMAIL = "admin@demo-restaurant.example"
ADMIN_PASSWORD = "test-admin-password"


@pytest.fixture()
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def seeded(db_session):
    from scripts.seed import seed

    seed(db_session, admin_password=ADMIN_PASSWORD)
    return db_session


def login(client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def make_staff(db, restaurant_id, email, password, is_active=True):
    staff = StaffUser(
        restaurant_id=restaurant_id,
        name="Staff",
        email=email,
        password_hash=hash_password(password),
        role="admin",
        is_active=is_active,
    )
    db.add(staff)
    db.commit()
    return staff


def test_login_sets_http_only_cookie_and_me_returns_staff(client, seeded):
    response = login(client)
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == ADMIN_EMAIL
    assert body["role"] == "admin"
    assert body["restaurant_id"] == 1
    assert "password_hash" not in body
    set_cookie = response.headers.get("set-cookie", "")
    assert "session=" in set_cookie
    assert "httponly" in set_cookie.lower()

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == ADMIN_EMAIL


def test_login_wrong_password_and_unknown_email_are_401(client, seeded):
    assert login(client, password="wrong").status_code == 401
    assert login(client, email="nobody@example.com").status_code == 401
    # failed logins must not create a session
    assert client.get("/api/auth/me").status_code == 401


def test_login_inactive_staff_is_403(client, seeded):
    staff = seeded.scalar(select(StaffUser).where(StaffUser.email == ADMIN_EMAIL))
    staff.is_active = False
    seeded.commit()
    assert login(client).status_code == 403
    assert client.get("/api/auth/me").status_code == 401


def test_logout_clears_session(client, seeded):
    assert login(client).status_code == 200
    assert client.get("/api/auth/me").status_code == 200
    response = client.post("/api/auth/logout")
    assert response.status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_admin_endpoints_reject_unauthenticated(client, seeded):
    evening = next_weekday(1)
    valid_create = {
        "source": "phone",
        "starts_at": local(evening, time(17, 30)).isoformat(),
        "party_size": 2,
        "name": "N",
        "email": "n@example.com",
        "phone": "123456",
    }
    assert client.get("/api/admin/reservations", params={"date": evening.isoformat()}).status_code == 401
    assert client.post("/api/admin/reservations", json=valid_create).status_code == 401
    assert client.post("/api/admin/reservations/1/cancel").status_code == 401
    assert client.post("/api/admin/reservations/1/lock").status_code == 401
    assert client.post("/api/admin/reservations/1/unlock").status_code == 401


def test_staff_are_scoped_to_their_own_restaurant(client, seeded):
    # a second restaurant (with booking rules) and its own staff user
    other = Restaurant(name="Other", timezone="Europe/Copenhagen", booking_horizon_days=30)
    seeded.add(other)
    seeded.flush()
    seeded.add(
        BookingRules(
            restaurant_id=other.id,
            slot_interval_minutes=15,
            reservation_duration_minutes=120,
            buffer_minutes=15,
            max_online_party_size=6,
            first_seating_start=time(17, 30),
            first_seating_last_start=time(18, 15),
            max_seatings_per_table=2,
        )
    )
    seeded.commit()
    make_staff(seeded, other.id, "other@restaurant.example", "other-password")
    # a reservation belonging to the demo restaurant (id 1)
    evening = next_weekday(1)
    make_reservation(seeded, [1], local(evening, time(17, 30)), restaurant_id=1)

    assert login(client, email="other@restaurant.example", password="other-password").status_code == 200
    # the other restaurant's per-date list does not see restaurant 1's reservations
    response = client.get("/api/admin/reservations", params={"date": evening.isoformat()})
    assert response.status_code == 200
    assert response.json() == []
    # and it cannot cancel them
    reservation = seeded.scalar(select(Reservation))
    assert client.post(f"/api/admin/reservations/{reservation.id}/cancel").status_code == 404
