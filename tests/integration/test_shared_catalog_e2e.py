"""End-to-end coverage of the shared topping catalog (shared-topping-catalog 7.1).

Constitution Principle III, user-vantage guard (the proposal's Impact note): the
end-to-end proof must drive catalog definition, dish reference, and intake
through the screens — no API-only setup. Every write in this flow is posted to
the `action` of the screen's own form with the JSON `/static/app.js` builds from
it, over a throwaway database:

* the manager defines the catalog on `/catalog` — the group-new form for the
  Toppings and Milk groups, the option-new form for each option with the
  substitution check as the boolean app.js posts — and attaches both groups to
  the dish on the recipe page's "topping groups" section (the row's attach
  toggle);
* the clerk's `/orders` start form renders the picker: the dish's block offers
  exactly the referenced visible options, the Milk group's Dairy as an explicit
  +0.00 default beside the paid Almond milk, and the checked ids ride the
  order-start POST;
* the charge (3.00 + 0.50 + 0.75 + 0.25 = 4.50 for one plate), the line's
  order-time snapshot (the manager's later catalog edit to +0.90 leaves the
  placed order at 4.50 with its 0.50), the fired order's kitchen ticket (the
  dish, one plate, the three selections, no money), and the stock (the
  production screen's run deducts the recipe's exact shares for one plate of a
  20-plate batch, and the on-hand strip shows the balances) are all asserted on
  the rendered screens and on the wire.

Two sessions, two clients: the catalog is manager territory (2.1) while intake,
the ticket and production are the clerk's — a login overwrites a client's
cookie, so the manager and the clerk never share one client (the flow tests'
warning, honoured by giving each session its own client over the same database).
The manager account is written straight to the database — the add_manager
precedent: no API path creates accounts.

Two catalog capabilities have no path through the screens — an option's
ingredient consumption (the option form carries the name, the delta and the
substitution check only) and a production run's order-line link (the run form
carries the dish and the plates only) — so their deduction is proven at the
wire by 6.2's chain test, not here; this test's stock proof is the recipe's own
exact deduction through the production screen.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.db import build_engine, session_factory
from app.main import create_app
from app.models.user import User, UserRole, hash_password

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
HTML_ACCEPT = {"Accept": "text/html"}
SECRET = "shared-catalog-e2e-secret"
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"
DISH = "Crêpe Classique"

# The rendered shapes, addressed by class so the tests read values rather than
# free text (the repo's UI-test convention): catalog group articles and option
# rows, the recipe page's toggle forms, the intake picker's block and checks,
# the start form's dish card, the working order card's charge and selections,
# the ticket's line, the production run's rows and the on-hand strip.
CATALOG_GROUP_RE = re.compile(
    r'<article class="catalog-group([^"]*)" data-group-id="(\d+)">(.*?)</article>', re.DOTALL
)
CATALOG_OPTION_RE = re.compile(r'<li class="catalog-option([^"]*)" data-option-id="(\d+)">(.*?)</li>', re.DOTALL)
CATALOG_FORM_RE = re.compile(
    r'<form class="catalog ([a-z-]+)" action="([^"]+)" data-method="([A-Z]+)">(.*?)</form>', re.DOTALL
)
CATALOG_INPUT_RE = re.compile(r'<input name="([a-z_]+)"[^>]*value="([^"]*)"')
CATALOG_CHECKBOX_RE = re.compile(r'<input type="checkbox" name="is_substitution"([^>]*)>')
RECIPE_GROUP_RE = re.compile(
    r'<article class="topping-group([^"]*)" data-group-id="(\d+)">(.*?)</article>', re.DOTALL
)
TOGGLE_FORM_RE = re.compile(
    r'<form class="recipe-groups ([a-z-]+)" action="([^"]+)" data-method="(POST|DELETE)"'
    r'(?: data-group-id="(\d+)")?>(.*?)</form>',
    re.DOTALL,
)
PICKER_BLOCK_RE = re.compile(r'<div class="order-toppings" data-recipe-id="(\d+)"[^>]*>(.*?)</div>', re.DOTALL)
FIELDSET_RE = re.compile(r'<fieldset class="topping-group">(.*?)</fieldset>', re.DOTALL)
LEGEND_RE = re.compile(r"<legend>(.*?)</legend>", re.DOTALL)
PICKER_OPTION_RE = re.compile(
    r'<input type="checkbox" class="order-topping" value="(\d+)">\s*(.+?)\s*\(([^)]*)\)\s*</label>', re.DOTALL
)
DISH_CARD_RE = re.compile(
    r'<label\b[^>]*>(?:(?!</?label\b).)*?<input type="radio" name="recipe_id"[^>]*value="(\d+)"[^>]*>(?:(?!</?label\b).)*?</label>',
    re.DOTALL,
)
START_FORM_RE = re.compile(r'<form class="order order-start" action="([^"]+)"')
TRANSITION_FORM_RE = re.compile(r'<form class="order order-transition" action="([^"]+)" data-to-status="([a-z_]+)"')
PRODUCTION_FORM_RE = re.compile(r'<form class="production" action="([^"]+)" data-method="POST"')
RUN_LINE_RE = re.compile(
    r'<tr class="run-line"[^>]*>\s*<td class="name"[^>]*>([^<]*)</td>\s*<td class="quantity"[^>]*>([^<]*)</td>'
)
BALANCE_RE = re.compile(
    r'<tr class="balance-row[^"]*"[^>]*>\s*<td class="name"[^>]*>([^<]*)</td>\s*<td class="quantity"[^>]*>([^<]*)</td>'
)
# A ticket is a work order, not a bill: no 2 dp money figure appears on it.
MONEY_RE = re.compile(r"\d+\.\d{2}(?!\d)")


@pytest.fixture()
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "shared-catalog-e2e.db"
    monkeypatch.setenv("CREPOS_DB", str(path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", SECRET)
    return path


@pytest.fixture()
def clerk(db_path: Path) -> Iterator[TestClient]:
    """The seeded clerk on its own client: the account that takes the order,
    reads the ticket, and logs production (the default role)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    with TestClient(create_app()) as client:
        login(client, DEMO_LOGIN, DEMO_PASSWORD)
        yield client


