"""HTTP seam tests for the staff admin reservation API (ticket 06): per-date
list, staff create (phone/walk-in) with recorded overrides and non-overridable
hard rules, staff cancel, and lock/unlock (is_locked writable only via staff
endpoints, and locking prevents allocator reassignment)."""

from datetime import time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.session import get_db
from app.main import app
from app.models import Reservation, ReservationTableAllocation, RestaurantTable, StaffUser
from app.security.passwords import hash_password
from app.services.availability import available_slots
from conftest import (
    UTC,
    allocation_table_ids,
    first_slot_utc,
    get_restaurant,
    get_rules,
    local,
    make_reservation,
    make_restaurant,
    next_weekday,
)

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
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return response


def make_staff(db, restaurant_id, email=ADMIN_EMAIL, password=ADMIN_PASSWORD):
    staff = StaffUser(
        restaurant_id=restaurant_id,
        name="Staff User",
        email=email,
        password_hash=hash_password(password),
        role="admin",
    )
    db.add(staff)
    db.commit()
    return staff


def staff_payload(evening, **overrides):
    payload = {
        "source": "phone",
        "starts_at": local(evening, time(17, 30)).isoformat(),
        "party_size": 2,
        "name": "Phone Customer",
        "email": "phone@example.com",
        "phone": "+45 98 76 54 32",
    }
    payload.update(overrides)
    return payload


def table_ids(db, restaurant_id):
    return {
        t.table_number: t.id
        for t in db.scalars(
            select(RestaurantTable).where(RestaurantTable.restaurant_id == restaurant_id)
        )
    }


# ---------------------------------------------------------------- list


def test_admin_list_shows_reservations_with_all_fields(client, seeded):
    evening = next_weekday(1)
    slot = first_slot_utc(seeded, evening, party_size=2)
    response = client.post(
        "/api/reservations",
        json={
            "name": "Jane Doe",
            "email": "jane@example.com",
            "phone": "+45 12 34 56 78",
            "party_size": 2,
            "starts_at": slot.isoformat(),
            "customer_note": "Window seat please",
        },
    )
    assert response.status_code == 201
    reservation_id = response.json()["id"]

    login(client)
    response = client.get("/api/admin/reservations", params={"date": evening.isoformat()})
    assert response.status_code == 200
    items = response.json()
    assert len(items) == 1
    item = items[0]
    assert item["id"] == reservation_id
    assert item["source"] == "online"
    assert item["status"] == "active"
    assert item["is_locked"] is False
    assert item["override_reason"] is None
    assert item["customer_note"] == "Window seat please"
    assert item["customer"]["name"] == "Jane Doe"
    assert item["customer"]["email"] == "jane@example.com"
    assert item["tables"] and item["tables"][0]["table_number"] >= 1


def test_admin_list_is_per_date(client, seeded):
    evening = next_weekday(1)
    login(client)
    other_day = next_weekday(2)
    response = client.get("/api/admin/reservations", params={"date": other_day.isoformat()})
    assert response.status_code == 200
    assert response.json() == []
    assert evening != other_day


# ------------------------------------------------------- staff create


def test_staff_create_phone_persists_and_has_no_manage_token(client, seeded):
    evening = next_weekday(1)
    login(client)
    response = client.post("/api/admin/reservations", json=staff_payload(evening))
    assert response.status_code == 201
    body = response.json()
    assert body["source"] == "phone"
    assert body["status"] == "active"
    assert body["customer"]["email"] == "phone@example.com"
    assert body["tables"]

    row = seeded.scalar(select(Reservation).where(Reservation.id == body["id"]))
    assert row.manage_token is None  # staff-created: no self-cancel token
    assert row.created_by_staff_id == 1
    assert row.override_reason is None  # on-window, on-grid, standard duration

    # and it appears in the per-date list
    listing = client.get("/api/admin/reservations", params={"date": evening.isoformat()}).json()
    assert [i["id"] for i in listing] == [body["id"]]


def test_staff_create_walk_in_anonymous_has_no_customer_and_no_token(client, seeded):
    evening = next_weekday(1)
    login(client)
    payload = staff_payload(evening, source="walk_in", name=None, email=None, phone=None)
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 201
    body = response.json()
    assert body["source"] == "walk_in"
    assert body["customer"] is None

    row = seeded.scalar(select(Reservation).where(Reservation.id == body["id"]))
    assert row.customer_id is None
    assert row.manage_token is None


