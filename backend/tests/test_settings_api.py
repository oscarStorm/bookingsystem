"""HTTP seam tests for the staff admin settings API (ticket 12): staff-scoped
CRUD + validation for the restaurant record, booking rules, opening hours and
tables. Key proofs: changing a booking rule through the API changes the
public availability output with no code change; invalid configurations are
rejected (open >= kitchen close, shrinking a table below an existing
reservation); every endpoint requires staff auth and is scoped to the staff
member's restaurant."""

from datetime import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.session import get_db
from app.main import app
from app.models import RestaurantTable, StaffUser
from app.repositories.restaurant_repository import get_booking_rules
from app.security.passwords import hash_password
from app.services.auth import StaffSession
from app.services.booking import BookingValidationError
from app.services.settings import update_booking_rules
from conftest import allocation_table_ids, local, make_reservation, make_restaurant, next_weekday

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


def availability_slots(client, day, party_size=2) -> list:
    response = client.get("/api/availability", params={"date": day.isoformat(), "party_size": party_size})
    assert response.status_code == 200
    return response.json()["slots"]


# --- authentication -----------------------------------------------------------


def test_settings_endpoints_require_staff_auth(client, seeded):
    for method, url in [
        ("get", "/api/admin/settings/restaurant"),
        ("patch", "/api/admin/settings/restaurant"),
        ("get", "/api/admin/settings/booking-rules"),
        ("put", "/api/admin/settings/booking-rules"),
        ("get", "/api/admin/settings/opening-hours"),
        ("put", "/api/admin/settings/opening-hours/1"),
        ("delete", "/api/admin/settings/opening-hours/1"),
        ("get", "/api/admin/settings/tables"),
        ("post", "/api/admin/settings/tables"),
        ("patch", "/api/admin/settings/tables/1"),
        ("delete", "/api/admin/settings/tables/1"),
    ]:
        if method in ("patch", "put", "post"):
            response = getattr(client, method)(url, json={})
        else:
            response = getattr(client, method)(url)
        assert response.status_code == 401, f"{method.upper()} {url}"


# --- read endpoints ------------------------------------------------------------


def test_get_restaurant_settings_returns_seed(client, seeded):
    login(client)
    response = client.get("/api/admin/settings/restaurant")
    assert response.status_code == 200
    assert response.json() == {
        "id": 1,
        "name": "Demo Restaurant",
        "timezone": "Europe/Copenhagen",
        "booking_horizon_days": 30,
    }


def test_get_booking_rules_returns_seed(client, seeded):
    login(client)
    response = client.get("/api/admin/settings/booking-rules")
    assert response.status_code == 200
    body = response.json()
    assert body["restaurant_id"] == 1
    assert body["slot_interval_minutes"] == 15
    assert body["reservation_duration_minutes"] == 120
    assert body["buffer_minutes"] == 15
    assert body["max_online_party_size"] == 6
    assert body["first_seating_start"] == "17:30:00"
    assert body["first_seating_last_start"] == "18:15:00"
    assert body["max_seatings_per_table"] == 2


def test_get_opening_hours_lists_all_seven_days_monday_closed(client, seeded):
    login(client)
    response = client.get("/api/admin/settings/opening-hours")
    assert response.status_code == 200
    days = response.json()
    assert [d["day_of_week"] for d in days] == list(range(7))
    assert days[0] == {"day_of_week": 0, "open_time": None, "kitchen_close_time": None, "close_time": None}
    for d in days[1:]:
        assert (d["open_time"], d["kitchen_close_time"], d["close_time"]) == (
            "17:30:00",
            "21:00:00",
            "00:00:00",
        )


def test_get_tables_returns_seed(client, seeded):
    login(client)
    response = client.get("/api/admin/settings/tables")
    assert response.status_code == 200
    tables = {t["table_number"]: t for t in response.json()}
    assert len(tables) == 7
    assert tables[1]["capacity"] == 4
    assert tables[1]["enclave_id"] is None
    assert tables[3]["enclave_id"] == 1
    assert all(t["is_active"] for t in tables.values())


# --- booking rules change availability with no code change ----------------------


