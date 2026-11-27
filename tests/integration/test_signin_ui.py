"""Integration coverage for the sign-in page and the browser's session round trip
(T007; contracts/pages.md §3, research R2/R3 — tests first, Principle II).

Everything is asserted at the HTTP boundary through `create_app()`, never through
`app.ui.signin` internals, so a rewrite of the route cannot break what the browser
contract promises (Principle II). The pinned rules, quoted from the contract:

* `GET /signin` renders without a session: "exactly two: `login_name` (text) and
  `password` (`type=\"password\"`, `autocomplete=\"current-password\"`), plus one
  submit control"; the form posts to the existing endpoint — "`POST /auth/login`
  with `content-type: application/json` and the browser-supplied `Origin`" —
  there is no second login path (research R1).
* An anonymous page request negotiates on `Accept` (research R2): "`Accept`
  includes `text/html` → `303` to `/signin?next=/stock`; otherwise `401`
  `UNAUTHORIZED` envelope" for `/stock`, `/recipes`, `/production` and `/reports`,
  and "`/reports` preserves its query string" (§1) so a filtered view survives
  the round trip. `TestClient` sends no `Accept`, so the five pinned envelope
  assertions elsewhere in the suite stay green.
* `next` is an absolute path only (research R3): "the value must begin with a
  single `/`, must not begin with `//`, must contain no scheme or authority, and
  must not be `/signin`. This is the redirect's guard against an open-redirect".
  Rejected values fall back to `/` and the page still renders 200; an accepted
  value is kept.
* Success: "`200` with `{"user": {id, login_name, display_name}}` and the session
  cookie → navigate to `next`, default `/`" — proven here by logging in and then
  fetching `/stock`, which renders the signed-in display name in the header (§2).
* Failure: "`401` → the page states 'Login name or password is not recognised.'
  (the endpoint's message, unaltered)" — the message is asserted byte-exact, since
  `http-api.md §Auth` fixes the credential refusal for every client.
* Sign-out: "`POST /auth/logout` (`204`), then navigate to `/signin`" — after
  logout a browser page request is `303` to `/signin` again, and the API is
  `401` again.

The interface the implementation must provide (RED until it exists):

* `src/app/ui/signin.py::create_signin_router() -> Router` — a `GET /signin`
  route that validates `next` exactly as pinned above and renders the page;
  mounted in `src/app/main.py::create_app()` (T008).
* `src/app/ui/templates/signin.html` extending `base.html` — the two fields, the
  validated `next` as a hidden field or a JS constant, URL-encoded (T009).
* `add_page_auth(app)` called in `create_app` and the four page routes switched
  from `current_user` to `require_session` (research R2: "a shared dependency
  used by all four auth-gated page routes"); the page-rewrite tasks (T011, T013,
  T016, T017) carry that wiring, so today the redirect assertions fail `401` and
  the `/signin` assertions fail `404` — both are gaps this file pins, not
  assertions to weaken.

The redirect assertions were proven satisfiable (and non-regressive) against a
throwaway stub of exactly this interface: with the stub mounted and the routers
wired, all 18 tests here and the whole integration suite passed; the stub was
then deleted, leaving the file red.

Isolation (Principle III): every test builds its own database in `tmp_path`.
"""

import re
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
HTML = {"Accept": "text/html"}
COOKIE_NAME = "crepos_session"
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
DEMO_DISPLAY_NAME = "Chef"  # seed_demo's default display name
LOGIN_REFUSAL_MESSAGE = "Login name or password is not recognised."

# The sign-in page's markup, read by attribute rather than by free text.
INPUT_RE = re.compile(r"<input\b[^>]*>")
ATTR_RE = re.compile(r'([A-Za-z-]+)="([^"]*)"')
SUBMIT_RE = re.compile(r'<button\b[^>]*type="submit"|<input\b[^>]*type="submit"')
FORM_RE = re.compile(r'<form\b[^>]*action="([^"]*)"')

