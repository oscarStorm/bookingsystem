"""Ticket 10: public GET /api/venue — the live venue configuration the
customer SPA uses instead of hardcoded sample data."""

import pytest
from fastapi.testclient import TestClient

from app.database.session import get_db
from app.main import app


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


def test_venue_returns_live_restaurant_configuration(client, seeded):
    response = client.get("/api/venue")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Demo Restaurant"
    assert body["timezone"] == "Europe/Copenhagen"
    assert body["booking_horizon_days"] == 30
    assert body["max_online_party_size"] == 6
    assert body["reservation_duration_minutes"] == 120
    # Tuesday–Sunday open 17:30–00:00 (kitchen 21:00); Monday has no row (closed)
    assert len(body["opening_hours"]) == 6
    by_day = {h["day_of_week"]: h for h in body["opening_hours"]}
    assert 0 not in by_day  # Monday closed
    assert by_day[1] == {
        "day_of_week": 1,
        "open_time": "17:30:00",
        "kitchen_close_time": "21:00:00",
        "close_time": "00:00:00",
    }
    assert set(by_day) == {1, 2, 3, 4, 5, 6}
    # contact fields are present (null when VENUE_* env vars are unset in tests)
    assert body["contact"] == {"address": None, "phone": None, "email": None}


def test_venue_404_when_restaurant_not_configured(client, db_session):
    assert client.get("/api/venue").status_code == 404


def test_venue_contact_from_environment(client, seeded, monkeypatch):
    from app.config import settings as settings_module

    monkeypatch.setenv("VENUE_ADDRESS", "Eksempelgade 12, 2200 København N")
    monkeypatch.setenv("VENUE_PHONE", "+45 33 12 34 56")
    monkeypatch.setenv("VENUE_EMAIL", "hej@demo-restaurant.example")
    settings_module.get_settings.cache_clear()
    try:
        body = client.get("/api/venue").json()
        assert body["contact"] == {
            "address": "Eksempelgade 12, 2200 København N",
            "phone": "+45 33 12 34 56",
            "email": "hej@demo-restaurant.example",
        }
    finally:
        settings_module.get_settings.cache_clear()
