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

User Story 2 (remove a line, T010) pins the same way: every `tr.cart-line`
carries `button.cart-remove` — native, `type="button"`, and
`aria-label="Remove {name} from the order"` (§4, FR-012) — wired through the
shared `removeLine` core so exactly the named line is deleted while the other
line and its count survive; an emptied cart shows `#sales-cart-empty`
("Nothing tapped yet") and hides the cart table; and the on-screen empty-order
refusal ("Tap at least one dish…") stands with nothing sent — FR-006: "System
MUST refuse to record an order that has been edited down to nothing, with the
existing on-screen refusal and no submission".
`tests/integration/test_sales_flow.py` pins the recorded half: a payload with
one of two lines removed records only the remaining dish at its tapped count,
and an order edited down to nothing is still refused (FR-002/FR-005/FR-006).

RED until T011 lands: the `cart-remove` button and its wiring through
`removeLine` do not exist in the shipped assets yet. The flow-side pins are
green by design — research R5: the write contract already accepts exactly what
an edited order produces, and every refusal is server-side today.

User Story 3 (keep an edited order through a reload or session expiry, T012)
pins the recovery half of FR-011 and the clear control of FR-010 the same way.
FR-011: "System MUST restore an edited pending order after a page reload: the
cart shows the edited lines and counts as left, not the original taps and not
empty. ... a recorded (or cleared) order is never restored" — and §7's
replacement spells out the mechanism: "On page load the entry is read and the
cart is rebuilt from the stored snapshot **without** requiring the dish's
button to exist ... A successful `POST /api/sales` and a `cart-clear` both
delete the entry ... An entry that fails to parse, or whose `plates` is not a
whole number ≥ 1, is discarded on read. A non-empty restored cart states in
the form's `role="status"` region that the pending order was recovered." §4
adds the control: `button.cart-clear` (in `form.sales`, `type="button"`)
"empties the whole order and deletes its persisted entry (FR-010);
`aria-label="Clear the whole order"`; never submits".

RED until T013/T014 land: the `cart-clear` control, its wiring to
`clearOrder()`, and the deletion of the §7 sales refill branch (`refillCart`,
the `entry.kind === "sales"` path) do not exist in the shipped assets yet.
The restore/discard/status/recorded-delete pins are green by design — the
T005 foundation already landed the load-time restore; they pin that the
T013/T014 cutover keeps it, recovery now being the load-time restore alone.
`tests/integration/test_sales_flow.py` pins the recorded half: the order read
back from the persisted shape records exactly the snapshot's order
(FR-005/FR-009, FR-011 scenario 3).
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


# --- feature 008 US2: line removal on the cart rows (T010, tests first) -----


