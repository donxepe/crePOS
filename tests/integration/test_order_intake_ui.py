"""Integration coverage for the order intake screen (change 6.1, D8).

`GET /orders` is the clerk's screen for the order they are working: the
start form while they hold no order in progress, and the working order —
built and edited while it is in the edit window, carried through its whole
lifecycle — fire, cancel, comp, settle — once they do. Everything here is
asserted at the HTTP boundary over a throwaway database:

* the page contract's negotiation — an anonymous HTML navigation is sent to
  sign in, an API-shaped one keeps the `401` envelope — and the nav marking
  the Orders page current;
* the start form: the channel radio group — nothing checked until chosen —
  one dish radio card per dish carrying name, price, and plate unit, the
  first dish checked by default, a dish with no saved version a disabled
  radio card stating its reason, and the empty entry while no dish exists;
* the topping picker's rendering: a hidden checkbox block per topping-bearing
  dish in both the start-order and add-line forms — one checkbox per option,
  its value the option id, its label the name and the price delta — and no
  block at all for a dish without a modifier group;
* the whole picker flow, end to end (intake-topping-picker, 2.1): a
  build-your-own crepe — the base dish plus a five-topping group at +$10
  each — started with three toppings picked off the rendered block, the
  line recording the three picks, the charge base + 3 × $10 per plate,
  and the kitchen ticket printing the picks;
* the working order's card: its lines with the steppers and remove controls
  (the decrements disabled at one plate), the charged total, the add-line
  form — the same dish radio cards as the start form, the version-less
  dish's disabled card included — the kitchen-ticket link, and the
  lifecycle forms whose visibility
  follows the state — the transition's next step along the forward path,
  cancellation before fire for a clerk and after fire for a manager only,
  comping the manager's alone, settlement at `handed_off` with the channel's
  methods as radios — the first checked, each option reading its kitchen word
  while its value attribute stays the stored name (uber_eats settling as
  PLATFORM without a choice);
* the freezes: a fired order's lines, a comped line, an order comped as a
  whole; and the working-order semantics — the newest in-progress order,
  back to the earlier one when the newest settles, back to the start form
  when it settles;
* an order whose lines were all removed says so and keeps its add-line form.

The orders are driven over the API (the endpoint the screen's own forms
post to), so every assertion stays on the wire: what the page prints is
exactly what the endpoints wrote.

RED until `order_intake.html` renders radio markup (tap-first-dish-grid,
task 2.1): the start form's channel radios, dish radio cards, the add-line
form's dish radio cards, and the settle form's payment-method radios are the
interface task 2.1 must provide.
"""

import re
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import add_manager

from app.cli import seed_demo
from app.ui.display import human_time, iso_time

BASE_URL = "http://testserver"
ORIGIN = {"Origin": BASE_URL}
HTML_ACCEPT = {"Accept": "text/html"}
DISH = "Crêpe Classique"
# The machine hook every printed timestamp must carry (ui-display-language).
TIME_HOOK_RE = re.compile(r'<time[^>]*datetime="([^"]+)"[^>]*>([^<]+)</time>')
MANAGER_LOGIN = "manager"
MANAGER_PASSWORD = "manager-demo-password"

TOPPING_DISH = "Crêpe Constructible"
# The toppings group the picker test dish carries: option name, price delta in whole cents.
TOPPINGS = (("Banana", 1000), ("Strawberry", 1000), ("Whipped cream", 750))

BUILD_YOUR_OWN_DISH = "Crêpe Sur Mesure"
# The build-your-own group 2.1 names: five toppings at +$10 each.
FIVE_TOPPINGS = (("Banana", 1000), ("Strawberry", 1000), ("Whipped cream", 1000),
                 ("Chocolate", 1000), ("Salted caramel", 1000))

# The forward path (design D2), in order: the screen's transition button is
# always the next step along it, and settlement is the move to `paid`.
FORWARD = ["received", "accepted", "fired", "ready", "handed_off", "paid", "closed"]


