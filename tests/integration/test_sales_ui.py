"""Integration coverage for the sales pages (feature 005; tests first — Principle II).

The two pages a cook uses — `GET /sales` (record an order) and
`GET /sales/{id}/ticket` (print the kitchen ticket) — are pinned at the HTTP
boundary against `contracts/pages.md` conventions this app already follows:

* an HTML navigation without a session gets `303 → /signin?next=<path>` with the
  path percent-encoded, exactly like every other auth-gated page;
* an API-shaped request (no `Accept: text/html`) to the same paths keeps the
  `401 UNAUTHORIZED` envelope, so the negotiation switch is shared, not forked;
* the sales page offers every costed dish as a tap target carrying its id and
  its server-rendered price, states a dish with no saved version instead of
  offering it, and shows the empty state pointing at the recipe page when there
  are no dishes;
* the ticket page prints the sale's dishes, plate counts, ticket number and
  timestamp, and refuses an unknown sale with the `NOT_FOUND` envelope;
* the nav marks Sales as the current page and the ticket page carries the
  print hook the shared script acts on.

Feature 008 (edit order before recording sale) adds the foundational hooks,
pinned the established asset way: `TestClient` runs no JavaScript, so the
behaviours that live in the shipped `/static/app.js` and `/static/app.css` are
pinned by the asset text the server ships, exactly the way the flash and the
clear-after-submit are pinned in `tests/integration/test_ui_feedback.py`. The
rules quoted verbatim from `specs/008-edit-sale-order/contracts/pages.md`:

* §4: "each cart row rendered by `renderCart()` is a `tr.cart-line[data-recipe-id]`"
  and "row order = first-tap order, preserved across edits";
* §7: "After **every** change to the sales cart (tap, `cart-inc`, `cart-dec`,
  `cart-remove`, `cart-clear`, payment-method change) the page writes
  `{lines: [{recipe_id, name, price_cents, plates}], payment_method}` to
  `sessionStorage` under `crepos-cart:/sales`; when the cart becomes empty the
  entry is deleted";
* the cart edit controls are native `<button>`s "at the 44 px tap-target rule
  (003 research R13)".

RED until the foundational implementation lands (T003/T005): `renderCart()` must
emit one `tr.cart-line[data-recipe-id]` per pending line in first-tap order, and
`persistCart()` must write the snapshot above to `sessionStorage` under
`crepos-cart:/sales` after every cart change and delete the entry when the cart
becomes empty.

User Story 1 (correct a plate count, T006) pins the steppers the same way:
every `tr.cart-line` carries native `button.cart-dec` / `button.cart-inc` with
`aria-label="Decrease plates of {name}"` / `"Increase plates of {name}"` (§4,
FR-012), both steppers move one plate through the shared `changePlates` core,
a decrease at 1 plate removes the line, and no control on the page can carry a
zero, negative, or fractional count (FR-007). `tests/integration/
test_sales_flow.py` pins the recorded half: an edited payload records exactly
the edited lines and total, charged at the server's snapshot (FR-005/FR-009).

RED until T007/T008 land: the stepper buttons and their ±1 wiring do not exist
in the shipped assets yet.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
CREPE_NAME = "Crêpe Classique"


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database; no state is shared between tests."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "sales-ui-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in client over the quickstart fixture."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def recipe_id(client: TestClient, name: str) -> int:
    rows = client.get("/api/recipes").json()
    return next(row["id"] for row in rows if row["name"] == name)


def add_versionless_recipe(db_path: Path, name: str) -> int:
    """A dish with no saved version, written straight to the database: no API path
    creates this state, but the row shape exists and the page must state it."""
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


class TestSignInNegotiation:
    def test_sales_page_redirects_anonymous_html_to_signin(self, client):
        response = client.get("/sales", headers={"Accept": "text/html"}, follow_redirects=False)
        assert response.status_code == 303, response.text
        assert response.headers["location"] == "/signin?next=%2Fsales"

    def test_sales_page_answers_api_shaped_anonymous_with_the_envelope(self, client):
        response = client.get("/sales")
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "UNAUTHORIZED"

    def test_ticket_redirects_anonymous_html_to_signin(self, client):
        response = client.get("/sales/1/ticket", headers={"Accept": "text/html"}, follow_redirects=False)
        assert response.status_code == 303, response.text
        assert response.headers["location"] == "/signin?next=%2Fsales%2F1%2Fticket"

    def test_ticket_answers_api_shaped_anonymous_with_the_envelope(self, client):
        response = client.get("/sales/1/ticket")
        assert response.status_code == 401, response.text
        assert response.json()["error"]["code"] == "UNAUTHORIZED"


class TestSalesPage:
    def test_marks_sales_as_the_current_nav_page(self, session):
        response = session.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        assert 'href="/sales" aria-current="page"' in response.text

    def test_offers_each_costed_dish_as_a_tap_with_its_price(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        response = session.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        page = response.text
        assert f'data-recipe-id="{crepe}"' in page
        assert 'data-price="3.00"' in page  # the seeded selling price, server-rendered

    def test_states_a_dish_with_no_saved_version_instead_of_offering_it(self, session, db_path):
        unknown_id = add_versionless_recipe(db_path, "Not costed yet")
        response = session.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        page = response.text
        assert "Not costed yet" in page
        assert f'data-recipe-id="{unknown_id}"' not in page  # not offered as a tap
        assert "no saved version" in page

    def test_empty_state_points_at_the_recipe_page(self, client, db_path):
        """A fresh kitchen has no dishes: the page says so and links to recipes."""
        from app.cli import init_database

        init_database(db_path, login_name=DEMO_LOGIN, display_name="Chef", password=DEMO_PASSWORD)
        login = client.post(
            "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
        )
        assert login.status_code == 200, login.text
        response = client.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        assert 'href="/recipes"' in response.text
        assert "No dishes yet" in response.text


class TestTicketPage:
    def test_prints_the_ordered_dishes_and_the_print_hook(self, session):
        crepe = recipe_id(session, CREPE_NAME)
        sale = session.post(
            "/api/sales",
            json={"lines": [{"recipe_id": crepe, "plates": 2}], "payment_method": "CASH"},
            headers=ORIGIN,
        ).json()
        response = session.get(f"/sales/{sale['id']}/ticket", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        page = response.text
        assert CREPE_NAME in page
        assert "2 plate" in page.lower()
        assert "data-print" in page  # the shared script's print hook
        assert sale["created_at"][:10] in page  # the ticket is dated

    def test_unknown_sale_is_a_not_found_envelope(self, session):
        response = session.get("/sales/4242/ticket", headers={"Accept": "text/html"})
        assert response.status_code == 404, response.text
        assert response.json()["error"]["code"] == "NOT_FOUND"


# --- feature 008 foundational: cart row hook, pending-cart store, tap targets --

CART_KEY = "crepos-cart:/sales"


def function_body(script: str, name: str) -> str:
    """The shipped script's text of one 2-space-indented top-level function."""
    marker = f"function {name}("
    assert marker in script, f"the shipped script must define {name}()"
    start = script.index(marker)
    end = script.find("\n  function ", start + 1)
    return script[start:] if end == -1 else script[start:end]


