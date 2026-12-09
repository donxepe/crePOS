"""Integration coverage for the order lifecycle end-to-end flows (change 7.1;
Principle III: at least one end-to-end flow per capability before merge).

The unit and contract suites pin the service's logic and each endpoint's
envelope; what they cannot prove is a whole flow across the HTTP boundary —
an order that is taken in, moves along the forward path, and settles as
revenue, carrying the modifier selections and the comp log the capabilities
promise. Everything here is asserted at the wire over a throwaway database
built per test:

* the happy path — a whatsapp intake carrying a modified line (+50, a 0
  delta, and a substitution option), walked received → accepted → fired →
  ready → handed_off, settled CASH: the order row renders the selections
  with their snapshotted deltas, every step appends exactly one event with
  its actor, and the settlement writes the `Sale` at the charged total —
  the deltas included — referencing the order (D1);
* the cancellation path — a clerk cancels an open order before fire and a
  manager one at `fired`, each with the required reason: the order goes
  terminal, the event records reason and actor, and the charge is left as
  recorded (cancellation does not zero it);
* the comp path — a manager comps one line of a fired order: the charged
  total drops by the comped line's whole charge, deltas included (D5), the
  line's snapshot is untouched, the comp survives the remaining
  transitions, and the settlement carries the reduced total.

The Sale's reference to its order is not rendered by `sale_row`, so it is
read from the row the settlement wrote — the recipe-contract precedent for
a link the read shapes do not carry. The manager account is written
straight to the database (the `add_manager` precedent: no API path creates
accounts), and the manager tests sign in over the same client after the
clerk's intake — the cookie is replaced in place, and nothing after the
handover needs the clerk session.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models import create_schema
from app.models.modifier import ModifierGroup, ModifierOption
from app.models.recipe import Recipe, RecipeModifierGroup, RecipeVersion
from app.models.sale import Sale
from app.models.user import User, UserRole, hash_password

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
SECRET = "orders-flow-only-secret"
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"
DISH = "Order Flow Crêpe"

# The forward path up to the settlement's door (design D2): `paid` is not a
# transition target — settlement is — and `closed` follows it.
FORWARD = ["received", "accepted", "fired", "ready", "handed_off"]


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """An app over the throwaway database, configured for `BASE_URL`."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", SECRET)
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(client: TestClient, db_path: Path) -> TestClient:
    """The logged-in clerk: the seeded account carries the model's default
    role (D3), over the quickstart fixture (Crêpe Classique at 3.00/plate)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login(client, DEMO_LOGIN, DEMO_PASSWORD)
    return client


# --------------------------------------------------------------- helpers


def login(client: TestClient, login_name: str, password: str) -> None:
    response = client.post(
        "/auth/login", json={"login_name": login_name, "password": password}, headers=ORIGIN
    )
    assert response.status_code == 200, f"login as {login_name!r} failed: {response.status_code} {response.text}"


def add_manager(db_path: Path) -> None:
    """A staff account with the manager role (D3), written straight to the
    database — the contract tests' precedent: no API path creates accounts."""
    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as db:
            db.add(
                User(
                    login_name=MANAGER_LOGIN,
                    display_name="Manager",
                    password_hash=hash_password(MANAGER_PASSWORD),
                    role=UserRole.MANAGER,
                )
            )
            db.commit()
    finally:
        engine.dispose()


def manager_login(client: TestClient, db_path: Path) -> None:
    """Add the manager account and sign it in over the same client.

    The cookie is replaced in place; the flow tests call this only once the
    clerk's intake is done, so nothing after the handover needs the clerk
    session — the contract tests' warning about mixing the two logins in
    one test does not apply to a deliberate, sequential handover.
    """
    add_manager(db_path)
    login(client, MANAGER_LOGIN, MANAGER_PASSWORD)


def _seeded_crepe(client: TestClient) -> dict:
    """The seeded Crêpe Classique row from the catalog the API serves."""
    rows = client.get("/api/recipes").json()
    crepe = next((row for row in rows if row["name"] == "Crêpe Classique"), None)
    assert crepe is not None, "the seeded catalog lost its dish"
    return crepe