PAGE_PATHS = ["/stock", "/recipes", "/production", "/reports"]


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database, configured for `BASE_URL`."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "signin-ui-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def seeded_client(client, db_path) -> TestClient:
    """The same client over the quickstart fixture, so a staff account exists."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    return client


def _envelope(response) -> dict:
    """Every non-2xx body is the contract envelope `{"error": {"code", "message", "details"}}`."""
    assert response.status_code >= 400
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must contain only 'error': {body!r}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


def _inputs(html: str) -> list[dict[str, str]]:
    """Every `<input>` tag on the page, as its attribute map."""
    return [dict(ATTR_RE.findall(tag)) for tag in INPUT_RE.findall(html)]


def _visible_fields(html: str) -> dict[str, dict[str, str]]:
    """The fields a cook can actually type into — hidden inputs are plumbing, not fields."""
    fields = {}
    for attrs in _inputs(html):
        if attrs.get("type") == "hidden":
            continue
        name = attrs.get("name")
        assert name, f"every visible input must be named: {attrs!r}"
        fields[name] = attrs
    return fields


def _next_value(html: str) -> str:
    """The `next` the page will navigate to after a successful sign-in.

    §3 allows either rendering mechanism ("a hidden field / JS constant"), so both
    are read; a page that carries neither has not implemented the contract.
    """
    for attrs in _inputs(html):
        if attrs.get("type") == "hidden" and attrs.get("name") == "next":
            return attrs.get("value", "")
    match = re.search(r'const NEXT = "([^"]*)"', html)
    assert match, "the page must carry the validated `next` as a hidden field or a JS constant"
    return match.group(1)


def _redirect_target(response) -> tuple[str, str | None]:
    """The path and the `next` query parameter of a `303` Location, decoded."""
    assert response.status_code == 303, f"expected 303, got {response.status_code}"
    location = response.headers["location"]
    parsed = urlparse(location)
    next_values = parse_qs(parsed.query).get("next")
    assert next_values, f"the redirect must carry `next`: {location!r}"
    return parsed.path, next_values[0]


# --- the sign-in page renders for anyone ----------------------------------------


def test_signin_is_reachable_without_a_session_and_shows_exactly_the_two_fields(client: TestClient):
    """contracts/pages.md §3: exactly two fields plus one submit control."""
    response = client.get("/signin", headers=HTML)
    assert response.status_code == 200, f"/signin must render anonymously, got {response.status_code}"

    fields = _visible_fields(response.text)
    assert set(fields) == {"login_name", "password"}, f"the page must have exactly the two contract fields: {fields!r}"

    password = fields["password"]
    assert password.get("type") == "password", "the password field must be a password field"
    assert password.get("autocomplete") == "current-password", (
        "§3 pins autocomplete for password managers"
    )

    login_name = fields["login_name"]
    assert login_name.get("type", "text") == "text", "login_name is a text field (§3)"

    assert len(SUBMIT_RE.findall(response.text)) == 1, "exactly one submit control (§3)"


def test_the_signin_form_posts_to_the_existing_login_endpoint(client: TestClient):
    """research R1: the page posts to `/auth/login`; there is no second login path."""
    response = client.get("/signin", headers=HTML)
    assert response.status_code == 200
    actions = FORM_RE.findall(response.text)
    assert actions == ["/auth/login"], f"the sign-in form must post to /auth/login, got {actions!r}"


# --- anonymous page requests negotiate on Accept (research R2) ------------------


@pytest.mark.parametrize("path", PAGE_PATHS)
def test_an_anonymous_browser_page_request_redirects_to_signin(client: TestClient, path: str):
    """§1/R2: `Accept` includes `text/html` → `303` to `/signin?next=<that path>`."""
    response = client.get(path, headers=HTML, follow_redirects=False)
    signin_path, next_value = _redirect_target(response)
    assert signin_path == "/signin"
    assert next_value == path, f"the redirect must return the staff member to {path}, got {next_value!r}"


@pytest.mark.parametrize("path", PAGE_PATHS)
def test_an_anonymous_non_browser_page_request_keeps_the_401_envelope(client: TestClient, path: str):
    """R2: a request with no `Accept` — every API client, every existing test — keeps the envelope."""
    response = client.get(path)
    assert response.status_code == 401
    assert _envelope(response)["code"] == "UNAUTHORIZED"


def test_the_redirect_preserves_the_reports_query_string(client: TestClient):
    """§1: "`/reports` preserves its query string" — a filtered view survives the round trip."""
    path = "/reports?from=2026-01-01&to=2026-01-31"
    response = client.get(path, headers=HTML, follow_redirects=False)
    signin_path, next_value = _redirect_target(response)
    assert signin_path == "/signin"
    assert next_value == path, f"the query string must survive the redirect, got {next_value!r}"


# --- `next` cannot become an open redirect (research R3) ------------------------


@pytest.mark.parametrize("bad_next", ["https://evil.example", "//evil.example", "/signin"])
def test_a_rejected_next_falls_back_to_the_landing_page_and_still_renders(client: TestClient, bad_next: str):
    """R3: scheme/authority, protocol-relative and self-referential `next` are ignored; `/` is used."""
    response = client.get(f"/signin?next={bad_next}", headers=HTML)
    assert response.status_code == 200, "the sign-in page must still render when `next` is rejected"
    assert _next_value(response.text) == "/", f"`next={bad_next!r}` must fall back to /, got {_next_value(response.text)!r}"
    assert "evil.example" not in response.text, "a rejected `next` must not appear anywhere on the page"


def test_an_accepted_next_is_kept(client: TestClient):
    """R3: an absolute same-origin path is accepted and returned to the browser."""
    response = client.get("/signin?next=/stock", headers=HTML)
    assert response.status_code == 200
    assert _next_value(response.text) == "/stock"


# --- the full round trip: sign in, get the page, sign out -----------------------


def test_signing_in_then_fetching_the_page_shows_the_signed_in_name(seeded_client: TestClient):
    """§3 success: cookie set → the originally requested page renders with the display name (§2)."""
    login = seeded_client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert login.status_code == 200
    assert login.json() == {"user": {"id": 1, "login_name": DEMO_LOGIN, "display_name": DEMO_DISPLAY_NAME}}
    assert seeded_client.cookies.get(COOKIE_NAME) is not None, "login must set the session cookie"

    response = seeded_client.get("/stock", headers=HTML)
    assert response.status_code == 200, "after signing in the browser reaches the page it asked for"
    assert DEMO_DISPLAY_NAME in response.text, "the header names the signed-in staff member (§2)"


def test_bad_credentials_are_refused_with_the_endpoints_message_verbatim(seeded_client: TestClient):
    """§3 failure: the page states the endpoint's message, unaltered."""
    response = seeded_client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": "wrong-password"}, headers=ORIGIN
    )
    assert response.status_code == 401
    assert _envelope(response)["message"] == LOGIN_REFUSAL_MESSAGE


def test_signing_out_sends_the_browser_back_to_signin(seeded_client: TestClient):
    """§3 sign-out: `POST /auth/logout` (204), then a browser page request is `303` to `/signin`."""
    seeded_client.post(
        "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
    )
    assert seeded_client.post("/auth/logout", headers=ORIGIN).status_code == 204

    response = seeded_client.get("/stock", headers=HTML, follow_redirects=False)
    signin_path, next_value = _redirect_target(response)
    assert signin_path == "/signin"
    assert next_value == "/stock", "after logout the browser is sent back to sign in, with the page remembered"

    assert seeded_client.get("/stock").status_code == 401, "the API keeps answering the envelope for nobody"
