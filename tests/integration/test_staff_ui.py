"""Integration coverage for the manager-only staff page (staff-accounts 6.1).

The delta spec ("A manager-only staff page exists in the UI", "Passwords exist
only as salted hashes") and design D6 pin the contract these tests encode:

* "The UI SHALL offer signed-in managers a staff page — reachable from the nav —
  that lists accounts with their roles and offers changing a role and resetting
  a password." — a manager's page lists every stored account, in creation
  order, each row with its login name, display name, and the role as the spec's
  value; the nav carries the link for managers only, as on the catalog screen
  (shared-topping-catalog 5.1) and the categories screen (dish-categories 4.2).
* "A signed-in clerk visiting the page SHALL be shown a refusal that states the
  manager gate in words and links back, not the staff data; an anonymous visitor
  SHALL be redirected to sign-in as on every auth-gated page." — the clerk's
  HTML request gets the refusal page in words (the catalog/categories pattern:
  the same `manager_refusal` vocabulary), every other caller keeps that
  envelope, and the anonymous HTML navigation gets the 303 →
  `/signin?next=<page>` while an API-shaped request keeps the 401 envelope
  (contracts/pages.md §1).
* "A manager sees and uses the staff page … after a role change or password
  reset, shows the updated state" — the role and password forms post to the
  endpoints that own the operations (`/api/staff/{id}/role`,
  `/api/staff/{id}/password`, task 5.2, mounted and manager-gated), and the
  reloaded page shows the stored state (INV-1: the endpoints are the only write
  path).
* "Passwords exist only as salted hashes" at the UI surface: no response and no
  page content ever echoes the plaintext, and the stored value is the project's
  PBKDF2 hash.

The tests pin:

* the gate: an anonymous HTML navigation is sent to sign-in with the page as
  `next` and an API-shaped request keeps the 401 envelope; a clerk is refused
  the page in words with no account data rendered and, API-shaped, with the
  endpoints' `manager_refusal` vocabulary; the nav link is manager-only;
* the listing: every stored account appears once, in creation order, each row
  carrying its id, display name, login name, and role — and no password hash
  anywhere on the page;
* the role form: it posts `{role}` to the role endpoint — the picker offers
  exactly the accepted values (`clerk`, `manager`), pre-filled with the stored
  role — and the reloaded page shows the new role;
* the password form: it posts `{password}` to the password endpoint, the new
  password authenticates at sign-in immediately, the old is rejected, the
  stored value is only the hash, and no page echoes the plaintext.

RED until staff-accounts 6.2 exists: it must provide `src/app/ui/staff.py` with
`create_staff_ui_router() -> APIRouter` serving `GET /staff` through
`layout.require_session` / `layout.render_page` (a clerk gets
`staff_forbidden.html` for HTML requests and the shared `manager_refusal`
envelope otherwise), mounted by `app.main.create_app`, with `staff.html` and
`staff_forbidden.html` and the manager-only `href="/staff"` nav link in
`base.html`. The markup hooks these tests read, all of them existing
conventions: an `<article class="staff-account" data-user-id="{id}">` per
account with `<h2>{display_name}</h2>`,
`<span class="login-name">{login_name}</span>`, and
`<span class="badge role">{role}</span>`;
`<form class="staff staff-role" action="/api/staff/{id}/role"
data-method="PUT">` with `<select name="role">` offering `clerk` and `manager`
(value first, the stored role's option carrying ` selected`); and
`<form class="staff staff-password" action="/api/staff/{id}/password"
data-method="PUT">` carrying `<input name="password">`. `/static/app.js` needs
no change: every form whose action is `/api/…` posts its named fields as JSON
through the shared core, and both payloads are strings — no `NUMERIC_FIELDS`
entry.
"""

import re
from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient
from helpers import DEMO_LOGIN, DEMO_PASSWORD, ORIGIN, login
from sqlalchemy import select

from app.db import build_engine, session_factory
from app.models.user import User, UserRole, verify_password

HTML_ACCEPT = {"Accept": "text/html"}
NEW_PASSWORD = "staff-page-reset-password"  # the password the reset form types