def test_changing_booking_rule_via_api_changes_availability(client, seeded):
    tuesday = next_weekday(1)
    before = availability_slots(client, tuesday)
    assert len(before) == 8  # 17:30–18:15 and 19:45–20:30 on a 15-min grid

    login(client)
    response = client.put(
        "/api/admin/settings/booking-rules", json={"first_seating_last_start": "17:45:00"}
    )
    assert response.status_code == 200
    assert response.json()["first_seating_last_start"] == "17:45:00"

    after = availability_slots(client, tuesday)
    # first window shrinks to 17:30–17:45, second window derives to 19:45–20:00
    assert len(after) == 4
    assert after != before


def test_changing_slot_interval_via_api_changes_slot_grid(client, seeded):
    tuesday = next_weekday(1)
    login(client)
    response = client.put("/api/admin/settings/booking-rules", json={"slot_interval_minutes": 30})
    assert response.status_code == 200
    slots = availability_slots(client, tuesday)
    # 30-min grid: 17:30, 18:00 | 19:45? no — derived window 19:45–20:30 -> 19:45? grid from open
    assert len(slots) == 4  # 17:30, 18:00, 20:00, 20:30


def test_invalid_booking_rules_rejected(client, seeded):
    login(client)
    # first window start after its end
    response = client.put(
        "/api/admin/settings/booking-rules",
        json={"first_seating_start": "18:15:00", "first_seating_last_start": "17:30:00"},
    )
    assert response.status_code == 400
    assert "first_seating_start" in response.json()["detail"]
    # non-positive duration (schema bound -> 400 via the validation handler)
    response = client.put("/api/admin/settings/booking-rules", json={"reservation_duration_minutes": 0})
    assert response.status_code == 400
    # rules unchanged afterwards
    assert client.get("/api/admin/settings/booking-rules").json()["reservation_duration_minutes"] == 120


# --- opening hours --------------------------------------------------------------


def test_opening_hours_start_not_before_kitchen_close_rejected(client, seeded):
    login(client)
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "17:30:00", "kitchen_close_time": "17:00:00", "close_time": "00:00:00"},
    )
    assert response.status_code == 400
    assert "kitchen_close" in response.json()["detail"]
    # equal is also rejected (strictly before)
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "17:30:00", "kitchen_close_time": "17:30:00", "close_time": "00:00:00"},
    )
    assert response.status_code == 400


def test_opening_hours_change_and_close_change_availability(client, seeded):
    tuesday = next_weekday(1)
    login(client)
    # open later: first bookable slot moves from 17:30 to 18:00
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "18:00:00", "kitchen_close_time": "21:00:00", "close_time": "00:00:00"},
    )
    assert response.status_code == 200
    slots = availability_slots(client, tuesday)
    assert len(slots) == 6  # first window 18:00–18:15 (2) + derived 19:45–20:30 (4)

    # close the day entirely: no slots
    response = client.delete("/api/admin/settings/opening-hours/1")
    assert response.status_code == 204
    assert availability_slots(client, tuesday) == []
    # deleting again -> 404 (already closed)
    assert client.delete("/api/admin/settings/opening-hours/1").status_code == 404
    # invalid weekday
    assert client.put(
        "/api/admin/settings/opening-hours/7",
        json={"open_time": "17:30:00", "kitchen_close_time": "21:00:00", "close_time": "00:00:00"},
    ).status_code == 400


def test_next_day_closing_time_is_allowed(client, seeded):
    login(client)
    # close_time 00:00 <= open_time 17:30 means next midnight — valid (ADR-0004)
    response = client.put(
        "/api/admin/settings/opening-hours/3",
        json={"open_time": "17:30:00", "kitchen_close_time": "21:00:00", "close_time": "00:00:00"},
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["open_time"], body["kitchen_close_time"], body["close_time"]) == (
        "17:30:00",
        "21:00:00",
        "00:00:00",
    )


# --- tables ---------------------------------------------------------------------