class TestLineRemoval:
    """§4 + FR-002/FR-006: every cart row carries a remove control routed
    through the shared edit core; an emptied order still shows the empty state
    and is still refused."""

    def test_cart_rows_carry_the_remove_button(self, client):
        """§4: each row rendered by `renderCart()` carries `button.cart-remove`
        — a native `<button>` (FR-012: keyboard-operable for free) with
        `type="button"`, because the cart lives inside `form.sales` and a
        remove button without it would submit the order on every tap."""
        script = client.get("/static/app.js").text
        body = function_body(script, "renderCart")
        assert "cart-remove" in body, "each cart row must carry the remove control (button.cart-remove, §4)"
        assert re.search(r"""createElement\(\s*["']button["']\s*\)|<button[\s>]""", body), (
            "the remove control must be a native <button> element (FR-012)"
        )
        assert re.search(
            r"""\btype\s*=\s*["']button["']|setAttribute\(\s*["']type["']\s*,\s*["']button["']""",
            body,
        ), 'the remove control must carry type="button": the cart is inside form.sales'

    def test_the_remove_button_labels_the_dish_and_the_action(self, client):
        """§4: `aria-label="Remove {name} from the order"` — the screen reader
        announces the dish and the action (FR-012). The dish name must follow
        the verb phrase: a static label, or a comment quoting the contract,
        does not satisfy it."""
        script = client.get("/static/app.js").text
        body = function_body(script, "renderCart")
        match = re.search(r'setAttribute\(\s*"aria-label"\s*,\s*[^;]*Remove[^;]*\)', body)
        assert match, 'the remove button must carry an aria-label naming the dish and the action (FR-012)'
        label = match.group(0)
        assert re.search(
            r"""Remove\s*(?:\$\{[^}]*\bname\b|["']?\s*\+\s*[\w.]*\bname\b)""",
            label,
        ), 'the label must read "Remove {name} from the order" — the dish name follows the verb'
        assert "from the order" in label, "the label must name the action: removing the dish from the order (§4)"

    def test_removing_one_line_deletes_only_that_line(self, client):
        """US2 scenario 1: the remove control deletes exactly the line it names —
        the other line and its count survive — through the shared edit core
        (T004), never a whole-cart clear."""
        script = client.get("/static/app.js").text
        body = function_body(script, "removeLine")
        assert re.search(r"cart\.delete\(\s*recipeId\s*\)", body), (
            "removeLine must delete exactly the line it names — the other line and its count survive"
        )
        assert "cart.clear(" not in body, "removing one line must not empty the whole order (FR-002)"
        assert "renderCart(" in body and "persistCart(" in body, (
            "removal re-renders (the amount recomputes, FR-004) and persists the edited snapshot (§7)"
        )

    def test_the_remove_button_is_wired_through_the_shared_edit_core(self, client):
        """The remove button is rebuilt by `renderCart()` on every edit, so its
        handler delegates from `form.sales` — the pattern the steppers use —
        and routes through `removeLine()` (T004): no story carries its own
        mutation path."""
        script = client.get("/static/app.js").text
        assert re.search(r'\.closest\(\s*"button\.cart-remove"\s*\)', script), (
            "the remove button must be wired by delegation from form.sales"
        )
        assert re.search(r"(?<!function )removeLine\(", script), (
            "the remove wiring must call the shared edit core removeLine() — not mutate the cart itself"
        )

    def test_removing_the_last_line_shows_the_empty_state_and_hides_the_table(self, client, session):
        """US2 scenario 2: an order edited down to nothing shows the "nothing
        tapped yet" state — `#sales-cart-empty` reappears and the cart table is
        hidden — and the page carries the note's text."""
        script = client.get("/static/app.js").text
        body = function_body(script, "renderCart")
        assert re.search(r'getElementById\(\s*"sales-cart-empty"\s*\)', body), (
            "the empty state must be the page's #sales-cart-empty note"
        )
        assert re.search(r"emptyNote\.hidden\s*=\s*cart\.size\s*>\s*0", body), (
            "the empty note must show again when the cart becomes empty"
        )
        assert re.search(r"table\.hidden\s*=\s*cart\.size\s*===\s*0", body), (
            "the cart table must be hidden when the cart becomes empty"
        )
        page = session.get("/sales", headers={"Accept": "text/html"})
        assert page.status_code == 200, page.text
        assert 'id="sales-cart-empty"' in page.text
        assert "Nothing tapped yet" in page.text, "the empty state names itself: nothing tapped yet"

    def test_the_empty_order_refusal_stands_with_nothing_sent(self, client):
        """FR-006 + US2 scenario 3: an order edited down to nothing is refused
        on screen with the existing message, and the refusal returns before any
        request is sent — nothing goes to the server."""
        script = client.get("/static/app.js").text
        body = function_body(script, "localProblem")
        assert re.search(r'form\.classList\.contains\(\s*"sales"\s*\)\s*&&\s*cart\.size\s*===\s*0', body), (
            "the sales form must still be refused while its cart is empty (FR-006)"
        )
        assert "Tap at least one dish" in body, "the refusal must keep the existing on-screen message"
        submit_body = function_body(script, "submit")
        assert re.search(r"if \(problem\) \{[^}]*?return;", submit_body), (
            "the refusal must return before any fetch — nothing is sent"
        )


# --- feature 008 US3: recovery, clear control, §7 branch deletion (T012, tests first) -----


