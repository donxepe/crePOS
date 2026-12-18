"""End-to-end coverage of the staff accounts flow (staff-accounts 6.3).

Constitution Principle III, user-vantage guard (the proposal's Impact note):
the end-to-end proof must drive the whole feature from the user's vantage point
— one journey, every step on the surface its user would use, over a throwaway
database:

* a fresh `crepos init` creates the kitchen's only account, and the init
  account signs in with it (the spec's "A fresh install's account passes the
  manager gates");
* the manager manages staff through the page: the staff page lists the init
  account as the `manager` init created it, the page's own password form
  resets the new clerk's password, and the page's own role form promotes it —
  the reloaded page showing the updated state each time ("A manager sees and
  uses the staff page");
* the clerk signs in with the reset password (the old one is refused — "A
  reset password replaces the old one"), places an order on the intake screen,
  and walks it to `fired` through the card's transition forms;
* the manager-only transition is refused at both of its vantage points: the
  clerk's card renders no cancel control at `fired` (the screen's gate), and
  the endpoint the cancel control posts to refuses with the manager gate
  ("cancelling at or after fired requires a manager" — order-lifecycle 3.4),
  leaving the order fired;
* the manager promotes the clerk through the page's role form ("A valid role
  change takes effect"), and the same transition then succeeds on the clerk's
  still-open session — the card offers the cancel control, the same POST
  cancels the order, and the cancelled order leaves the working view.

Two sessions, two clients: the manager and the clerk never share one client,
because a login overwrites that client's cookie (the flow tests' warning,
honoured by giving each session its own client over the same database).

Two steps are flagged as having no path through the staff page (Principle
III): the page offers no add-account control — the spec's page requirement
lists accounts, changes a role, and resets a password, while adding an account
lives on the host CLI and the API — so the clerk is added through
`POST /api/staff`, the manager-gated endpoint that owns account creation and
the write path the page's own controls post beside; and the kitchen's dish
comes from the quickstart fixture (`seed-demo`), because `init` creates only
the schema and the account — an order needs a dish to carry.
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import ORIGIN, login, make_client

from app.cli import DEFAULT_ADMIN_LOGIN, main

HTML_ACCEPT = {"Accept": "text/html"}
INIT_PASSWORD = "kitchen-init-password"
CLERK_LOGIN = "waiter"
CLERK_DISPLAY = "Waiter"
CLERK_PASSWORD = "waiter-first-password"
RESET_PASSWORD = "waiter-reset-password"
DISH = "Crêpe Classique"  # the quickstart fixture's dish
CANCEL_REASON = "customer changed their mind"

# The rendered shapes, addressed by class so the tests read values rather than
# free text (the repo's UI-test convention): the staff page's account articles
# and their forms, the intake screen's start form, dish card, transition form
# and cancel control, and the fired chip.
STAFF_RE = re.compile(r'<article class="staff-account" data-user-id="(\d+)">(.*?)</article>', re.DOTALL)
LOGIN_RE = re.compile(r'<span class="login-name">([^<]+)</span>')
ROLE_RE = re.compile(r'<span class="badge role">([^<]+)</span>')
STAFF_FORM_RE = re.compile(
    r'<form class="staff ([a-z-]+)" action="([^"]+)" data-method="([A-Z]+)">(.*?)</form>', re.DOTALL
)
DISH_CARD_RE = re.compile(
    r'<label\b[^>]*>(?:(?!</?label\b).)*?<input type="radio" name="recipe_id"[^>]*value="(\d+)"[^>]*>(?:(?!</?label\b).)*?</label>',
    re.DOTALL,
)
START_FORM_RE = re.compile(r'<form class="order order-start" action="([^"]+)"')
TRANSITION_FORM_RE = re.compile(r'<form class="order order-transition" action="([^"]+)" data-to-status="([a-z_]+)"')
CANCEL_FORM_RE = re.compile(r'<form class="order order-cancel" action="([^"]+)"')


# --------------------------------------------------------------- helpers


def page_of(client: TestClient, path: str) -> str:
    response = client.get(path, headers=HTML_ACCEPT)
    assert response.status_code == 200, response.text
    return response.text


def account_row(page: str, login_name: str) -> str:
    """One account article's body, found by the login name it prints."""
    for _user_id, body in STAFF_RE.findall(page):
        match = LOGIN_RE.search(body)
        if match and match.group(1) == login_name:
            return body
    raise AssertionError(f"the staff page lists no account {login_name!r}")


