"""Integration coverage for the ingredient details page (T004; tests first - Principle II).
One request-driven pass of User Story 1 at the HTTP boundary only - no service
internals, no direct SQL - so the assertions stay valid for as long as the contract
holds. Pinned rules, quoted from specs/006-ingredient-details-page/contracts/pages.md:

§1 Route entry (query string): ``?before=<positive integer movement id>`` — a cursor
naming the last movement already shown; the page renders strictly older movements.
Absent ⇒ newest page. A malformed value (non-numeric, ≤ 0) degrades to the newest
page rather than erroring: rendered links only ever contain valid ids, and a
consult-only ledger must never dead-end on a hand-typed URL.

§1 Accept negotiation (unknown id): unknown id → shared unknown-item page
(``Accept`` includes ``text/html``) or ``404`` ``NOT_FOUND`` envelope (other Accepts).

§2 Page contract:
- Balance line: name + current stored balance as ``get_ingredient_row`` formats it
  (same string /stock prints for the row) — no computed figure appears on this page
  (FR-003/SC-002).
- Ledger rows: each movement exactly as ``movement_row`` renders it today … newest
  first, 50 per page (``DETAILS_PAGE_SIZE = 50``).
- Older affordance: single link **``Load older movements``** →
  ``/ingredients/{id}?before=<id of last rendered row>`` iff the probe fetch returned
  a further row; it disappears at the terminus — checked per fetch, never from a
  stored count (FR-002).
- Empty ledger: ``p.empty`` naming the first action: record a movement for this
  ingredient in the shared card on /stock, with a link there (shared empty-state
  convention, FR-002).

§2 Markup hooks: ledger rows carry the **same classes as /stock's movement <li>s** so
SC-003 parity is styleable and testable without duplication; ``.load-older`` is the
only pagination control.

§4 Unknown-item page: identical shell, same navigation; body states that ingredient
``{id}`` is not known; links back to /stock; status is ``404`` for HTML requests on an
unknown id (parity with ``GET /recipes/{id}``), other Accepts get the standard
envelope.

RED by design (Principle II): none of this exists yet. The implementation must land:
    src/app/services/stock.py::get_ingredient_row(session, ingredient_id) -> dict | None
        — the single row with both relationships joined, formatted with the same
        ``ingredient_row`` the /stock route already uses (name/balance/unit strings
        byte-identical — SC-003); ``None`` when the id is unknown.
and the route contract of contracts/pages.md §1/§2/§4:
    GET /ingredients/{ingredient_id}   — session required; renders the details page
        (one <h1> = stored name, the balance line, up to 50 ledger rows, the single
        .load-older affordance when more rows exist); ``?before`` cursors strictly
        older rows and malformed values return the newest page; unknown id with HTML
        in Accept renders templates/ingredient_unknown.html at 404, any other Accept
        raises DomainError(NOT_FOUND) — RED until T005–T008 land.

The change ingredient-price-entry puts the price in force on this page (pinned
rule — openspec/changes/ingredient-price-entry/specs/ingredient-prices/spec.md
R2, "The price in force is visible on the ingredient's page"):

> The ingredient's page SHALL show the price currently in force for that
> ingredient, per its registered unit of measure, or SHALL state that no price
> is recorded. The page SHALL print the price as the price service outputs it
> and SHALL NOT compute it.

RED until task 1.2 lands — the implementation must provide:
    the details route (src/app/ui/stock.py) carrying the price in force in its
    context — ``costing.price_at(session, ingredient_id, now)`` (int cents, or
    ``None`` when no price row is in force) rendered with ``units.format_cents``
    — and templates/ingredient.html printing it read-only per the registered
    unit of measure, or the stated "no price recorded" when ``None``.

The change ingredient-price-entry puts a price form on this page (pinned rule —
openspec/changes/ingredient-price-entry/specs/ingredient-prices/spec.md R1,
"A price is recorded from the ingredient's page"):

> Managers SHALL be able to record an ingredient's unit price from that
> ingredient's page. The recorded price SHALL take effect immediately and SHALL
> append to the ingredient's price history. The page SHALL write through the
> existing price endpoint only — no page-only write route.

RED until task 2.2 lands — the implementation must provide:
    templates/ingredient.html carrying a price form that follows the
    display-form pattern: a fixed server-rendered action
    ``/api/ingredients/{ingredient_id}/prices`` posting POST through the
    shared submit core (static/app.js — the endpoint's own route, INV-1: no
    page-only write path), carrying only ``input[name=unit_cost]``
    (required) and its ``role="status"`` line, with no ``effective_from``
    control (backdating and scheduling remain API-only). A price recorded
    through the form takes effect immediately and the page shows it as the
    current price; a refused price shows the endpoint's refusal message and
    appends no row.

The change ingredient-minimum-entry moves the minimum reorder level's edit
surface to this page (pinned rules — openspec/changes/ingredient-minimum-entry/
specs/ingredient-minimum/spec.md R1 "A minimum is recorded from the
ingredient's page" and R2 "The form reflects the stored minimum"):

> Managers SHALL be able to record an ingredient's minimum stock quantity from
> that ingredient's page. The recorded minimum SHALL take effect immediately.
> The page SHALL write through the existing PATCH endpoint only — no page-only
> write route.

> The ingredient's page SHALL pre-fill the minimum field with the stored
> minimum in the ingredient's registered unit of measure, so the manager sees
> the value they are changing. The page SHALL NOT compute or convert the
> figure.

RED until task 1.2 lands — the implementation must provide:
    templates/ingredient.html carrying a minimum form that follows the
    display-form pattern: a fixed server-rendered action
    ``/api/ingredients/{ingredient_id}`` with ``data-method="PATCH"`` and its
    own ``data-kind="minimum"`` — the session-expiry refill key app.js stores
    per form, and what keeps the page's forms distinguishable, since the
    display form patches the same endpoint for the same ingredient — carrying
    only ``input[name=min_stock_quantity]`` (``required``, pre-filled
    server-side with ``row.min_stock_quantity`` — the stored minimum as the
    row prints it in the registered unit of measure, labelled with it; never
    computed or converted) and its ``role="status"`` line
    (``.minimum-status``); ``form.minimum`` styling mirrors the price form.
    A saved minimum takes effect immediately and shows everywhere it prints
    on the next read; a refused minimum shows the endpoint's refusal message
    and changes nothing.
"""