class TestCartRowHook:
    """§4: every pending line is a `tr.cart-line[data-recipe-id]`, in first-tap order."""

    def test_cart_rows_carry_the_recipe_hook(self, client):
        script = client.get("/static/app.js").text
        body = function_body(script, "renderCart")
        assert "cart-line" in body, "renderCart must tag each row with the cart-line hook"
        assert re.search(r'dataset\.recipeId\s*=|setAttribute\(\s*"data-recipe-id"', body), (
            "each row must carry its recipe id as data-recipe-id"
        )

    def test_rows_keep_first_tap_order(self, client):
        """The cart `Map` is keyed by recipe id in insertion order, so iterating it
        emits first-tap order; edits must never reorder the lines (§4)."""
        script = client.get("/static/app.js").text
        body = function_body(script, "renderCart")
        assert re.search(r"cart\.(values|entries)\(\)", body), (
            "rows must be emitted by iterating the cart Map (insertion = first-tap order)"
        )
        assert "sort" not in body, "renderCart must never reorder the lines"


class TestPendingCartStore:
    """§7: one pending-order store — write after every change, delete when empty."""

    def test_the_script_names_the_contract_key(self, client):
        script = client.get("/static/app.js").text
        assert f'"{CART_KEY}"' in script, f"the store key must be {CART_KEY}"

    def test_the_snapshot_uses_the_contract_shape(self, client):
        script = client.get("/static/app.js").text
        body = function_body(script, "persistCart")
        for field in ("recipe_id", "name", "price_cents", "plates", "payment_method"):
            assert f"{field}:" in body, f"the snapshot must carry {field}"

    def test_the_entry_is_written_after_a_tap(self, client):
        script = client.get("/static/app.js").text
        assert re.search(r'setItem\(\s*"crepos-cart:/sales"', script), (
            "the snapshot must be written to sessionStorage under the contract key"
        )
        assert "persistCart(" in function_body(script, "addPlate"), (
            "tapping a dish is a cart change: it must persist"
        )

    def test_the_payment_method_change_persists(self, client):
        script = client.get("/static/app.js").text
        match = re.search(r'addEventListener\(\s*"change"\s*,\s*[^;]*persistCart\b', script)
        assert match, "a payment-method change is a cart change: it must persist"
        line_start = script.rfind("\n", 0, match.start())
        target = script[line_start : match.start()]
        assert "payment" in target or "sales" in target, (
            "the persisting change listener must be bound to the payment select or the sales form"
        )

    def test_the_entry_is_deleted_when_the_cart_becomes_empty(self, client):
        script = client.get("/static/app.js").text
        body = function_body(script, "persistCart")
        assert re.search(r'removeItem\(\s*"crepos-cart:/sales"', body), (
            "an emptied cart must delete the persisted entry"
        )
        assert "cart.size === 0" in body, "the delete must be keyed to the cart becoming empty"