@pytest.fixture()
def manager(db_path: Path, clerk: TestClient) -> Iterator[TestClient]:
    """The manager on a second client over the same database — catalog territory
    (2.1) while the clerk's flow runs. `clerk` is a dependency only for its
    seeding; the two sessions never share one client, because a login overwrites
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


def page_of(client: TestClient, path: str) -> str:
    response = client.get(path, headers=HTML_ACCEPT)
    assert response.status_code == 200, response.text
    return response.text


def catalog_form(client: TestClient, kind: str, action: str | None = None) -> tuple[str, str, str]:
    """One catalog form as `(action, method, body)` — the first whose class is
    `kind` and whose action matches `action`, if given."""
    page = page_of(client, "/catalog")
    for form_kind, form_action, method, body in CATALOG_FORM_RE.findall(page):
        if form_kind == kind and (action is None or form_action == action):
            return form_action, method, body
    raise AssertionError(f"the catalog screen renders no {kind} form for {action!r}")


def create_group(client: TestClient, name: str) -> int:
    """Define a catalog group by data entry alone: the group-new form's own
    action, posted the way `/static/app.js` does it."""
    action, method, body = catalog_form(client, "catalog-group-new")
    assert (action, method) == ("/api/modifier-groups", "POST")
    assert 'name="name"' in body, "the form carries the endpoint's field"
    created = client.post(action, json={"name": name}, headers=ORIGIN)
    assert created.status_code == 201, created.text
    group_id = created.json()["id"]
    # The screen lists the new group by its own id.
    assert f'<article class="catalog-group" data-group-id="{group_id}">' in page_of(client, "/catalog")
    return group_id


def add_option(client: TestClient, group_id: int, name: str, delta_cents: int, is_substitution: bool = False) -> int:
    """Add a catalog option through that group's option-new form: the delta as
    whole cents, the substitution check as the boolean app.js posts."""
    action, method, body = catalog_form(client, "catalog-option-new", f"/api/modifier-groups/{group_id}/options")
    assert method == "POST"
    assert 'name="price_delta_cents"' in body and 'name="is_substitution"' in body
    created = client.post(
        action, json={"name": name, "price_delta_cents": delta_cents, "is_substitution": is_substitution}, headers=ORIGIN
    )
    assert created.status_code == 201, created.text
    option_id = created.json()["id"]
    # The screen lists the option with its signed delta and the substitution badge.
    row = option_row(page_of(client, "/catalog"), group_id, option_id)
    assert name in row
    assert f"+{delta_cents / 100:.2f}" in row, "the delta prints signed, the way the picker prints it"
    assert ('<span class="badge substitution">substitution</span>' in row) is is_substitution
    return option_id


def edit_option(client: TestClient, group_id: int, option_id: int, delta_cents: int) -> None:
    """Edit an option live through that option's edit form: the form reopens
    with its values, the delta is retyped, the substitution check rides as the
    boolean app.js posts (`catalogPayload`)."""
    action, method, body = catalog_form(
        client, "catalog-option-edit", f"/api/modifier-groups/{group_id}/options/{option_id}"
    )
    assert method == "PATCH"
    saved = {name: value for name, value in CATALOG_INPUT_RE.findall(body)}
    check = CATALOG_CHECKBOX_RE.search(body)
    if check:
        saved["is_substitution"] = "checked" in check.group(1)
    saved["price_delta_cents"] = delta_cents
    edited = client.patch(action, json=saved, headers=ORIGIN)
    assert edited.status_code == 200, edited.text
    # The screen shows the new delta: live edits reach every referencing dish.
    assert f"+{delta_cents / 100:.2f}" in option_row(page_of(client, "/catalog"), group_id, option_id)


def group_article(page: str, group_id: int) -> str:
    """One catalog group article's body, by its group id."""
    for _classes, row_id, article in CATALOG_GROUP_RE.findall(page):
        if int(row_id) == group_id:
            return article
    raise AssertionError(f"group {group_id} is not listed on the catalog screen")