import itertools
import re

from fastapi.testclient import TestClient

from app.units import DISPLAY_UNITS

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
HTML_ACCEPT = {"Accept": "text/html"}
JSON_ACCEPT = {"Accept": "application/json"}

PAGE_SIZE = 50  # contracts/pages.md §2: "newest first, 50 per page (DETAILS_PAGE_SIZE = 50)"

H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.DOTALL)
LI_TAG_RE = re.compile(r"<li\b[^>]*>")
DATA_MOVEMENT_ID_RE = re.compile(r'data-movement-id="(\d+)"')
CLASS_RE = re.compile(r'class="([^"]*)"')
TR_RE = re.compile(r"<tr\b([^>]*)>(.*?)</tr>", re.DOTALL)
LOAD_OLDER_TAG_RE = re.compile(r'<a\b[^>]*class="[^"]*\bload-older\b[^"]*"[^>]*>')
EMPTY_P_RE = re.compile(r'(<p\b[^>]*class="[^"]*\bempty\b[^"]*"[^>]*>).*?</p>', re.DOTALL)
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


# --- shared helpers ----------------------------------------------------------


def _ingredient_by_name(session: TestClient, name: str) -> dict[str, object]:
    """The API row for a seeded ingredient; the stored `name` is what the page must print."""
    rows = session.get("/api/ingredients?low_stock=all").json()
    match = [row for row in rows if row["name"] == name]
    assert len(match) == 1, f"expected exactly one ingredient named {name!r}, got {[r['name'] for r in rows]}"
    return match[0]


def _create_ingredient(session: TestClient, name: str, unit: str = "kg") -> dict[str, object]:
    """A fresh balance row at 0 with no movements (data-model: an ingredient without prices)."""
    response = session.post("/api/ingredients", json={"name": name, "unit_of_measure": unit}, headers=ORIGIN)
    assert response.status_code == 201, f"creating {name!r}: {response.status_code} {response.text}"
    return response.json()


def _receipt(session: TestClient, ingredient_id: int, quantity: str = "1.000", unit_cost: str = "2.00") -> None:
    response = session.post(
        f"/api/ingredients/{ingredient_id}/receipts",
        json={"quantity": quantity, "unit_cost": unit_cost},
        headers=ORIGIN,
    )
    assert response.status_code == 201, f"recording a receipt: {response.status_code} {response.text}"


def _movement_ids(session: TestClient, ingredient_id: int) -> list[int]:
    """The complete ledger via the API, newest first — the ordering source of truth."""
    response = session.get(f"/api/ingredients/{ingredient_id}/movements")
    assert response.status_code == 200, f"listing movements: {response.status_code} {response.text}"
    return [int(movement["id"]) for movement in response.json()]

def _ledger_rows(page: str) -> list[tuple[int, frozenset[str]]]:
    """(movement id, class set) per ledger row, in render order.

    The data-movement-id attribute is what makes a <li> a movement row on /stock; the
    details page must reuse that same markup (contracts/pages.md §2 markup hooks).
    """
    rows: list[tuple[int, frozenset[str]]] = []
    for tag in LI_TAG_RE.findall(page):
        m = DATA_MOVEMENT_ID_RE.search(tag)
        if m is None:
            continue
        classes = CLASS_RE.search(tag)
        rows.append((int(m.group(1)), frozenset(classes.group(1).split()) if classes else frozenset()))
    return rows


def _load_older(page: str) -> tuple[str, str] | None:
    """The single .load-older affordance as (href, text), or None when absent."""
    tags = LOAD_OLDER_TAG_RE.findall(page)
    if len(tags) > 1:
        raise AssertionError(f"the .load-older link is the only pagination control; found {len(tags)}")
    if not tags:
        return None
    href = re.search(r'href="([^"]*)"', tags[0])
    assert href is not None, "the .load-older link has no href"
    body = page.split(tags[0], 1)[1].split("</a>", 1)[0]
    return href.group(1), " ".join(body.split())


def _stock_figure(page: str, ingredient_id: int) -> str:
    """The /stock row's quantity cell for one id — the only figure a page may print."""
    for tag, body in TR_RE.findall(page):
        if not re.search(rf'data-ingredient-id="{ingredient_id}"', tag):
            continue
        cell = re.search(r'<td[^>]*class="quantity"[^>]*>(.*?)</td>', body, re.DOTALL)
        assert cell is not None, f"/stock row for {ingredient_id} has no quantity cell"
        return " ".join(cell.group(1).split())
    raise AssertionError(f"no /stock row for ingredient {ingredient_id}")


def _numbers(page: str) -> set[str]:
    """Every numeric token on the page; FR-012 says each one is service output."""
    return set(NUMBER_RE.findall(page))