class TestCartEditTapTarget:
    """The edit controls live on a phone: 44 px at every width (003 research R13)."""

    def test_the_cart_edit_controls_get_the_tap_target_rule(self, client):
        css = client.get("/static/app.css").text
        match = re.search(r"(?:button\.)?\.cart-(?:dec|inc|remove|clear)[^{}]*\{([^}]*)\}", css)
        assert match, "app.css must carry a tap-target rule naming the cart edit controls"
        body = match.group(1)
        assert "min-height: 2.75rem" in body, "the controls need the 44 px tap height"
        assert "min-width: 2.75rem" in body, "the controls need the 44 px tap width"


# --- feature 008 US1: plate steppers on the cart rows (T006, tests first) -----


class TestPlateSteppers:
    """§4 + FR-007: every cart row carries native steppers; a count stays whole
    and at least 1, and a decrease at 1 plate removes the line."""

    def test_cart_rows_carry_the_native_stepper_buttons(self, client):
        """§4: each row rendered by `renderCart()` carries `button.cart-dec` and
        `button.cart-inc` — native `<button>`s (FR-012: keyboard-operable for
        free), `type="button"` because the cart lives inside `form.sales` and a
        stepper without it would submit the order on every tap."""
        script = client.get("/static/app.js").text
        body = function_body(script, "renderCart")
        assert "cart-dec" in body, "each cart row must carry the decrease stepper (button.cart-dec)"
        assert "cart-inc" in body, "each cart row must carry the increase stepper (button.cart-inc)"
        assert re.search(r"""createElement\(\s*["']button["']\s*\)|<button[\s>]""", body), (
            "the steppers must be native <button> elements (FR-012)"
        )
        assert re.search(
            r"""\btype\s*=\s*["']button["']|setAttribute\(\s*["']type["']\s*,\s*["']button["']""",
            body,
        ), 'each stepper must carry type="button": the cart is inside form.sales'

    def test_the_stepper_labels_name_the_dish_and_the_action(self, client):
        """§4: `aria-label="Decrease plates of {name}"` / `"Increase plates of
        {name}"` — the screen reader announces the dish and the action (FR-012).
        The dish name must follow the verb phrase: a static label, or a comment
        quoting the contract, does not satisfy it."""
        script = client.get("/static/app.js").text
        body = function_body(script, "renderCart")
        for verb in ("Decrease plates of", "Increase plates of"):
            assert re.search(
                re.escape(verb) + r"""\s*(?:\$\{[^}]*\bname\b|["']?\s*\+\s*[\w.]*\bname\b)""",
                body,
            ), f'the stepper label must read "{verb} {{name}}" — dish and action (FR-012)'

    def test_the_steppers_keep_the_count_whole_and_at_least_one(self, client):
        """FR-007: decrease lowers the line by 1 and at 1 plate removes it,
        increase raises it by 1 — both through the shared edit core (T004), so
        no path produces a zero, negative, or fractional count."""
        script = client.get("/static/app.js").text
        assert re.search(r"changePlates\([^;]{0,80}?,\s*-\s*1\s*\)", script), (
            "the decrease stepper must call changePlates with -1: one plate down"
        )
        assert re.search(r"changePlates\([^;]{0,80}?,\s*(?:\+\s*)?1\s*\)", script), (
            "the increase stepper must call changePlates with +1: one plate up"
        )
        body = function_body(script, "changePlates")
        assert re.search(r"<\s*=\s*0|<\s*1\b", body), (
            "changePlates must guard the count: a decrease below one plate is refused (FR-007)"
        )
        assert "cart.delete(" in body or "removeLine(" in body, (
            "decreasing a 1-plate line must remove it — a zero-plate row never exists (FR-007)"
        )

    def test_the_sales_page_offers_no_free_text_count_control(self, session):
        """FR-007 + the spec assumption (no free-text at the counter): plate
        counts change only by the ±1 steppers — the page carries no quantity
        field that could hold a zero, negative, or fractional count."""
        response = session.get("/sales", headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text
        assert "<input" not in response.text, (
            "a free-text quantity control would allow a zero, negative, or fractional count (FR-007)"
        )
