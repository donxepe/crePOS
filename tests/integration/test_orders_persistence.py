"""Integration coverage for the open-order restore (change 4.2; order-lifecycle
spec: "Open orders survive reload and session expiry", design D7/D8).

The 008 cart lived in the browser and vanished with it; D8 moves the open
order to the server, and `GET /api/orders/open` is the restore read the
intake screen makes after a reload or a re-sign-in. Everything here is
asserted at the HTTP boundary — status codes and bodies — over a
throwaway database built per test:

* an open order — `received` or `accepted`, D7's edit window — comes back
  exactly as it was left, including an edit made after intake;
* a page reload — the same session cookie, a fresh request — restores it;
* a session expiry — the cookie no longer authenticates — followed by
  signing in again restores the same order, because the lookup is keyed
  by the clerk's account, never by the session;
* an order that has left the window — `fired` onward or `cancelled` — or
  one already settled is no longer the intake screen's to restore (404):
  recovery covers only the order in progress;
* a clerk with no open order, and the open order of another clerk, are
  404 — one clerk's restore never answers another's;
* an unauthenticated request is `UNAUTHORIZED`.

The expiry is simulated with the auth module's own issuing function over
a one-microsecond `session_ttl`, so the cookie the client sends is
already expired when it is sent — the app answers exactly as it would
for a session that lapsed, and no token-format knowledge leaks into the
test. The one edit has no endpoint yet — 3.2's service functions are
mounted by the intake screen (6.1) — so the test writes it through the
service over the same database, the precedent the orders contract tests
set with `add_manager` for the state no API path reaches; every
assertion stays on the wire.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import COOKIE_NAME, AuthConfig, issue_session_token
from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}
SECRET = "orders-persistence-only-secret"
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"
SECOND_LOGIN = "second-clerk"
SECOND_PASSWORD = "second-clerk-password"


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database, configured for `BASE_URL`."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", SECRET)
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def session(db_path, client) -> TestClient:
    """A logged-in clerk over the quickstart fixture (Crêpe Classique at 3.00/plate)."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
    login = client.post("/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN)
    assert login.status_code == 200, f"seed-demo account login failed: {login.status_code} {login.text}"
    return client


def _error(response) -> dict:
    """Every non-2xx body is the contract envelope `{"error": {"code", "message", "details"}}`."""
    assert response.status_code >= 400, f"expected a failure, got {response.status_code}: {response.text}"
    body = response.json()
    assert isinstance(body, dict) and set(body) == {"error"}, f"body must contain only 'error': {body!r}"
    error = body["error"]
    assert set(error) == {"code", "message", "details"}, f"error envelope keys: {error!r}"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], list)
    return error


def recipe_id(client: TestClient, name: str) -> int:
    """The seeded dish's id, read from the recipe catalog the API already serves."""
    rows = client.get("/api/recipes").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded dish {name!r} missing from the catalog"
    return by_name[name]["id"]


def intake(client: TestClient, channel: str = "whatsapp", *, plates: int = 1) -> dict:
    """One intake over the seeded dish; asserts the 201 and returns the order row."""
    crepe = recipe_id(client, "Crêpe Classique")
    response = client.post(
        "/api/orders",
        json={"channel": channel, "lines": [{"recipe_id": crepe, "plates": plates}]},
        headers=ORIGIN,
    )
    assert response.status_code == 201, response.text
    return response.json()