# --- tests -------------------------------------------------------------------


def test_the_details_page_names_the_ingredient_exactly_as_stored(session: TestClient):
    """FR-001 / data-model: the <h1> is the stored row name, verbatim - no suffix, no reformatting."""
    flour = _ingredient_by_name(session, "Flour")
    response = session.get(f"/ingredients/{flour['id']}", headers=HTML_ACCEPT)
    assert response.status_code == 200, f"the route is unknown or refusing: {response.status_code} {response.text}"
    h1 = H1_RE.search(response.text)
    assert h1 is not None, "no <h1> on the details page (contracts/pages.md §2 shell row)"
    assert h1.group(1).strip() == flour["name"], (
        f"<h1> must be the stored name {flour['name']!r} exactly, got {h1.group(1)!r}"
    )


def test_the_balance_line_prints_the_stock_pages_figure_byte_for_byte(session: TestClient):
    """SC-003: one figure, two surfaces. The details page may print no number /stock does not."""
    flour = _ingredient_by_name(session, "Flour")
    stock_page = session.get("/stock").text
    details_page = session.get(f"/ingredients/{flour['id']}", headers=HTML_ACCEPT).text
    figure = _stock_figure(stock_page, int(flour["id"]))
    assert figure in details_page, (
        f"the {figure!r} that /stock prints for this balance must appear byte-identically on the details page"
    )
    extra = _numbers(details_page) - _numbers(stock_page)
    assert not extra, (
        f"figures the stock page never prints anywhere: {sorted(extra)} "
        "(FR-012/SC-003: no computed figure appears on this page)"
    )


def test_the_ledger_prints_newest_first_reusing_the_stock_movement_classes(session: TestClient):
    """§2: newest first, same markup classes as /stock's movement <li> rows."""
    flour = _ingredient_by_name(session, "Flour")
    ingredient_id = int(flour["id"])
    for quantity in ("2.000", "3.500"):
        _receipt(session, ingredient_id, quantity)
    expected = _movement_ids(session, ingredient_id)
    stock_rows = dict(_ledger_rows(session.get("/stock").text))
    details_rows = _ledger_rows(session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text)
    shown = [movement_id for movement_id, _ in details_rows]
    assert shown == expected[:PAGE_SIZE], (
        f"the ledger must be newest-first exactly as the API lists it: {shown}, expected {expected[:PAGE_SIZE]}"
    )
    for movement_id, classes in details_rows:
        assert stock_rows.get(movement_id) is not None, f"/stock renders no movement row for {movement_id}"
        assert classes == stock_rows[movement_id], (
            f"ledger row {movement_id} must reuse /stock's movement <li> classes "
            f"{sorted(stock_rows[movement_id])}, got {sorted(classes)}"
        )


def test_the_ledger_pages_fifty_rows_and_loads_strictly_older_on_request(session: TestClient):
    """§1/§2: 50 per page, one .load-older to ?before=<last shown>, gone at the terminus."""
    item = _create_ingredient(session, "Canned tomatoes", unit="pieces")
    ingredient_id = int(item["id"])
    for i in range(1, PAGE_SIZE + 11):
        _receipt(session, ingredient_id, quantity=f"{i}.000")
    expected = _movement_ids(session, ingredient_id)
    assert len(expected) == PAGE_SIZE + 10

    first_rows = _ledger_rows(session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text)
    shown = [movement_id for movement_id, _ in first_rows]
    assert shown == expected[:PAGE_SIZE], "page one is the newest fifty, newest first"
    assert all(newer > older for newer, older in itertools.pairwise(shown)), "rows must go strictly newer to older"

    affordance = _load_older(session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text)
    assert affordance is not None, "more rows than fit exist: the .load-older affordance must be present"
    href, text = affordance
    assert "Load older movements" in text, f"the affordance names itself, got {text!r}"
    assert href == f"/ingredients/{ingredient_id}?before={shown[-1]}", (
        f"the affordance is the cursor URL ?before=<id of last rendered row>, got {href!r}"
    )

    second_page = session.get(href, headers=HTML_ACCEPT)
    assert second_page.status_code == 200, f"following the affordance: {second_page.status_code} {second_page.text}"
    remainder = [movement_id for movement_id, _ in _ledger_rows(second_page.text)]
    assert remainder == expected[PAGE_SIZE:], (
        f"the followed page renders strictly older rows with no overlap: got {remainder}, expected {expected[PAGE_SIZE:]}"
    )
    assert not set(shown) & set(remainder), "no row may appear on two pages"
    assert _load_older(second_page.text) is None, "the affordance vanishes on the terminal page"


def test_a_malformed_before_returns_the_newest_page(session: TestClient):
    """§1: a non-positive-integer before is silently ignored — 200 on the newest page, never a 4xx/5xx."""
    flour = _ingredient_by_name(session, "Flour")
    ingredient_id = int(flour["id"])
    _receipt(session, ingredient_id)
    newest = _movement_ids(session, ingredient_id)[0]
    for bad in ("0", "-5", "abc"):
        response = session.get(f"/ingredients/{ingredient_id}?before={bad}", headers=HTML_ACCEPT)
        assert response.status_code == 200, (
            f"?before={bad} must degrade to the newest page, not {response.status_code}"
        )
        shown = [movement_id for movement_id, _ in _ledger_rows(response.text)]
        assert shown and shown[0] == newest, f"?before={bad} did not render the newest page: {shown[:3]}…"


