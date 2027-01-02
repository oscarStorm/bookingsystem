"""HTTP seam tests for ticket 07: the staff move endpoint (atomic in-place
allocation change, ADR-0006) and staff table-notes CRUD."""

from datetime import datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.session import get_db
from app.main import app
from app.models import (
    BookingRules,
    Reservation,
    ReservationTableAllocation,
    Restaurant,
    RestaurantTable,
    StaffUser,
    TableNote,
)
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


def table_ids(db, restaurant_id):
    return {
        t.table_number: t.id
        for t in db.scalars(
            select(RestaurantTable).where(RestaurantTable.restaurant_id == restaurant_id)
        )
    }


def make_online_reservation(client, db, evening, party_size=2, slot=None):
    slot = slot or first_slot_utc(db, evening, party_size)
    response = client.post(
        "/api/reservations",
        json={
            "name": "Jane Doe",
            "email": "jane@example.com",
            "phone": "+45 12 34 56 78",
            "party_size": party_size,
            "starts_at": slot.isoformat(),
        },
    )
    assert response.status_code == 201
    return response.json(), slot


# ------------------------------------------------------------------- move


def test_move_changes_only_allocations_and_preserves_identity(client, seeded):
    evening = next_weekday(1)
    body, slot = make_online_reservation(client, seeded, evening, party_size=2)
    rid = body["id"]
    before = seeded.scalar(select(Reservation).where(Reservation.id == rid))
    before_state = (
        before.starts_at, before.ends_at, before.party_size,
        before.customer_id, before.manage_token, before.status, before.is_locked,
    )
    original_tables = allocation_table_ids(seeded, rid)
    assert original_tables  # allocated somewhere

    login(client)
    # move to the standalone 4-top (table number 1) — different from the original
    target = table_ids(seeded, 1)[1]
    if target in original_tables:
        target = table_ids(seeded, 1)[2]
    response = client.post(f"/api/admin/reservations/{rid}/move", json={"table_ids": [target]})
    assert response.status_code == 200
    after_body = response.json()
    assert [t["table_id"] for t in after_body["tables"]] == [target]

    seeded.expire_all()
    after = seeded.scalar(select(Reservation).where(Reservation.id == rid))
    # id, times, party size, customer, manage token, status, lock — all preserved
    assert after.id == rid
    assert (
        after.starts_at, after.ends_at, after.party_size,
        after.customer_id, after.manage_token, after.status, after.is_locked,
    ) == before_state
    # allocation rows: old ones gone, new one present, same protected interval
    rows = seeded.scalars(
        select(ReservationTableAllocation).where(
            ReservationTableAllocation.reservation_id == rid
        )
    ).all()
    assert [r.table_id for r in rows] == [target]
    assert rows[0].is_active is True
    assert rows[0].protected_from == before_state[0]
    assert rows[0].protected_until == before_state[1] + timedelta(minutes=15)  # buffer kept


def test_move_to_enclave_combination(client, seeded):
    evening = next_weekday(1)
    body, _ = make_online_reservation(client, seeded, evening, party_size=4)
    rid = body["id"]
    tables = table_ids(seeded, 1)
    login(client)
    # enclave 1 = tables 3,4,5 (combined capacity 6); enclave 2 = tables 6,7
    response = client.post(
        f"/api/admin/reservations/{rid}/move", json={"table_ids": [tables[3], tables[4]]}
    )
    assert response.status_code == 200
    assert sorted(t["table_id"] for t in response.json()["tables"]) == sorted(
        [tables[3], tables[4]]
    )


def test_move_rejected_for_locked_reservation(client, seeded):
    evening = next_weekday(1)
    body, _ = make_online_reservation(client, seeded, evening)
    rid = body["id"]
    tables = table_ids(seeded, 1)
    login(client)
    assert client.post(f"/api/admin/reservations/{rid}/lock").status_code == 200
    response = client.post(
        f"/api/admin/reservations/{rid}/move", json={"table_ids": [tables[1]]}
    )
    assert response.status_code == 409
    # unlock restores movability
    assert client.post(f"/api/admin/reservations/{rid}/unlock").status_code == 200
    assert (
        client.post(f"/api/admin/reservations/{rid}/move", json={"table_ids": [tables[1]]}).status_code
        == 200
    )