def test_table_crud(client, seeded):
    login(client)
    response = client.post(
        "/api/admin/settings/tables",
        json={"table_number": 8, "capacity": 2, "allocation_priority": 50},
    )
    assert response.status_code == 201
    created = response.json()
    assert created["table_number"] == 8 and created["is_active"] is True

    # duplicate number -> 409; unknown enclave -> 400; valid enclave -> 201
    assert client.post(
        "/api/admin/settings/tables", json={"table_number": 8, "capacity": 2}
    ).status_code == 409
    assert client.post(
        "/api/admin/settings/tables", json={"table_number": 9, "capacity": 2, "enclave_id": 999}
    ).status_code == 400
    assert client.post(
        "/api/admin/settings/tables", json={"table_number": 9, "capacity": 2, "enclave_id": 1}
    ).status_code == 201

    tables = client.get("/api/admin/settings/tables").json()
    assert len(tables) == 9

    # patch capacity / priority / active flag
    response = client.patch("/api/admin/settings/tables/1", json={"capacity": 6, "allocation_priority": 5})
    assert response.status_code == 200
    assert response.json()["capacity"] == 6

    # unknown table -> 404
    assert client.patch("/api/admin/settings/tables/999", json={"capacity": 2}).status_code == 404

    # delete a table without history -> 204; with history -> 400
    assert client.delete("/api/admin/settings/tables/9").status_code == 204
    seeded.add(make_reservation(seeded, [1], local(next_weekday(2), time(17, 30)), party_size=4))
    seeded.commit()
    assert client.delete("/api/admin/settings/tables/1").status_code == 400


def test_duplicate_table_number_race_hits_unique_constraint(client, seeded, monkeypatch):
    """If the pre-check is overtaken by a concurrent create, the DB unique
    constraint is the backstop and the API still answers 409 (translated in
    the service, with rollback — never a raw IntegrityError from the API)."""
    import app.services.settings as settings_service

    login(client)
    monkeypatch.setattr(settings_service, "get_table_by_number", lambda db, rid, n: None)
    response = client.post("/api/admin/settings/tables", json={"table_number": 1, "capacity": 2})
    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]


def test_shrink_below_existing_reservation_rejected_and_deactivate_guarded(client, seeded):
    login(client)
    # a future party of 4 on table 1 (capacity 4)
    seeded.add(make_reservation(seeded, [1], local(next_weekday(2), time(17, 30)), party_size=4))
    seeded.commit()

    # shrinking to 2 would leave the party of 4 without capacity -> 400
    response = client.patch("/api/admin/settings/tables/1", json={"capacity": 2})
    assert response.status_code == 400
    assert "party of 4" in response.json()["detail"]
    # deactivating while an upcoming reservation exists -> 400
    assert client.patch("/api/admin/settings/tables/1", json={"is_active": False}).status_code == 400
    # capacity unchanged
    table = next(t for t in client.get("/api/admin/settings/tables").json() if t["id"] == 1)
    assert table["capacity"] == 4 and table["is_active"] is True

    # table 2 has no reservations: deactivate and delete work
    assert client.patch("/api/admin/settings/tables/2", json={"is_active": False}).status_code == 200
    assert client.delete("/api/admin/settings/tables/2").status_code == 204
    numbers = [t["table_number"] for t in client.get("/api/admin/settings/tables").json()]
    assert 2 not in numbers


def test_deactivated_table_disappears_from_availability(client, seeded):
    tuesday = next_weekday(1)
    # party of 6 only fits Enclave 1 (tables 3+4+5, 2 seats each)
    before = availability_slots(client, tuesday, party_size=6)
    assert len(before) == 8
    login(client)
    table3 = next(t for t in client.get("/api/admin/settings/tables").json() if t["table_number"] == 3)
    assert client.patch(f"/api/admin/settings/tables/{table3['id']}", json={"is_active": False}).status_code == 200
    assert availability_slots(client, tuesday, party_size=6) == []


# --- restaurant record -----------------------------------------------------------


