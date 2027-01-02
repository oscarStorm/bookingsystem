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
    # table/allocation details are never exposed (reassignment may change them)
    assert "table" not in mail["text"].lower()
    assert "table" not in mail["html"].lower()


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


# ------------------------------------------------- hardening (ticket 08)


class FakeResendProvider:
    """Simulates Resend incl. Idempotency-Key deduplication: an accepted key
    is only ever accepted once; a replayed key returns the cached response."""

    def __init__(self):
        self.requests = []  # (idempotency_key, payload)
        self.accepted_keys = set()
        self.lose_first_response = False

    def post(self, url, headers=None, json=None, timeout=None):
        key = headers.get("Idempotency-Key")
        self.requests.append((key, json))
        if key in self.accepted_keys:
            return FakeResponse()  # deduplicated replay: no new send
        self.accepted_keys.add(key)

        class _Resp(FakeResponse):
            def raise_for_status(self):
                if provider.lose_first_response:
                    provider.lose_first_response = False
                    raise email_mod.httpx.HTTPError("response lost after acceptance")
                return None

        provider = self
        return _Resp()


class FakeResponse:
    def raise_for_status(self):
        return None


def _patch_email_settings(monkeypatch, provider, environment="test", public_base_url=None):
    monkeypatch.setattr(email_mod.httpx, "post", provider.post)
    settings = Settings(
        environment=environment,  # type: ignore[arg-type]
        database_url="postgresql://u:p@localhost/db",
        secret_key="s",
        resend_api_key="re_test_key",
        public_base_url=public_base_url,
    )
    monkeypatch.setattr(email_mod, "get_settings", lambda: settings)
    import app.api.reservations as reservations_mod

    monkeypatch.setattr(reservations_mod, "get_settings", lambda: settings)
    return settings


def test_idempotency_key_dedupes_lost_response_retry(db_session, seeded, monkeypatch):
    provider = FakeResendProvider()
    provider.lose_first_response = True  # accepted, but the HTTP response is lost
    _patch_email_settings(monkeypatch, provider)

    evening = next_weekday(1)
    body = client_post_reservation(db_session, evening)
    rid = body["id"]

    # first attempt: provider accepts, response lost -> rollback, nothing marked
    assert send_confirmation_if_due(db_session, rid, "http://testserver/") is False
    assert seeded.scalar(select(Reservation.email_sent_at).where(Reservation.id == rid)) is None
    # retry with the same reservation: same Idempotency-Key -> provider dedupes
    assert send_confirmation_if_due(db_session, rid, "http://testserver/") is True

    assert len(provider.requests) == 2
    assert provider.requests[0][0] == provider.requests[1][0] == f"reservation-{rid}-confirmation"
    assert len(provider.accepted_keys) == 1  # the provider accepted exactly one email
    assert seeded.scalar(select(Reservation.email_sent_at).where(Reservation.id == rid)) is not None


def test_production_requires_trusted_https_public_base_url(client, seeded, monkeypatch):
    provider = FakeResendProvider()
    # production WITHOUT PUBLIC_BASE_URL: booking succeeds, but no email is sent
    _patch_email_settings(monkeypatch, provider, environment="production", public_base_url=None)
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=booking_payload(seeded, evening))
    assert response.status_code == 201
    assert response.json()["cancellation_link"]
    assert provider.requests == []
    rid = response.json()["id"]
    assert seeded.scalar(select(Reservation.email_sent_at).where(Reservation.id == rid)) is None


def test_production_uses_configured_https_public_base_url(client, seeded, monkeypatch):
    provider = FakeResendProvider()
    _patch_email_settings(
        monkeypatch, provider, environment="production", public_base_url="https://demo.example.com"
    )
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=booking_payload(seeded, evening))
    assert response.status_code == 201
    rid = response.json()["id"]
    token = response.json()["manage_token"]
    assert len(provider.requests) == 1
    mail = provider.requests[0][1]
    # the link uses the trusted configured base, not the incoming request host
    assert f"https://demo.example.com/api/reservations/cancel/{token}" in mail["text"]
    assert "testserver" not in mail["text"] and "testserver" not in mail["html"]
    assert seeded.scalar(select(Reservation.email_sent_at).where(Reservation.id == rid)) is not None


def test_production_rejects_non_https_public_base_url(client, seeded, monkeypatch):
    provider = FakeResendProvider()
    # production with a plain-HTTP PUBLIC_BASE_URL: no email, booking still 201
    _patch_email_settings(
        monkeypatch, provider, environment="production", public_base_url="http://demo.example.com"
    )
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=booking_payload(seeded, evening))
    assert response.status_code == 201
    assert response.json()["cancellation_link"]
    assert provider.requests == []
    rid = response.json()["id"]
    assert seeded.scalar(select(Reservation.email_sent_at).where(Reservation.id == rid)) is None


def test_background_task_failure_does_not_affect_booking_response(client, seeded, monkeypatch):
    # the email runs in a background task with its own session; even if it blows
    # up, the customer-facing 201 + cancellation link are unaffected
    def boom(db, reservation_id, base_url):
        raise RuntimeError("email subsystem exploded")

    # the background task catches everything from the send step
    monkeypatch.setattr(email_mod, "send_confirmation_if_due", boom)
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=booking_payload(seeded, evening))
    assert response.status_code == 201
    assert response.json()["cancellation_link"]


def test_background_email_does_not_block_concurrent_booking(db_session, db_engine, seeded, monkeypatch):
    """Regression: the confirmation email must not hold a reservation ROW lock
    across the Resend HTTP call — the booking path locks all of the evening's
    reservation rows FOR UPDATE, so a row lock would block other customers'
    reservations for the same evening (LockNotAvailable). Sender coordination
    uses a per-reservation advisory lock instead."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.services.booking import create_reservation

    evening = next_weekday(1)
    first = client_post_reservation(db_session, evening)
    rid = first["id"]

    provider_started = threading.Event()
    release_provider = threading.Event()
    sent = []

    class _Resp:
        def raise_for_status(self):
            return None

    def paused_post(url, headers=None, json=None, timeout=None):
        provider_started.set()
        assert release_provider.wait(timeout=30)
        sent.append(json)
        return _Resp()

    monkeypatch.setattr(email_mod.httpx, "post", paused_post)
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

    outcomes = []

    def send_email():
        with Session(bind=db_engine) as s:
            outcomes.append(send_confirmation_if_due(s, rid, "http://testserver/"))

    thread = threading.Thread(target=send_email)
    thread.start()
    assert provider_started.wait(timeout=30)  # the Resend call is now in flight

    # a second valid reservation for the SAME evening, from an independent
    # session, must complete while the provider is still paused (lock timeout
    # guards against the old row-lock behaviour failing this test)
    slot = first_slot_utc(db_session, evening, party_size=2)
    with Session(bind=db_engine) as s:
        s.execute(text("SET LOCAL lock_timeout = '5s'"))
        second = create_reservation(
            s,
            name="Other Customer",
            email="other@example.com",
            phone="+45 55 66 77 88",
            party_size=2,
            starts_at=slot,
        )
    assert second.id != rid

    release_provider.set()
    thread.join(timeout=30)
    assert outcomes == [True]
    assert len(sent) == 1
    assert db_session.scalar(
        select(Reservation.email_sent_at).where(Reservation.id == rid)
    ) is not None
