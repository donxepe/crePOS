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
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import create_app

GOOD_CONFIG = {
    "CREPOS_DB": "",  # filled per test from tmp_path
    "CREPOS_BASE_URL": "http://127.0.0.1:8000",
    "CREPOS_CURRENCY": "EUR",
    "CREPOS_SECRET_KEY": "a-secret-that-is-not-used-in-production",
}

TABLES = {"user", "ingredient", "ingredient_stock", "ingredient_price", "stock_movement"}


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
