"""Contract coverage for the order endpoints (changes 4.1–4.2; tests first — Principle II).

Pinned at the HTTP boundary against `specs/order-lifecycle/` and the change's
design:

* `POST /api/orders` with `{channel, lines}` answers 201 with the order row —
  channel, `received` state, submitting clerk, snapshot lines, empty event log,
  and the charged total at the seeded prices (2 plates of Crêpe Classique at
  3.00 = "6.00") — and repeated dishes stay separate lines, the intake the
  service records (D4/D7);
* `GET /api/orders` answers newest-first, filtered by `channel` and `status`,
  an empty filter value leaving that side open; `GET /api/orders/{id}` answers
  the order the intake wrote, and an unknown id is 404;
* `GET /api/orders/open` answers the clerk's open order by account — the
  restore read of 4.2 — and is a 404 when the clerk has none;
* `POST /api/orders/{id}/transition` moves one step along the forward path and
  appends exactly one event (D2); a skipped state names the one allowed step,
  and `paid`/`cancelled` are refused as targets — settlement's and
  cancellation's operations;
* `POST /api/orders/{id}/cancel` requires the reason and gates by role and
  state: a clerk cancels only before `fired`, a manager only before `handed_off`
  (3.4);
* `POST /api/orders/{id}/comp` is a manager operation comping one line
  (`order_line_id`) or the whole order (3.5, D5): the event carries the comped
  scope and amount, the answered order's charged total has dropped, and a comp
  is refused once the order is paid;
* `POST /api/orders/{id}/settle` answers the `Sale` the settlement wrote (D1):
  the charged amount carries any comps, `uber_eats` settles as PLATFORM without
  a method, and every other channel must name one of its methods (3.6, D5);
* every refusal uses the shared envelope — 400 `VALIDATION_ERROR` naming the
  offending value or field, 404 `NOT_FOUND`, 401 `UNAUTHORIZED` — and a refused
  operation leaves nothing observable behind: the order list and the order's own
  state are unchanged (conformance #3).

Every assertion is made over HTTP only (Principle III).
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
MANAGER_LOGIN = "boss"
MANAGER_PASSWORD = "manager-demo-password"

MONEY_RE = re.compile(r"^\d+\.\d{2}$")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
CHANNELS = {"whatsapp", "uber_eats", "counter"}
STATUSES = {"received", "accepted", "fired", "ready", "handed_off", "paid", "closed", "cancelled"}


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "orders-contract-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture (Crêpe Classique at 3.00/plate).

    The seeded account carries the model's default role — a clerk (D3) — so
    these tests exercise the clerk side of every permission gate.
    """
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def add_manager(db_path: Path, login_name: str, password: str) -> None:
    """A staff account with the manager role (D3), written straight to the database.

    No API path creates accounts — there is no user-management endpoint — and
    the manager gates (comping, cancelling at or after `fired`) must be
    testable, so the test writes the row the 1.3 migration backfills existing
    accounts with.
    """
    from app.db import build_engine, session_factory
    from app.models import create_schema
    from app.models.user import User, UserRole, hash_password

    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            session.add(
                User(
                    login_name=login_name,
                    display_name="Manager",
                    password_hash=hash_password(password),
                    role=UserRole.MANAGER,
                )
            )
            session.commit()
    finally:
        engine.dispose()


@pytest.fixture()
def manager_session(db_path, client) -> TestClient:
    """A logged-in client with the manager role: the gate for comping and for
    cancelling at or after `fired`. Never mixed with `session` in one test —
    the login overwrites the cookie of the same client."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": MANAGER_LOGIN, "password": MANAGER_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"manager account login failed: {login.status_code} {login.text}"
    return client


def envelope(response, code: str) -> dict:
    """Every refused request is `{"error": {"code", "message", "details"}}` at its status."""
    status = {"VALIDATION_ERROR": 400, "NOT_FOUND": 404, "UNAUTHORIZED": 401}[code]
    assert response.status_code == status, f"expected {status} for {code}, got {response.status_code}: {response.text}"
    body = response.json()
    assert set(body) == {"error"}, f"refusal is not the envelope: {body}"
    assert body["error"]["code"] == code, f"expected {code}: {body}"
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert isinstance(body["error"]["details"], list)
    return body


def recipe_id(client: TestClient, name: str) -> int:
    """The seeded dish's id, read from the recipe catalog the API already serves."""
    rows = client.get("/api/recipes").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded dish {name!r} missing from the catalog"
    return by_name[name]["id"]


