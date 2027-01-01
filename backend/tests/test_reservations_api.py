"""HTTP seam tests for the customer write path (ticket 04): POST
/api/reservations and the public manage-token cancellation endpoints.
The app's get_db dependency is overridden to yield the per-test db_session.
"""

from datetime import datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database.session import get_db
from app.main import app
from app.models import Reservation, ReservationTableAllocation
from conftest import TZ, UTC, first_slot_utc, local, make_reservation, next_weekday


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

    seed(db_session, admin_password="test-admin-password")
    return db_session


def booking_payload(db, evening, party_size=2, **overrides):
    slots = None
    try:
        slots = [first_slot_utc(db, evening)]
    except IndexError:
        slots = []  # closed day / beyond horizon: no slots to pick
    start = slots[0] if slots else local(evening, time(17, 30)).astimezone(UTC)
    payload = {
        "name": "Jane Doe",
        "email": "jane@example.com",
        "phone": "+45 12 34 56 78",
        "party_size": party_size,
        "starts_at": start.isoformat(),
    }
    payload.update(overrides)
    return payload


def test_post_reservation_returns_201_with_token_and_link(client, seeded):
    evening = next_weekday(1)
    payload = booking_payload(seeded, evening, party_size=4)
    response = client.post("/api/reservations", json=payload)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "active"
    assert body["source"] == "online"
    assert body["party_size"] == 4
    assert datetime.fromisoformat(body["starts_at"]) == datetime.fromisoformat(payload["starts_at"])
    assert body["manage_token"]
    assert body["cancellation_link"].endswith(body["manage_token"])
    assert body["tables"] == [{"table_id": 1, "table_number": 1}]  # single table for party 4
    # persisted
    assert seeded.scalar(select(Reservation.id)) == body["id"]


def test_post_reservation_then_availability_shrinks(client, seeded):
    evening = next_weekday(1)
    payload = booking_payload(seeded, evening, party_size=6)
    response = client.post("/api/reservations", json=payload)
    assert response.status_code == 201
    assert response.json()["tables"] and len(response.json()["tables"]) == 3  # Enclave 1 combined
    slots_response = client.get(
        "/api/availability", params={"date": evening.isoformat(), "party_size": 6}
    )
    assert payload["starts_at"] not in slots_response.json()["slots"]
    assert len(slots_response.json()["slots"]) == 4


@pytest.mark.parametrize(
    "override,match",
    [
        ({"email": "not-an-email"}, "email"),
        ({"party_size": 0}, "party_size"),
        ({"customer_note": "x" * 1001}, "customer_note"),
        ({"name": ""}, "name"),
    ],
)
def test_post_reservation_invalid_input_is_400_with_field_errors(client, seeded, override, match):
    evening = next_weekday(1)
    payload = booking_payload(seeded, evening, **override)
    response = client.post("/api/reservations", json=payload)
    assert response.status_code == 400
    assert match in str(response.json()["detail"])


def test_post_reservation_party_above_max_is_400_contact_message(client, seeded):
    evening = next_weekday(1)
    payload = booking_payload(seeded, evening, party_size=7)
    response = client.post("/api/reservations", json=payload)
    assert response.status_code == 400
    assert "contact the restaurant" in response.json()["detail"]


@pytest.mark.parametrize("bad", ["monday", "off_grid", "beyond_horizon"])
def test_post_reservation_unbookable_slot_is_400(client, seeded, bad):
    today = datetime.now(TZ).date()
    if bad == "monday":
        evening = next_weekday(0)
    elif bad == "beyond_horizon":
        evening = today + timedelta(days=31)
    else:
        evening = next_weekday(1)
    start = local(evening, time(17, 35) if bad == "off_grid" else time(17, 30)).astimezone(UTC)
    payload = booking_payload(seeded, evening)
    payload["starts_at"] = start.isoformat()
    response = client.post("/api/reservations", json=payload)
    assert response.status_code == 400


def test_post_reservation_conflict_is_409_with_alternative_slots(client, seeded):
    evening = next_weekday(1)
    first = client.post("/api/reservations", json=booking_payload(seeded, evening, party_size=6))
    assert first.status_code == 201
    second = client.post("/api/reservations", json=booking_payload(seeded, evening, party_size=6))
    assert second.status_code == 409
    body = second.json()
    assert body["detail"]
    assert len(body["alternative_slots"]) == 4
    assert booking_payload(seeded, evening)["starts_at"] not in body["alternative_slots"]


def test_cancellation_flow_over_http(client, seeded):
    evening = next_weekday(1)
    # party 6 takes all of Enclave 1, so the slot visibly disappears for party 6
    payload = booking_payload(seeded, evening, party_size=6)
    created = client.post("/api/reservations", json=payload).json()
    token = created["manage_token"]
    assert len(created["tables"]) == 3

    # GET shows the reservation behind the link
    details = client.get(f"/api/reservations/cancel/{token}")
    assert details.status_code == 200
    assert details.json()["id"] == created["id"]
    assert details.json()["status"] == "active"

    # availability shrank
    slots = client.get("/api/availability", params={"date": evening.isoformat(), "party_size": 6}).json()
    assert created["starts_at"] not in slots["slots"]

    # POST cancels
    cancelled = client.post(f"/api/reservations/cancel/{token}")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    # capacity freed again
    slots_after = client.get(
        "/api/availability", params={"date": evening.isoformat(), "party_size": 6}
    ).json()
    assert created["starts_at"] in slots_after["slots"]

    # repeating the cancel is safe (idempotent)
    again = client.post(f"/api/reservations/cancel/{token}")
    assert again.status_code == 200
    assert again.json()["status"] == "cancelled"


def test_cancellation_unknown_token_is_404(client, seeded):
    import uuid

    assert client.get(f"/api/reservations/cancel/{uuid.uuid4()}").status_code == 404
    assert client.post(f"/api/reservations/cancel/{uuid.uuid4()}").status_code == 404


def test_availability_simulates_reassignment_but_get_persists_nothing(client, seeded):
    evening = next_weekday(1)
    # two movable party-2 reservations occupy Enclave-1 tables 3 and 4 at 17:30
    make_reservation(seeded, [3], local(evening, time(17, 30)))
    make_reservation(seeded, [4], local(evening, time(17, 30)))
    rows_before = seeded.scalar(select(func.count()).select_from(ReservationTableAllocation))

    # GET availability for party 6: the 17:30 slot is bookable via a SIMULATED
    # reassignment plan — and no allocation rows changed
    payload = booking_payload(seeded, evening, party_size=6)
    slots = client.get("/api/availability", params={"date": evening.isoformat(), "party_size": 6}).json()
    slot_starts = {datetime.fromisoformat(s) for s in slots["slots"]}
    assert datetime.fromisoformat(payload["starts_at"]) in slot_starts
    assert seeded.scalar(select(func.count()).select_from(ReservationTableAllocation)) == rows_before

    # POST actually applies the plan: 201, new reservation on all of Enclave 1
    created = client.post("/api/reservations", json=payload)
    assert created.status_code == 201
    assert len(created.json()["tables"]) == 3
