"""Integration coverage for staff sessions (T015; contracts/http-api.md §Auth, conformance #6).

Everything here is asserted at the HTTP boundary — status codes, bodies and the
`Set-Cookie` header — never through `app.auth` internals, so a refactor of the
token format cannot break these tests (constitution Principle II):

* a request with no session is `UNAUTHORIZED`;
* `POST /auth/login` sets a session cookie that is `HttpOnly`, `SameSite=Lax`,
  carries the 12 h inactivity window, and is `Secure` only when the configured
  base URL is `https`;
* `GET /auth/me` returns exactly `{user: {id, login_name, display_name}}` for a
  cookie holder and `UNAUTHORIZED` for anyone else;
* `POST /auth/logout` answers 204 and the session no longer authenticates;
* every state-changing request — login and logout included — must carry an
  `Origin` matching the configured base URL; a foreign or missing `Origin` is
  `UNAUTHORIZED` before the route runs.

One test is RED by design (Principle II, test-first): `test_an_unauthenticated_api_call_is_unauthorized`
targets `GET /api/ingredients`, whose router lands in T020. Until then the route
does not exist and the app answers 404 — that is the gap the test pins, and it
turns green when the router is mounted, not by weakening the assertion.

Isolation (Principle III): every test builds its own database in `tmp_path`, so
no test depends on another's state and none touches the network.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import seed_demo
from app.main import create_app

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard must accept
ORIGIN = {"Origin": BASE_URL}
FOREIGN_ORIGIN = "http://not-the-kitchen.example"
COOKIE_NAME = "crepos_session"  # the cookie the app actually sets, asserted from the response
SESSION_MAX_AGE = 43200  # 12 h, research R7
DEMO_LOGIN = "chef"
DEMO_PASSWORD = "kitchen-demo-password"


@pytest.fixture()
def db_path(tmp_path) -> Path:
    return tmp_path / "kitchen.db"


@pytest.fixture()
def client(db_path, monkeypatch) -> Iterator[TestClient]:
    """An app over a throwaway database, configured for `BASE_URL`."""
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", BASE_URL)
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "integration-only-secret")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture()
def seeded_client(client, db_path) -> TestClient:
    """The same client over the quickstart fixture, so a staff account exists."""
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)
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


def _login(client: TestClient, login_name: str = DEMO_LOGIN, password: str = DEMO_PASSWORD):
    return client.post("/auth/login", json={"login_name": login_name, "password": password}, headers=ORIGIN)


# --- no session: nothing is reachable -------------------------------------------


def test_an_unauthenticated_api_call_is_unauthorized(client: TestClient):
    """RED until T020 mounts the ingredient router: `/api/ingredients` is 404 today."""
    response = client.get("/api/ingredients")
    assert response.status_code == 401, (
        f"a protected endpoint without a session must answer 401, got {response.status_code}: {response.text}"
    )
    assert _error(response)["code"] == "UNAUTHORIZED"


def test_an_unauthenticated_me_is_unauthorized(client: TestClient):
    response = client.get("/auth/me")
    assert response.status_code == 401
    assert _error(response)["code"] == "UNAUTHORIZED"


def test_a_forged_cookie_is_unauthorized(seeded_client: TestClient):
    seeded_client.cookies.set(COOKIE_NAME, "someone-elses-session")
    response = seeded_client.get("/auth/me")
    assert response.status_code == 401
    assert _error(response)["code"] == "UNAUTHORIZED"


# --- login: the cookie and the account it names ---------------------------------


def test_login_sets_an_http_only_lax_session_cookie_with_the_inactivity_window(seeded_client: TestClient):
    response = _login(seeded_client)
    assert response.status_code == 200, response.text
    set_cookie = response.headers.get("set-cookie", "")
    assert COOKIE_NAME in set_cookie, f"login must set the session cookie, got {set_cookie!r}"
    assert "HttpOnly" in set_cookie, "the session cookie must not be readable by scripts"
    assert "samesite=lax" in set_cookie.lower(), f"the cookie must be SameSite=Lax, got {set_cookie!r}"
    assert f"max-age={SESSION_MAX_AGE}" in set_cookie.lower(), (
        f"the cookie must carry the 12 h inactivity window, got {set_cookie!r}"
    )
    assert seeded_client.cookies.get(COOKIE_NAME), "the client must hold the session cookie after login"
    assert "Secure" not in set_cookie.lower(), "an http base URL must not set a Secure cookie"


def test_the_session_cookie_is_secure_when_the_base_url_is_https(db_path, monkeypatch):
    monkeypatch.setenv("CREPOS_DB", str(db_path))
    monkeypatch.setenv("CREPOS_BASE_URL", "https://kitchen.example")
    monkeypatch.setenv("CREPOS_CURRENCY", "EUR")
    monkeypatch.setenv("CREPOS_SECRET_KEY", "integration-only-secret")
    seed_demo(db_path, login_name=DEMO_LOGIN, password=DEMO_PASSWORD)

    with TestClient(create_app()) as client:
        response = client.post(
            "/auth/login",
            json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD},
            headers={"Origin": "https://kitchen.example"},
        )
    assert response.status_code == 200, response.text
    assert "Secure" in response.headers.get("set-cookie", ""), (
        "behind TLS the session cookie must be Secure"
    )


def test_a_wrong_password_is_unauthorized_and_sets_no_cookie(seeded_client: TestClient):
    response = _login(seeded_client, password="wrong-password")
    assert response.status_code == 401
    assert _error(response)["code"] == "UNAUTHORIZED"
    assert "set-cookie" not in response.headers, "a failed login must not hand out a session"
    assert seeded_client.cookies.get(COOKIE_NAME) is None


def test_unknown_staff_is_unauthorized_with_the_same_message_as_a_wrong_password(seeded_client: TestClient):
    bad_password = _login(seeded_client, password="wrong-password")
    unknown = _login(seeded_client, login_name="nobody")
    assert bad_password.status_code == unknown.status_code == 401
    assert _error(bad_password)["message"] == _error(unknown)["message"], (
        "the response must not reveal which half of the credentials exists"
    )


# --- me: the payload the contract fixes ------------------------------------------


def test_me_returns_the_logged_in_staff_member(seeded_client: TestClient):
    login = _login(seeded_client)
    assert login.status_code == 200, login.text
    assert set(login.json()) == {"user"}, f"the login body must contain only 'user': {login.json()!r}"

    me = seeded_client.get("/auth/me")
    assert me.status_code == 200
    user = me.json()["user"]
    assert set(user) == {"id", "login_name", "display_name"}, f"the contract fixes these three keys: {user!r}"
    assert user == {"id": login.json()["user"]["id"], "login_name": DEMO_LOGIN, "display_name": "Chef"}
    assert isinstance(user["id"], int)


# --- logout: 204 and the session is over -----------------------------------------


def test_logout_returns_204_and_ends_the_session(seeded_client: TestClient):
    _login(seeded_client)
    assert seeded_client.cookies.get(COOKIE_NAME)

    response = seeded_client.post("/auth/logout", headers=ORIGIN)
    assert response.status_code == 204, f"logout must answer 204, got {response.status_code}: {response.text}"
    assert response.text == "", "a 204 carries no body"
    assert seeded_client.cookies.get(COOKIE_NAME) is None, "logout must clear the session cookie"

    after = seeded_client.get("/auth/me")
    assert after.status_code == 401
    assert _error(after)["code"] == "UNAUTHORIZED"


def test_logging_out_twice_is_still_204(seeded_client: TestClient):
    _login(seeded_client)
    assert seeded_client.post("/auth/logout", headers=ORIGIN).status_code == 204
    assert seeded_client.post("/auth/logout", headers=ORIGIN).status_code == 204


# --- the Origin guard on state-changing requests ----------------------------------


def test_a_state_changing_request_with_a_foreign_origin_is_unauthorized(seeded_client: TestClient):
    response = seeded_client.post(
        "/auth/login",
        json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD},
        headers={"Origin": FOREIGN_ORIGIN},
    )
    assert response.status_code == 401, f"a foreign Origin must be rejected, got {response.status_code}"
    assert _error(response)["code"] == "UNAUTHORIZED"
    assert seeded_client.cookies.get(COOKIE_NAME) is None, "a rejected request must not create a session"
    assert seeded_client.get("/auth/me").status_code == 401


def test_a_state_changing_request_with_no_origin_is_unauthorized(seeded_client: TestClient):
    response = seeded_client.post("/auth/login", json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD})
    assert response.status_code == 401, "the Origin is mandatory, not optional"
    error = _error(response)
    assert error["code"] == "UNAUTHORIZED"
    assert error["details"], "the response must say what Origin it saw"


def test_a_foreign_origin_on_a_different_port_is_not_the_kitchen_origin(seeded_client: TestClient):
    response = seeded_client.post(
        "/auth/login",
        json={"login_name": DEMO_LOGIN, "password": DEMO_PASSWORD},
        headers={"Origin": "http://testserver:8080"},
    )
    assert response.status_code == 401
    assert _error(response)["code"] == "UNAUTHORIZED"