def test_move_rejected_for_started_reservation(client, db_session):
    from conftest import make_restaurant

    restaurant = make_restaurant(db_session, [(1, 4, None, 10)])
    make_staff(db_session, restaurant.id)
    evening = next_weekday(1)
    # a reservation that started in the past (created directly, bypassing slot rules)
    past = local(evening, time(17, 30)) - timedelta(days=7)
    r = make_reservation(db_session, [1], past, restaurant_id=restaurant.id)
    login(client)
    response = client.post(f"/api/admin/reservations/{r.id}/move", json={"table_ids": [1]})
    assert response.status_code == 409


def test_move_rejected_for_cancelled_and_unknown(client, seeded):
    evening = next_weekday(1)
    body, _ = make_online_reservation(client, seeded, evening)
    rid = body["id"]
    login(client)
    assert client.post(f"/api/admin/reservations/{rid}/cancel").status_code == 200
    assert (
        client.post(f"/api/admin/reservations/{rid}/move", json={"table_ids": [1]}).status_code
        == 409
    )
    assert client.post("/api/admin/reservations/999999/move", json={"table_ids": [1]}).status_code == 404


def test_move_rejects_invalid_targets(client, seeded):
    evening = next_weekday(1)
    body, _ = make_online_reservation(client, seeded, evening, party_size=4)
    rid = body["id"]
    tables = table_ids(seeded, 1)
    login(client)
    # unknown table
    assert (
        client.post(f"/api/admin/reservations/{rid}/move", json={"table_ids": [9999]}).status_code
        == 400
    )
    # mixed enclaves (table 3 = enclave 1, table 6 = enclave 2)
    assert (
        client.post(
            f"/api/admin/reservations/{rid}/move", json={"table_ids": [tables[3], tables[6]]}
        ).status_code
        == 400
    )
    # insufficient capacity: party of 4 onto a 2-top
    assert (
        client.post(f"/api/admin/reservations/{rid}/move", json={"table_ids": [tables[2]]}).status_code
        == 400
    )
    # empty set
    assert client.post(f"/api/admin/reservations/{rid}/move", json={"table_ids": []}).status_code == 400


def test_move_conflict_with_existing_reservation(client, db_session):
    from conftest import make_restaurant

    restaurant = make_restaurant(db_session, [(1, 4, None, 10), (2, 4, None, 20)])
    make_staff(db_session, restaurant.id)
    evening = next_weekday(1)
    slot = first_slot_utc(db_session, evening, party_size=2)
    mover = make_reservation(db_session, [1], slot, party_size=2, restaurant_id=restaurant.id)
    blocker = make_reservation(db_session, [2], slot, party_size=2, restaurant_id=restaurant.id)

    login(client)
    # table 2 is occupied for the same protected interval -> 409
    response = client.post(f"/api/admin/reservations/{mover.id}/move", json={"table_ids": [2]})
    assert response.status_code == 409
    assert allocation_table_ids(db_session, mover.id) == {1}  # unchanged
    # a later, non-overlapping time on table 2 would be fine — use another free table instead
    assert (
        client.post(f"/api/admin/reservations/{mover.id}/move", json={"table_ids": [1]}).status_code
        == 200
    )
    assert blocker.id != mover.id