def row_role(body: str) -> str:
    """The role badge an account article prints."""
    match = ROLE_RE.search(body)
    assert match, "the account article carries its role badge"
    return match.group(1)


def account_form(page: str, user_id: int, kind: str) -> tuple[str, str, str]:
    """The account's `{kind}` form (`staff-role` / `staff-password`) as
    `(action, method, body)` — the page carries exactly one per account,
    posting to the endpoint that owns the operation (INV-1)."""
    suffix = kind.removeprefix("staff-")
    action = f"/api/staff/{user_id}/{suffix}"
    matches = [match for match in STAFF_FORM_RE.findall(page) if match[1] == action]
    assert len(matches) == 1, f"the page carries exactly one {kind} form for account {user_id}"
    found_kind, _, method, body = matches[0]
    assert found_kind == kind, f"the form carries its class hook (`form.{kind}`)"
    return action, method, body


def dish_card_id(page: str) -> int:
    """The quickstart dish's recipe id, read from the start form's radio card —
    the id the order is placed with."""
    for match in DISH_CARD_RE.finditer(page):
        text = " ".join(re.sub(r"<[^>]+>", " ", match.group(0)).split())
        if text.startswith(f"{DISH} — "):
            return int(match.group(1))
    raise AssertionError(f"the start form offers no {DISH!r}")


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
    assert f'Order #{order_id} — <span class="chip chip-fired">Fired</span>' in page_of(client, "/orders")


# --------------------------------------------------------------- the flow