def test_an_unknown_id_is_the_shared_unknown_item_page_for_html_callers(session: TestClient):
    """§4/FR-007: 404 for HTML callers — names the lookup as unknown and offers back-to-stock."""
    response = session.get("/ingredients/9999", headers=HTML_ACCEPT)
    assert response.status_code == 404, f"unknown ids are a 404 even for HTML callers: {response.status_code}"
    assert "text/html" in response.headers.get("content-type", ""), (
        f"an Accept of text/html must get the page, not an envelope: {response.headers.get('content-type')!r}"
    )
    body = response.text
    assert "9999" in body, "the page states which id is not known"
    assert "unknown" in body.lower(), "the page states the ingredient is not known in this kitchen"
    assert re.search(r'<a\b[^>]*href="/stock"', body), "the page links back to the stock overview"


def test_an_unknown_id_is_the_not_found_envelope_for_non_html_callers(session: TestClient):
    """§1/§4: every other Accept keeps the standard 404 NOT_FOUND envelope."""
    response = session.get("/ingredients/9999", headers=JSON_ACCEPT)
    assert response.status_code == 404, f"non-HTML callers get the envelope at 404: {response.status_code}"
    body = response.json()
    assert body["error"]["code"] == "NOT_FOUND", (
        f"the standard envelope, got: {body!r}"
    )


DETAILS_DISPLAY_FORM_RE = re.compile(
    r'<form class="display" action="(/api/ingredients/(\d+))" data-method="PATCH" data-kind="display">(.*?)</form>',
    re.DOTALL,
)


def test_the_details_page_always_shows_the_display_unit_form(session: TestClient):
    """§2 display form / FR-004: the form is always visible on the details page, posting only `display_unit`."""
    flour = _ingredient_by_name(session, "Flour")
    ingredient_id = int(flour["id"])
    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    form = DETAILS_DISPLAY_FORM_RE.search(page)
    assert form is not None, "the details page is the display unit's sole home (FR-004)"
    action, form_id, body = form.groups()
    assert action == f"/api/ingredients/{ingredient_id}" and form_id == str(ingredient_id), (
        f"the form posts to the ingredient's own endpoint, got {action!r}"
    )
    assert set(re.findall(r'<select name="([a-z_]+)"', body)) == {"display_unit"}, (
        "the display form must send only display_unit"
    )
    options = re.findall(r'<option value="([^"]+)"', body)
    assert options == list(DISPLAY_UNITS[flour["unit_of_measure"]]), (
        f"the options are the sub-units of the registered unit in the relocated markup's order, got {options}"
    )
    assert f'value="{flour["display_unit"]}" selected' in body, (
        "the stored value is selected — the registered unit when no preference is set"
    )
    assert re.search(r'<p class="display-status" role="status"', body), "the form carries its status line"


def test_the_stock_page_carries_no_display_unit_control(session: TestClient):
    """§3 removed per row / FR-004: the toggle and the hidden form block are gone from /stock."""
    page = session.get("/stock").text
    assert "display-toggle" not in page, "the per-row disclosure toggle must be removed (FR-004)"
    assert 'data-kind="display"' not in page, "no display form may survive on /stock rows (sole home: the details page)"


def test_saving_a_display_unit_from_the_details_page_shows_it_everywhere_and_moves_no_stock(session: TestClient):
    """§2 writes: a valid PATCH persists, both surfaces re-render in the new unit, no movement is written."""
    flour = _ingredient_by_name(session, "Flour")
    ingredient_id = int(flour["id"])
    before = _movement_ids(session, ingredient_id)

    updated = session.patch(f"/api/ingredients/{ingredient_id}", json={"display_unit": "g"}, headers=ORIGIN)
    assert updated.status_code == 200, updated.text

    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    assert 'value="g" selected' in page, "the reload shows the new preference selected"
    assert "10000 g" in page, "the balance line prints the stored balance in the new unit"
    assert "10000 g" in session.get("/stock").text, "/stock renders the balance in the new unit too"
    assert _movement_ids(session, ingredient_id) == before, "a display preference writes no movement (data-model)"


def test_a_refused_display_unit_leaves_the_select_on_its_previous_value(session: TestClient):
    """§2 writes / refusal unchanged: the endpoint's message is the refusal, the select reverts on reload."""
    flour = _ingredient_by_name(session, "Flour")
    ingredient_id = int(flour["id"])
    before = _movement_ids(session, ingredient_id)

    refused = session.patch(f"/api/ingredients/{ingredient_id}", json={"display_unit": "L"}, headers=ORIGIN)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "VALIDATION_ERROR", refused.text
    assert "display_unit" in refused.json()["error"]["message"], "the endpoint's refusal names the field"

    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    assert 'value="kg" selected' in page, "the select still holds the previous value after the refusal"
    assert _movement_ids(session, ingredient_id) == before, "a refusal changes no stock and writes no movement"


def test_an_ingredient_with_no_movements_shows_the_empty_state_and_no_figures(session: TestClient):
    """§2 empty ledger / FR-012: p.empty naming the first action with a link to /stock; no computed figure anywhere."""
    item = _create_ingredient(session, "Saffron")
    ingredient_id = int(item["id"])
    stock_page = session.get("/stock").text
    response = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT)
    assert response.status_code == 200, f"an empty ledger is a page, not an error: {response.status_code}"
    page = response.text

    empty_match = EMPTY_P_RE.search(page)
    assert empty_match is not None, "an ingredient without movements renders the p.empty state"
    assert re.search(r'<a\b[^>]*href="/stock"', empty_match.group(0)), (
        "the empty state links to /stock, where the first action lives"
    )
    assert _ledger_rows(page) == [], "no movements: no ledger rows"

    figure = _stock_figure(stock_page, ingredient_id)
    assert figure in page, f"the balance line still prints /stock's {figure!r} byte-identically"
    extra = _numbers(page) - _numbers(stock_page)
    assert not extra, (
        f"figures the stock page never prints anywhere: {sorted(extra)} "
        "(FR-012: every number on the page is service output)"
    )


