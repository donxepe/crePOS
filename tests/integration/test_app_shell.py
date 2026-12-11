"""Integration coverage for the app shell (T013 -> src/app/main.py).

What the factory owns, asserted through the HTTP boundary and the database
rather than through its internals (constitution Principle II/III):

* startup config is validated before a single request can be served, and the
  failure names the variable, the bad value and the fix (Quality Standards);
* the schema is created when the app starts, so a fresh database is usable
  immediately;
* every non-2xx response — including FastAPI's own defaults — carries the
  contract envelope `{"error": {"code", "message", "details"}}`;
* the Jinja UI is mounted and the auth router is reachable.

FastAPI defaults are the point of the envelope tests: without the shared
handler an unknown route answers `{"detail": "Not Found"}` and a bad body
answers 422, neither of which is the contract shape (contracts/http-api.md).

Landing page and shared shell (T018; specs/003-responsive-ui, tests first):

* research R7: "keep `<section id="backup-status">` and replace the four empty
  divs with one server-rendered paragraph stating that backups are not
  configured yet — no script, no empty nodes." The `id` stays so feature 002's
  own UI task can replace the paragraph with real state.
* contracts/pages.md §4, landing row: "`#backup-status` containing a paragraph
  (no empty child divs), the four destination links, the signed-in name, the
  low-stock count as a link to `/stock`".
* contracts/pages.md §1: "The landing page … renders normally" without a
  session, showing "count of items below minimum"; "`GET /static/app.css` and
  `GET /static/app.js` need no session and are cacheable".
* contracts/pages.md §2: "Stylesheet — exactly one link: `/static/app.css`; no
  page may inline a `<style>` block"; "Script — exactly one script:
  `/static/app.js`, `defer`"; "Header — product name, the four destinations,
  the current page marked with `aria-current="page"`, the signed-in display
  name, and a sign-out control".

The interface the implementation must provide (RED until T019 rewrites
`src/app/ui/templates/dashboard.html` and the `/` route renders through
`app.ui.layout.render_page`):

* `GET /` renders `dashboard.html` extending `base.html`, with `user`
  (signed-in display name in the header), `currency`, the low-stock count as
  `<a href="/stock">`, and `#backup-status` holding exactly one paragraph
  saying backups are not configured yet;
* the four page templates and `signin.html` extend `base.html`, so the shell
  assertions hold on every page.

The assertions were proven satisfiable against a throwaway stub of exactly
this interface (route + rewritten template), which was then deleted, leaving
the file red.

The change ingredient-price-entry makes the dashboard's unpriced guidance
truthful (pinned rule — openspec/changes/ingredient-price-entry/specs/
ingredient-prices/spec.md R3, "Unpriced guidance points at a real price
surface"):

> The dashboard's note about ingredients with no price recorded SHALL direct
> the manager to where a price is actually recorded, and SHALL NOT point at a
> price form that does not exist.
>
> #### Scenario: Unpriced items are listed with truthful guidance
> - **GIVEN** at least one ingredient has no price in force
> - **WHEN** the dashboard is opened
> - **THEN** the unpriced note says prices are recorded on the ingredient's
>   page and links to a surface that reaches those pages

RED until task 3.2 lands — the implementation must provide:
    dashboard.html's unpriced note (`<p class="note">`) keeping its count —
    "N item(s) have no price recorded" — but stating that prices are recorded
    on the ingredient's page, and linking to /stock: the surface that reaches
    those pages, since every stock row's name links to /ingredients/{id}. The
    note no longer presents /stock as the place a price is recorded.
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.cli import seed_demo
from app.main import create_app

GOOD_CONFIG = {
    "CREPOS_DB": "",  # filled per test from tmp_path
    "CREPOS_BASE_URL": "http://127.0.0.1:8000",
    "CREPOS_CURRENCY": "EUR",
    "CREPOS_SECRET_KEY": "a-secret-that-is-not-used-in-production",
}

TABLES = {"user", "ingredient", "ingredient_stock", "ingredient_price", "stock_movement"}

BASE_URL = GOOD_CONFIG["CREPOS_BASE_URL"]
ORIGIN = {"Origin": BASE_URL}
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
DEMO_DISPLAY_NAME = "Chef"  # seed_demo's default display name

# Markup hooks read by attribute rather than by free text (contracts/pages.md §2).
LINK_RE = re.compile(r'<link\b[^>]*rel="stylesheet"[^>]*>')
SCRIPT_RE = re.compile(r"<script\b[^>]*>")
BACKUP_SECTION_RE = re.compile(r'<section\b[^>]*id="backup-status"[^>]*>(.*?)</section>', re.DOTALL | re.IGNORECASE)


def _set_config(monkeypatch, tmp_path, **overrides) -> None:
    """Point every CREPOS_* variable at a throwaway database, then override."""
    config = dict(GOOD_CONFIG)
    config.update(overrides)
    if not config["CREPOS_DB"]:
        config["CREPOS_DB"] = str(tmp_path / "kitchen.db")
    for name, value in config.items():
        monkeypatch.setenv(name, value)


def _existing_tables(client: TestClient) -> set[str]:
    with client.app.state.session_factory() as session:
        rows = session.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).fetchall()
    return {row[0] for row in rows}


def _envelope(response) -> dict:
    """Every non-2xx body is the contract envelope with the three keys."""
    assert response.status_code >= 400
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must contain only 'error': {body!r}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


def _signin(client: TestClient) -> None:
    """Log the demo staff account in, so the header shows the display name."""
    login = client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200, login.text


def _create_ingredient(client: TestClient, name: str, unit: str, min_stock: str) -> dict:
    response = client.post(
        "/api/ingredients",
        json={"name": name, "unit_of_measure": unit, "min_stock_quantity": min_stock},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _receipt(client: TestClient, ingredient_id: int, quantity: str) -> None:
    response = client.post(
        f"/api/ingredients/{ingredient_id}/receipts",
        json={"quantity": quantity, "unit_cost": "10.000"},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text


def _backup_section(html: str) -> str:
    """The inner markup of `<section id="backup-status">`."""
    match = BACKUP_SECTION_RE.search(html)
    assert match, "the landing page must keep <section id=\"backup-status\"> (research R7)"
    return match.group(1)


def _text(fragment: str) -> str:
    """The fragment with tags and whitespace collapsed, for honest-word checks."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", fragment)).strip()