class TestPendingOrderRestoredOnLoad:
    """FR-011 + §7: the persisted snapshot is the order as left — the edited
    counts, not the original taps, and not empty. Once the §7 sales branch is
    deleted (T014) this load-time restore is the only recovery path, so the
    pins below guard that cutover."""

    def test_the_load_time_restore_rebuilds_the_cart_from_the_snapshot(self, client):
        """US3 scenario 1 / FR-011: on page load the entry is read and the cart
        is rebuilt from the stored snapshot — the snapshot's counts (the edited
        ones), never the original taps, and not empty."""
        script = client.get("/static/app.js").text
        body = function_body(script, "restoreCart")
        assert 'getItem("crepos-cart:/sales"' in body, (
            "the restore must read the pending-order entry under the contract key (§7)"
        )
        assert re.search(r"plates:\s*line\.plates", body), (
            "a restored line must carry the snapshot's plate count — the edited "
            "count, not the original taps (FR-011)"
        )
        assert re.search(r"(?<!function )restoreCart\(", script), (
            "the restore must run on page load, wired from the sales-form setup"
        )

    def test_the_restore_needs_no_dish_button(self, client):
        """§7 edge case: a dish deleted while the order waited keeps its line —
        the restore rebuilds from the snapshot's own name/price/plates and
        never queries the page's dish buttons (recording is then refused
        server-side, naming the dish)."""
        script = client.get("/static/app.js").text
        body = function_body(script, "restoreCart")
        assert "button.dish" not in body, (
            "the restore must not require the dish's button to exist — a vanished dish keeps its line (§7)"
        )
        assert re.search(r"name:\s*String\(line\.name", body), (
            "the restored line's name comes from the snapshot, not from the page"
        )
        assert "price_cents" in body, (
            "the restored line's price comes from the snapshot's price_cents (§7 shape)"
        )

    def test_a_corrupt_entry_is_discarded(self, client):
        """§7: an entry that fails to parse, or whose `plates` is not a whole
        number ≥ 1, is discarded on read — deleted, cart starts empty; a
        corrupt store must never record a wrong order."""
        script = client.get("/static/app.js").text
        body = function_body(script, "restoreCart")
        assert re.search(r"JSON\.parse", body), "the entry is parsed on read (§7)"
        assert re.search(r"Number\.isInteger\(\s*line\.plates\s*\)", body), (
            "the restored count must be a whole number (§7)"
        )
        assert re.search(r"line\.plates\s*<\s*1", body), "the restored count must be at least 1 (§7)"
        assert re.search(r'removeItem\(\s*"crepos-cart:/sales"', body), (
            "the discard deletes the entry — the cart starts empty (§7)"
        )

    def test_a_restored_order_states_the_recovery(self, client, session):
        """§7: a non-empty restored cart states the recovery in the form's
        `role="status"` region — the page carries the region, and the script
        announces the recovered order through it."""
        script = client.get("/static/app.js").text
        body = function_body(script, "restoreCart")
        assert re.search(r"show\(\s*statusRegion\(\s*form\s*\)", body), (
            "a non-empty restore must state itself in the form's status region (§7)"
        )
        assert re.search(r"cart\.size\s*>\s*0", body), (
            "only a non-empty restore states anything — an empty cart stays silent"
        )
        assert re.search(r"recover", body, re.IGNORECASE), (
            "the status must state the recovery: the pending order was recovered"
        )
        page = session.get("/sales", headers={"Accept": "text/html"})
        assert page.status_code == 200, page.text
        assert 'role="status"' in page.text, (
            "the sales form carries the role=status region the recovery states itself in"
        )