def test_staff_create_phone_requires_contact_details(client, seeded):
    evening = next_weekday(1)
    login(client)
    payload = staff_payload(evening, email=None)
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 400


def test_staff_create_rejects_partial_contact_instead_of_dropping_it(client, seeded):
    evening = next_weekday(1)
    login(client)
    # a walk-in with only a phone number is not silently anonymized
    payload = staff_payload(evening, source="walk_in", name=None, email=None)
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 400


def test_staff_create_off_window_requires_and_records_override_reason(client, seeded):
    evening = next_weekday(1)
    login(client)
    # 19:00 is on the 15-minute grid but outside both seating windows
    off_window = staff_payload(evening, starts_at=local(evening, time(19, 0)).isoformat())

    response = client.post("/api/admin/reservations", json=off_window)
    assert response.status_code == 400  # override without a reason is rejected

    response = client.post(
        "/api/admin/reservations",
        json=staff_payload(
            evening,
            starts_at=local(evening, time(19, 0)).isoformat(),
            override_reason="Regular customer, no window slot left",
        ),
    )
    assert response.status_code == 201
    assert response.json()["override_reason"] == "Regular customer, no window slot left"

    listing = client.get("/api/admin/reservations", params={"date": evening.isoformat()}).json()
    assert listing[0]["override_reason"] == "Regular customer, no window slot left"


def test_staff_create_duration_override(client, seeded):
    evening = next_weekday(1)
    login(client)
    slot = first_slot_utc(seeded, evening, party_size=2)

    payload = staff_payload(evening, starts_at=slot.isoformat(), duration_minutes=60)
    assert client.post("/api/admin/reservations", json=payload).status_code == 400

    payload["override_reason"] = "Short visit"
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 201
    body = response.json()
    from datetime import datetime as _dt
    assert _dt.fromisoformat(body["ends_at"]) == slot + timedelta(minutes=60)
    # the buffer is never overridden: protected interval still ends_at + 15 min
    allocation = seeded.scalar(
        select(ReservationTableAllocation).where(
            ReservationTableAllocation.reservation_id == body["id"]
        )
    )
    assert allocation.protected_until == slot + timedelta(minutes=75)


def test_staff_create_party_size_override_needs_reason(client, db_session):
    restaurant = make_restaurant(db_session, [(1, 4, None, 10)], max_online_party_size=2)
    make_staff(db_session, restaurant.id)
    evening = next_weekday(1)
    slot = first_slot_utc(db_session, evening, party_size=2)

    login(client)
    payload = staff_payload(
        evening, starts_at=slot.isoformat(), party_size=4  # above the online limit of 2
    )
    assert client.post("/api/admin/reservations", json=payload).status_code == 400
    payload["override_reason"] = "Large party, anniversary"
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 201
    assert response.json()["party_size"] == 4


def test_staff_create_max_seatings_override(client, db_session):
    # one table, max 2 seatings per evening; two online reservations already use them
    restaurant = make_restaurant(db_session, [(1, 4, None, 10)], duration_minutes=60, buffer_minutes=15)
    make_staff(db_session, restaurant.id)
    evening = next_weekday(1)
    make_reservation(db_session, [1], local(evening, time(17, 30)), duration_minutes=60, buffer_minutes=15, restaurant_id=restaurant.id)
    make_reservation(db_session, [1], local(evening, time(18, 45)), duration_minutes=60, buffer_minutes=15, restaurant_id=restaurant.id)

    login(client)
    # 20:00 is off-window, before the kitchen cutoff, and the table is free —
    # but it would be the table's third seating this evening
    payload = staff_payload(evening, starts_at=local(evening, time(20, 0)).isoformat())
    assert client.post("/api/admin/reservations", json=payload).status_code == 400
    payload["override_reason"] = "Third seating on request"
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 201
    assert response.json()["override_reason"] == "Third seating on request"


# --------------------------------------------- never-overridable rules


