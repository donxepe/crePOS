"""Integration coverage for the modified-line chain (shared-topping-catalog 6.2).

The task's confirmation, at the wire: the order-intake picker offers exactly a
dish's referenced *visible* options; an order with a modified line charges the
delta; the charge and the selections are snapshotted at intake so a later
catalog edit reaches new orders only; the kitchen ticket prints the dish and
its selections with no money on it; and a production run linked to the line
deducts the selected option's ingredient consumption.

Everything is driven through the surfaces the kitchen actually uses — the
intake screen's rendered picker block, the order API, the manager-gated
catalog API, the ticket page, the production API, and the stock list — over a
throwaway database per test. The dish is the seeded Crêpe Classique (3.00 a
plate, 20 plates a batch), so the hand calculation is exact: 3.00 + 0.50 = 3.50
charged; editing the option to +0.80 leaves that order at 3.50 with its 0.50
snapshot while a newer order charges 3.80; and one plate deducts the
recipe's quarter-batch shares plus the Extra cheese option's 1,000 mg of
cheese (ceil(20,000 mg ÷ 20)), leaving flour 9.950, milk 3.980, butter 1.990,
sugar 0.995 and cheese 0.499.

Two sessions, two clients: the catalog is manager territory (2.1) while
intake, the ticket and production are the clerk's — a login overwrites a
client's cookie, so the manager and the clerk never share one client (the
flow tests' warning, honoured by giving each session its own client over the
same database). The manager account is written straight to the database — the
add_manager precedent: no API path creates accounts.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models import create_schema
from app.models.user import User, UserRole, hash_password

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
HTML_ACCEPT = {"Accept": "text/html"}
SECRET = "modifier-chain-only-secret"
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"
DISH = "Crêpe Classique"
GROUP = "Toppings"

# The intake picker's rendered shapes, addressed by class so the test reads
# values rather than free text (the recipe page tests' hooks): the dish's
# topping block, its group fieldsets, and each option checkbox with its delta.
PICKER_BLOCK_RE = re.compile(r'<div class="order-toppings" data-recipe-id="(\d+)"[^>]*>(.*?)</div>', re.DOTALL)
FIELDSET_RE = re.compile(r'<fieldset class="topping-group">(.*?)</fieldset>', re.DOTALL)
LEGEND_RE = re.compile(r"<legend>(.*?)</legend>", re.DOTALL)
PICKER_OPTION_RE = re.compile(
    r'<input type="checkbox" class="order-topping" value="(\d+)">\s*(.+?)\s*\(([^)]*)\)\s*</label>', re.DOTALL
)
# A ticket is a work order, not a bill: no 2 dp money figure appears on it.
MONEY_RE = re.compile(r"\d+\.\d{2}(?!\d)")


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def clerk(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The seeded clerk on its own client: the account that attaches the group,
    takes the order, reads the ticket, and logs production (the default role)."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", SECRET)
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    with TestClient(create_app()) as client:
        login(client, DEMO_LOGIN, DEMO_PASSWORD)
        yield client


@pytest.fixture()
def manager(db_path: Path, clerk: TestClient) -> Iterator[TestClient]:
    """The manager on a second client over the same database — catalog territory
    (2.1) while the clerk's flow runs. `clerk` is a dependency only for its
    seeding; the two sessions never share a client, because a login overwrites
    that client's cookie."""
    add_manager(db_path)
    with TestClient(create_app()) as client:
        login(client, MANAGER_LOGIN, MANAGER_PASSWORD)
        yield client


# --------------------------------------------------------------- helpers


def login(client: TestClient, login_name: str, password: str) -> None:
    response = client.post(
        "/auth/login", json={"login_name": login_name, "password": password}, headers=ORIGIN
    )
    assert response.status_code == 200, f"login as {login_name!r} failed: {response.status_code} {response.text}"


def add_manager(db_path: Path) -> None:
    """A staff account with the manager role, written straight to the database —
    the flow tests' precedent: no API path creates accounts."""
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


def dish_id(client: TestClient) -> int:
    rows = client.get("/api/recipes", headers=ORIGIN).json()
    by_name = {row["name"]: row for row in rows}
    assert DISH in by_name, "the seeded catalog lost its dish"
    return by_name[DISH]["id"]


