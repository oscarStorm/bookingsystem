"""Ticket 10: phone validation on the public POST /api/reservations.

The same rules the customer form applies client-side (libphonenumber-js) are
enforced server-side with the `phonenumbers` port: Danish numbers are exactly
eight national digits excluding +45 (accepted as `12345678`, `12 34 56 78`
or `+45 12 34 56 78`, all normalized to `+4512345678` with the prefix applied
once); unprefixed input is interpreted as Danish; other countries must be
valid international numbers and are stored in E.164. Invalid submissions get
HTTP 400 with a phone field error and create no reservation.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database.session import get_db
from app.main import app
from app.models import Customer, Reservation
from conftest import first_slot_utc, next_weekday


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


def _payload(seeded, evening, phone):
    return {
        "name": "Jane Doe",
        "email": "jane@example.com",
        "phone": phone,
        "party_size": 2,
        "starts_at": first_slot_utc(seeded, evening).isoformat(),
    }


def _stored_phone(db) -> str | None:
    return db.scalar(select(Customer.phone))


def _assert_phone_field_error(response) -> None:
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert isinstance(detail, list), "a field-level error list, not a plain string"
    phone_errors = [e for e in detail if e.get("loc", [None])[-1] == "phone"]
    assert phone_errors, f"expected a phone field error, got: {detail}"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("12345678", "+4512345678"),
        ("12 34 56 78", "+4512345678"),
        ("+45 12 34 56 78", "+4512345678"),  # prefix applied once, not doubled
        ("+4512345678", "+4512345678"),
        ("(12) 34-56-78", "+4512345678"),
        ("+1 415 555 2671", "+14155552671"),  # valid international -> E.164
        ("+44 20 7946 0958", "+442079460958"),
    ],
)
def test_valid_phone_formats_accepted_and_normalized(client, seeded, raw, expected):
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=_payload(seeded, evening, raw))
    assert response.status_code == 201, response.json()
    assert _stored_phone(seeded) == expected


@pytest.mark.parametrize("raw", ["1234567", "123456789", "+45 123 456 7", "+45 1234 5678 9"])
def test_wrong_digit_count_rejected(client, seeded, raw):
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=_payload(seeded, evening, raw))
    _assert_phone_field_error(response)
    assert seeded.scalar(select(func.count(Reservation.id))) == 0  # no booking created


@pytest.mark.parametrize("raw", ["12a34567", "12 34 abc 78", "++4512345678", "45+12345678", ""])
def test_invalid_characters_rejected(client, seeded, raw):
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=_payload(seeded, evening, raw))
    _assert_phone_field_error(response)
    assert seeded.scalar(select(func.count(Reservation.id))) == 0


@pytest.mark.parametrize("raw", ["+1 123", "+999 123456", "+44 1", "+45 12 34 56 78 90"])
def test_invalid_international_numbers_rejected(client, seeded, raw):
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=_payload(seeded, evening, raw))
    _assert_phone_field_error(response)
    assert seeded.scalar(select(func.count(Reservation.id))) == 0


def test_unprefixed_input_is_interpreted_as_danish(client, seeded):
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=_payload(seeded, evening, "98 76 54 32"))
    assert response.status_code == 201
    assert _stored_phone(seeded) == "+4598765432"


def test_rejection_creates_no_customer_row_either(client, seeded):
    evening = next_weekday(1)
    response = client.post("/api/reservations", json=_payload(seeded, evening, "123"))
    _assert_phone_field_error(response)
    assert seeded.scalar(select(func.count(Customer.id))) == 0