@pytest.fixture()
def manager_session(client: TestClient, db_path: Path) -> TestClient:
    """A logged-in manager: the gate for comping and post-fire cancellation.
    Never mixed with `session` in one test — the login overwrites the cookie
    of the same client."""
    seed_demo(db_path, login_name="chef", password="kitchen-demo-password")
    add_manager(db_path, MANAGER_LOGIN, MANAGER_PASSWORD)
    response = client.post(
        "/auth/login", json={"login_name": MANAGER_LOGIN, "password": MANAGER_PASSWORD}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    return client


def add_staff(db_path: Path, login_name: str, password: str) -> None:
    """A staff account with the default (clerk) role, written straight to the
    database — for the page with no demo data, so the catalog is empty."""
    from app.db import build_engine, session_factory
    from app.models import create_schema
    from app.models.user import User, hash_password

    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            session.add(
                User(login_name=login_name, display_name="Chef", password_hash=hash_password(password))
            )
            session.commit()
    finally:
        engine.dispose()


def add_versionless_recipe(db_path: Path, name: str) -> int:
    """A dish with no saved version, written straight to the database."""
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


def add_modifier_option(db_path: Path, recipe_name: str, name: str, price_delta_cents: int) -> int:
    """One modifier option in a catalog group the dish references, written straight
    to the database: the group is global and the recipe-level join carries the
    reference — the shape the catalog endpoints create (the recipe save carries
    group references, not inline definitions, 3.1)."""
    from sqlalchemy import select

    from app.db import build_engine, session_factory
    from app.models import create_schema
    from app.models.modifier import ModifierGroup, ModifierOption
    from app.models.recipe import Recipe, RecipeModifierGroup

    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            recipe = session.scalar(select(Recipe).where(Recipe.name == recipe_name))
            assert recipe is not None and recipe.current_version is not None
            group = ModifierGroup(name="Extras")
            session.add(group)
            session.flush()
            option = ModifierOption(modifier_group_id=group.id, name=name, price_delta_cents=price_delta_cents)
            session.add(option)
            session.add(RecipeModifierGroup(recipe_id=recipe.id, modifier_group_id=group.id))
            session.commit()
            return option.id
    finally:
        engine.dispose()


def topping_options(db_path: Path, recipe_name: str) -> list[tuple[int, str, int]]:
    """The option ids, names, and whole-cent price deltas of the dish's referenced
    groups, read straight from the database — the same rows the page's picker
    renders from (the recipe_toppings read shape, D3)."""
    from sqlalchemy import select

    from app.db import build_engine, session_factory
    from app.models.modifier import ModifierGroup, ModifierOption
    from app.models.recipe import Recipe, RecipeModifierGroup

    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            recipe = session.scalar(select(Recipe).where(Recipe.name == recipe_name))
            assert recipe is not None
            rows = session.execute(
                select(ModifierOption.id, ModifierOption.name, ModifierOption.price_delta_cents)
                .join(ModifierGroup, ModifierOption.modifier_group_id == ModifierGroup.id)
                .join(RecipeModifierGroup, RecipeModifierGroup.modifier_group_id == ModifierGroup.id)
                .where(RecipeModifierGroup.recipe_id == recipe.id)
                .order_by(ModifierOption.id)
            ).all()
            return [(row[0], row[1], row[2]) for row in rows]
    finally:
        engine.dispose()


def create_topping_dish(
    client: TestClient, db_path: Path, name: str, toppings: tuple[tuple[str, int], ...]
) -> tuple[int, list[tuple[int, str, int]]]:
    """A dish carrying a toppings modifier group, created over the recipe API and
    referenced to the group through the recipe-level join (shared-topping-catalog
    D2): the save carries group references, not inline definitions (3.1), so the
    fixture writes the catalog group, its options, and the join row straight to the
    database — the precedent the dish-reference tests set — and returns the option
    ids, names, and deltas the page renders from."""
    from sqlalchemy import select

    from app.db import build_engine, session_factory
    from app.models.modifier import ModifierGroup, ModifierOption
    from app.models.recipe import Recipe, RecipeModifierGroup

    response = client.post(
        "/api/recipes",
        json={
            "name": name,
            "plates_per_batch": 20,
            "selling_price": "4.00",
            "lines": [{"ingredient_id": ingredient_id(client, "Flour"), "quantity_per_batch": "1.000"}],
        },
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            recipe = session.scalar(select(Recipe).where(Recipe.name == name))
            assert recipe is not None, f"{name} was not saved"
            group = ModifierGroup(name="Toppings")
            session.add(group)
            session.flush()
            for option_name, delta in toppings:
                session.add(ModifierOption(modifier_group_id=group.id, name=option_name, price_delta_cents=delta))
            session.add(RecipeModifierGroup(recipe_id=recipe.id, modifier_group_id=group.id))
            session.commit()
    finally:
        engine.dispose()
    return dish_id(client, name), topping_options(db_path, name)


def dish_id(client: TestClient, name: str = DISH) -> int:
    rows = client.get("/api/recipes").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded dish {name!r} missing from the catalog"
    return by_name[name]["id"]


def ingredient_id(client: TestClient, name: str) -> int:
    rows = client.get("/api/ingredients").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded ingredient {name!r} missing from the stock list"
    return by_name[name]["id"]


def intake(client: TestClient, channel: str = "counter", *, plates: int = 2) -> dict:
    """One intake over the seeded dish; the order the screen will show."""
    response = client.post(
        "/api/orders",
        json={"channel": channel, "lines": [{"recipe_id": dish_id(client), "plates": plates}]},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def advance_to(client: TestClient, order_id: int, target: str) -> dict:
    """Walk the order along the forward path to `target`, one transition each."""
    row = client.get(f"/api/orders/{order_id}", headers=ORIGIN).json()
    while row["status"] != target:
        nxt = FORWARD[FORWARD.index(row["status"]) + 1]
        response = client.post(f"/api/orders/{order_id}/transition", json={"to_status": nxt}, headers=ORIGIN)
        assert response.status_code == 200, response.text
        row = response.json()
    return row


def settle(client: TestClient, order_id: int, method: str | None = None) -> dict:
    body = {} if method is None else {"payment_method": method}
    response = client.post(f"/api/orders/{order_id}/settle", json=body, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def comp(client: TestClient, order_id: int, reason: str = "apology", line_id: int | None = None) -> dict:
    body: dict[str, object] = {"reason": reason}
    if line_id is not None:
        body["order_line_id"] = line_id
    response = client.post(f"/api/orders/{order_id}/comp", json=body, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.json()


def page(client: TestClient) -> str:
    response = client.get("/orders", headers=HTML_ACCEPT)
    assert response.status_code == 200, response.text
    return response.text


# Radio-card markup (tap-first-dish-grid, D1): the parsers the radio
# assertions read — a page's radio group, one radio's tag, one card's text.


def radios(body: str, name: str) -> list[str]:
    """Every radio input named `name`, in DOM order, as its full opening tag.

    The intake contract (design D1): a radio renders as
    `<input type="radio" name="…" …>` — `type` then `name`, with `value`,
    `checked`, and `disabled` in any order after.
    """
    return re.findall(rf'<input type="radio" name="{name}"[^>]*>', body)


def radio_value(tag: str) -> str:
    """The value a radio's opening tag carries."""
    match = re.search(r'value="([^"]*)"', tag)
    assert match is not None, f"radio tag carries no value: {tag}"
    return match.group(1)


def radio_tag(body: str, name: str, value: str) -> str:
    """The one radio named `name` whose value is `value` — its opening tag."""
    matches = [tag for tag in radios(body, name) if f'value="{value}"' in tag]
    assert len(matches) == 1, f"expected exactly one {name} radio valued {value!r}, found {len(matches)}"
    return matches[0]


def dish_card(body: str, dish: int) -> str:
    """The visible text of the dish card holding dish `dish`'s radio: the label
    wrapping it, tags stripped — the card's text, as the clerk reads it."""
    match = re.search(
        rf'<label\b[^>]*>(?:(?!</?label\b)[\s\S])*?name="recipe_id"(?:(?!</?label\b)[\s\S])*?'
        rf'value="{dish}"(?:(?!</?label\b)[\s\S])*?</label>',
        body,
    )
    assert match is not None, f"no dish card renders a radio for dish {dish}"
    return re.sub(r"<[^>]+>", " ", match.group(0))


def payment_option(body: str, method: str) -> str:
    """The visible text of the settle form's payment option carrying the radio
    valued `method`: the label wrapping it, tags stripped — the words the clerk
    reads beside the option's machine hook."""
    match = re.search(
        rf'<label class="payment-option"(?:(?!</?label\b)[\s\S])*?name="payment_method"(?:(?!</?label\b)[\s\S])*?'
        rf'value="{method}"(?:(?!</?label\b)[\s\S])*?</label>',
        body,
    )
    assert match is not None, f"the settle form renders no payment option valued {method!r}"
    return re.sub(r"<[^>]+>", " ", match.group(0)).strip()


# --------------------------------------------------------------- page contract


def test_anonymous_html_navigation_redirects_to_signin(client: TestClient):
    response = client.get("/orders", headers=HTML_ACCEPT, follow_redirects=False)
    assert response.status_code == 303, response.text
    assert response.headers["location"] == "/signin?next=%2Forders"


def test_anonymous_api_request_keeps_the_unauthorized_envelope(client: TestClient):
    response = client.get("/orders")
    assert response.status_code == 401, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == "UNAUTHORIZED"


def test_the_nav_marks_the_orders_page_current(session: TestClient):
    assert '<a href="/orders" aria-current="page">Orders</a>' in page(session)
    other = session.get("/recipes", headers=HTML_ACCEPT)
    assert other.status_code == 200, other.text
    assert '<a href="/orders" aria-current="page">' not in other.text
    assert '<a href="/orders">Orders</a>' in other.text


# ----------------------------------------------------------------- start form


def test_the_start_form_offers_channel_radios_and_dish_cards(session: TestClient, db_path: Path):
    """The start form's choices are radios (tap-first-dish-grid, D1/D5/D6): the
    channel is a radio group with nothing checked until chosen, every dish is a
    radio card whose text carries name, price, and plate unit, the first dish is
    checked by default, and a dish with no saved version is a disabled radio card
    stating its reason. RED until `order_intake.html` renders radio markup (2.1).
    """
    orphan = add_versionless_recipe(db_path, "Mystery special")
    body = page(session)
    assert 'class="order order-start" action="/api/orders"' in body

    # Channel: one radio per channel, nothing checked until chosen (D6).
    channels = radios(body, "channel")
    assert {radio_value(tag) for tag in channels} == {"whatsapp", "uber_eats", "counter"}
    assert not any("checked" in tag for tag in channels)

    # Dishes: one radio card per dish; the first dish (the catalog is in name
    # order) is checked by default; the card's text carries name, price, and
    # plate unit.
    crepe = dish_id(session)
    dish_radios = radios(body, "recipe_id")
    assert {radio_value(tag) for tag in dish_radios} == {str(crepe), str(orphan)}
    assert "checked" in radio_tag(body, "recipe_id", str(crepe))
    assert f"{DISH} — 3.00 EUR / plate" in dish_card(body, crepe)

    # A dish with no saved version has no price to charge: a disabled radio
    # whose card states the reason (D5).
    assert "disabled" in radio_tag(body, "recipe_id", str(orphan))
    assert "no saved version" in dish_card(body, orphan)

    assert 'name="plates" type="number" min="1" step="1" value="1" required' in body


def test_the_add_line_form_offers_the_same_dish_radio_group(session: TestClient, db_path: Path):
    """With an order in progress, the add-line form renders the start form's
    dish radio group (tap-first-dish-grid, D1/D5): one radio card per dish
    whose text carries name, price, and plate unit, and a dish with no saved
    version a disabled radio card stating its reason. RED until
    `order_intake.html` renders radio markup (2.1).
    """
    orphan = add_versionless_recipe(db_path, "Mystery special")
    order = intake(session)
    body = page(session)
    assert f'<form class="order order-add" action="/api/orders/{order["id"]}/lines">' in body

    # The same dish radio group as the start form: one radio per dish, and
    # the card's text carries name, price, and plate unit.
    crepe = dish_id(session)
    dish_radios = radios(body, "recipe_id")
    assert {radio_value(tag) for tag in dish_radios} == {str(crepe), str(orphan)}
    assert f"{DISH} — 3.00 EUR / plate" in dish_card(body, crepe)

    # A dish with no saved version has no price to charge: a disabled radio
    # whose card states the reason (D5).
    assert "disabled" in radio_tag(body, "recipe_id", str(orphan))
    assert "no saved version" in dish_card(body, orphan)


def test_the_entry_is_empty_until_a_dish_exists(client: TestClient, db_path: Path):
    add_staff(db_path, "chef", "kitchen-demo-password")
    response = client.post(
        "/auth/login", json={"login_name": "chef", "password": "kitchen-demo-password"}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    body = page(client)
    assert "No dishes yet" in body
    assert 'class="order order-start"' not in body


# ------------------------------------------------------------- topping picker


def assert_topping_block(body: str, topping_dish_id: int, options: list[tuple[int, str, int]]) -> None:
    """The topping-bearing dish's hidden block: one checkbox per option —
    value the option id, label the name and its price delta — every figure
    the server rendered."""
    assert f'<div class="order-toppings" data-recipe-id="{topping_dish_id}" hidden>' in body
    for option_id, option_name, delta_cents in options:
        assert f'<input type="checkbox" class="order-topping" value="{option_id}">' in body
        assert f"{option_name} (+{delta_cents / 100:.2f})" in body


def test_the_start_form_offers_a_checkbox_per_topping_option(session: TestClient, db_path: Path):
    topping_dish_id, options = create_topping_dish(session, db_path, TOPPING_DISH, TOPPINGS)
    body = page(session)
    assert_topping_block(body, topping_dish_id, options)
    # The seeded dish carries no modifier group: no block for it.
    assert f'data-recipe-id="{dish_id(session)}"' not in body


def test_the_add_line_form_offers_the_same_topping_checkboxes(session: TestClient, db_path: Path):
    topping_dish_id, options = create_topping_dish(session, db_path, TOPPING_DISH, TOPPINGS)
    intake(session)
    body = page(session)
    assert_topping_block(body, topping_dish_id, options)
    assert f'data-recipe-id="{dish_id(session)}"' not in body


# --------------------------------------- end-to-end: picker feeding the order


def rendered_topping_ids(body: str, dish: int) -> list[int]:
    """The option ids the screen's picker offers for one dish — read out of the
    rendered block itself, the exact ids `app.js` collects from the checked
    inputs, so the test picks what the page actually presented."""
    block = re.search(
        rf'<div class="order-toppings" data-recipe-id="{dish}"[^>]*>(.*?)</div>', body, re.DOTALL
    )
    assert block is not None, "the dish rendered no topping block"
    return [int(value) for value in re.findall(r'class="order-topping" value="(\d+)"', block.group(1))]


def test_the_picker_feeds_a_whole_build_your_own_order_end_to_end(session: TestClient, db_path: Path):
    """The whole feature over the real screen's data (intake-topping-picker, 2.1):
    a build-your-own crepe — the base dish plus a five-topping group at +$10
    each — started with three toppings selected; the order line records the
    three toppings, the charged total is base + 3 × $10 per plate, and the
    kitchen ticket prints them. The write path's own contract is
    `tests/contract/test_orders_lines_contract.py`'s; this checks the picker
    feeding it (Principle III)."""
    dish, options = create_topping_dish(session, db_path, BUILD_YOUR_OWN_DISH, FIVE_TOPPINGS)
    body = page(session)

    # The picker offers exactly the referenced group's five options, in render order.
    offered = rendered_topping_ids(body, dish)
    assert offered == [option_id for option_id, _, _ in options]

    # The clerk checks three of them — the ids the page rendered, as toppingIds
    # collects them — and starts the order the way the order-start form does.
    picked = offered[:3]
    picked_names = [name for option_id, name, _ in options if option_id in picked]
    base = Decimal(
        next(row["selling_price"] for row in session.get("/api/recipes").json() if row["id"] == dish)
    )
    plates = 2
    response = session.post(
        "/api/orders",
        json={"channel": "counter", "lines": [{"recipe_id": dish, "plates": plates, "modifiers": picked}]},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    order = response.json()

    # The line records the three toppings, in tap order, at their snapshotted deltas.
    line = order["lines"][0]
    assert [(entry["name"], entry["price_delta"]) for entry in line["modifiers"]] == [
        (name, "10.00") for name in picked_names
    ]

    # The charge is base + 3 × $10 per plate — on the line and on the order's total.
    expected = (base + 30) * plates
    assert Decimal(line["line_total"]) == expected
    assert Decimal(order["charged_total"]) == expected

    # The screen's working order prints the picks, and the kitchen ticket prints them.
    body = page(session)
    assert f'<span class="modifiers">({", ".join(picked_names)})</span>' in body
    ticket = session.get(f"/orders/{order['id']}/ticket", headers=HTML_ACCEPT)
    assert ticket.status_code == 200, ticket.text
    assert f'<span class="ticket-modifiers">{", ".join(picked_names)}</span>' in ticket.text


# ------------------------------------------------------------- working order


def test_the_working_order_renders_its_lines_and_lifecycle(session: TestClient):
    order = intake(session)
    body = page(session)
    assert f'<section class="order" data-order-id="{order["id"]}">' in body
    # The heading names the order and its lifecycle state; the state rides
    # the heat-coded chip (the words stay the cue, the hue reinforces).
    assert f'Order #{order["id"]} — <span class="chip chip-received">Received</span>' in body
    assert "Counter" in body and "by Chef" in body
    assert f"charged <strong>{order['charged_total']} EUR</strong>" in body
    line = order["lines"][0]
    assert f'<form class="order order-line-edit" action="/api/orders/{order["id"]}/lines/{line["id"]}" data-method="PATCH">' in body
    assert f'<input type="hidden" name="plates" value="{line["plates"]}">' in body
    assert f'aria-label="Decrease plates of {DISH}"' in body
    assert f'aria-label="Increase plates of {DISH}"' in body
    assert f'aria-label="Remove {DISH} from the order"' in body
    assert f'<form class="order order-add" action="/api/orders/{order["id"]}/lines">' in body
    # The lifecycle: the next step along the forward path, and cancellation —
    # a clerk cancels before the order is fired.
    assert 'data-to-status="accepted"' in body and "Accept the order" in body
    assert "Cancel the order" in body
    # Not yet: settlement is handed_off's, comping is the manager's.
    assert "Settle the order" not in body
    assert "Comp" not in body
    assert f'href="/orders/{order["id"]}/ticket"' in body


def test_the_received_instant_carries_its_machine_hook(session: TestClient):
    """ui-display-language "Staff screens render timestamps in kitchen language":
    the intake header's received instant prints in kitchen form *and* travels in a
    `<time datetime>` hook, so a reader's browser can re-print it in their own zone
    instead of the server's UTC."""
    order = intake(session)
    body = page(session)
    hook = TIME_HOOK_RE.search(body)
    assert hook is not None, "the received instant carries no <time datetime> hook"
    assert hook.group(1) == iso_time(order["created_at"]), (
        f"the hook carries {hook.group(1)!r}, the API's instant is {order['created_at']!r}"
    )
    assert hook.group(2) == human_time(order["created_at"]), (
        f"the text reads {hook.group(2)!r}, not the kitchen form of {order['created_at']!r}"
    )


def test_the_decrement_button_is_disabled_at_one_plate(session: TestClient):
    intake(session, plates=1)
    body = page(session)
    assert f'aria-label="Decrease plates of {DISH}" disabled' in body
    assert f'aria-label="Increase plates of {DISH}"' in body


def test_a_fired_order_keeps_its_screen_frozen(session: TestClient):
    order = intake(session)
    advance_to(session, order["id"], "fired")
    body = page(session)
    # The edit window is closed: no steppers, no remove, no add-line form.
    assert "order-line-edit" not in body
    assert "order-line-remove" not in body
    assert "order-add" not in body
    # The lifecycle carries on: the next step is ready, and a clerk no longer
    # cancels at or after firing.
    assert 'data-to-status="ready"' in body and "Mark ready" in body
    assert "Cancel the order" not in body
    assert f'href="/orders/{order["id"]}/ticket"' in body


def test_transition_labels_follow_the_forward_path(session: TestClient):
    order = intake(session)
    labels = {
        "received": ("accepted", "Accept the order"),
        "accepted": ("fired", "Fire to the kitchen"),
        "fired": ("ready", "Mark ready"),
        "ready": ("handed_off", "Hand off to the customer"),
    }
    for status, (nxt, label) in labels.items():
        assert session.get(f"/api/orders/{order['id']}", headers=ORIGIN).json()["status"] == status
        body = page(session)
        assert f'data-to-status="{nxt}"' in body, f"at {status}: no transition to {nxt}"
        assert label in body, f"at {status}: no {label!r} button"
        response = session.post(
            f"/api/orders/{order['id']}/transition", json={"to_status": nxt}, headers=ORIGIN
        )
        assert response.status_code == 200, response.text
    # At handed_off the transition is settlement's, not the path's: no
    # transition button, the settle form instead.
    body = page(session)
    assert "order-transition" not in body
    assert "Settle the order" in body


def test_the_clerk_can_cancel_before_fire_only(session: TestClient):
    order = intake(session)
    assert "Cancel the order" in page(session)
    advance_to(session, order["id"], "fired")
    assert "Cancel the order" not in page(session)


def test_a_manager_can_cancel_after_fire(manager_session: TestClient):
    order = intake(manager_session)
    advance_to(manager_session, order["id"], "fired")
    body = page(manager_session)
    assert "Cancel the order" in body
    assert 'name="reason"' in body


# -------------------------------------------------------------------- comping


def test_the_clerk_sees_no_comp_forms(session: TestClient):
    intake(session)
    body = page(session)
    assert "Comp" not in body


def test_the_manager_can_comp_the_whole_order(manager_session: TestClient):
    order = intake(manager_session)
    body = page(manager_session)
    assert "Comp the whole order" in body
    line = order["lines"][0]
    assert f'data-line-id="{line["id"]}"' in body and "Comp line" in body
    comp(manager_session, order["id"])
    body = page(manager_session)
    # The whole order is comped: the comp forms are gone, and the lines are
    # frozen like a fired order's — the charge is the audit record. (The
    # add-line form stays: the edit window is still open, and a new line is
    # a new charge the endpoint prices on its own.)
    assert "Comp the whole order" not in body
    assert "Comp line" not in body
    assert "order-line-edit" not in body


def test_a_comped_line_loses_its_edit_controls(manager_session: TestClient):
    order = intake(manager_session, plates=1)
    # The same dish twice: one line comped, the other still editable.
    added = manager_session.post(
        f"/api/orders/{order['id']}/lines",
        json={"recipe_id": dish_id(manager_session), "plates": 2},
        headers=ORIGIN,
    ).json()
    comped_id = order["lines"][0]["id"]
    comp(manager_session, order["id"], line_id=comped_id)
    body = page(manager_session)
    # Exactly the un-comped line keeps its controls.
    assert body.count('class="order order-line-edit"') == 1
    assert body.count("order-line-remove") == 1
    assert f'action="/api/orders/{order["id"]}/lines/{added["lines"][1]["id"]}"' in body


def test_a_modified_line_prints_its_options(session: TestClient, db_path: Path):
    option = add_modifier_option(db_path, DISH, "Extra cheese", 50)
    session.post(
        "/api/orders",
        json={"channel": "counter", "lines": [{"recipe_id": dish_id(session), "plates": 1, "modifiers": [option]}]},
        headers=ORIGIN,
    )
    body = page(session)
    assert "Extra cheese" in body


# ------------------------------------------------------------------- settling


def test_a_whatsapp_order_settles_with_a_method_choice(session: TestClient):
    order = intake(session, channel="whatsapp")
    advance_to(session, order["id"], "handed_off")
    body = page(session)
    # Two or more methods: the settle form offers them as radios (D1), the
    # first method checked by default (D6). RED until `order_intake.html`
    # renders radio markup (tap-first-dish-grid, 2.1).
    methods = radios(body, "payment_method")
    assert {radio_value(tag) for tag in methods} == {"CASH", "CARD", "TRANSFER"}
    assert sum("checked" in tag for tag in methods) == 1
    assert "checked" in methods[0]
    settle(session, order["id"], "CASH")
    # Settled: the screen is back to the start form, the order left it.
    body = page(session)
    assert "Start an order" in body
    assert "order-line-edit" not in body


def test_the_settle_form_reads_its_payment_radios_in_kitchen_words(session: TestClient):
    """ui-display-language: the settle form's payment options read as kitchen
    words while their value attributes stay the stored enum names — the machine
    hook (what the form posts and the settlement stores) remains raw, the words
    beside it are the kitchen's (spec: "Payment choices read as words")."""
    order = intake(session, channel="whatsapp")
    advance_to(session, order["id"], "handed_off")
    body = page(session)
    # The value attributes are the stored names: the form posts what the
    # settlement stores, unchanged.
    methods = radios(body, "payment_method")
    assert {radio_value(tag) for tag in methods} == {"CASH", "CARD", "TRANSFER"}
    # The words beside each radio are its kitchen word, never the stored enum.
    for stored, kitchen in (("CASH", "Cash"), ("CARD", "Card"), ("TRANSFER", "Transfer")):
        assert payment_option(body, stored) == kitchen, f"{stored} does not read as {kitchen!r}"


def test_an_uber_eats_order_settles_without_a_method_choice(session: TestClient):
    order = intake(session, channel="uber_eats")
    advance_to(session, order["id"], "handed_off")
    body = page(session)
    # The platform collects the money; the clerk only records that it did.
    assert 'name="payment_method"' not in body
    assert "settles through the platform" in body
    settle(session, order["id"])
    assert "Start an order" in page(session)


# -------------------------------------------------------- working-order scope


def test_the_screen_shows_the_newest_in_progress_order(session: TestClient):
    first = intake(session)
    second = intake(session, channel="whatsapp")
    body = page(session)
    assert f'data-order-id="{second["id"]}"' in body
    assert f'data-order-id="{first["id"]}"' not in body
    # The newest settles: the screen falls back to the earlier one.
    advance_to(session, second["id"], "handed_off")
    settle(session, second["id"], "CASH")
    body = page(session)
    assert f'data-order-id="{first["id"]}"' in body
    assert f'data-order-id="{second["id"]}"' not in body


def test_an_order_whose_lines_were_all_removed_says_so(session: TestClient):
    order = intake(session)
    line = order["lines"][0]
    response = session.delete(f"/api/orders/{order['id']}/lines/{line['id']}", headers=ORIGIN)
    assert response.status_code == 200, response.text
    body = page(session)
    assert "No lines yet" in body
    # The edit window is open: the add-line form stays.
    assert f'<form class="order order-add" action="/api/orders/{order["id"]}/lines">' in body