def transition(client: TestClient, order_id: int, to_status: str) -> dict:
    """One allowed step along the forward path; asserts the 200 and returns the order row."""
    response = client.post(f"/api/orders/{order_id}/transition", json={"to_status": to_status}, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.json()


def adjust_the_only_line(db_path: Path, order: dict, plates: int) -> None:
    """Change the plate count of the order's only line through the service.

    The edit endpoints land with the intake screen (6.1); 3.2's service
    function is the edited state the restore must come back with, and
    writing it here over the same database is the `add_manager` precedent
    for the state no API path reaches. `begin_immediate` commits the
    block, so the order is at its edited state when this returns.
    """
    from app.db import build_engine, session_factory
    from app.services.orders import adjust_order_line

    engine = build_engine(db_path)
    try:
        with session_factory(engine)() as db:
            adjust_order_line(db, order["id"], order["lines"][0]["id"], plates)
    finally:
        engine.dispose()


def add_second_clerk(db_path: Path) -> None:
    """A second clerk account, written straight to the database.

    No API path creates accounts, and the restore must be keyed by the
    account — one clerk's open order must never answer another's — so
    the test needs a second identity; this is the `add_manager` precedent.
    """
    from app.db import build_engine, session_factory
    from app.models import create_schema
    from app.models.user import User, UserRole, hash_password

    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as db:
            db.add(
                User(
                    login_name=SECOND_LOGIN,
                    display_name="Second Clerk",
                    password_hash=hash_password(SECOND_PASSWORD),
                    role=UserRole.CLERK,
                )
            )
            db.commit()
    finally:
        engine.dispose()


def expire_the_session(client: TestClient) -> None:
    """Replace the client's cookie with an already-expired one.

    The token is issued by the auth module's own function with a
    one-microsecond `session_ttl`, so its expiry — `int(time.time())` at
    issue, rounded down — is already past when it is sent, and
    `user_id_from_token` refuses it exactly as it would a session that
    lapsed over its 12 h. No token-format knowledge leaks into the test.

    The replacement lands in the same jar slot the app's own Set-Cookie
    occupies, so the jar keeps exactly one session cookie — as a browser
    would — and signing in again replaces it in place rather than
    leaving a stale second one beside it.
    """
    user_id = client.get("/auth/me").json()["user"]["id"]
    expired = issue_session_token(
        user_id,
        AuthConfig(base_url=BASE_URL, secret_key=SECRET, session_ttl=timedelta(microseconds=1)),
    )
    domain = next((cookie.domain for cookie in client.cookies.jar if cookie.name == COOKIE_NAME), "")
    client.cookies.set(COOKIE_NAME, expired, domain=domain)


class TestOpenOrderRestore:
    def test_a_reload_restores_the_open_order_as_it_was_left(self, session, db_path):
        """Spec scenario "Order restored after reload": the same cookie, a
        fresh request — the order comes back as it was left, the edit
        included, not empty and not the original intake."""
        order = intake(session, plates=2)
        adjust_the_only_line(db_path, order, 3)
        restored = session.get("/api/orders/open")
        assert restored.status_code == 200, restored.text
        row = restored.json()
        assert row["id"] == order["id"]
        assert row["status"] == "received"
        assert row["channel"] == "whatsapp"
        assert row["user"]["id"] == order["user"]["id"]
        assert row["lines"][0]["plates"] == 3, "the restored order is the edited one, not the intake"
        assert row["lines"][0]["line_total"] == "9.00"
        assert row["charged_total"] == "9.00", "3 plates at the seeded 3.00"

    def test_a_session_expiry_and_signing_in_again_restore_the_same_order(self, session, db_path):
        """Spec scenario "Order restored after session expiry": the cookie
        stops authenticating, the clerk signs in again, and the same open
        order comes back — the lookup is keyed by the account, not the session."""
        order = intake(session, plates=1)
        adjust_the_only_line(db_path, order, 2)
        expire_the_session(session)
        expired = session.get("/api/orders/open")
        assert expired.status_code == 401, expired.text
        assert _error(expired)["code"] == "UNAUTHORIZED"
        again = session.post(
            "/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD}, headers=ORIGIN
        )
        assert again.status_code == 200, again.text
        restored = session.get("/api/orders/open")
        assert restored.status_code == 200, restored.text
        row = restored.json()
        assert row["id"] == order["id"], "the same order, found by the account the new session names"
        assert row["lines"][0]["plates"] == 2
        assert row["charged_total"] == "6.00"

    def test_an_order_that_moved_on_is_no_longer_restored(self, session):
        """Recovery covers the order in progress: once the order is `fired`
        its lines are frozen (D7) and the intake screen has nothing to
        restore — and the same holds once it is settled."""
        order = intake(session)
        transition(session, order["id"], "accepted")
        fired = transition(session, order["id"], "fired")
        assert fired["status"] == "fired"
        gone = session.get("/api/orders/open")
        assert gone.status_code == 404, gone.text
        assert _error(gone)["code"] == "NOT_FOUND"
        order = transition(session, order["id"], "ready")
        order = transition(session, order["id"], "handed_off")
        settled = session.post(
            f"/api/orders/{order['id']}/settle", json={"payment_method": "CASH"}, headers=ORIGIN
        )
        assert settled.status_code == 201, settled.text
        settled_read = session.get("/api/orders/open")
        assert settled_read.status_code == 404
        assert _error(settled_read)["code"] == "NOT_FOUND"

    def test_a_cancelled_order_is_not_restored(self, session):
        """`cancelled` is terminal and outside the edit window — the intake
        screen has nothing to restore from it."""
        order = intake(session)
        cancelled = session.post(
            f"/api/orders/{order['id']}/cancel", json={"reason": "the customer called it off"}, headers=ORIGIN
        )
        assert cancelled.status_code == 200, cancelled.text
        response = session.get("/api/orders/open")
        assert response.status_code == 404
        assert _error(response)["code"] == "NOT_FOUND"

    def test_a_clerk_with_no_open_order_is_404(self, session):
        """A clerk who has nothing in progress is told so — a 404, not an
        empty order to render."""
        response = session.get("/api/orders/open")
        assert response.status_code == 404
        assert _error(response)["code"] == "NOT_FOUND"

    def test_one_clerks_open_order_never_answers_another(self, session, db_path):
        """The restore is keyed by the account: clerk A's open order does
        not surface for clerk B, and each clerk's own open order answers
        only for them."""
        order = intake(session, plates=1)
        add_second_clerk(db_path)
        with TestClient(create_app()) as second_client:
            login = second_client.post(
                "/auth/login", json={"login_name": SECOND_LOGIN, "password": SECOND_PASSWORD}, headers=ORIGIN
            )
            assert login.status_code == 200, login.text
            b_without = second_client.get("/api/orders/open")
            assert b_without.status_code == 404, "clerk A's open order must not answer for clerk B"
            own = intake(second_client, channel="counter", plates=2)
            b_restored = second_client.get("/api/orders/open")
            assert b_restored.status_code == 200, b_restored.text
            assert b_restored.json()["id"] == own["id"]
            a_restored = session.get("/api/orders/open")
            assert a_restored.status_code == 200, a_restored.text
            assert a_restored.json()["id"] == order["id"], "clerk A still restores clerk A's order"

    def test_the_restore_read_requires_a_session(self, client):
        response = client.get("/api/orders/open")
        assert response.status_code == 401
        assert _error(response)["code"] == "UNAUTHORIZED"