class TestRecordedOrClearedOrderNeverRestored:
    """FR-011 scenario 4: a recorded (or cleared) order is never restored — a
    successful `POST /api/sales` and a `cart-clear` both delete the entry."""

    def test_a_recorded_sale_deletes_the_persisted_entry(self, client):
        """FR-011 scenario 4 / §7: the success path of `submit()` empties the
        sales cart before the reload, and the emptied cart deletes its entry —
        the reload restores nothing."""
        script = client.get("/static/app.js").text
        submit_body = function_body(script, "submit")
        assert "clearForm(" in submit_body, (
            "a successful write empties the form before the reload — the cart with it"
        )
        body = function_body(script, "clearForm")
        assert re.search(r'contains\(\s*"sales"\s*\)', body), (
            "the sales cart is JS state form.reset() cannot touch: it is emptied here too"
        )
        assert "cart.clear(" in body and "persistCart(" in body, (
            "the recorded order leaves the cart, and the emptied cart deletes its entry (§7)"
        )

    def test_clearing_empties_the_order_and_deletes_the_entry(self, client):
        """FR-010 + FR-011 scenario 4: clearing empties the whole order at once
        through the shared edit core — the emptied cart deletes the persisted
        entry, so a cleared order is never restored."""
        script = client.get("/static/app.js").text
        body = function_body(script, "clearOrder")
        assert "cart.clear(" in body, "clearing empties the whole order at once (FR-010)"
        assert "renderCart(" in body, "the emptied order re-renders — the empty state shows (FR-004)"
        assert "persistCart(" in body, (
            "the emptied cart deletes the persisted entry — a cleared order is never restored (§7)"
        )


class TestClearOrderControl:
    """§4 + FR-010: `form.sales` ships `button.cart-clear[type="button"]`,
    labelled "Clear the whole order", wired to the shared edit core — with
    FR-011 making a reload restore the order, reload is no longer a way to
    discard it, so the clear control is."""

    def test_the_sales_form_ships_the_clear_control(self, session):
        """§4: `button.cart-clear` (in `form.sales`, `type="button"`) — a native
        button that never submits — labelled "Clear the whole order" (FR-010,
        FR-012)."""
        page = session.get("/sales", headers={"Accept": "text/html"})
        assert page.status_code == 200, page.text
        form_start = page.text.index('<form class="sales"')
        form_html = page.text[form_start : page.text.index("</form>", form_start)]
        match = re.search(r"<button\b[^>]*cart-clear[^>]*>", form_html)
        assert match, "form.sales must ship the clear control (button.cart-clear, §4)"
        tag = match.group(0)
        assert re.search(r'\btype\s*=\s*"button"', tag), (
            'the clear control must never submit: type="button" (§4)'
        )
        assert re.search(r'aria-label\s*=\s*"Clear the whole order"', tag), (
            'the clear control must be labelled "Clear the whole order" (§4, FR-010/FR-012)'
        )

    def test_the_clear_control_is_wired_to_the_shared_edit_core(self, client):
        """§4/T013: pressing the clear control calls `clearOrder()` (T004) —
        the shared edit core's third edit; no story carries its own mutation
        path."""
        script = client.get("/static/app.js").text
        assert re.search(r"(?<!function )clearOrder\(", script), (
            "the clear control must be wired to the shared edit core clearOrder() — not empty the cart itself"
        )


class TestSection7SalesBranchDeleted:
    """§7 (T014, clean cutover — Principle IV): the sales kind leaves the
    `{kind, ingredient_id, fields}` pending-entry mechanism. The continuous
    cart entry already holds the order at 401 time, so the expired-session
    outcome (FR-008) is the ordinary load-time restore — no second store of
    the pending order survives, and no dead symbol is left behind."""

    def test_the_sales_refill_function_is_gone(self, client):
        """§7: `refillCart` is deleted — the load-time restore is the only
        recovery path."""
        script = client.get("/static/app.js").text
        assert "refillCart" not in script, (
            "the §7 sales refill branch must be deleted as a clean cutover — no refillCart left"
        )

    def test_the_refill_no_longer_branches_on_the_sales_kind(self, client):
        """§7: the `entry.kind === "sales"` path of `refill()` is gone — the
        §7 envelope keeps its behavior for every other form kind only."""
        script = client.get("/static/app.js").text
        assert not re.search(r"""entry\.kind\s*===\s*["']sales["']""", script), (
            'the refill() sales branch must be deleted: no entry.kind === "sales" path left'
        )