def test_staff_create_cannot_override_kitchen_cutoff(client, seeded):
    evening = next_weekday(1)
    login(client)
    payload = staff_payload(
        evening,
        starts_at=local(evening, time(21, 0)).isoformat(),  # kitchen closes 21:00
        override_reason="VIP",
    )
    assert client.post("/api/admin/reservations", json=payload).status_code == 400


def test_staff_create_cannot_override_closing_time(client, seeded):
    evening = next_weekday(1)
    login(client)
    # 20:45 is before the kitchen cutoff, but 200 minutes would end at 00:05 —
    # after closing (00:00 = next midnight)
    payload = staff_payload(
        evening,
        starts_at=local(evening, time(20, 45)).isoformat(),
        duration_minutes=200,
        override_reason="Long dinner",
    )
    assert client.post("/api/admin/reservations", json=payload).status_code == 400


def test_staff_create_closing_time_is_second_precise(client, seeded):
    evening = next_weekday(1)
    login(client)
    # 20:45:30 + 195 min ends at 00:00:30 — 30 seconds past closing: rejected,
    # even with an override reason (ADR-0004: closing is never overridable)
    past_closing = staff_payload(
        evening,
        starts_at=local(evening, time(20, 45, 30)).isoformat(),
        duration_minutes=195,
        override_reason="Long dinner",
    )
    assert client.post("/api/admin/reservations", json=past_closing).status_code == 400

    # 20:45:00 + 195 min ends exactly at 00:00 closing: allowed (end <= closing)
    exact_closing = staff_payload(
        evening,
        starts_at=local(evening, time(20, 45)).isoformat(),
        duration_minutes=195,
        override_reason="Long dinner",
    )
    response = client.post("/api/admin/reservations", json=exact_closing)
    assert response.status_code == 201