# --- the current price on the page (ingredient-price-entry 1.1; spec R2) --------


def test_the_details_page_shows_the_price_in_force_per_registered_unit(session: TestClient):
    """R2 "Priced ingredient shows its price": the price in force prints byte-identical
    as the price service outputs it — per the registered unit, never recomputed for
    the display unit. The price is recorded through the endpoint with no receipt, so
    the empty ledger proves the figure comes from the price line, not a movement row."""
    olive_oil = _create_ingredient(session, "Olive Oil", unit="kg")
    ingredient_id = int(olive_oil["id"])

    # The manager watches this ingredient in grams; a price is always per the
    # registered unit — the display preference changes quantities, never prices.
    switched = session.patch(f"/api/ingredients/{ingredient_id}", json={"display_unit": "g"}, headers=ORIGIN)
    assert switched.status_code == 200, switched.text

    priced = session.post(f"/api/ingredients/{ingredient_id}/prices", json={"unit_cost": "3.50"}, headers=ORIGIN)
    assert priced.status_code == 201, f"recording a price: {priced.status_code} {priced.text}"

    # The price in force as the price service outputs it: the newest-first history's
    # first row is exactly what costing.price_at applies right now (contracts §Prices).
    price_in_force = session.get(f"/api/ingredients/{ingredient_id}/prices").json()[0]["unit_cost"]
    assert price_in_force == "3.50", f"the endpoint echoed a different figure: {price_in_force!r}"

    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT)
    assert page.status_code == 200, page.text
    assert price_in_force in page.text, (
        "the page must print the price in force exactly as the price service outputs it (R2)"
    )
    assert "0.0035" not in page.text, (
        "3.50 per kg is 0.0035 per gram — the page shows the registered unit's price, "
        "never a recomputation for the display unit (R2: SHALL NOT compute it)"
    )


def test_the_details_page_states_no_price_recorded_for_an_ingredient_with_no_price(session: TestClient):
    """R2 "Unpriced ingredient says so": with no price row in force the page states
    "no price recorded" — rather than showing a zero or blank price."""
    paprika = _create_ingredient(session, "Smoked Paprika", unit="kg")
    ingredient_id = int(paprika["id"])

    # The precondition, read from the API: no price row exists for this ingredient.
    assert session.get(f"/api/ingredients/{ingredient_id}/prices").json() == [], (
        "the ingredient must start with no price in force"
    )

    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT)
    assert page.status_code == 200, page.text
    assert "no price recorded" in page.text, (
        "the page must state that no price is recorded, not leave the figure out (R2)"
    )
    assert not re.search(r"\b0\.00\b", page.text), (
        'the statement replaces a zero price — no standalone "0.00" figure anywhere '
        "(R2: rather than showing a zero or blank price)"
    )


# --- the price form on the page (ingredient-price-entry 2.1; spec R1) ----------


PRICE_FORM_RE = re.compile(
    r'(<form\b[^>]*\baction="(/api/ingredients/(\d+)/prices)"[^>]*>)(.*?)</form>',
    re.DOTALL,
)


def _price_form(page: str) -> tuple[str, int, str]:
    """The details page's price form as (form tag, ingredient id, form body).

    The form's own action is the write path under test: the shared submit core
    (app.js §1) posts JSON to the URL in the form's `action`, so a test that
    parses the action out of the markup and posts to it writes through the
    existing endpoint — INV-1: no page-only write route — knowing no path but
    the one the page itself renders.
    """
    match = PRICE_FORM_RE.search(page)
    assert match is not None, (
        "the details page carries no price form with a fixed action on "
        "/api/ingredients/{id}/prices (ingredient-price-entry spec R1)"
    )
    tag, _action, ingredient_id, body = match.groups()
    return tag, int(ingredient_id), body


def test_the_details_page_carries_a_price_form_posting_to_the_existing_endpoint(session: TestClient):
    """R1 markup: the form's fixed action is the existing price endpoint's own
    path (INV-1: the page's write path IS the API route — no page-only write
    route), the method is POST, and the form carries only `input[name=unit_cost]`
    (required) plus its status line — no `effective_from` control, because
    backdating and scheduling remain API-only."""
    item = _create_ingredient(session, "Cumin")
    ingredient_id = int(item["id"])
    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text

    tag, form_id, body = _price_form(page)
    assert form_id == ingredient_id, f"the form's action names this ingredient's prices endpoint, got id {form_id}"

    method = re.search(r'data-method="([^"]*)"', tag) or re.search(r'\smethod="([^"]*)"', tag)
    resolved = (method.group(1) if method else "post").upper()
    assert resolved == "POST", f"the price form posts POST to its action, got method {resolved!r}"

    controls = set(re.findall(r'<(?:input|select|textarea)\b[^>]*\bname="([a-z_]+)"', body))
    assert controls == {"unit_cost"}, (
        f"the form carries only unit_cost — no effective_from control on the page "
        f"(backdating and scheduling stay API-only) — got {sorted(controls)}"
    )
    unit_cost_input = re.search(r'<input\b[^>]*\bname="unit_cost"[^>]*>', body)
    assert unit_cost_input is not None and "required" in unit_cost_input.group(0), (
        "the unit_cost input is required — an empty form never posts"
    )
    assert re.search(r'role="status"', body), (
        "the form carries its status line — where the shared submit core shows "
        "the endpoint's refusal message verbatim"
    )