def test_the_staff_flow_runs_end_to_end_from_init_to_the_manager_gate(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole feature, one journey (6.3): a fresh `init` creates its account,
    the init account signs in and manages staff through the page — the page
    lists it as a manager, a clerk added through the account-creation endpoint
    has its password reset and its promotion posted through the page's own
    forms; the clerk signs in with the reset password, places and fires an
    order, and is refused the manager-only cancellation at `fired` — no cancel
    control on the card, the endpoint naming the manager gate — until the
    manager promotes it through the page, after which the same transition
    succeeds on the clerk's still-open session."""
    # --- a fresh init, and the quickstart fixture that gives the kitchen
    # its dish (flagged: init creates only the schema and the account) ---
    assert main(["init", "--db", str(db_path), "--password", INIT_PASSWORD]) == 0
    assert main(["seed-demo", "--db", str(db_path)]) == 0

    with make_client(db_path, monkeypatch) as manager:
        # --- the init account signs in, and the page lists it as the
        # manager init created it ---
        login(manager, DEFAULT_ADMIN_LOGIN, INIT_PASSWORD)
        page = page_of(manager, "/staff")
        assert 'href="/staff"' in page, "the staff page is reachable from the nav"
        assert row_role(account_row(page, DEFAULT_ADMIN_LOGIN)) == "manager", (
            "the init account is the manager init created"
        )

        # --- the manager adds the clerk: POST /api/staff, the endpoint that
        # owns account creation (flagged: the page offers no add control) ---
        added = manager.post(
            "/api/staff",
            json={
                "login_name": CLERK_LOGIN,
                "display_name": CLERK_DISPLAY,
                "password": CLERK_PASSWORD,
                "role": "clerk",
            },
            headers=ORIGIN,
        )
        assert added.status_code == 201, added.text
        clerk_id = added.json()["id"]
        assert added.json()["role"] == "clerk"

        page = page_of(manager, "/staff")
        assert row_role(account_row(page, CLERK_LOGIN)) == "clerk", (
            "the reloaded page lists the new account with its role"
        )

        # --- the manager resets its password through the page's own form ---
        action, method, body = account_form(page, clerk_id, "staff-password")
        assert method == "PUT"
        assert 'name="password"' in body, "the form carries the endpoint's field"
        reset = manager.put(action, json={"password": RESET_PASSWORD}, headers=ORIGIN)
        assert reset.status_code == 200, reset.text
        assert RESET_PASSWORD not in reset.text, "the response never echoes the password"
        page = page_of(manager, "/staff")
        assert RESET_PASSWORD not in page, "the page never echoes the password"
        assert row_role(account_row(page, CLERK_LOGIN)) == "clerk", "the reset leaves the role alone"

        with make_client(db_path, monkeypatch) as clerk:
            # --- the clerk signs in: the old password is refused, the reset
            # one works at sign-in immediately ---
            stale = clerk.post(
                "/auth/login",
                json={"login_name": CLERK_LOGIN, "password": CLERK_PASSWORD},
                headers=ORIGIN,
            )
            assert stale.status_code == 401, "the old password no longer authenticates"
            login(clerk, CLERK_LOGIN, RESET_PASSWORD)

            # --- the clerk places the order on the intake screen and walks
            # it to `fired` through the card's transition forms ---
            page = page_of(clerk, "/orders")
            dish = dish_card_id(page)
            match = START_FORM_RE.search(page)
            assert match and match.group(1) == "/api/orders", "the start form posts to the order endpoint"
            started = clerk.post(
                match.group(1),
                json={"channel": "counter", "lines": [{"recipe_id": dish, "plates": 1, "modifiers": []}]},
                headers=ORIGIN,
            )
            assert started.status_code == 201, started.text
            order_id = started.json()["id"]
            assert started.json()["status"] == "received"
            fire(clerk, order_id)

            # --- the manager-only transition is refused at both vantage
            # points: the clerk's card renders no cancel control at `fired`,
            # and the endpoint names the manager gate ---
            page = page_of(clerk, "/orders")
            assert "order-cancel" not in page, "the screen offers the clerk no cancel control at fired"
            refused = clerk.post(
                f"/api/orders/{order_id}/cancel", json={"reason": CANCEL_REASON}, headers=ORIGIN
            )
            assert refused.status_code == 400, refused.text
            assert refused.json()["error"]["code"] == "VALIDATION_ERROR", refused.text
            assert "requires a manager" in refused.json()["error"]["message"], (
                "the refusal names the manager gate"
            )
            assert f'Order #{order_id} — <span class="chip chip-fired">Fired</span>' in page_of(clerk, "/orders"), (
                "the refusal leaves the order fired"
            )

            # --- the manager promotes through the page's role form, and the
            # same transition then succeeds on the clerk's still-open session
            # ("the account's permissions match the new role immediately") ---
            page = page_of(manager, "/staff")
            action, method, _body = account_form(page, clerk_id, "staff-role")
            assert method == "PUT"
            promoted = manager.put(action, json={"role": "manager"}, headers=ORIGIN)
            assert promoted.status_code == 200, promoted.text
            assert promoted.json()["role"] == "manager"
            assert row_role(account_row(page_of(manager, "/staff"), CLERK_LOGIN)) == "manager", (
                "the reloaded page shows the new role"
            )

            page = page_of(clerk, "/orders")
            match = CANCEL_FORM_RE.search(page)
            assert match, "the promoted clerk's card now offers the cancel control"
            assert match.group(1) == f"/api/orders/{order_id}/cancel"
            cancelled = clerk.post(match.group(1), json={"reason": CANCEL_REASON}, headers=ORIGIN)
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["status"] == "cancelled"

            # --- the cancelled order leaves the working view: the screen is
            # the start form again ---
            page = page_of(clerk, "/orders")
            assert START_FORM_RE.search(page), "the working view is clear of the cancelled order"