def test_move_respects_max_seatings(client, db_session):
    from conftest import make_restaurant

    # two tables; table 2 already has its two seatings this evening
    restaurant = make_restaurant(
        db_session, [(1, 4, None, 10), (2, 4, None, 20)], duration_minutes=60, buffer_minutes=15
    )
    make_staff(db_session, restaurant.id)
    evening = next_weekday(1)
    make_reservation(
        db_session, [2], local(evening, time(17, 30)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,
    )
    make_reservation(
        db_session, [2], local(evening, time(18, 45)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,
    )
    mover = make_reservation(
        db_session, [1], local(evening, time(17, 30)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,
    )

    login(client)
    # table 2 at max seatings -> rejected; table 1 (its own) is fine
    assert (
        client.post(f"/api/admin/reservations/{mover.id}/move", json={"table_ids": [2]}).status_code
        == 400
    )
    assert (
        client.post(f"/api/admin/reservations/{mover.id}/move", json={"table_ids": [1]}).status_code
        == 200
    )


def test_move_scoped_to_own_restaurant(client, seeded):
    # second restaurant + staff; a reservation in restaurant 1 must be invisible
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
    evening = next_weekday(1)
    r = make_reservation(seeded, [1], local(evening, time(17, 30)), restaurant_id=1)

    login(client, email="other@restaurant.example", password="other-password")
    assert client.post(f"/api/admin/reservations/{r.id}/move", json={"table_ids": [1]}).status_code == 404


def test_move_requires_auth(client, seeded):
    evening = next_weekday(1)
    r = make_reservation(seeded, [1], local(evening, time(17, 30)))
    assert client.post(f"/api/admin/reservations/{r.id}/move", json={"table_ids": [2]}).status_code == 401


# --------------------------- evening coverage of late staff reservations


def _late_override_restaurant(db_session, with_mover=True):
    """60-min duration / 15-min buffer; table 1 has reservations at 17:30 and
    20:50 (the latter an approved staff override past the last online slot),
    table 2 is free. Mover sits at 18:45 on table 2."""
    from conftest import make_restaurant

    restaurant = make_restaurant(
        db_session, [(1, 4, None, 10), (2, 4, None, 20)], duration_minutes=60, buffer_minutes=15
    )
    make_staff(db_session, restaurant.id)
    evening = next_weekday(1)
    make_reservation(
        db_session, [1], local(evening, time(17, 30)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,
    )
    make_reservation(
        db_session, [1], local(evening, time(20, 50)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,  # staff override, past last slot
    )
    mover = None
    if with_mover:
        mover = make_reservation(
            db_session, [2], local(evening, time(18, 45)), duration_minutes=60,
            buffer_minutes=15, restaurant_id=restaurant.id,
        )
    return restaurant, evening, mover


def test_move_rejected_when_late_staff_reservation_puts_target_at_seating_limit(
    client, db_session
):
    # table 1 already has TWO seatings this evening (17:30 + the 20:50
    # override); moving the 18:45 reservation onto it would make three
    restaurant, evening, mover = _late_override_restaurant(db_session)
    login(client)
    response = client.post(f"/api/admin/reservations/{mover.id}/move", json={"table_ids": [1]})
    assert response.status_code == 400
    assert allocation_table_ids(db_session, mover.id) == {2}  # unchanged


def test_staff_create_prefers_compliant_table_despite_late_staff_reservation(
    client, db_session
):
    # table 1 is at its seating limit (17:30 + 20:50 override); table 2 is
    # free — a standard 18:45 booking for two must get table 2, no override
    restaurant, evening, _mover = _late_override_restaurant(db_session, with_mover=False)
    login(client)
    payload = {
        "source": "phone",
        "starts_at": local(evening, time(18, 45)).isoformat(),
        "party_size": 2,
        "name": "Phone Customer",
        "email": "phone@example.com",
        "phone": "+45 98 76 54 32",
    }
    response = client.post("/api/admin/reservations", json=payload)
    assert response.status_code == 201
    assert response.json()["override_reason"] is None
    assert [t["table_number"] for t in response.json()["tables"]] == [2]


def test_move_rollback_preserves_original_allocation_on_constraint_failure(
    client, db_session, db_engine, monkeypatch
):
    # mover sits on table 1 at 18:45; a blocker occupies table 2 for the exact
    # same protected interval. We hide table 2's intervals from the service's
    # evening context (simulating a missed read) so the pre-check passes and
    # the EXCLUDE constraint fires when the replacement rows are inserted —
    # the rollback must leave the original allocation intact.
    import app.services.admin as admin_mod
    from conftest import make_restaurant
    from sqlalchemy.orm import Session

    restaurant = make_restaurant(
        db_session, [(1, 4, None, 10), (2, 4, None, 20)], duration_minutes=60, buffer_minutes=15
    )
    make_staff(db_session, restaurant.id)
    tables = table_ids(db_session, restaurant.id)
    evening = next_weekday(1)
    mover = make_reservation(
        db_session, [tables[1]], local(evening, time(18, 45)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,
    )
    blocker = make_reservation(
        db_session, [tables[2]], local(evening, time(18, 45)), duration_minutes=60,
        buffer_minutes=15, restaurant_id=restaurant.id,
    )

    real_load = admin_mod.load_evening_context

    def blinded_load(db, restaurant_, rules, evening_, today=None):
        ctx = real_load(db, restaurant_, rules, evening_, today=today)
        if ctx is not None:
            ctx.protected_by_table.pop(tables[2], None)  # hide the blocker's interval
        return ctx

    monkeypatch.setattr(admin_mod, "load_evening_context", blinded_load)

    login(client)
    response = client.post(
        f"/api/admin/reservations/{mover.id}/move", json={"table_ids": [tables[2]]}
    )
    assert response.status_code == 409  # EXCLUDE violation at commit -> 409

    # independent session: the original allocation is intact and active
    with Session(bind=db_engine) as s:
        rows = s.scalars(
            select(ReservationTableAllocation).where(
                ReservationTableAllocation.reservation_id == mover.id
            )
        ).all()
        assert [r.table_id for r in rows] == [tables[1]]  # still on table 1
        assert all(r.is_active for r in rows)
        blocker_rows = s.scalars(
            select(ReservationTableAllocation).where(
                ReservationTableAllocation.reservation_id == blocker.id
            )
        ).all()
        assert [r.table_id for r in blocker_rows] == [tables[2]]
        assert all(r.is_active for r in blocker_rows)


# ------------------------------------------------------------------ notes


def test_table_notes_crud(client, seeded):
    tables = table_ids(seeded, 1)
    login(client)

    # create with expiry
    expires = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    response = client.post(
        f"/api/admin/tables/{tables[1]}/notes",
        json={"content": "Wobbly leg — check before service", "expires_at": expires},
    )
    assert response.status_code == 201
    note = response.json()
    assert note["table_id"] == tables[1]
    assert note["content"] == "Wobbly leg — check before service"
    assert note["expires_at"] is not None
    assert note["staff_id"] == 1

    # create without expiry
    response = client.post(
        f"/api/admin/tables/{tables[1]}/notes", json={"content": "Reserved for VIPs on Fridays"}
    )
    assert response.status_code == 201
    assert response.json()["expires_at"] is None

    # list
    response = client.get(f"/api/admin/tables/{tables[1]}/notes")
    assert response.status_code == 200
    notes = response.json()
    assert len(notes) == 2
    assert {n["content"] for n in notes} == {
        "Wobbly leg — check before service",
        "Reserved for VIPs on Fridays",
    }

    # delete
    note_id = notes[0]["id"]
    assert client.delete(f"/api/admin/notes/{note_id}").status_code == 204
    assert client.delete(f"/api/admin/notes/{note_id}").status_code == 404  # gone
    remaining = client.get(f"/api/admin/tables/{tables[1]}/notes").json()
    assert len(remaining) == 1


def test_table_notes_validation_and_scoping(client, seeded):
    tables = table_ids(seeded, 1)
    login(client)
    # empty content rejected by schema -> 400
    assert client.post(f"/api/admin/tables/{tables[1]}/notes", json={"content": ""}).status_code == 400
    # past expiry rejected
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    assert (
        client.post(
            f"/api/admin/tables/{tables[1]}/notes",
            json={"content": "x", "expires_at": past},
        ).status_code
        == 400
    )
    # unknown table -> 404
    assert client.post("/api/admin/tables/9999/notes", json={"content": "x"}).status_code == 404
    assert client.get("/api/admin/tables/9999/notes").status_code == 404

    # other restaurant's table is invisible
    other = Restaurant(name="Other", timezone="Europe/Copenhagen", booking_horizon_days=30)
    seeded.add(other)
    seeded.flush()
    other_table = RestaurantTable(
        restaurant_id=other.id, enclave_id=None, table_number=1, capacity=2, allocation_priority=1
    )
    seeded.add(other_table)
    seeded.commit()
    assert client.get(f"/api/admin/tables/{other_table.id}/notes").status_code == 404

    # unauthenticated -> 401
    client.post("/api/auth/logout")
    assert client.get(f"/api/admin/tables/{tables[1]}/notes").status_code == 401
    assert client.post(f"/api/admin/tables/{tables[1]}/notes", json={"content": "x"}).status_code == 401


def test_table_notes_never_affect_availability(client, seeded):
    evening = next_weekday(1)
    before = available_slots(seeded, get_restaurant(seeded), get_rules(seeded), evening, 2)
    tables = table_ids(seeded, 1)
    login(client)
    for number in (1, 2, 3):
        assert (
            client.post(
                f"/api/admin/tables/{tables[number]}/notes", json={"content": "do not seat"}
            ).status_code
            == 201
        )
    after = available_slots(seeded, get_restaurant(seeded), get_rules(seeded), evening, 2)
    assert before == after  # identical bookable slots with notes present
    # and the notes exist
    for number in (1, 2, 3):
        assert len(client.get(f"/api/admin/tables/{tables[number]}/notes").json()) == 1