def test_recording_a_price_from_the_details_page_makes_it_the_price_in_force(session: TestClient):
    """R1 "Manager prices an ingredient that has never been bought": the form
    posts through the existing endpoint — the price takes effect immediately
    (no effective_from sent) and the page then shows it as the current price,
    replacing the "no price recorded" statement."""
    item = _create_ingredient(session, "Nutmeg")
    ingredient_id = int(item["id"])
    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    tag, _form_id, _body = _price_form(page)
    action = re.search(r'\baction="([^"]+)"', tag).group(1)

    # What the shared submit core sends: the named field as the payload key,
    # posted as JSON to the URL in the form's own action.
    recorded = session.post(action, json={"unit_cost": "4.25"}, headers=ORIGIN)
    assert recorded.status_code == 201, f"recording a price: {recorded.status_code} {recorded.text}"

    # Effective immediately: the newest-first history's first row is exactly
    # what costing.price_at applies right now (contracts §Prices).
    history = session.get(f"/api/ingredients/{ingredient_id}/prices").json()
    assert history[0]["unit_cost"] == "4.25", f"the recorded price is in force: {history}"

    reloaded = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    assert "4.25" in reloaded, "the page shows the recorded price as the current price (R1)"
    assert "no price recorded" not in reloaded, (
        "the recorded price replaces the unpriced statement — a fresh ingredient "
        "has no movements, so the phrase can only come from the price line"
    )


def test_a_refused_price_shows_the_endpoints_message_and_appends_no_row(session: TestClient):
    """R1 "A refused price changes nothing": the endpoint refuses before any row
    is written — the refusal message is what the status line shows verbatim
    (shared core §2: the endpoint's error.message verbatim), the price history
    gains no row, and the page still states no price recorded."""
    item = _create_ingredient(session, "Clove")
    ingredient_id = int(item["id"])
    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    tag, _form_id, _body = _price_form(page)
    action = re.search(r'\baction="([^"]+)"', tag).group(1)

    refused = session.post(action, json={"unit_cost": "not-a-price"}, headers=ORIGIN)
    assert refused.status_code == 400, refused.text
    error = refused.json()["error"]
    assert error["code"] == "VALIDATION_ERROR", refused.text
    assert "unit_cost" in error["message"], (
        f"the endpoint's refusal names the field — the message the status line "
        f"shows verbatim: {error['message']!r}"
    )

    assert session.get(f"/api/ingredients/{ingredient_id}/prices").json() == [], (
        "a refused price appends no row — the endpoint validates before writing"
    )
    reloaded = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    assert "no price recorded" in reloaded, (
        "the refusal changed nothing on the page — the unpriced statement stands"
    )


# --- the minimum form on the page (ingredient-minimum-entry 1.1; specs R1/R2) ---


FORM_TAG_RE = re.compile(r"(<form\b[^>]*>)(.*?)</form>", re.DOTALL)


def _tag_attrs(tag: str) -> dict[str, str]:
    """A tag's attributes as a name→value dict; attribute order is not the contract."""
    return dict(re.findall(r'\b([a-z][a-z-]*)="([^"]*)"', tag))


def _minimum_form(page: str) -> tuple[str, int, str]:
    """The details page's minimum form as (form tag, ingredient id, form body).

    Like the price form, the form's own action is the write path under test:
    the shared submit core posts JSON to the URL in the form's `action`, so a
    test that parses the action out of the markup and posts to it writes
    through the existing PATCH endpoint — INV-1: no page-only write route —
    knowing no path but the one the page itself renders. The display form
    patches the same endpoint for the same ingredient, so the two are told
    apart by their `data-kind`: the session-expiry refill key app.js stores
    per form, and what keeps the page's forms distinguishable.
    """
    for match in FORM_TAG_RE.finditer(page):
        tag, body = match.group(1), match.group(2)
        attrs = _tag_attrs(tag)
        target = re.fullmatch(r"/api/ingredients/(\d+)", attrs.get("action", ""))
        if target is not None and attrs.get("data-kind") == "minimum":
            return tag, int(target.group(1)), body
    raise AssertionError(
        "the details page carries no minimum form with a fixed action on "
        "/api/ingredients/{id} (data-method PATCH, its own data-kind) "
        "(ingredient-minimum-entry spec R1)"
    )


def _minimum_value(body: str) -> str:
    """The value the form's `min_stock_quantity` input is pre-filled with."""
    input_tag = re.search(r'<input\b[^>]*\bname="min_stock_quantity"[^>]*>', body)
    assert input_tag is not None, "the minimum form carries input[name=min_stock_quantity]"
    value = re.search(r'\bvalue="([^"]*)"', input_tag.group(0))
    assert value is not None, (
        "the field is pre-filled server-side with the stored minimum "
        "(R2: the manager sees the value they are changing — no client fill)"
    )
    return value.group(1)


def _stock_row(page: str, ingredient_id: int) -> tuple[str, str, str]:
    """One /stock row for an id as (row tag, minimum-cell text, status-cell markup)."""
    for tag, body in TR_RE.findall(page):
        if not re.search(rf'data-ingredient-id="{ingredient_id}"', tag):
            continue
        minimum_cell = re.search(r'<td[^>]*class="minimum"[^>]*>(.*?)</td>', body, re.DOTALL)
        status_cell = re.search(r'<td[^>]*class="status"[^>]*>(.*?)</td>', body, re.DOTALL)
        assert minimum_cell is not None and status_cell is not None, (
            f"/stock row for ingredient {ingredient_id} has no minimum/status cell"
        )
        return tag, " ".join(minimum_cell.group(1).split()), " ".join(status_cell.group(1).split())
    raise AssertionError(f"no /stock row for ingredient {ingredient_id}")