def test_update_restaurant_settings(client, seeded):
    login(client)
    response = client.patch(
        "/api/admin/settings/restaurant",
        json={"name": "Renamed", "timezone": "Europe/Berlin", "booking_horizon_days": 14},
    )
    assert response.status_code == 200
    assert response.json()["name"] == "Renamed"
    assert response.json()["timezone"] == "Europe/Berlin"
    assert response.json()["booking_horizon_days"] == 14

    assert client.patch("/api/admin/settings/restaurant", json={"timezone": "Not/AZone"}).status_code == 400
    assert client.patch("/api/admin/settings/restaurant", json={"booking_horizon_days": 0}).status_code == 400


# --- hardening regressions (review round) ----------------------------------------


def test_concurrent_rule_edits_conflicting_edit_rejected(seeded):
    """Two sessions edit the seating window concurrently (start 17:30–18:15):
    session A moves the start to 18:00 and commits; session B — holding the
    stale 17:30 read — tries to move the last start to 17:45, which would make
    the window invalid (18:00 > 17:45). The rules row is re-read under FOR
    UPDATE, so B's edit is validated against A's committed values and
    rejected; the persisted window is verified through a fresh session."""
    from sqlalchemy.orm import Session as DbSession

    staff = StaffSession(id=1, restaurant_id=1, name="Admin", email=ADMIN_EMAIL, role="admin")
    db_b = DbSession(bind=seeded.get_bind(), expire_on_commit=False)
    try:
        # B reads the rules first (stale once A commits)
        rules_b = get_booking_rules(db_b, 1)
        assert (rules_b.first_seating_start, rules_b.first_seating_last_start) == (
            time(17, 30),
            time(18, 15),
        )
        # A moves the start to 18:00 and commits
        update_booking_rules(seeded, staff, first_seating_start=time(18, 0))
        # B's conflicting edit must be rejected, not silently merged
        with pytest.raises(BookingValidationError, match="first_seating_start"):
            update_booking_rules(db_b, staff, first_seating_last_start=time(17, 45))
        db_b.rollback()
        # fresh session: only A's change persisted
        db_fresh = DbSession(bind=seeded.get_bind(), expire_on_commit=False)
        try:
            rules = get_booking_rules(db_fresh, 1)
            assert (rules.first_seating_start, rules.first_seating_last_start) == (
                time(18, 0),
                time(18, 15),
            )
        finally:
            db_fresh.close()
    finally:
        db_b.close()


def test_clearing_enclave_of_combined_table_rejected(client, seeded):
    """A party of six combined over tables 3+4+5 (Enclave 1): clearing table 3's
    enclave would invalidate that multi-table reservation -> 400, and the
    original configuration and allocations survive the rejection."""
    reservation = make_reservation(seeded, [3, 4, 5], local(next_weekday(2), time(17, 30)), party_size=6)
    seeded.commit()
    login(client)
    table3 = next(t for t in client.get("/api/admin/settings/tables").json() if t["table_number"] == 3)
    response = client.patch(f"/api/admin/settings/tables/{table3['id']}", json={"clear_enclave": True})
    assert response.status_code == 400
    assert "reservation" in response.json()["detail"]
    # original configuration and allocations intact
    table = next(t for t in client.get("/api/admin/settings/tables").json() if t["id"] == table3["id"])
    assert table["enclave_id"] == 1
    assert allocation_table_ids(seeded, reservation.id) == {3, 4, 5}


def test_oversized_numeric_settings_rejected_and_availability_still_works(client, seeded):
    login(client)
    # 10,000,000 days would overflow date arithmetic at booking time
    assert client.patch(
        "/api/admin/settings/restaurant", json={"booking_horizon_days": 10_000_000}
    ).status_code == 400
    for field in ("reservation_duration_minutes", "buffer_minutes", "slot_interval_minutes"):
        assert client.put(
            "/api/admin/settings/booking-rules", json={field: 10_000_000}
        ).status_code == 400
    # saved settings intact and public availability still works
    assert client.get("/api/admin/settings/restaurant").json()["booking_horizon_days"] == 30
    rules = client.get("/api/admin/settings/booking-rules").json()
    assert rules["reservation_duration_minutes"] == 120
    assert rules["buffer_minutes"] == 15
    assert rules["slot_interval_minutes"] == 15
    assert len(availability_slots(client, next_weekday(1))) == 8