def create_ingredient(client: TestClient, name: str, unit: str) -> dict:
    response = client.post("/api/ingredients", json={"name": name, "unit_of_measure": unit}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def receipt(client: TestClient, ingredient_id: int, quantity: str, unit_cost: str) -> None:
    response = client.post(
        f"/api/ingredients/{ingredient_id}/receipts",
        json={"quantity": quantity, "unit_cost": unit_cost, "supplier": "Demo dairy"},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text


def create_group(client: TestClient, name: str) -> dict:
    response = client.post("/api/modifier-groups", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def add_option(client: TestClient, group_id: int, payload: dict) -> dict:
    response = client.post(f"/api/modifier-groups/{group_id}/options", json=payload, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def edit_option(client: TestClient, group_id: int, option_id: int, payload: dict) -> dict:
    response = client.patch(f"/api/modifier-groups/{group_id}/options/{option_id}", json=payload, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.json()


def hide_option(client: TestClient, group_id: int, option_id: int) -> None:
    response = client.post(f"/api/modifier-groups/{group_id}/options/{option_id}/hide", headers=ORIGIN)
    assert response.status_code == 200, response.text


def attach_group(client: TestClient, recipe_id: int, group_id: int) -> None:
    """The dish references the catalog group through the recipe-level join (2.2)
    — any signed-in staff member, the recipe save's own gate."""
    response = client.post(
        f"/api/recipes/{recipe_id}/modifier-groups", json={"modifier_group_id": group_id}, headers=ORIGIN
    )
    assert response.status_code == 201, response.text


def setup_flow(clerk: TestClient, manager: TestClient) -> dict:
    """The fixture the chain runs on, every step over the wire: cheese in stock
    at a price, the Toppings group with a paid option that consumes cheese, a
    zero-delta option, and a third option the manager hides — then the dish
    references the group."""
    dish = dish_id(clerk)
    cheese = create_ingredient(clerk, "Cheese", "kg")
    receipt(clerk, cheese["id"], "0.500", "10.00")

    group = create_group(manager, GROUP)
    extra_cheese = add_option(
        manager,
        group["id"],
        {
            "name": "Extra cheese",
            "price_delta_cents": 50,
            "ingredients": [{"ingredient_id": cheese["id"], "quantity_per_batch": "0.020"}],
        },
    )
    no_onions = add_option(manager, group["id"], {"name": "No onions", "price_delta_cents": 0})
    peppers = add_option(manager, group["id"], {"name": "Extra peppers", "price_delta_cents": 30})
    hide_option(manager, group["id"], peppers["id"])

    attach_group(clerk, dish, group["id"])
    return {
        "dish": dish,
        "group": group["id"],
        "extra_cheese": extra_cheese["id"],
        "no_onions": no_onions["id"],
        "peppers": peppers["id"],
    }


def picker_groups(page: str, recipe_id: int) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """What the intake picker offers for the dish: its topping block's groups
    as `(legend, [(option_id, name, delta)])`, read from the rendered screen."""
    block = None
    for block_id, body in PICKER_BLOCK_RE.findall(page):
        if int(block_id) == recipe_id:
            block = body
    assert block is not None, f"the picker offers no topping block for dish {recipe_id}"
    groups = []
    for fieldset in FIELDSET_RE.findall(block):
        legend = LEGEND_RE.search(fieldset)
        assert legend is not None, "every picker group carries a legend"
        groups.append((legend.group(1), PICKER_OPTION_RE.findall(fieldset)))
    return groups


def intake(client: TestClient, dish: int, plates: int, modifiers: list[int] | None = None) -> dict:
    line: dict = {"recipe_id": dish, "plates": plates}
    if modifiers:
        line["modifiers"] = modifiers
    response = client.post("/api/orders", json={"channel": "whatsapp", "lines": [line]}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def transition(client: TestClient, order_id: int, to_status: str) -> None:
    response = client.post(
        f"/api/orders/{order_id}/transition", json={"to_status": to_status}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text


def balances(client: TestClient) -> dict[str, str]:
    """The stock list exactly as the contract renders it — the state a client sees."""
    response = client.get("/api/ingredients?low_stock=all", headers=ORIGIN)
    assert response.status_code == 200, response.text
    return {item["name"]: item["quantity"] for item in response.json()}


# --- the picker: referenced, visible options only -------------------------


def test_the_picker_offers_exactly_the_dishes_referenced_visible_options(
    clerk: TestClient, manager: TestClient
) -> None:
    """The task's confirmation, on the rendered intake screen: the dish offers
    the referenced group's visible options with their signed deltas, and the
    hidden option is not offered — the block is the dish's to customize with."""
    flow = setup_flow(clerk, manager)

    page = clerk.get("/orders", headers=HTML_ACCEPT)
    assert page.status_code == 200, page.text
    assert picker_groups(page.text, flow["dish"]) == [
        (
            GROUP,
            [
                (str(flow["extra_cheese"]), "Extra cheese", "+0.50"),
                (str(flow["no_onions"]), "No onions", "+0.00"),
            ],
        )
    ], "the picker offers the referenced visible options and nothing else — the hidden one included out"


# --- the chain: charge, snapshot, ticket, stock ----------------------------


def test_a_modified_order_charges_its_delta_snapshots_it_tickets_and_deducts_stock(
    clerk: TestClient, manager: TestClient
) -> None:
    """One modified line end to end: the intake charges the delta on the line
    and the order; a later catalog edit reaches a newer order only — this one
    keeps its order-time snapshot; the fired order's ticket prints the dish,
    its plate count and the selection with no money; and the production run
    linked to the line deducts the option's cheese share on top of the
    recipe's own quarter-batch."""
    flow = setup_flow(clerk, manager)

    # Charge: 3.00 + 0.50 = 3.50, the selection recorded with its delta.
    order = intake(clerk, flow["dish"], 1, [flow["extra_cheese"]])
    assert order["charged_total"] == "3.50", order["charged_total"]
    line = order["lines"][0]
    assert (line["unit_price"], line["line_total"]) == ("3.00", "3.50")
    assert line["modifiers"] == [
        {
            "modifier_option_id": flow["extra_cheese"],
            "name": "Extra cheese",
            "group": GROUP,
            "price_delta": "0.50",
            "is_substitution": False,
        }
    ]

    # Snapshot: the catalog edit reaches new orders, never this one.
    edit_option(manager, flow["group"], flow["extra_cheese"], {"price_delta_cents": 80})
    reloaded = clerk.get(f"/api/orders/{order['id']}", headers=ORIGIN).json()
    assert reloaded["charged_total"] == "3.50", "the edit must not rewrite the order's charge"
    assert reloaded["lines"][0]["modifiers"][0]["price_delta"] == "0.50", "the line keeps its order-time delta"
    newer = intake(clerk, flow["dish"], 1, [flow["extra_cheese"]])
    assert newer["charged_total"] == "3.80", "a new order charges the edited delta"

    # Ticket: the fired order prints the dish, its plates and the selection — no bill.
    transition(clerk, order["id"], "accepted")
    transition(clerk, order["id"], "fired")
    ticket = clerk.get(f"/orders/{order['id']}/ticket", headers=HTML_ACCEPT)
    assert ticket.status_code == 200, ticket.text
    page = ticket.text
    assert DISH in page
    assert "1 plate" in page.lower(), "the modified line prints its plate count"
    assert "Extra cheese" in page, "the line's selection prints"
    assert "No onions" not in page and "Extra peppers" not in page, "only the selections print"
    assert not MONEY_RE.search(page), "a ticket is a work order, not a bill"

    # Stock: the linked run books the option's cheese share with the recipe's own.
    logged = clerk.post(
        "/api/production",
        json={"recipe_id": flow["dish"], "plates": 1, "order_line_id": line["id"]},
        headers=ORIGIN,
    )
    assert logged.status_code == 201, logged.text
    entry = logged.json()
    assert entry["order_line_id"] == line["id"], "the run is linked to the line it produced"
    cheese_line = next(item for item in entry["lines"] if item["name"] == "Cheese")
    assert cheese_line["quantity_used"] == "0.001", (
        "the option's 20,000 mg per batch, one plate of a 20-plate batch, rounds up to 1,000 mg"
    )
    assert balances(clerk) == {
        "Flour": "9.950",
        "Milk": "3.980",
        "Butter": "1.990",
        "Sugar": "0.995",
        "Cheese": "0.499",
    }, "one plate deducts each recipe line's quarter-batch share and the option's cheese"