# The rendered shapes, addressable by class so the tests read values rather
# than free text: an account article, its display name, login name, role badge,
# the account's role/password forms, and the role picker's options.
STAFF_RE = re.compile(r'<article class="staff-account" data-user-id="(\d+)">(.*?)</article>', re.DOTALL)
NAME_RE = re.compile(r"<h2>\s*(.*?)\s*</h2>", re.DOTALL)
LOGIN_RE = re.compile(r'<span class="login-name">([^<]+)</span>')
ROLE_RE = re.compile(r'<span class="badge role">([^<]+)</span>')
FORM_RE = re.compile(
    r'<form class="staff ([a-z-]+)" action="([^"]+)" data-method="([A-Z]+)">(.*?)</form>', re.DOTALL
)
ROLE_SELECT_RE = re.compile(r'<select name="role"[^>]*>(.*?)</select>', re.DOTALL)
OPTION_RE = re.compile(r'<option value="([^"]*)"( selected)?>([^<]*)</option>')


@contextmanager
def db(db_path: Path):
    """A session over the test database; the engine is disposed afterwards."""
    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as session:
            yield session
    finally:
        engine.dispose()


def account_id(db_path: Path, login_name: str) -> int:
    """The stored account's id — the fixture's own row, read as the recorded state."""
    with db(db_path) as session:
        user = session.scalar(select(User).where(User.login_name == login_name))
        assert user is not None, f"the fixture must carry the {login_name!r} account"
        return user.id


def staff_rows(page: str) -> list[tuple[int, str]]:
    """Every account article as `(user_id, body)`, page order."""
    return [(int(user_id), body) for user_id, body in STAFF_RE.findall(page)]


def row_for(page: str, user_id: int) -> str:
    """One account article's body, by its id."""
    bodies = [body for row_id, body in staff_rows(page) if row_id == user_id]
    assert len(bodies) == 1, f"the page carries exactly one article for account {user_id}"
    return bodies[0]


def row_value(body: str, pattern: re.Pattern[str]) -> str:
    """A value read from an article's addressable markup (never free text)."""
    match = pattern.search(body)
    assert match, "the account article carries the value in its addressable markup"
    return match.group(1)


def account_form(page: str, user_id: int, kind: str) -> tuple[str, str, str]:
    """The account's `{kind}` form (`staff-role` / `staff-password`) as
    `(action, method, body)`; the page carries exactly one per account, posting
    to the endpoint that owns the operation (INV-1)."""
    suffix = kind.removeprefix("staff-")
    action = f"/api/staff/{user_id}/{suffix}"
    matches = [match for match in FORM_RE.findall(page) if match[1] == action]
    assert len(matches) == 1, (
        f"the page carries exactly one {kind} form for account {user_id}, posting to {action}"
    )
    found_kind, _, method, body = matches[0]
    assert found_kind == kind, f"the form carries its class hook (`form.{kind}`)"
    return action, method, body


def role_options(body: str) -> list[tuple[str, bool]]:
    """The role picker's options as `(value, selected)`, DOM order."""
    select_block = ROLE_SELECT_RE.search(body)
    assert select_block, "the role form carries the role picker"
    return [(value, bool(selected)) for value, selected, _ in OPTION_RE.findall(select_block.group(1))]


def staff_page(client: TestClient) -> str:
    """The staff page as a browser navigation sees it."""
    response = client.get("/staff", headers=HTML_ACCEPT)
    assert response.status_code == 200, response.text
    return response.text


# --- the gate (D6, mirroring the catalog and categories screens) ---


def test_the_staff_page_is_not_public(client: TestClient):
    # No session: an HTML navigation is sent to sign-in with the page as `next`,
    # an API-shaped request keeps the 401 envelope (contracts/pages.md §1, the
    # pages' own rule).
    html = client.get("/staff", headers=HTML_ACCEPT, follow_redirects=False)
    assert html.status_code == 303, html.text
    assert html.headers["location"] == "/signin?next=%2Fstaff"
    anonymous = client.get("/staff")
    assert anonymous.status_code == 401, anonymous.text
    assert anonymous.json()["error"]["code"] == "UNAUTHORIZED", anonymous.text


def test_a_clerk_is_refused_the_page_in_words_with_no_account_data(clerk: TestClient):
    page = clerk.get("/staff", headers=HTML_ACCEPT)
    assert page.status_code == 200, page.text
    assert "requires a manager" in page.text, "the page states the manager gate in words"
    assert 'href="/"' in page.text, "the page links back"

    # No staff data is rendered: no account articles, no account ids, and no
    # form posting to the staff endpoints.
    assert "staff-account" not in page.text
    assert "data-user-id" not in page.text
    assert "/api/staff" not in page.text

    refused = clerk.get("/staff")
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "VALIDATION_ERROR", refused.text
    assert "requires a manager" in refused.json()["error"]["message"], (
        "the refusal the endpoints give"
    )

    # The clerk is never offered the page: the nav link is manager-only.
    assert 'href="/staff"' not in clerk.get("/recipes").text