def _low_count(page: str) -> int:
    """The server-computed below-minimum count from /stock's counts line."""
    match = re.search(r"(\d+) item\(s\) below minimum", page)
    assert match is not None, "/stock's counts line names the below-minimum count"
    return int(match.group(1))


def test_the_details_page_carries_a_minimum_form_posting_to_the_existing_endpoint(session: TestClient):
    """R1 markup: the form's fixed action is the existing PATCH endpoint's own
    path (INV-1: the page's write path IS the API route — no page-only write
    route), the method is PATCH, and the form carries only
    `input[name=min_stock_quantity]` (required) plus its status line. Its
    `data-kind` is its own: the refill key the session-expiry retry stores per
    form (app.js keys a pending entry by kind + ingredient id), and the
    display form patches the same endpoint for the same ingredient — the two
    PATCH forms must stay distinguishable, so no two forms on the page share
    a kind."""
    flour = _ingredient_by_name(session, "Flour")
    ingredient_id = int(flour["id"])
    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text

    tag, form_id, body = _minimum_form(page)
    assert form_id == ingredient_id, f"the form's action names this ingredient's own endpoint, got id {form_id}"
    attrs = _tag_attrs(tag)
    assert attrs.get("data-method") == "PATCH", (
        f"the minimum form patches its action, got data-method {attrs.get('data-method')!r}"
    )
    assert "minimum" in attrs.get("class", "").split(), (
        f"the form is styled as form.minimum (mirroring the price form), "
        f"got class {attrs.get('class')!r}"
    )

    controls = set(re.findall(r'<(?:input|select|textarea)\b[^>]*\bname="([a-z_]+)"', body))
    assert controls == {"min_stock_quantity"}, (
        f"the form carries only min_stock_quantity — the key a script PATCHes — "
        f"got {sorted(controls)}"
    )
    input_tag = re.search(r'<input\b[^>]*\bname="min_stock_quantity"[^>]*>', body)
    assert input_tag is not None and "required" in input_tag.group(0), (
        "the min_stock_quantity input is required — an empty form never posts"
    )

    status = re.search(r'<p\b[^>]*\brole="status"[^>]*>', body)
    assert status is not None and "minimum-status" in _tag_attrs(status.group(0)).get("class", "").split(), (
        "the form carries its minimum-status line — where the shared submit core "
        "shows the endpoint's refusal message verbatim"
    )

    kinds = re.findall(r'data-kind="([^"]*)"', page)
    assert len(kinds) == len(set(kinds)), (
        f"the page's forms must stay distinguishable by their refill keys, got {kinds}"
    )


def test_the_minimum_form_is_prefilled_with_the_stored_minimum_in_the_registered_unit(session: TestClient):
    """R2 "The stored minimum is shown on the form": the field holds the stored
    minimum as the row prints it — in the ingredient's registered unit of
    measure, labelled with it — so the manager sees the value they are changing."""
    flour = _ingredient_by_name(session, "Flour")
    ingredient_id = int(flour["id"])
    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    _tag, _form_id, body = _minimum_form(page)

    stored = str(flour["min_stock_quantity"])
    prefilled = _minimum_value(body)
    assert prefilled == stored, (
        f"the field is pre-filled with the stored minimum as the row prints it "
        f"({stored!r}), got {prefilled!r} (R2: server-filled, never computed)"
    )
    label = re.search(r"<label\b[^>]*>(.*?)</label>", body, re.DOTALL)
    assert label is not None, "the field is labelled"
    label_text = " ".join(re.sub(r"<[^>]+>", " ", label.group(1)).split())
    assert str(flour["unit_of_measure"]) in label_text, (
        f"the label names the registered unit of measure "
        f"({flour['unit_of_measure']!r}), got {label_text!r}"
    )


def test_the_minimum_form_stays_in_the_registered_unit_when_the_display_unit_changes(session: TestClient):
    """R2 "SHALL NOT compute or convert the figure": the manager reads this
    ingredient in grams; the stored minimum stays in the registered unit — the
    pre-fill is the registered-unit string the row prints, never its
    display-unit conversion, and the label never follows the display
    preference."""
    flour = _ingredient_by_name(session, "Flour")
    ingredient_id = int(flour["id"])
    switched = session.patch(f"/api/ingredients/{ingredient_id}", json={"display_unit": "g"}, headers=ORIGIN)
    assert switched.status_code == 200, switched.text
    row = _ingredient_by_name(session, "Flour")  # re-read: the display preference is now "g"
    assert row["display_min_stock_quantity"] != row["min_stock_quantity"], (
        "the precondition: the row prints a different figure in the display unit"
    )

    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    _tag, _form_id, body = _minimum_form(page)
    prefilled = _minimum_value(body)
    assert prefilled == row["min_stock_quantity"], (
        f"the field holds the registered-unit figure the row prints "
        f"({row['min_stock_quantity']!r}), not the display-unit conversion "
        f"({row['display_min_stock_quantity']!r}) — R2: never computed or converted"
    )
    label = re.search(r"<label\b[^>]*>(.*?)</label>", body, re.DOTALL)
    assert label is not None, "the field is labelled"
    label_text = " ".join(re.sub(r"<[^>]+>", " ", label.group(1)).split())
    assert row["unit_of_measure"] in label_text, (
        f"the label stays on the registered unit ({row['unit_of_measure']!r}), got {label_text!r}"
    )