def test_staff_create_prefers_seating_compliant_candidate(client, db_session):
    # table 1 (cap 2) reaches its two-seating limit with later reservations;
    # table 2 (cap 4) is completely free — a standard party of 2 at 17:30
    # must get table 2 without any override
    restaurant = make_restaurant(db_session, [(1, 2, None, 10), (2, 4, None, 20)])
    make_staff(db_session, restaurant.id)
    tables = table_ids(db_session, restaurant.id)
    evening = next_weekday(1)
    make_reservation(db_session, [tables[1]], local(evening, time(19, 45)), restaurant_id=restaurant.id)
    make_reservation(
        db_session, [tables[1]], local(evening, time(22, 0)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,
    )

    login(client)
    payload = staff_payload(evening, starts_at=local(evening, time(17, 30)).isoformat(), party_size=2)
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 201  # no override_reason needed
    assert response.json()["override_reason"] is None
    assert [t["table_number"] for t in response.json()["tables"]] == [2]

    # when BOTH tables are at the seating limit, the override path still applies
    make_reservation(db_session, [tables[2]], local(evening, time(19, 45)), restaurant_id=restaurant.id)
    make_reservation(
        db_session, [tables[2]], local(evening, time(22, 0)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,
    )
    assert client.post("/api/admin/reservations", json=payload).status_code == 400
    payload["override_reason"] = "Full house, extra seating"
    assert client.post("/api/admin/reservations", json=payload).status_code == 201


def test_staff_create_cannot_override_capacity(client, seeded):
    evening = next_weekday(1)
    login(client)
    payload = staff_payload(evening, party_size=99, override_reason="Huge party")
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 409


def test_staff_create_cannot_override_conflicts_or_buffer(client, db_session):
    restaurant = make_restaurant(db_session, [(1, 4, None, 10)])
    make_staff(db_session, restaurant.id)
    evening = next_weekday(1)
    make_reservation(db_session, [1], local(evening, time(17, 30)), restaurant_id=restaurant.id)
    # existing reservation protects the table until 19:45 (end 19:30 + 15 min buffer)

    login(client)
    conflicting = staff_payload(
        evening, starts_at=local(evening, time(19, 30)).isoformat(), override_reason="Please"
    )
    response = client.post("/api/admin/reservations", json=conflicting)
    assert response.status_code == 409  # conflicts are never overridden

    # touching the end of the protected interval is fine (half-open interval)
    ok = staff_payload(evening, starts_at=local(evening, time(19, 45)).isoformat())
    assert client.post("/api/admin/reservations", json=ok).status_code == 201


def test_staff_create_closed_day_and_horizon_rejected(client, seeded):
    login(client)
    monday = next_weekday(0)  # Monday: closed in the seed (no opening_hours row)
    payload = staff_payload(monday, starts_at=local(monday, time(17, 30)).isoformat())
    assert client.post("/api/admin/reservations", json=payload).status_code == 400


# ---------------------------------------------------------- staff cancel


def test_staff_cancel_frees_capacity_and_is_idempotent(client, seeded):
    evening = next_weekday(1)
    slot = first_slot_utc(seeded, evening, party_size=2)
    response = client.post(
        "/api/reservations",
        json={
            "name": "Jane Doe",
            "email": "jane@example.com",
            "phone": "+45 12 34 56 78",
            "party_size": 2,
            "starts_at": slot.isoformat(),
        },
    )
    reservation_id = response.json()["id"]

    login(client)
    response = client.post(f"/api/admin/reservations/{reservation_id}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"

    rows = seeded.scalars(
        select(ReservationTableAllocation).where(
            ReservationTableAllocation.reservation_id == reservation_id
        )
    ).all()
    assert rows and all(not row.is_active for row in rows)  # capacity freed

    # repeating the cancel is safe
    assert client.post(f"/api/admin/reservations/{reservation_id}/cancel").status_code == 200
    # unknown id -> 404
    assert client.post("/api/admin/reservations/999999/cancel").status_code == 404
    # the cancelled reservation still shows in the list, marked cancelled
    listing = client.get("/api/admin/reservations", params={"date": evening.isoformat()}).json()
    assert listing[0]["status"] == "cancelled"


# ------------------------------------------------------------ lock/unlock


def test_lock_prevents_reassignment_and_unlock_restores_it(client, db_session):
    # floor plan: a six-seat, a four-seat and an empty two-seat table
    restaurant = make_restaurant(
        db_session, [(1, 6, None, 10), (2, 4, None, 20), (3, 2, None, 30)]
    )
    make_staff(db_session, restaurant.id)
    tables = table_ids(db_session, restaurant.id)
    evening = next_weekday(1)
    slot = first_slot_utc(db_session, evening, party_size=2)
    assert slot == local(evening, time(17, 30)).astimezone(UTC)

    # a party of 4 on the six-seat table, a party of 2 on the four-seat table
    big = make_reservation(db_session, [tables[1]], slot, party_size=4, restaurant_id=restaurant.id)
    small = make_reservation(db_session, [tables[2]], slot, party_size=2, restaurant_id=restaurant.id)

    login(client)
    # lock the small reservation: the allocator must not move it anymore
    response = client.post(f"/api/admin/reservations/{small.id}/lock")
    assert response.status_code == 200
    assert response.json()["is_locked"] is True
    listing = client.get("/api/admin/reservations", params={"date": evening.isoformat()}).json()
    assert next(i for i in listing if i["id"] == small.id)["is_locked"] is True

    # a new party of 6 can only fit the six-seat table; making room would
    # require moving the locked reservation -> conflict
    response = client.post(
        "/api/reservations",
        json={
            "name": "Big Party",
            "email": "big@example.com",
            "phone": "+45 11 22 33 44",
            "party_size": 6,
            "starts_at": slot.isoformat(),
        },
    )
    assert response.status_code == 409
    assert allocation_table_ids(db_session, small.id) == {tables[2]}  # unmoved

    # unlock: reassignment becomes possible again
    response = client.post(f"/api/admin/reservations/{small.id}/unlock")
    assert response.status_code == 200
    assert response.json()["is_locked"] is False

    response = client.post(
        "/api/reservations",
        json={
            "name": "Big Party",
            "email": "big@example.com",
            "phone": "+45 11 22 33 44",
            "party_size": 6,
            "starts_at": slot.isoformat(),
        },
    )
    assert response.status_code == 201
    # the unlocked reservation was reassigned to the empty two-seat table
    assert allocation_table_ids(db_session, small.id) == {tables[3]}
    # id, times and token are preserved by the move (ADR-0005/0006)
    db_session.refresh(small)
    assert small.starts_at == slot
    assert small.manage_token is not None
    # the big reservation moved to the four-seat table, the new party got the six-seat
    assert allocation_table_ids(db_session, big.id) == {tables[2]}