# --- the listing: what the page shows a manager ---


def test_a_managers_staff_page_lists_every_account_with_its_roles(manager: TestClient, db_path: Path):
    assert 'href="/staff"' in manager.get("/recipes").text, "a manager's nav carries the staff link"

    page = staff_page(manager)
    assert "pbkdf2" not in page, "the page never prints the stored password hashes"

    with db(db_path) as session:
        stored = session.scalars(select(User).order_by(User.id)).all()
    rows = staff_rows(page)
    assert [user_id for user_id, _ in rows] == [user.id for user in stored], (
        "every stored account appears once, in creation order"
    )
    for (user_id, body), user in zip(rows, stored, strict=True):
        assert row_value(body, NAME_RE) == user.display_name, "the row names the account"
        assert row_value(body, LOGIN_RE) == user.login_name, "the row carries its login name"
        assert row_value(body, ROLE_RE) == user.role.value, "the role is shown as the spec's value"
    assert {row_value(body, ROLE_RE) for _, body in rows} <= {"clerk", "manager"}, (
        "roles are the spec's values, never the internal member names"
    )


# --- the forms: the endpoint is the only write path (INV-1) ---


def test_the_role_form_posts_to_the_role_endpoint_and_the_reloaded_page_shows_the_new_role(
    manager: TestClient, db_path: Path
):
    """Spec: a valid role change takes effect through the page's own form — the
    picker offers exactly the accepted values, pre-filled with the stored role —
    and the reloaded page shows the updated state."""
    chef_id = account_id(db_path, DEMO_LOGIN)
    action, method, body = account_form(staff_page(manager), chef_id, "staff-role")
    assert method == "PUT"

    options = role_options(body)
    assert sorted(value for value, _ in options) == ["clerk", "manager"], (
        "the picker offers exactly the endpoint's accepted values"
    )
    assert [value for value, is_selected in options if is_selected] == ["clerk"], (
        "the picker pre-fills the stored role"
    )

    new_role = next(value for value, _ in options if value != "clerk")  # the manager promotes the chef
    changed = manager.put(action, json={"role": new_role}, headers=ORIGIN)
    assert changed.status_code == 200, changed.text
    assert changed.json()["role"] == new_role

    reloaded = staff_page(manager)
    assert row_value(row_for(reloaded, chef_id), ROLE_RE) == new_role, (
        "the reloaded page shows the new role"
    )
    with db(db_path) as session:
        stored = session.get(User, chef_id)
        assert stored is not None and stored.role is UserRole.MANAGER, "the stored role changed"


def test_the_password_form_resets_through_the_endpoint_the_new_password_authenticates_and_no_page_echoes_it(
    manager: TestClient, db_path: Path
):
    """Spec: a reset password replaces the old one through the page's own form —
    the new password authenticates at sign-in immediately, the old is rejected,
    the stored value is only the PBKDF2 hash, and no response or page content
    ever echoes the plaintext."""
    chef_id = account_id(db_path, DEMO_LOGIN)
    action, method, body = account_form(staff_page(manager), chef_id, "staff-password")
    assert method == "PUT"
    assert 'name="password"' in body, "the form carries the endpoint's field"

    reset = manager.put(action, json={"password": NEW_PASSWORD}, headers=ORIGIN)
    assert reset.status_code == 200, reset.text
    assert NEW_PASSWORD not in reset.text, "the response must never echo the password"

    reloaded = staff_page(manager)
    assert NEW_PASSWORD not in reloaded, "the page never echoes the password"
    assert row_value(row_for(reloaded, chef_id), ROLE_RE) == "clerk", (
        "the reset leaves the role alone — the row is re-read from the database"
    )

    with db(db_path) as session:
        stored = session.get(User, chef_id)
        assert stored is not None
        assert stored.password_hash.startswith("pbkdf2_sha256$"), "the password is stored as the project's hash"
        assert verify_password(NEW_PASSWORD, stored.password_hash), "the new password authenticates"
        assert not verify_password(DEMO_PASSWORD, stored.password_hash), "the old password no longer matches"

    # The recorded state is a working credential: sign in as the chef with the
    # new password (the login overwrites this client's cookie — the last step).
    login(manager, DEMO_LOGIN, NEW_PASSWORD)