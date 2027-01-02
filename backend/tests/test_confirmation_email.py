"""HTTP seam tests for ticket 08 (ADR-0008): exactly one confirmation email
per online reservation, sent post-commit via Resend; email_sent_at records
provider acceptance; failure never blocks the booking; the email contains the
reservation details and cancellation link but never the customer note."""

import threading
from datetime import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config.settings import Settings
from app.database.session import get_db
from app.main import app
from app.models import Reservation
import app.services.email as email_mod
from app.services.email import send_confirmation_if_due
from conftest import first_slot_utc, local, next_weekday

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


@pytest.fixture()
def sent_emails(monkeypatch):
    """Capture Resend API calls instead of performing HTTP; enable the API key."""
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            return None

    def fake_post(url, headers=None, json=None, timeout=None):
        assert url == email_mod.RESEND_API_URL
        assert headers["Authorization"] == "Bearer re_test_key"
        calls.append(json)
        return FakeResponse()

    monkeypatch.setattr(email_mod.httpx, "post", fake_post)
    monkeypatch.setattr(
        email_mod,
        "get_settings",
        lambda: Settings(
            environment="test",
            database_url="postgresql://u:p@localhost/db",
            secret_key="s",
            resend_api_key="re_test_key",
        ),
    )
    return calls


def booking_payload(db, evening, **overrides):
    slot = first_slot_utc(db, evening, party_size=2)
    payload = {
        "name": "Jane Doe",
        "email": "jane@example.com",
        "phone": "+45 12 34 56 78",
        "party_size": 2,
        "starts_at": slot.isoformat(),
        "customer_note": "allergic to nuts — please tell the kitchen",
    }
    payload.update(overrides)
    return payload


def test_online_booking_sends_one_email_and_sets_email_sent_at(client, seeded, sent_emails):
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=booking_payload(seeded, evening))
    assert response.status_code == 201
    body = response.json()
    # on-screen confirmation always shows the cancellation link
    assert body["cancellation_link"].endswith(f"/api/reservations/cancel/{body['manage_token']}")

    # exactly one email, post-commit, and email_sent_at recorded
    assert len(sent_emails) == 1
    assert seeded.scalar(
        select(Reservation.email_sent_at).where(Reservation.id == body["id"])
    ) is not None

    mail = sent_emails[0]
    assert mail["to"] == ["jane@example.com"]
    # reservation details + cancellation link are in the body
    assert "Demo Restaurant" in mail["subject"]
    link = f"http://testserver/api/reservations/cancel/{body['manage_token']}"
    assert link in mail["text"] and link in mail["html"]
    assert "Jane Doe" in mail["text"]
    assert "Party size: 2" in mail["text"]
    # the customer note (sensitive) is never included
    assert "allergic" not in mail["text"] and "allergic" not in mail["html"]
    assert "nuts" not in mail["text"] and "nuts" not in mail["html"]


def test_resend_attempt_is_a_noop(client, seeded, sent_emails):
    evening = next_weekday(1)
    body = client.post("/api/reservations", json=booking_payload(seeded, evening)).json()
    assert len(sent_emails) == 1
    # a resend attempt is a no-op: no second email, email_sent_at unchanged
    assert send_confirmation_if_due(seeded, body["id"], "http://testserver/") is False
    assert len(sent_emails) == 1


def test_concurrent_sends_email_exactly_once(db_session, db_engine, seeded, sent_emails, monkeypatch):
    evening = next_weekday(1)
    body = client_post_reservation(db_session, evening)
    rid = body["id"]
    results = []

    def worker():
        from sqlalchemy.orm import Session

        with Session(bind=db_engine) as s:
            results.append(send_confirmation_if_due(s, rid, "http://testserver/"))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert results.count(True) == 1
    assert len(sent_emails) == 1


def client_post_reservation(db, evening):
    # create via the service directly (the API path is covered above)
    from app.services.booking import create_reservation

    slot = first_slot_utc(db, evening, party_size=2)
    result = create_reservation(
        db,
        name="Jane Doe",
        email="jane@example.com",
        phone="+45 12 34 56 78",
        party_size=2,
        starts_at=slot,
    )
    return {"id": result.id, "manage_token": result.manage_token}


def test_email_failure_never_blocks_booking(client, seeded, monkeypatch):
    def failing_post(url, headers=None, json=None, timeout=None):
        raise email_mod.httpx.HTTPError("provider down")

    monkeypatch.setattr(email_mod.httpx, "post", failing_post)
    monkeypatch.setattr(
        email_mod,
        "get_settings",
        lambda: Settings(
            environment="test",
            database_url="postgresql://u:p@localhost/db",
            secret_key="s",
            resend_api_key="re_test_key",
        ),
    )
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=booking_payload(seeded, evening))
    assert response.status_code == 201  # booking succeeds
    body = response.json()
    assert body["cancellation_link"]  # link still shown on screen
    # nothing recorded as sent
    assert seeded.scalar(
        select(Reservation.email_sent_at).where(Reservation.id == body["id"])
    ) is None


def test_no_api_key_means_no_email_but_booking_works(client, seeded):
    # default test settings have resend_api_key=None
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=booking_payload(seeded, evening))
    assert response.status_code == 201
    body = response.json()
    assert body["cancellation_link"]
    assert seeded.scalar(
        select(Reservation.email_sent_at).where(Reservation.id == body["id"])
    ) is None


def test_email_html_escapes_customer_name(client, seeded, sent_emails):
    evening = next_weekday(1)
    payload = booking_payload(seeded, evening, name="<script>alert(1)</script>")
    response = client.post("/api/reservations", json=payload)
    assert response.status_code == 201
    assert len(sent_emails) == 1
    mail = sent_emails[0]
    assert "<script>" not in mail["html"]
    assert "&lt;script&gt;" in mail["html"]
    assert "<script>" in mail["text"]  # plain-text body is safe as-is


def test_staff_created_reservation_gets_no_email(client, seeded, sent_emails):
    evening = next_weekday(1)
    client.post("/api/auth/login", json={"email": "admin@demo-restaurant.example", "password": ADMIN_PASSWORD})
    response = client.post(
        "/api/admin/reservations",
        json={
            "source": "phone",
            "starts_at": local(evening, time(17, 30)).isoformat(),
            "party_size": 2,
            "name": "Phone Customer",
            "email": "phone@example.com",
            "phone": "+45 98 76 54 32",
        },
    )
    assert response.status_code == 201
    assert sent_emails == []  # no manage token -> no confirmation email