def _dish_with_modifiers(client: TestClient, db_path: Path) -> tuple[int, dict[str, int]]:
    """Create the flow dish over the API at 4.00/plate with a paid option, a free
    one, and a substitution, and return its recipe id with the option ids by
    name — the options are catalog rows the dish references through the join (the
    recipe save carries group references, not inline definitions, 3.1), the
    manager-account precedent: the read shapes do not render modifiers."""
    response = client.post(
        "/api/recipes",
        json={
            "name": DISH,
            "plates_per_batch": 10,
            "selling_price": "4.00",
            "lines": [
                {"ingredient_id": _seeded_crepe(client)["lines"][0]["ingredient_id"], "quantity_per_batch": "0.200"}
            ],
        },
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    with session_factory(build_engine(db_path))() as db:
        recipe = db.scalar(select(Recipe).where(Recipe.name == DISH))
        assert recipe is not None, "the save did not create the dish"
        version = db.scalar(select(RecipeVersion).where(RecipeVersion.recipe_id == recipe.id))
        assert version is not None, "the save did not create the version"
        group = ModifierGroup(name="Extras")
        db.add(group)
        db.flush()
        for option_name, delta_cents, is_substitution in (
            ("Extra cheese", 50, False),
            ("No onions", 0, False),
            ("Almond milk for dairy", 25, True),
        ):
            db.add(
                ModifierOption(
                    modifier_group_id=group.id,
                    name=option_name,
                    price_delta_cents=delta_cents,
                    is_substitution=is_substitution,
                )
            )
        db.add(RecipeModifierGroup(recipe_id=recipe.id, modifier_group_id=group.id))
        db.commit()
        rows = db.execute(
            select(ModifierOption.name, ModifierOption.id).where(ModifierOption.modifier_group_id == group.id)
        ).all()
        return recipe.id, {name: option_id for name, option_id in rows}


def intake(client: TestClient, lines: list[dict]) -> dict:
    """One whatsapp intake over the given lines; asserts the 201."""
    response = client.post("/api/orders", json={"channel": "whatsapp", "lines": lines}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def transition(client: TestClient, order_id: int, to_status: str) -> dict:
    response = client.post(
        f"/api/orders/{order_id}/transition", json={"to_status": to_status}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return response.json()


def advance(client: TestClient, order_id: int, target: str) -> dict:
    """Walk the order to `target` along the forward path, one transition each."""
    row = client.get(f"/api/orders/{order_id}", headers=ORIGIN).json()
    while row["status"] != target:
        row = transition(client, order_id, FORWARD[FORWARD.index(row["status"]) + 1])
    return row


def cancel(client: TestClient, order_id: int, reason: str) -> dict:
    response = client.post(f"/api/orders/{order_id}/cancel", json={"reason": reason}, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.json()


def comp(client: TestClient, order_id: int, reason: str, line_id: int) -> dict:
    response = client.post(
        f"/api/orders/{order_id}/comp", json={"reason": reason, "order_line_id": line_id}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return response.json()


def settle(client: TestClient, order_id: int, method: str) -> dict:
    response = client.post(
        f"/api/orders/{order_id}/settle", json={"payment_method": method}, headers=ORIGIN
    )
    assert response.status_code == 201, response.text
    return response.json()


def sale_order_ref(db_path: Path, sale_id: int) -> int | None:
    """The `Sale.order_id` the settlement wrote (D1) — the read shapes do not
    render it, so the link is read from the row, the recipe-contract
    precedent for a reference the wire does not carry."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as db:
            sale = db.get(Sale, sale_id)
            assert sale is not None, f"the settlement wrote no Sale {sale_id}"
            return sale.order_id
    finally:
        engine.dispose()


# ------------------------------------------------------------- happy path


def test_a_whatsapp_order_with_modifiers_flows_to_settlement(session, db_path):
    """The full forward path at the wire, carrying a modifier: intake in
    `received` with the selections rendered on the line, one event per
    step along the path, and the settlement as the `Sale` at the charged
    total — the deltas included — referencing the order."""
    dish_id, options = _dish_with_modifiers(session, db_path)
    order = intake(
        session,
        [
            {
                "recipe_id": dish_id,
                "plates": 2,
                "modifiers": [options["Extra cheese"], options["No onions"], options["Almond milk for dairy"]],
            }
        ],
    )
    assert order["channel"] == "whatsapp"
    assert order["status"] == "received"
    assert order["user"]["login_name"] == DEMO_LOGIN, "the order is attributed to the intake clerk (FR-003)"
    assert order["charged_total"] == "9.50", "(4.00 + 0.50 + 0.00 + 0.25) × 2 plates"
    assert order["events"] == [], "intake appends no event; the log starts with the first transition"

    line = order["lines"][0]
    assert line["unit_price"] == "4.00"
    assert line["line_total"] == "9.50"
    selections = {selection["name"]: selection for selection in line["modifiers"]}
    assert selections["Extra cheese"]["price_delta"] == "0.50"
    assert selections["No onions"]["price_delta"] == "0.00"
    almond = selections["Almond milk for dairy"]
    assert almond["is_substitution"] is True, "the substitution is recorded on the line"
    assert almond["price_delta"] == "0.25"

    walked = advance(session, order["id"], "handed_off")
    assert walked["status"] == "handed_off"
    assert [(event["from_status"], event["to_status"]) for event in walked["events"]] == [
        ("received", "accepted"),
        ("accepted", "fired"),
        ("fired", "ready"),
        ("ready", "handed_off"),
    ], "one event per transition, oldest first"
    assert all(event["actor"]["login_name"] == DEMO_LOGIN for event in walked["events"])
    assert all(event["reason"] is None for event in walked["events"]), "a transition carries no reason"

    sale = settle(session, order["id"], "CASH")
    assert sale["payment_method"] == "CASH"
    assert sale["total"] == "9.50", "the settlement carries the charge the selections raised"
    assert sale["user"]["login_name"] == DEMO_LOGIN

    paid = session.get(f"/api/orders/{order['id']}", headers=ORIGIN).json()
    assert paid["status"] == "paid"
    settled_event = paid["events"][-1]
    assert (settled_event["from_status"], settled_event["to_status"]) == ("handed_off", "paid")
    assert settled_event["actor"]["login_name"] == DEMO_LOGIN
    assert sale_order_ref(db_path, sale["id"]) == order["id"], "the settlement references the order (D1)"


# ------------------------------------------------------ cancellation path


def test_a_clerk_cancels_an_open_order_before_fire(session):
    """The clerk's cancellation path: intake, one step to `accepted`, cancel
    with the required reason — the order goes terminal, the event records
    reason and actor, and the charge is left as recorded."""
    dish_id = _seeded_crepe(session)["id"]
    order = intake(session, [{"recipe_id": dish_id, "plates": 1}])
    advance(session, order["id"], "accepted")

    cancelled = cancel(session, order["id"], "customer changed their mind")
    assert cancelled["status"] == "cancelled"
    assert cancelled["charged_total"] == "3.00", "cancellation does not zero the charge"
    event = cancelled["events"][-1]
    assert (event["from_status"], event["to_status"]) == ("accepted", "cancelled")
    assert event["reason"] == "customer changed their mind"
    assert event["actor"]["login_name"] == DEMO_LOGIN


def test_a_manager_cancels_an_order_after_fire(session, db_path):
    """The manager's cancellation path at `fired` — the D3 gate's other
    side: the clerk's part ends at the intake, the manager takes it from
    there, and the event records the manager as actor."""
    dish_id = _seeded_crepe(session)["id"]
    order = intake(session, [{"recipe_id": dish_id, "plates": 2}])
    advance(session, order["id"], "fired")
    manager_login(session, db_path)

    cancelled = cancel(session, order["id"], "the kitchen ran out of the dish")
    assert cancelled["status"] == "cancelled"
    event = cancelled["events"][-1]
    assert (event["from_status"], event["to_status"]) == ("fired", "cancelled")
    assert event["actor"]["login_name"] == MANAGER_LOGIN


# --------------------------------------------------------------- comp path


def test_a_manager_comp_a_line_and_settle_at_the_reduced_total(session, db_path):
    """The comp path at the wire: a fired order, the manager comps one line,
    the charged total drops by that line's whole charge — deltas included
    (D5) — while the line's snapshot stands, the comp survives the
    remaining transitions, and the settlement carries the reduced total."""
    dish_id, options = _dish_with_modifiers(session, db_path)
    order = intake(
        session,
        [
            {
                "recipe_id": dish_id,
                "plates": 2,
                "modifiers": [options["Extra cheese"], options["Almond milk for dairy"]],
            },
            {"recipe_id": dish_id, "plates": 1},
        ],
    )
    assert order["charged_total"] == "13.50", "(4.00 + 0.50 + 0.25) × 2 + 4.00"
    modified_line = order["lines"][0]["id"]

    advance(session, order["id"], "fired")
    manager_login(session, db_path)

    reason = "the customer complained about the wait"
    comped = comp(session, order["id"], reason, modified_line)
    assert comped["charged_total"] == "4.00", "the comp drops the line's whole charge, deltas included"
    assert comped["lines"][0]["line_total"] == "9.50", "the comp is an event, never a mutation of the line (D5)"
    comp_event = comped["events"][-1]
    assert comp_event["from_status"] is None and comp_event["to_status"] is None, "a comp is not a transition"
    assert comp_event["comp_order_line_id"] == modified_line
    assert comp_event["comp_amount"] == "9.50"
    assert comp_event["reason"] == reason
    assert comp_event["actor"]["login_name"] == MANAGER_LOGIN

    handed_off = advance(session, order["id"], "handed_off")
    assert handed_off["charged_total"] == "4.00", "the comp survives the remaining transitions"

    sale = settle(session, order["id"], "CASH")
    assert sale["total"] == "4.00", "the settlement carries the comped total (D5: Σ lines − Σ comps)"
    assert sale["user"]["login_name"] == MANAGER_LOGIN
    assert sale_order_ref(db_path, sale["id"]) == order["id"]