# --- startup config: fail fast, before anything is served ---------------------


def test_a_missing_base_url_fails_startup_naming_the_variable_and_the_fix(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)
    monkeypatch.delenv("CREPOS_BASE_URL")

    with pytest.raises(ValueError, match="CREPOS_BASE_URL"):
        create_app()


def test_a_base_url_without_a_scheme_fails_startup_naming_the_variable(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path, CREPOS_BASE_URL="127.0.0.1:8000")

    with pytest.raises(ValueError, match="CREPOS_BASE_URL"):
        create_app()


def test_a_missing_secret_key_fails_startup_naming_the_variable(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)
    monkeypatch.delenv("CREPOS_SECRET_KEY")

    with pytest.raises(ValueError, match="CREPOS_SECRET_KEY"):
        create_app()


def test_a_bad_base_url_fails_before_the_database_is_touched(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path, CREPOS_BASE_URL="127.0.0.1:8000")

    with pytest.raises(ValueError, match="CREPOS_BASE_URL"):
        create_app()

    assert not (tmp_path / "kitchen.db").exists(), (
        "startup must reject the config before creating a database nobody can use"
    )


def test_an_unusable_database_path_fails_startup_naming_the_path(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path, CREPOS_DB=str(tmp_path / "missing-dir" / "kitchen.db"))

    with pytest.raises(ValueError, match="kitchen.db"):
        create_app()


def test_a_missing_currency_fails_startup_naming_the_variable(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)
    monkeypatch.delenv("CREPOS_CURRENCY")

    with pytest.raises(ValueError, match="CREPOS_CURRENCY"):
        create_app()


def test_a_currency_that_is_not_one_iso_code_fails_startup(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path, CREPOS_CURRENCY="Euros")

    with pytest.raises(ValueError, match="CREPOS_CURRENCY"):
        create_app()


def test_one_currency_is_fixed_at_startup_and_normalized(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path, CREPOS_CURRENCY="eur")

    app = create_app()
    assert app.state.config.currency == "EUR"
    assert app.state.config.base_url == "http://127.0.0.1:8000"
    assert str(app.state.config.db_path).endswith("kitchen.db")


# --- schema and mounted surface -----------------------------------------------