def test_timezone_bearing_times_rejected_settings_intact(client, seeded):
    login(client)
    # restaurant-local times only — 17:30:00Z is rejected across rules + hours
    response = client.put(
        "/api/admin/settings/booking-rules", json={"first_seating_start": "17:30:00Z"}
    )
    assert response.status_code == 400
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "17:30:00+01:00", "kitchen_close_time": "21:00:00", "close_time": "00:00:00"},
    )
    assert response.status_code == 400
    # saved settings untouched
    assert client.get("/api/admin/settings/booking-rules").json()["first_seating_start"] == "17:30:00"
    hours = client.get("/api/admin/settings/opening-hours").json()
    assert hours[1]["open_time"] == "17:30:00"


def test_kitchen_cutoff_after_closing_rejected_next_day_closing_kept(client, seeded):
    login(client)
    # same-day close 19:00 is before kitchen cutoff 21:00 -> 400
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "17:00:00", "kitchen_close_time": "21:00:00", "close_time": "19:00:00"},
    )
    assert response.status_code == 400
    assert "close_time" in response.json()["detail"]
    # next-day close 00:00 (ADR-0004): kitchen 21:00 is before next midnight -> allowed
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "17:00:00", "kitchen_close_time": "21:00:00", "close_time": "00:00:00"},
    )
    assert response.status_code == 200
    assert response.json()["close_time"] == "00:00:00"


def test_kitchen_cutoff_compared_at_full_second_precision(client, seeded):
    """The cutoff-vs-closing comparison includes seconds: a 19:00:30 kitchen
    cutoff is later than a 19:00:00 closing and must be rejected; an exact
    match is allowed; rejected updates leave the saved hours unchanged."""
    login(client)
    original = client.get("/api/admin/settings/opening-hours").json()[1]
    assert (original["open_time"], original["kitchen_close_time"], original["close_time"]) == (
        "17:30:00",
        "21:00:00",
        "00:00:00",
    )

    # 30 seconds past closing -> 400 (minute truncation would have allowed it)
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "17:00:00", "kitchen_close_time": "19:00:30", "close_time": "19:00:00"},
    )
    assert response.status_code == 400
    assert "close_time" in response.json()["detail"]

    # exact cutoff == closing match -> allowed (only "later than" is rejected)
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "17:00:00", "kitchen_close_time": "19:00:00", "close_time": "19:00:00"},
    )
    assert response.status_code == 200

    # restore the seeded next-day-midnight closing (valid under ADR-0004)
    response = client.put(
        "/api/admin/settings/opening-hours/1",
        json={"open_time": "17:00:00", "kitchen_close_time": "21:00:00", "close_time": "00:00:00"},
    )
    assert response.status_code == 200
    assert response.json()["close_time"] == "00:00:00"

    # a rejected update leaves the saved hours unchanged
    response = client.put(
        "/api/admin/settings/opening-hours/2",
        json={"open_time": "17:30:00", "kitchen_close_time": "23:59:59", "close_time": "22:00:00"},
    )
    assert response.status_code == 400
    day2 = client.get("/api/admin/settings/opening-hours").json()[2]
    assert (day2["open_time"], day2["kitchen_close_time"], day2["close_time"]) == (
        "17:30:00",
        "21:00:00",
        "00:00:00",
    )


# --- restaurant scoping ----------------------------------------------------------


def test_settings_scoped_to_staff_restaurant(client, seeded):
    other = make_restaurant(seeded, [(1, 2, None, 1)])
    make_staff(seeded, other.id, email="other@example.com", password="other-password")
    login(client, email="other@example.com", password="other-password")

    # the other restaurant sees only its own table, not the seeded 7
    tables = client.get("/api/admin/settings/tables").json()
    assert len(tables) == 1
    # the seeded restaurant's table id 1 is unknown here -> 404
    assert client.patch("/api/admin/settings/tables/1", json={"capacity": 9}).status_code == 404
    assert client.delete("/api/admin/settings/tables/1").status_code == 404
    # and its own restaurant record is the custom one
    assert client.get("/api/admin/settings/restaurant").json()["name"] == "Custom"
