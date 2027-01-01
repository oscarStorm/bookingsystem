"""HTTP seam tests for GET /api/availability?date&party_size (ticket 03).
The app's get_db dependency is overridden to yield the per-test db_session.
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.session import get_db
from app.main import app
from app.models import RestaurantTable
from conftest import TZ, UTC, local, make_reservation, next_weekday

TZ = ZoneInfo("Europe/Copenhagen")  # re-exported for readability in assertions


@pytest.fixture()
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_availability_returns_sorted_utc_slots(client, seeded):
    day = next_weekday(1)  # Tuesday (Monday is closed in the seed)
    response = client.get("/api/availability", params={"date": day.isoformat(), "party_size": 4})
    assert response.status_code == 200
    body = response.json()
    assert body["date"] == day.isoformat()
    assert body["party_size"] == 4
    assert body["timezone"] == "Europe/Copenhagen"
    slots = [datetime.fromisoformat(s) for s in body["slots"]]
    assert len(slots) == 8
    assert slots == sorted(slots)
    assert slots[0] == datetime.combine(day, time(17, 30), tzinfo=TZ).astimezone(UTC)
    assert slots[-1] == datetime.combine(day, time(20, 30), tzinfo=TZ).astimezone(UTC)


def test_closed_monday_and_beyond_horizon_return_empty_slots(client, seeded):
    today = datetime.now(TZ).date()
    monday = next_weekday(0)
    beyond = today + timedelta(days=31)
    for day in (monday, beyond):
        response = client.get("/api/availability", params={"date": day.isoformat(), "party_size": 2})
        assert response.status_code == 200
        assert response.json()["slots"] == []


def test_party_too_large_for_any_combination_returns_empty(client, seeded):
    day = next_weekday(1)
    response = client.get("/api/availability", params={"date": day.isoformat(), "party_size": 7})
    assert response.status_code == 200
    assert response.json()["slots"] == []


def test_party_of_six_is_available_via_enclave_combination(client, seeded):
    day = next_weekday(1)
    response = client.get("/api/availability", params={"date": day.isoformat(), "party_size": 6})
    assert response.status_code == 200
    assert len(response.json()["slots"]) == 8


def test_existing_reservation_shrinks_availability_over_http(client, seeded):
    evening = next_weekday(1)
    start_utc = local(evening, time(17, 30)).astimezone(UTC)
    table3 = seeded.scalar(select(RestaurantTable).where(RestaurantTable.table_number == 3))
    make_reservation(seeded, [table3.id], local(evening, time(17, 30)), is_locked=True)

    response = client.get("/api/availability", params={"date": evening.isoformat(), "party_size": 6})
    assert response.status_code == 200
    slots = [datetime.fromisoformat(s) for s in response.json()["slots"]]
    # party 6 needs all of Enclave 1; the 17:30 reservation blocks the first window
    assert start_utc not in slots
    assert len(slots) == 4


def test_invalid_params_are_400(client, seeded):
    # the API contract maps request-validation failures to 400 with field errors
    day = next_weekday(1)
    assert client.get("/api/availability", params={"date": day.isoformat(), "party_size": 0}).status_code == 400
    assert client.get("/api/availability", params={"date": "not-a-date", "party_size": 2}).status_code == 400
    assert client.get("/api/availability", params={"party_size": 2}).status_code == 400
    assert client.get("/api/availability", params={"date": day.isoformat()}).status_code == 400


def test_no_restaurant_configured_is_404(client, db_session):
    response = client.get(
        "/api/availability", params={"date": next_weekday(1).isoformat(), "party_size": 2}
    )
    assert response.status_code == 404