def add_versionless_recipe(db_path: Path, name: str) -> int:
    """A dish with no saved version, written straight to the database.

    No API path can produce this state (every `POST /api/recipes` writes version 1
    in the same transaction), but the row shape exists and the intake path must
    refuse it — an order cannot pin a version that was never saved.
    """
    from app.db import build_engine, session_factory
    from app.models import create_schema
    from app.models.recipe import Recipe

    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            recipe = Recipe(name=name)
            session.add(recipe)
            session.commit()
            return recipe.id
    finally:
        engine.dispose()


def intake(client: TestClient, channel: str = "whatsapp", *, plates: int = 1, lines: list | None = None) -> dict:
    """One intake over the seeded dish (Crêpe Classique at 3.00/plate)."""
    crepe = recipe_id(client, "Crêpe Classique")
    response = client.post(
        "/api/orders",
        json={"channel": channel, "lines": lines if lines is not None else [{"recipe_id": crepe, "plates": plates}]},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def transition(client: TestClient, order_id: int, to_status: str) -> dict:
    """One allowed step along the forward path; asserts the 200 and returns the order row."""
    response = client.post(f"/api/orders/{order_id}/transition", json={"to_status": to_status}, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.json()


def walk_to_handed_off(client: TestClient, order: dict) -> dict:
    """Move an order one step at a time to `handed_off` — the one state from
    which settlement happens (3.6)."""
    for target in ("accepted", "fired", "ready", "handed_off"):
        order = transition(client, order["id"], target)
    return order


def settle(client: TestClient, order_id: int, payment_method: str) -> dict:
    """Settle an order; asserts the 201 and returns the sale row."""
    response = client.post(f"/api/orders/{order_id}/settle", json={"payment_method": payment_method}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


class TestPostOrders:
    def test_records_an_intake_in_received_with_its_channel(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/orders",
            json={"channel": "whatsapp", "lines": [{"recipe_id": crepe, "plates": 2}]},
            headers=ORIGIN,
        )
        assert response.status_code == 201, response.text
        order = response.json()
        assert order["id"] >= 1
        assert order["channel"] == "whatsapp"
        assert order["status"] == "received"
        assert order["user"]["login_name"] == DEMO_LOGIN
        assert TIMESTAMP_RE.match(order["created_at"])
        assert order["charged_total"] == "6.00"
        assert MONEY_RE.match(order["charged_total"])
        assert order["events"] == []  # intake appends no event (D2)
        assert len(order["lines"]) == 1
        line = order["lines"][0]
        assert line["id"] >= 1
        assert line["recipe_id"] == crepe
        assert line["recipe_name"] == "Crêpe Classique"
        assert line["plates"] == 2
        assert line["unit_price"] == "3.00"
        assert line["line_total"] == "6.00"
        assert line["version"] >= 1

    def test_repeated_dishes_stay_separate_lines(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        order = intake(
            session,
            lines=[{"recipe_id": crepe, "plates": 2}, {"recipe_id": crepe, "plates": 1}],
        )
        # Unlike a recorded sale, an intake keeps the dish the customer named
        # twice: two lines, the total the sum of them.
        assert len(order["lines"]) == 2
        assert [line["plates"] for line in order["lines"]] == [2, 1]
        assert order["charged_total"] == "9.00"

    def test_refuses_an_unknown_channel_naming_the_allowed_set(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/orders",
            json={"channel": "telegram", "lines": [{"recipe_id": crepe, "plates": 1}]},
            headers=ORIGIN,
        )
        body = envelope(response, "VALIDATION_ERROR")
        assert all(channel in body["error"]["message"] for channel in CHANNELS)
        assert session.get("/api/orders").json() == []  # conformance #3

    def test_refuses_an_empty_order(self, session):
        response = session.post("/api/orders", json={"channel": "whatsapp", "lines": []}, headers=ORIGIN)
        envelope(response, "VALIDATION_ERROR")

    def test_refuses_a_malformed_line(self, session):
        response = session.post(
            "/api/orders", json={"channel": "whatsapp", "lines": [{"recipe_id": 1}]}, headers=ORIGIN
        )
        envelope(response, "VALIDATION_ERROR")

    @pytest.mark.parametrize("plates", [0, -2, 1.5, True])
    def test_refuses_a_plate_count_that_is_not_a_whole_number_at_least_one(self, session, plates):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/orders",
            json={"channel": "whatsapp", "lines": [{"recipe_id": crepe, "plates": plates}]},
            headers=ORIGIN,
        )
        envelope(response, "VALIDATION_ERROR")

    def test_refuses_an_unknown_dish_without_writing(self, session):
        response = session.post(
            "/api/orders",
            json={"channel": "whatsapp", "lines": [{"recipe_id": 9999, "plates": 1}]},
            headers=ORIGIN,
        )
        envelope(response, "NOT_FOUND")
        assert session.get("/api/orders").json() == []

    def test_refuses_a_dish_with_no_saved_version(self, session, db_path):
        orphan = add_versionless_recipe(db_path, "Not costed yet")
        response = session.post(
            "/api/orders",
            json={"channel": "whatsapp", "lines": [{"recipe_id": orphan, "plates": 1}]},
            headers=ORIGIN,
        )
        envelope(response, "NOT_FOUND")

    def test_refuses_unknown_payload_fields(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/orders",
            json={"channel": "whatsapp", "lines": [{"recipe_id": crepe, "plates": 1}], "tip": 5},
            headers=ORIGIN,
        )
        body = envelope(response, "VALIDATION_ERROR")
        assert "tip" in body["error"]["message"]

    def test_requires_a_session(self, client):
        response = client.post(
            "/api/orders", json={"channel": "whatsapp", "lines": [{"recipe_id": 1, "plates": 1}]}, headers=ORIGIN
        )
        envelope(response, "UNAUTHORIZED")

    def test_requires_the_matching_origin(self, session):
        crepe = recipe_id(session, "Crêpe Classique")
        response = session.post(
            "/api/orders",
            json={"channel": "whatsapp", "lines": [{"recipe_id": crepe, "plates": 1}]},
            headers={"Origin": "http://evil.example"},
        )
        envelope(response, "UNAUTHORIZED")


class TestGetOrders:
    def test_list_is_newest_first(self, session):
        first = intake(session, channel="whatsapp")
        second = intake(session, channel="counter")
        rows = session.get("/api/orders").json()
        assert [row["id"] for row in rows] == [second["id"], first["id"]]

    def test_filters_by_channel(self, session):
        whatsapp = intake(session, channel="whatsapp")
        uber = intake(session, channel="uber_eats")
        intake(session, channel="counter")
        rows = session.get("/api/orders", params={"channel": "uber_eats"}).json()
        assert [row["id"] for row in rows] == [uber["id"]]
        assert all(row["channel"] == "uber_eats" for row in rows)
        assert whatsapp["id"] not in [row["id"] for row in rows]

    def test_filters_by_state(self, session):
        open_order = intake(session)
        fired = intake(session)
        transition(session, fired["id"], "accepted")
        transition(session, fired["id"], "fired")
        rows = session.get("/api/orders", params={"status": "fired"}).json()
        assert [row["id"] for row in rows] == [fired["id"]]
        assert open_order["id"] not in [row["id"] for row in rows]

    def test_combines_the_channel_and_state_filters(self, session):
        intake(session, channel="counter")
        uber = intake(session, channel="uber_eats")
        rows = session.get("/api/orders", params={"channel": "uber_eats", "status": "received"}).json()
        assert [row["id"] for row in rows] == [uber["id"]]
        # The same order under a state it is not in is absent, not an error.
        assert session.get("/api/orders", params={"channel": "uber_eats", "status": "fired"}).json() == []

    def test_an_empty_filter_value_leaves_that_side_open(self, session):
        intake(session, channel="whatsapp")
        intake(session, channel="counter")
        rows = session.get("/api/orders", params={"channel": "", "status": ""}).json()
        assert len(rows) == 2

    def test_refuses_an_unknown_channel_filter(self, session):
        body = envelope(session.get("/api/orders", params={"channel": "telegram"}), "VALIDATION_ERROR")
        assert all(channel in body["error"]["message"] for channel in CHANNELS)

    def test_refuses_an_unknown_state_filter(self, session):
        body = envelope(session.get("/api/orders", params={"status": "teleported"}), "VALIDATION_ERROR")
        assert all(state in body["error"]["message"] for state in STATUSES)

    def test_requires_a_session(self, client):
        envelope(client.get("/api/orders"), "UNAUTHORIZED")


class TestGetOrder:
    def test_reads_one_order_by_id(self, session):
        order = intake(session)
        response = session.get(f"/api/orders/{order['id']}")
        assert response.status_code == 200
        assert response.json() == order

    def test_unknown_order_is_404(self, session):
        envelope(session.get("/api/orders/4242"), "NOT_FOUND")

    def test_requires_a_session(self, client):
        envelope(client.get("/api/orders/1"), "UNAUTHORIZED")


class TestOpenOrder:
    """`GET /api/orders/open` — the intake screen's restore read (4.2):
    the clerk's open order by account, the same order row every other
    read answers, and a 404 when the clerk has none."""

    def test_answers_the_open_order_as_the_same_order_row(self, session):
        order = intake(session, plates=2)
        response = session.get("/api/orders/open")
        assert response.status_code == 200, response.text
        assert response.json() == order, "the restore read answers the same renderer every read uses"

    def test_a_clerk_with_no_open_order_is_404(self, session):
        envelope(session.get("/api/orders/open"), "NOT_FOUND")

    def test_an_order_outside_the_edit_window_is_no_longer_open(self, session):
        order = intake(session)
        transition(session, order["id"], "accepted")
        transition(session, order["id"], "fired")
        envelope(session.get("/api/orders/open"), "NOT_FOUND")

    def test_a_cancelled_order_is_not_open(self, session):
        order = intake(session)
        cancelled = session.post(
            f"/api/orders/{order['id']}/cancel",
            json={"reason": "the customer called it off"},
            headers=ORIGIN,
        )
        assert cancelled.status_code == 200, cancelled.text
        envelope(session.get("/api/orders/open"), "NOT_FOUND")

    def test_requires_a_session(self, client):
        envelope(client.get("/api/orders/open"), "UNAUTHORIZED")


class TestTransition:
    def test_moves_one_step_and_records_the_event(self, session):
        order = intake(session)
        moved = transition(session, order["id"], "accepted")
        assert moved["status"] == "accepted"
        assert len(moved["events"]) == 1
        event = moved["events"][0]
        assert event["from_status"] == "received"
        assert event["to_status"] == "accepted"
        assert event["actor"]["login_name"] == DEMO_LOGIN
        assert event["reason"] is None
        assert event["comp_order_line_id"] is None
        assert event["comp_amount"] is None
        assert TIMESTAMP_RE.match(event["created_at"])

    def test_walks_the_forward_path_one_step_at_a_time(self, session):
        order = intake(session)
        for target in ("accepted", "fired", "ready", "handed_off"):
            order = transition(session, order["id"], target)
            assert order["status"] == target
        assert len(order["events"]) == 4

    def test_refuses_a_skipped_state(self, session):
        order = intake(session)
        body = envelope(
            session.post(f"/api/orders/{order['id']}/transition", json={"to_status": "fired"}, headers=ORIGIN),
            "VALIDATION_ERROR",
        )
        assert "accepted" in body["error"]["message"]  # the one allowed step is named
        again = session.get(f"/api/orders/{order['id']}").json()
        assert again["status"] == "received"
        assert again["events"] == []  # conformance #3

    def test_refuses_paid_as_a_transition_target(self, session):
        order = walk_to_handed_off(session, intake(session))
        body = envelope(
            session.post(f"/api/orders/{order['id']}/transition", json={"to_status": "paid"}, headers=ORIGIN),
            "VALIDATION_ERROR",
        )
        assert "settle" in body["error"]["message"]
        assert session.get(f"/api/orders/{order['id']}").json()["status"] == "handed_off"

    def test_refuses_cancelled_as_a_transition_target(self, session):
        order = intake(session)
        body = envelope(
            session.post(f"/api/orders/{order['id']}/transition", json={"to_status": "cancelled"}, headers=ORIGIN),
            "VALIDATION_ERROR",
        )
        assert "cancel" in body["error"]["message"]
        assert session.get(f"/api/orders/{order['id']}").json()["status"] == "received"

    def test_refuses_a_target_that_is_not_a_state(self, session):
        order = intake(session)
        body = envelope(
            session.post(f"/api/orders/{order['id']}/transition", json={"to_status": "teleported"}, headers=ORIGIN),
            "VALIDATION_ERROR",
        )
        assert all(state in body["error"]["message"] for state in STATUSES)

    def test_refuses_an_unknown_order(self, session):
        envelope(
            session.post("/api/orders/4242/transition", json={"to_status": "accepted"}, headers=ORIGIN),
            "NOT_FOUND",
        )

    def test_refuses_unknown_payload_fields(self, session):
        order = intake(session)
        body = envelope(
            session.post(
                f"/api/orders/{order['id']}/transition", json={"to_status": "accepted", "note": "hi"}, headers=ORIGIN
            ),
            "VALIDATION_ERROR",
        )
        assert "note" in body["error"]["message"]

    def test_requires_a_session(self, client):
        envelope(client.post("/api/orders/1/transition", json={"to_status": "accepted"}, headers=ORIGIN), "UNAUTHORIZED")


class TestCancel:
    def test_a_clerk_cancels_before_firing(self, session):
        order = intake(session)
        response = session.post(
            f"/api/orders/{order['id']}/cancel", json={"reason": "customer changed their mind"}, headers=ORIGIN
        )
        assert response.status_code == 200, response.text
        cancelled = response.json()
        assert cancelled["status"] == "cancelled"
        assert len(cancelled["events"]) == 1
        event = cancelled["events"][0]
        assert event["from_status"] == "received"
        assert event["to_status"] == "cancelled"
        assert event["reason"] == "customer changed their mind"
        assert event["actor"]["login_name"] == DEMO_LOGIN

    def test_a_clerk_cancels_an_accepted_order(self, session):
        order = intake(session)
        transition(session, order["id"], "accepted")
        response = session.post(f"/api/orders/{order['id']}/cancel", json={"reason": "duplicate order"}, headers=ORIGIN)
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "cancelled"

    def test_a_clerk_cannot_cancel_after_firing(self, session):
        order = intake(session)
        transition(session, order["id"], "accepted")
        transition(session, order["id"], "fired")
        response = session.post(f"/api/orders/{order['id']}/cancel", json={"reason": "kitchen refuses"}, headers=ORIGIN)
        envelope(response, "VALIDATION_ERROR")
        assert session.get(f"/api/orders/{order['id']}").json()["status"] == "fired"  # conformance #3

    def test_a_manager_cancels_after_firing(self, manager_session):
        order = intake(manager_session)
        transition(manager_session, order["id"], "accepted")
        transition(manager_session, order["id"], "fired")
        response = manager_session.post(
            f"/api/orders/{order['id']}/cancel", json={"reason": "customer called off"}, headers=ORIGIN
        )
        assert response.status_code == 200, response.text
        cancelled = response.json()
        assert cancelled["status"] == "cancelled"
        assert cancelled["events"][-1]["actor"]["login_name"] == MANAGER_LOGIN

    def test_cancellation_after_handed_off_is_refused(self, manager_session):
        order = walk_to_handed_off(manager_session, intake(manager_session))
        response = manager_session.post(
            f"/api/orders/{order['id']}/cancel", json={"reason": "too late"}, headers=ORIGIN
        )
        envelope(response, "VALIDATION_ERROR")
        assert manager_session.get(f"/api/orders/{order['id']}").json()["status"] == "handed_off"

    @pytest.mark.parametrize("reason", [None, "", "   ", 7])
    def test_cancellation_without_a_reason_is_refused(self, session, reason):
        order = intake(session)
        response = session.post(f"/api/orders/{order['id']}/cancel", json={"reason": reason}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert "reason" in body["error"]["message"]
        assert session.get(f"/api/orders/{order['id']}").json()["status"] == "received"

    def test_cancellation_without_a_reason_field_is_refused(self, session):
        order = intake(session)
        response = session.post(f"/api/orders/{order['id']}/cancel", json={}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert any("reason" in detail for detail in body["error"]["details"])

    def test_an_already_cancelled_order_is_refused(self, session):
        order = intake(session)
        session.post(f"/api/orders/{order['id']}/cancel", json={"reason": "first"}, headers=ORIGIN)
        response = session.post(f"/api/orders/{order['id']}/cancel", json={"reason": "again"}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert "already cancelled" in body["error"]["message"]

    def test_refuses_an_unknown_order(self, session):
        envelope(session.post("/api/orders/4242/cancel", json={"reason": "ghost"}, headers=ORIGIN), "NOT_FOUND")

    def test_refuses_unknown_payload_fields(self, session):
        order = intake(session)
        body = envelope(
            session.post(f"/api/orders/{order['id']}/cancel", json={"reason": "x", "note": "y"}, headers=ORIGIN),
            "VALIDATION_ERROR",
        )
        assert "note" in body["error"]["message"]

    def test_requires_a_session(self, client):
        envelope(client.post("/api/orders/1/cancel", json={"reason": "x"}, headers=ORIGIN), "UNAUTHORIZED")


class TestComp:
    def test_a_manager_comps_one_line(self, manager_session):
        crepe = recipe_id(manager_session, "Crêpe Classique")
        order = intake(
            manager_session,
            lines=[{"recipe_id": crepe, "plates": 2}, {"recipe_id": crepe, "plates": 1}],
        )
        line_to_comp = order["lines"][1]  # 3.00 of the 9.00
        response = manager_session.post(
            f"/api/orders/{order['id']}/comp",
            json={"reason": "the dish was burnt", "order_line_id": line_to_comp["id"]},
            headers=ORIGIN,
        )
        assert response.status_code == 200, response.text
        comped = response.json()
        assert comped["charged_total"] == "6.00"  # 9.00 - 3.00, the comp dropped it (D5)
        assert len(comped["events"]) == 1
        event = comped["events"][0]
        assert event["comp_order_line_id"] == line_to_comp["id"]
        assert event["comp_amount"] == "3.00"
        assert event["reason"] == "the dish was burnt"
        assert event["actor"]["login_name"] == MANAGER_LOGIN
        assert event["from_status"] is None and event["to_status"] is None  # a comp is not a transition

    def test_a_manager_comps_the_whole_order(self, manager_session):
        order = intake(manager_session, plates=2)  # 6.00
        response = manager_session.post(
            f"/api/orders/{order['id']}/comp", json={"reason": "goodwill"}, headers=ORIGIN
        )
        assert response.status_code == 200, response.text
        comped = response.json()
        assert comped["charged_total"] == "0.00"
        event = comped["events"][0]
        assert event["comp_order_line_id"] is None  # the scope is the whole order
        assert event["comp_amount"] == "6.00"

    def test_comping_is_refused_once_paid(self, manager_session):
        order = walk_to_handed_off(manager_session, intake(manager_session, plates=2))
        settle(manager_session, order["id"], "CASH")
        response = manager_session.post(
            f"/api/orders/{order['id']}/comp", json={"reason": "second drink"}, headers=ORIGIN
        )
        body = envelope(response, "VALIDATION_ERROR")
        assert "paid" in body["error"]["message"]
        paid = manager_session.get(f"/api/orders/{order['id']}").json()
        assert paid["status"] == "paid"
        assert paid["charged_total"] == "6.00"  # the refusal changed nothing (conformance #3)

    def test_a_clerk_cannot_comp(self, session):
        order = intake(session)
        response = session.post(f"/api/orders/{order['id']}/comp", json={"reason": "on the house"}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert "manager" in body["error"]["message"]
        assert session.get(f"/api/orders/{order['id']}").json()["charged_total"] == "3.00"

    @pytest.mark.parametrize("reason", [None, "", 5])
    def test_comp_without_a_reason_is_refused(self, manager_session, reason):
        order = intake(manager_session)
        response = manager_session.post(f"/api/orders/{order['id']}/comp", json={"reason": reason}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert "reason" in body["error"]["message"]
        assert manager_session.get(f"/api/orders/{order['id']}").json()["charged_total"] == "3.00"

    def test_comp_without_a_reason_field_is_refused(self, manager_session):
        order = intake(manager_session)
        response = manager_session.post(f"/api/orders/{order['id']}/comp", json={}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert any("reason" in detail for detail in body["error"]["details"])

    def test_comping_a_line_of_another_order_is_refused(self, manager_session):
        first = intake(manager_session)
        second = intake(manager_session)
        response = manager_session.post(
            f"/api/orders/{second['id']}/comp",
            json={"reason": "wrong order", "order_line_id": first["lines"][0]["id"]},
            headers=ORIGIN,
        )
        envelope(response, "NOT_FOUND")
        assert manager_session.get(f"/api/orders/{second['id']}").json()["charged_total"] == "3.00"

    def test_an_already_comped_scope_is_refused(self, manager_session):
        order = intake(manager_session, plates=2)
        manager_session.post(f"/api/orders/{order['id']}/comp", json={"reason": "first"}, headers=ORIGIN)
        response = manager_session.post(f"/api/orders/{order['id']}/comp", json={"reason": "again"}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert "no charge left" in body["error"]["message"]

    def test_refuses_an_unknown_order(self, manager_session):
        envelope(
            manager_session.post("/api/orders/4242/comp", json={"reason": "ghost"}, headers=ORIGIN), "NOT_FOUND"
        )

    def test_refuses_unknown_payload_fields(self, manager_session):
        order = intake(manager_session)
        body = envelope(
            manager_session.post(
                f"/api/orders/{order['id']}/comp", json={"reason": "x", "note": "y"}, headers=ORIGIN
            ),
            "VALIDATION_ERROR",
        )
        assert "note" in body["error"]["message"]

    def test_requires_a_session(self, client):
        envelope(client.post("/api/orders/1/comp", json={"reason": "x"}, headers=ORIGIN), "UNAUTHORIZED")


class TestSettle:
    def test_settles_a_handed_off_order_in_cash(self, session):
        order = walk_to_handed_off(session, intake(session, plates=2))
        response = session.post(
            f"/api/orders/{order['id']}/settle", json={"payment_method": "CASH"}, headers=ORIGIN
        )
        assert response.status_code == 201, response.text
        sale = response.json()
        assert sale["payment_method"] == "CASH"
        assert sale["total"] == "6.00"
        assert MONEY_RE.match(sale["total"])
        assert sale["user"]["login_name"] == DEMO_LOGIN
        assert TIMESTAMP_RE.match(sale["created_at"])
        paid = session.get(f"/api/orders/{order['id']}").json()
        assert paid["status"] == "paid"
        assert len(paid["events"]) == 5  # four transitions + the settlement event (D2)
        assert paid["events"][-1]["from_status"] == "handed_off"
        assert paid["events"][-1]["to_status"] == "paid"

    def test_an_uber_eats_order_settles_via_the_platform(self, session):
        order = walk_to_handed_off(session, intake(session, channel="uber_eats"))
        response = session.post(f"/api/orders/{order['id']}/settle", json={}, headers=ORIGIN)
        assert response.status_code == 201, response.text
        sale = response.json()
        assert sale["payment_method"] == "PLATFORM"  # the platform collects; no method named (D5)
        assert sale["total"] == "3.00"

    def test_refuses_a_card_method_for_an_uber_eats_order(self, session):
        order = walk_to_handed_off(session, intake(session, channel="uber_eats"))
        body = envelope(
            session.post(f"/api/orders/{order['id']}/settle", json={"payment_method": "CASH"}, headers=ORIGIN),
            "VALIDATION_ERROR",
        )
        assert "PLATFORM" in body["error"]["message"]
        assert session.get(f"/api/orders/{order['id']}").json()["status"] == "handed_off"  # conformance #3

    def test_refuses_platform_for_a_non_platform_channel(self, session):
        order = walk_to_handed_off(session, intake(session))
        body = envelope(
            session.post(f"/api/orders/{order['id']}/settle", json={"payment_method": "PLATFORM"}, headers=ORIGIN),
            "VALIDATION_ERROR",
        )
        assert "uber_eats" in body["error"]["message"]

    def test_refuses_a_missing_method_for_a_whatsapp_order(self, session):
        order = walk_to_handed_off(session, intake(session))
        body = envelope(session.post(f"/api/orders/{order['id']}/settle", json={}, headers=ORIGIN), "VALIDATION_ERROR")
        assert all(method in body["error"]["message"] for method in ("CASH", "CARD", "TRANSFER"))

    def test_refuses_an_order_that_has_not_been_handed_off(self, session):
        order = intake(session)
        response = session.post(f"/api/orders/{order['id']}/settle", json={"payment_method": "CASH"}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert "handed_off" in body["error"]["message"]
        assert session.get(f"/api/orders/{order['id']}").json()["status"] == "received"

    def test_refuses_settling_twice(self, session):
        order = walk_to_handed_off(session, intake(session))
        session.post(f"/api/orders/{order['id']}/settle", json={"payment_method": "CASH"}, headers=ORIGIN)
        response = session.post(f"/api/orders/{order['id']}/settle", json={"payment_method": "CASH"}, headers=ORIGIN)
        body = envelope(response, "VALIDATION_ERROR")
        assert "already settled" in body["error"]["message"]

    def test_the_settled_amount_carries_the_comps(self, manager_session):
        crepe = recipe_id(manager_session, "Crêpe Classique")
        order = intake(
            manager_session,
            lines=[{"recipe_id": crepe, "plates": 2}, {"recipe_id": crepe, "plates": 1}],
        )
        manager_session.post(
            f"/api/orders/{order['id']}/comp",
            json={"reason": "burnt", "order_line_id": order["lines"][1]["id"]},
            headers=ORIGIN,
        )
        order = walk_to_handed_off(manager_session, order)
        response = manager_session.post(
            f"/api/orders/{order['id']}/settle", json={"payment_method": "CASH"}, headers=ORIGIN
        )
        assert response.status_code == 201, response.text
        assert response.json()["total"] == "6.00"  # 9.00 - 3.00 comp: settlement bills the charged amount (D5)

    def test_refuses_an_unknown_order(self, session):
        envelope(session.post("/api/orders/4242/settle", json={"payment_method": "CASH"}, headers=ORIGIN), "NOT_FOUND")

    def test_refuses_unknown_payload_fields(self, session):
        order = intake(session)
        body = envelope(
            session.post(
                f"/api/orders/{order['id']}/settle", json={"payment_method": "CASH", "tip": 1}, headers=ORIGIN
            ),
            "VALIDATION_ERROR",
        )
        assert "tip" in body["error"]["message"]

    def test_requires_a_session(self, client):
        envelope(client.post("/api/orders/1/settle", json={"payment_method": "CASH"}, headers=ORIGIN), "UNAUTHORIZED")