def option_row(page: str, group_id: int, option_id: int) -> str:
    """One option row's body within a group article, by its option id."""
    for _classes, row_id, row in CATALOG_OPTION_RE.findall(group_article(page, group_id)):
        if int(row_id) == option_id:
            return row
    raise AssertionError(f"option {option_id} is not listed under group {group_id}")


def attach_group(client: TestClient, recipe_id: int, group_id: int) -> None:
    """Attach a group to the dish on the recipe page's topping-groups section:
    the row's own attach form, posted the way `groupReferencePayload` does —
    the group id as a whole number from the form's `data-group-id`."""
    page = page_of(client, f"/recipes/{recipe_id}")
    body = next(
        (body for _classes, row_id, body in RECIPE_GROUP_RE.findall(page) if int(row_id) == group_id), None
    )
    assert body is not None, f"group {group_id} is not listed on the recipe page"
    match = TOGGLE_FORM_RE.search(body)
    assert match, f"no topping-group toggle form in the row: {body!r}"
    kind, action, method, data_group_id, _ = match.groups()
    assert (kind, method, data_group_id) == ("recipe-group-attach", "POST", str(group_id))
    assert action == f"/api/recipes/{recipe_id}/modifier-groups"
    response = client.post(action, json={"modifier_group_id": group_id}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    # The page reloads to the detach control (FR-012): the reference is on.
    page = page_of(client, f"/recipes/{recipe_id}")
    body = next(body for _classes, row_id, body in RECIPE_GROUP_RE.findall(page) if int(row_id) == group_id)
    kind, action, method, _data_group_id, _ = TOGGLE_FORM_RE.search(body).groups()
    assert (kind, method) == ("recipe-group-detach", "DELETE")
    assert action == f"/api/recipes/{recipe_id}/modifier-groups/{group_id}"


def dish_card(page: str) -> tuple[int, str]:
    """The dish the start form offers, as `(id, the price per plate)` — read
    from the dish's radio card, the label wrapping its `recipe_id` radio and
    its text stripped: the figure the order is charged from. RED until
    `order_intake.html` renders the dish radio cards (tap-first-dish-grid
    2.1): against today's `<select>` markup no card exists to read."""
    for match in DISH_CARD_RE.finditer(page):
        text = " ".join(re.sub(r"<[^>]+>", " ", match.group(0)).split())
        if text.startswith(f"{DISH} — "):
            return int(match.group(1)), text.split(" — ", 1)[1].split(" ")[0]
    raise AssertionError(f"the start form offers no {DISH!r}")


def picker_groups(client: TestClient, dish: int) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """What the intake screen's picker offers for the dish: its topping block's
    groups as `(legend, [(option_id, name, delta)])`, read from the rendered
    screen — the exact ids and figures `app.js` collects and prints."""
    page = page_of(client, "/orders")
    block = None
    for block_id, body in PICKER_BLOCK_RE.findall(page):
        if int(block_id) == dish:
            block = body
    assert block is not None, f"the picker offers no topping block for dish {dish}"
    groups = []
    for fieldset in FIELDSET_RE.findall(block):
        legend = LEGEND_RE.search(fieldset)
        assert legend is not None, "every picker group carries a legend"
        groups.append((legend.group(1), PICKER_OPTION_RE.findall(fieldset)))
    return groups


def intake(client: TestClient, dish: int, plates: int, picked: list[int]) -> dict:
    """Start the order the way the start form does: the form's own action, the
    payload `orderPayload` builds — channel, the dish, the plates, and the
    checked topping ids in DOM order."""
    page = page_of(client, "/orders")
    match = START_FORM_RE.search(page)
    assert match, "the intake screen renders no start form"
    assert match.group(1) == "/api/orders"
    response = client.post(
        match.group(1),
        json={"channel": "counter", "lines": [{"recipe_id": dish, "plates": plates, "modifiers": picked}]},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def fire(client: TestClient, order_id: int) -> None:
    """Walk the order to `fired` through the card's transition forms: each step
    posts the next status the screen offers, and the page reloads between them."""
    for expected in ("accepted", "fired"):
        page = page_of(client, "/orders")
        match = TRANSITION_FORM_RE.search(page)
        assert match, "the working order card renders no transition form"
        action, to_status = match.groups()
        assert to_status == expected, f"the card offers {to_status!r}, expected {expected!r}"
        assert action == f"/api/orders/{order_id}/transition"
        response = client.post(action, json={"to_status": to_status}, headers=ORIGIN)
        assert response.status_code == 200, response.text
    # The card states the order's new state.
    assert f"Order #{order_id} — fired" in page_of(client, "/orders")


def log_production(client: TestClient, dish: int, plates: int) -> None:
    """Log the run through the production screen's own form: the dish and the
    plate count, posted the way app.js does."""
    page = page_of(client, "/production")
    match = PRODUCTION_FORM_RE.search(page)
    assert match, "the production screen renders no run form"
    assert match.group(1) == "/api/production"
    response = client.post(match.group(1), json={"recipe_id": dish, "plates": plates}, headers=ORIGIN)
    assert response.status_code == 201, response.text


def run_lines(page: str) -> dict[str, str]:
    """What the production log's run took out of stock: `{ingredient: quantity+unit}`."""
    return {name: quantity for name, quantity in RUN_LINE_RE.findall(page)}


def balances(page: str) -> dict[str, str]:
    """The on-hand strip: `{ingredient: quantity+unit}`."""
    return {name: quantity for name, quantity in BALANCE_RE.findall(page)}


# --------------------------------------------------------------- the flow


def test_the_shared_catalog_flow_runs_end_to_end_through_the_screens(
    clerk: TestClient, manager: TestClient
) -> None:
    """The whole feature, one journey, every step on a screen (7.1): the manager
    defines the Toppings and Milk groups on the catalog screen and attaches them
    to the dish on its recipe page; the clerk's start form offers the picker —
    Dairy as an explicit +0.00 default beside the paid Almond milk — and the
    order with the three selections charges 3.00 + 0.50 + 0.75 + 0.25 = 4.50 for
    one plate; the manager's later catalog edit to +0.90 leaves the placed order
    at 4.50 with its 0.50 snapshot; the fired order's ticket prints the dish, one
    plate and the three selections with no money; and the production screen's run
    deducts the recipe's exact shares for one plate of a 20-plate batch, leaving
    Flour 9.950 kg, Milk 3.980 L, Butter 1.990 kg and Sugar 0.995 kg."""
    dish, base_price = dish_card(page_of(clerk, "/orders"))

    # --- the manager defines the catalog on the catalog screen ---
    toppings = create_group(manager, "Toppings")
    cheese = add_option(manager, toppings, "Extra cheese", 50)
    cream = add_option(manager, toppings, "Whipped cream", 75)
    milk = create_group(manager, "Milk")
    dairy = add_option(manager, milk, "Dairy", 0)
    almond = add_option(manager, milk, "Almond milk", 25, is_substitution=True)

    # --- the manager attaches both groups to the dish on its recipe page ---
    attach_group(manager, dish, toppings)
    attach_group(manager, dish, milk)

    # --- the clerk's picker: referenced visible options, the explicit default ---
    assert picker_groups(clerk, dish) == [
        ("Toppings", [(str(cheese), "Extra cheese", "+0.50"), (str(cream), "Whipped cream", "+0.75")]),
        ("Milk", [(str(dairy), "Dairy", "+0.00"), (str(almond), "Almond milk", "+0.25")]),
    ], "the picker offers exactly the referenced visible options — Dairy as the explicit +0.00 default"

    # --- the clerk places the order: the checked ids ride the start form's POST ---
    order = intake(clerk, dish, 1, [cheese, cream, almond])

    # Charge: 3.00 + 0.50 + 0.75 + 0.25 = 4.50 — on the line and on the order.
    assert order["charged_total"] == "4.50", order["charged_total"]
    line = order["lines"][0]
    assert line["unit_price"] == base_price == "3.00", "the line charges the plate price the start form rendered"
    assert line["line_total"] == "4.50"
    # The line's snapshot: the three selections at their order-time deltas, the
    # milk alternative marked the substitution, in the order the clerk tapped.
    assert line["modifiers"] == [
        {
            "modifier_option_id": cheese,
            "name": "Extra cheese",
            "group": "Toppings",
            "price_delta": "0.50",
            "is_substitution": False,
        },
        {
            "modifier_option_id": cream,
            "name": "Whipped cream",
            "group": "Toppings",
            "price_delta": "0.75",
            "is_substitution": False,
        },
        {
            "modifier_option_id": almond,
            "name": "Almond milk",
            "group": "Milk",
            "price_delta": "0.25",
            "is_substitution": True,
        },
    ]

    # The screen's working order card carries the same charge and selections.
    card = page_of(clerk, "/orders")
    assert "charged <strong>4.50 EUR</strong>" in card
    assert '<span class="modifiers">(Extra cheese, Whipped cream, Almond milk)</span>' in card

    # --- Snapshot: the manager edits the cheese option live on the catalog
    # screen; the placed order keeps its order-time values. ---
    edit_option(manager, toppings, cheese, 90)
    reloaded = clerk.get(f"/api/orders/{order['id']}", headers=ORIGIN).json()
    assert reloaded["charged_total"] == "4.50", "the edit must not rewrite the order's charge"
    assert reloaded["lines"][0]["modifiers"][0]["price_delta"] == "0.50", "the line keeps its order-time delta"

    # --- Ticket: fire the order through the card's transition forms. ---
    fire(clerk, order["id"])
    ticket = clerk.get(f"/orders/{order['id']}/ticket", headers=HTML_ACCEPT)
    assert ticket.status_code == 200, ticket.text
    assert DISH in ticket.text
    assert "1 plate" in ticket.text.lower(), "the modified line prints its plate count"
    assert '<span class="ticket-modifiers">Extra cheese, Whipped cream, Almond milk</span>' in ticket.text
    assert not MONEY_RE.search(ticket.text), "a ticket is a work order, not a bill"

    # --- Stock: the cook logs the run on the production screen; the recipe's
    # exact shares leave stock and the on-hand strip shows the balances. ---
    log_production(clerk, dish, 1)
    production = page_of(clerk, "/production")
    assert f"1 plate(s) of {DISH}" in production, "the run is logged for the dish the order named"
    assert run_lines(production) == {
        "Flour": "0.050 kg",
        "Milk": "0.020 L",
        "Butter": "0.010 kg",
        "Sugar": "0.005 kg",
    }, "one plate of a 20-plate batch deducts each recipe line's exact share"
    assert balances(production) == {
        "Flour": "9.950 kg",
        "Milk": "3.980 L",
        "Butter": "1.990 kg",
        "Sugar": "0.995 kg",
    }, "the on-hand strip shows the balances the run left"