def test_saving_a_minimum_from_the_details_page_changes_it_everywhere_and_moves_no_stock(session: TestClient):
    """R1 "Manager changes a minimum": saving through the form's own action —
    the shared submit core posts the one named field as JSON to the URL in the
    form's action — changes the minimum everywhere it prints on the next read:
    the API row, /stock's Minimum cell, the badge, the below-minimum count, and
    the page's own pre-fill. A PATCH is not a movement (INV-1): the ledger
    gains nothing."""
    item = _create_ingredient(session, "Rosemary")
    ingredient_id = int(item["id"])
    _receipt(session, ingredient_id, quantity="1.000")  # 1.000 kg on hand
    seeded = session.patch(
        f"/api/ingredients/{ingredient_id}", json={"min_stock_quantity": "0.500"}, headers=ORIGIN
    )
    assert seeded.status_code == 200, seeded.text
    before = _movement_ids(session, ingredient_id)

    stock_before = session.get("/stock").text
    row_tag_before, minimum_before, status_before = _stock_row(stock_before, ingredient_id)
    assert minimum_before == "0.500 kg", f"the row starts at the seeded minimum, got {minimum_before!r}"
    assert "badge ok" in status_before and "is-low" not in row_tag_before, (
        "1.000 on hand at a 0.500 minimum reads as enough"
    )
    low_before = _low_count(stock_before)

    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    tag, _form_id, _body = _minimum_form(page)
    action = re.search(r'\baction="([^"]+)"', tag).group(1)

    # What the shared submit core sends: the named field as the payload key,
    # posted as JSON to the URL in the form's own action.
    saved = session.patch(action, json={"min_stock_quantity": "2.000"}, headers=ORIGIN)
    assert saved.status_code == 200, f"saving the minimum: {saved.status_code} {saved.text}"

    # Every surface follows on the next read: the minimum is in force from the
    # moment it is recorded, and the badge and below-minimum count follow it
    # there (R1's scenario).
    row = _ingredient_by_name(session, "Rosemary")
    assert row["min_stock_quantity"] == "2.000", f"the API row carries the new minimum: {row}"
    assert row["is_low_stock"] is True, "1.000 on hand now falls below the 2.000 minimum"
    stock_after = session.get("/stock").text
    row_tag_after, minimum_after, status_after = _stock_row(stock_after, ingredient_id)
    assert minimum_after == "2.000 kg", f"/stock's Minimum cell follows, got {minimum_after!r}"
    assert "badge low" in status_after and "is-low" in row_tag_after, "the row is now badged low"
    assert _low_count(stock_after) == low_before + 1, "the below-minimum count follows"
    reloaded = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    _tag, _form_id, body = _minimum_form(reloaded)
    assert _minimum_value(body) == "2.000", "the page's own pre-fill follows the new minimum"
    assert _movement_ids(session, ingredient_id) == before, (
        "a minimum writes no movement (INV-1: a PATCH is not a movement)"
    )


def test_a_refused_minimum_shows_the_endpoints_message_and_changes_nothing(session: TestClient):
    """R1 "A refused minimum changes nothing": the endpoint refuses a negative
    minimum before writing anything — the message naming the field is what the
    status line shows verbatim (shared core: the endpoint's error.message
    verbatim) — and the stored minimum, the page's pre-fill, /stock's row and
    the ledger all stand exactly as they were."""
    item = _create_ingredient(session, "Thyme")
    ingredient_id = int(item["id"])
    _receipt(session, ingredient_id, quantity="0.500")
    stored = session.patch(
        f"/api/ingredients/{ingredient_id}", json={"min_stock_quantity": "1.000"}, headers=ORIGIN
    )
    assert stored.status_code == 200, stored.text
    before = _movement_ids(session, ingredient_id)
    stock_before = session.get("/stock").text
    _row_tag, minimum_before, status_before = _stock_row(stock_before, ingredient_id)
    low_before = _low_count(stock_before)

    page = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    tag, _form_id, _body = _minimum_form(page)
    action = re.search(r'\baction="([^"]+)"', tag).group(1)

    refused = session.patch(action, json={"min_stock_quantity": "-1.000"}, headers=ORIGIN)
    assert refused.status_code == 400, refused.text
    error = refused.json()["error"]
    assert error["code"] == "VALIDATION_ERROR", refused.text
    assert "min_stock_quantity" in error["message"], (
        f"the endpoint's refusal names the field — the message the status line "
        f"shows verbatim: {error['message']!r}"
    )

    row = _ingredient_by_name(session, "Thyme")
    assert row["min_stock_quantity"] == "1.000", f"the stored minimum is unchanged: {row}"
    reloaded = session.get(f"/ingredients/{ingredient_id}", headers=HTML_ACCEPT).text
    _tag, _form_id, body = _minimum_form(reloaded)
    assert _minimum_value(body) == "1.000", "the page still pre-fills the stored minimum"
    stock_after = session.get("/stock").text
    _row_tag, minimum_after, status_after = _stock_row(stock_after, ingredient_id)
    assert (minimum_after, status_after) == (minimum_before, status_before), "/stock stands unchanged"
    assert _low_count(stock_after) == low_before, "the below-minimum count stands unchanged"
    assert _movement_ids(session, ingredient_id) == before, "a refusal writes no movement"