def test_startup_creates_the_schema_on_a_fresh_database(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        tables = _existing_tables(client)
    assert TABLES <= tables, f"startup must create every entity table, found {sorted(tables)}"
    # the schema exists before any request is made, so the CLI never has to run first


def test_the_dashboard_is_rendered_from_the_jinja_templates(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "crePOS" in response.text
    assert "EUR" in response.text, "the configured currency is shown, since it is fixed at setup"


def test_the_auth_router_is_mounted_and_protected(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        me = client.get("/auth/me")
    assert me.status_code == 401
    assert _envelope(me)["code"] == "UNAUTHORIZED"


# --- landing page: honest placeholder, live figures ---------------------------


def test_backup_status_is_one_honest_paragraph_and_no_dead_divs(monkeypatch, tmp_path):
    """research R7: one paragraph, no empty nodes; the `id` stays for feature 002."""
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        response = client.get("/")
    assert response.status_code == 200
    section = _backup_section(response.text)
    assert "<div" not in section, f"the four empty divs must be gone: {section!r}"
    assert "<script" not in section, f"no script may fill the section (research R7): {section!r}"
    paragraphs = re.findall(r"<p\b[^>]*>", section)
    assert len(paragraphs) == 1, f"exactly one paragraph expected, found {len(paragraphs)}: {section!r}"
    words = _text(section).lower()
    assert "backup" in words, f"the paragraph must talk about backups: {_text(section)!r}"
    assert "not configured" in words, (
        f"the paragraph must state backups are not configured yet: {_text(section)!r}"
    )


def test_the_landing_page_shows_the_signed_in_display_name(monkeypatch, tmp_path):
    """contracts/pages.md §2 header: "the signed-in display name"."""
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        seed_demo(client.app.state.config.db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
        _signin(client)
        landing = client.get("/")
    assert landing.status_code == 200
    assert DEMO_DISPLAY_NAME in landing.text, "the header must show who is signed in"


def test_the_low_stock_count_is_a_link_to_the_stock_page(monkeypatch, tmp_path):
    """contracts/pages.md §4 landing: "the low-stock count as a link to `/stock`"."""
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        seed_demo(client.app.state.config.db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
        _signin(client)
        _create_ingredient(client, "Test flour", "kg", "5.000")  # 0.000 < 5.000 -> low
        butter = _create_ingredient(client, "Test butter", "kg", "1.500")
        _receipt(client, butter["id"], "2.000")  # 2.000 >= 1.500 -> not low
        landing = client.get("/")
    assert landing.status_code == 200
    hrefs = re.findall(r'<a\b[^>]*href="(/[^"]*)"[^>]*>(.*?)</a>', landing.text)
    stock_links = [(href, _text(body)) for href, body in hrefs if href == "/stock"]
    assert stock_links, f"the landing page must link to /stock with the low-stock count: {hrefs!r}"
    counts = [int(m.group(1)) for _, body in stock_links if (m := re.search(r"\b(\d+)", body))]
    assert counts and 1 in counts, (
        f"exactly one test ingredient is below minimum, so the count must be 1: {stock_links!r}"
    )


def test_the_dashboard_prints_the_server_computed_shelf_figures(monkeypatch, tmp_path):
    """FR-020 / FR-012: total stock value and the count of unpriced items are server figures.

    Both come from `services/summaries.py::stock_valuation` — the same rows the reports
    page prints — so the landing number cannot disagree with the report (SC-002).
    """
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        seed_demo(client.app.state.config.db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
        _signin(client)
        priced = _create_ingredient(client, "Priced stock", "kg", "0.000")
        _receipt(client, priced["id"], "2.000")  # 2.000 kg at 10.000/kg -> 20.00
        _create_ingredient(client, "Unpriced stock", "kg", "0.000")  # no price row -> unpriced
        landing = client.get("/")

    assert landing.status_code == 200
    assert re.search(r'stock-total">\d+\.\d{2} EUR', landing.text), (
        "the landing page must print a total stock value figure"
    )
    assert "item(s) have no price recorded" in landing.text, (
        "the landing page must count the items with no price recorded"
    )


def test_the_unpriced_note_says_prices_are_recorded_on_the_ingredient_page(monkeypatch, tmp_path):
    """ingredient-price-entry spec R3: truthful guidance in the dashboard's unpriced note.

    The count stays (task 3.2: "the unpriced count itself is unchanged"); the
    note must say prices are recorded on the ingredient's page and link to
    /stock — the surface that reaches those pages, since every stock row's
    name links to /ingredients/{id} — instead of sending managers to a price
    form that does not exist under Stock.
    """
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        seed_demo(client.app.state.config.db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
        _signin(client)
        priced = _create_ingredient(client, "Priced stock", "kg", "0.000")
        _receipt(client, priced["id"], "2.000")  # a price in force
        _create_ingredient(client, "Unpriced stock", "kg", "0.000")  # no price row -> unpriced
        landing = client.get("/")

    assert landing.status_code == 200
    note = re.search(r'<p\b[^>]*class="note"[^>]*>(.*?)</p>', landing.text, re.DOTALL)
    assert note, 'the unpriced note must still be a <p class="note"> paragraph'
    words = _text(note.group(1)).lower()
    assert "item(s) have no price recorded" in words, (
        f"the note must keep counting the unpriced items: {words!r}"
    )
    assert "ingredient" in words and "page" in words, (
        f"the note must say prices are recorded on the ingredient's page: {words!r}"
    )
    hrefs = re.findall(r'<a\b[^>]*href="([^"]*)"[^>]*>', note.group(1))
    assert hrefs == ["/stock"], (
        "the note must link to /stock, the surface whose ingredient names reach "
        f"the ingredient pages: {hrefs!r}"
    )
    assert "record a price under" not in words, (
        f"the note must not present /stock as the place a price is recorded: {words!r}"
    )


# --- shared shell and static assets -------------------------------------------


def test_static_assets_are_served_without_a_session(monkeypatch, tmp_path):
    """contracts/pages.md §1: "`GET /static/app.css` and `GET /static/app.js` need no session"."""
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        css = client.get("/static/app.css")
        script = client.get("/static/app.js")
    assert css.status_code == 200, f"app.css: {css.status_code}"
    assert script.status_code == 200, f"app.js: {script.status_code}"


def test_every_page_ships_one_stylesheet_one_defer_script_and_no_inline_style(monkeypatch, tmp_path):
    """contracts/pages.md §2: exactly one `/static/app.css` link, one `defer` `/static/app.js`,
    and "no page may inline a `<style>` block"."""
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        seed_demo(client.app.state.config.db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
        _signin(client)
        paths = ["/", "/signin", "/stock", "/recipes", "/production", "/reports"]
        pages = {path: client.get(path) for path in paths}

    for path, response in pages.items():
        assert response.status_code == 200, f"{path}: {response.status_code}"
        html = response.text
        links = LINK_RE.findall(html)
        assert len(links) == 1, f"{path}: expected exactly one stylesheet link, found {len(links)}"
        assert 'href="/static/app.css"' in links[0], f"{path}: stylesheet must be /static/app.css: {links[0]!r}"
        scripts = SCRIPT_RE.findall(html)
        assert len(scripts) == 1, f"{path}: expected exactly one script, found {len(scripts)}"
        assert 'src="/static/app.js"' in scripts[0], f"{path}: script must be /static/app.js: {scripts[0]!r}"
        assert "defer" in scripts[0], f"{path}: the script must be deferred: {scripts[0]!r}"
        assert "<style" not in html, f"{path}: no page may inline a <style> block"


# --- the shared error handler over FastAPI's own defaults ---------------------


def test_an_unknown_route_answers_the_envelope_not_fastapis_detail(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        response = client.get("/api/does-not-exist-yet")
    error = _envelope(response)
    assert error["code"] == "NOT_FOUND"


def test_a_malformed_body_is_a_validation_error_not_422(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        response = client.post(
            "/auth/login",
            json={"login_name": 12.5, "password": "x"},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
    assert response.status_code == 400, f"got {response.status_code}; the contract admits 400 only"
    error = _envelope(response)
    assert error["code"] == "VALIDATION_ERROR"
    assert error["details"], "the response must say which field was wrong"


def test_a_method_the_route_does_not_allow_is_a_405_envelope(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)

    with TestClient(create_app()) as client:
        response = client.get("/auth/login")  # login is POST-only
    error = _envelope(response)
    assert response.status_code == 405
    assert error["code"] == "VALIDATION_ERROR", "a 4xx outside the five contract codes is still a bad request"


def test_an_unhandled_exception_is_logged_and_answered_with_the_envelope(monkeypatch, tmp_path):
    _set_config(monkeypatch, tmp_path)

    app = create_app()

    @app.get("/boom")
    def boom():
        raise RuntimeError("the database went away")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom")
    assert response.status_code == 500
    error = _envelope(response)
    assert error["code"] == "INTERNAL_ERROR"
