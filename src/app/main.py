"""The application factory (T013; plan.md Project Structure).

`create_app` is the only place the app is assembled: it reads the startup config,
validates it, creates the schema, attaches the Origin guard, mounts the auth
router and the Jinja UI, and registers the shared error handler. Nothing is
deferred to request time — a bad database path, base URL, currency or secret key
stops the process at startup with a message naming the variable, the value and
the fix (constitution Quality Standards).

Config comes from the environment, so the same factory serves the CLI
(`mise run crepos serve`) and the contract harness:

| variable | meaning |
|---|---|
| `CREPOS_DB` | the single SQLite file (default `kitchen.db`) |
| `CREPOS_BASE_URL` | the URL staff use; also the Origin the guard accepts (R7) |
| `CREPOS_CURRENCY` | the one currency, fixed at setup |
| `CREPOS_SECRET_KEY` | signs the session cookie |
| `CREPOS_BACKUP_DIR` | optional: where automatic backups write their snapshots; unset keeps backups off — when set, `app.backup.config` validates the directory, `CREPOS_BACKUP_CADENCE`, and `CREPOS_OFFSITE` fail-fast at startup |

`api/ingredients.py` (T020), `api/recipes.py` (T029), `api/prices.py` (T042),
`api/production.py` (T036) and `api/sales.py` (feature 005) mount here, as does
the period report (`api/summaries.py`, T045), the backup status/runs/config
surface (`api/backup.py`, database-backup task 5.2), and the manager-gated
staff accounts surface (`api/staff.py`, staff-accounts task 5.2).
Server-rendered pages mount as routers too:
`ui/signin.py` (T008) adds `GET /signin`,
`ui/stock.py` (T023) adds `GET /stock`, `ui/recipes.py` (T030) adds
`GET /recipes` and `GET /recipes/{recipe_id}`, `ui/production.py` (T037) adds
`GET /production`, and `ui/sales.py` (feature 005) adds `GET /sales` and
`GET /sales/{sale_id}/ticket`; `ui/reports.py` (T046) adds `GET /reports`, and
`ui/staff.py` (staff-accounts task 6.2) adds the manager-only `GET /staff`. Static
assets (`ui/static/`) are mounted at `/static` (T003, research R9).
"""

import logging
import os
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from app.api.backup import create_backup_router
from app.api.categories import create_categories_router
from app.api.ingredients import create_ingredients_router
from app.api.modifiers import create_modifiers_router
from app.api.orders import create_orders_router
from app.api.prices import create_prices_router
from app.api.production import create_production_router
from app.api.recipes import create_recipes_router
from app.api.sales import create_sales_router
from app.api.staff import create_staff_router
from app.api.summaries import create_summaries_router
from app.auth import AuthConfig, add_origin_guard, create_auth_router, get_session
from app.backup.config import BackupConfig
from app.backup.scheduler import start_scheduler
from app.backup.status import derive_status
from app.db import build_engine, session_factory
from app.errors import DomainError, envelope
from app.models import create_schema
from app.services.stock import list_stock
from app.services.summaries import stock_valuation
from app.ui.catalog import create_catalog_ui_router
from app.ui.categories import create_categories_ui_router
from app.ui.display import (
    channel_label,
    human_time,
    iso_time,
    movement_label,
    payment_label,
    status_label,
)
from app.ui.layout import add_page_auth, render_page
from app.ui.orders import create_orders_ui_router
from app.ui.production import create_production_ui_router
from app.ui.recipes import create_recipes_ui_router
from app.ui.reports import create_reports_ui_router
from app.ui.sales import create_sales_ui_router
from app.ui.signin import create_signin_router
from app.ui.staff import create_staff_ui_router
from app.ui.stock import create_stock_router
from app.units import format_cents

logger = logging.getLogger("crepos")

DEFAULT_DB_PATH = "kitchen.db"
TEMPLATES_DIR = Path(__file__).parent / "ui" / "templates"
STATIC_DIR = Path(__file__).parent / "ui" / "static"
CURRENCY_LENGTH = 3
VALIDATION_CODE = "VALIDATION_ERROR"
UNAUTHORIZED_CODE = "UNAUTHORIZED"
NOT_FOUND_CODE = "NOT_FOUND"
INTERNAL_CODE = "INTERNAL_ERROR"
# Statuses the contract names; everything else is classified by 4xx/5xx.
CONTRACT_CODES = {400: VALIDATION_CODE, 401: UNAUTHORIZED_CODE, 404: NOT_FOUND_CODE, 409: "INSUFFICIENT_STOCK"}


@dataclass(frozen=True)
class AppConfig:
    """The validated startup configuration of one kitchen."""

    db_path: Path
    base_url: str
    currency: str
    secret_key: str
    # `None` is the shipped truth of an unconfigured kitchen: automatic backups
    # are off. Set, it is a validated `BackupConfig` (`app.backup.config` fails
    # fast at startup on an unusable directory, cadence, or offsite destination,
    # 002-db-backup quickstart), so downstream code never re-checks the env.
    backup: BackupConfig | None = None


def _currency(value: str) -> str:
    currency = value.strip().upper()
    if len(currency) != CURRENCY_LENGTH or not currency.isalpha():
        raise ValueError(
            f"CREPOS_CURRENCY={value!r} is not one currency: it must be a 3-letter ISO 4217 code, "
            "e.g. CREPOS_CURRENCY=EUR (crePOS handles a single currency, fixed at setup)"
        )
    return currency


def _base_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(
            f"CREPOS_BASE_URL={value!r} is not a usable URL: it needs a scheme and a host, e.g. "
            "CREPOS_BASE_URL=http://127.0.0.1:8000 — it is both the address staff use and the "
            "Origin the guard accepts"
        )
    return value


def load_config(env: Mapping[str, str] | None = None) -> AppConfig:
    """Read and validate the environment, failing fast with what, where and how to fix it."""
    source = os.environ if env is None else env

    base_url = source.get("CREPOS_BASE_URL", "").strip()
    if not base_url:
        raise ValueError(
            "CREPOS_BASE_URL is not set: crePOS needs the URL staff use, e.g. "
            "CREPOS_BASE_URL=http://127.0.0.1:8000 — state-changing requests must carry this Origin"
        )
    base_url = _base_url(base_url)

    secret_key = source.get("CREPOS_SECRET_KEY", "")
    if not secret_key:
        raise ValueError(
            "CREPOS_SECRET_KEY is not set: sessions are signed with it, so set it to a long random "
            "string (keep it out of version control) or crePOS cannot log anyone in"
        )

    return AppConfig(
        db_path=Path(source.get("CREPOS_DB", DEFAULT_DB_PATH)),
        base_url=base_url,
        currency=_currency(source.get("CREPOS_CURRENCY", "")),
        secret_key=secret_key,
        backup=BackupConfig.from_env(source),
    )


def _validation_details(exc: RequestValidationError) -> list[str]:
    """Turn Pydantic's error list into the field names a cook can act on."""
    details = []
    for error in exc.errors():
        location = ".".join(part for part in map(str, error["loc"]) if part != "body") or "request"
        details.append(f"{location}: {error['msg']}")
    return details


def register_error_handlers(app: FastAPI) -> None:
    """Make every non-2xx response the contract envelope.

    FastAPI's own answers are not the contract shape: an unrouted path returns
    `{"detail": "Not Found"}` and a malformed body returns 422. Both are mapped
    once, here, so no route has to remember it. A service-layer refusal
    (`app.errors.DomainError`, raised by `services/stock.py::apply_movement`) is
    rendered from the code the service chose, so the route stays a thin adapter.
    """

    def _body(status: int, detail: object, request: Request) -> dict[str, object]:
        if isinstance(detail, dict) and {"code", "message", "details"} <= detail.keys():
            # `app.auth` raised the inner object already; wrap it, don't rewrite it.
            return {"error": detail}
        code = CONTRACT_CODES.get(status, INTERNAL_CODE if status >= 500 else VALIDATION_CODE)
        return envelope(code, str(detail), [f"{request.method} {request.url.path}"])

    @app.exception_handler(RequestValidationError)
    def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content=envelope(VALIDATION_CODE, "The request is not valid.", _validation_details(exc)),
        )

    @app.exception_handler(StarletteHTTPException)
    def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=_body(exc.status_code, exc.detail, request))

    @app.exception_handler(DomainError)
    def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.body())

    @app.exception_handler(Exception)
    def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # Quality Standards: a user-facing failure is logged with enough context to
        # diagnose it without reproducing it locally.
        logger.exception(
            "unhandled error on %s %s: %s", request.method, request.url.path, type(exc).__name__
        )
        return JSONResponse(
            status_code=500,
            content=envelope(
                INTERNAL_CODE,
                "The kitchen server failed; nothing was changed.",
                [f"{type(exc).__name__}"],
            ),
        )


def create_app(config: AppConfig | None = None) -> FastAPI:
    """Build the app for one kitchen, or fail with an actionable config error.

    When `config.backup` is present, the lifespan starts the in-process backup
    scheduler (`app.backup.scheduler`): it computes due times from the persisted
    `state.json`, records boundaries missed while the app was down, and spawns
    `python -m app.backup.cycle`; it stops cleanly on shutdown and is exposed as
    `app.state.backup_scheduler` so the config API can wake it on a cadence
    change (database-backup task 5.2). Disabled backups start nothing."""
    config = config or load_config()
    engine = build_engine(config.db_path)  # names the unusable path and the fix
    create_schema(engine)  # a fresh database is usable without `cli init`

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Backups run only when `AppConfig.backup` is present: `start_scheduler`
        # returns None for a disabled kitchen and never writes state. The
        # scheduler object (None when disabled) is the wake event the cadence
        # change API interrupts.
        app.state.backup_scheduler = start_scheduler(config.backup, config.db_path)
        yield
        if app.state.backup_scheduler is not None:
            app.state.backup_scheduler.stop()
        engine.dispose()

    app = FastAPI(title="crePOS", lifespan=lifespan)
    app.state.config = config
    app.state.backup_scheduler = None
    app.state.session_factory = session_factory(engine)
    app.state.auth = AuthConfig(base_url=config.base_url, secret_key=config.secret_key)
    app.state.templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    # The pages print the kitchen's language, not the stored enums and machine
    # timestamps (theme critique F5): the render-side helpers are Jinja filters
    # so every template reaches them through the one env.
    app.state.templates.env.filters["human_time"] = human_time
    app.state.templates.env.filters["iso_time"] = iso_time
    app.state.templates.env.filters["channel_label"] = channel_label
    app.state.templates.env.filters["status_label"] = status_label
    app.state.templates.env.filters["movement_label"] = movement_label
    app.state.templates.env.filters["payment_label"] = payment_label

    add_origin_guard(app, app.state.auth)
    register_error_handlers(app)
    # T011: `layout.add_page_auth` turns `RedirectToSignin` (raised by
    # `require_session` on an HTML request without a session) into the
    # `303 → /signin?next=…` the page contract promises (contracts/pages.md §1).
    add_page_auth(app)
    app.include_router(create_auth_router())
    app.include_router(create_signin_router())
    app.include_router(create_ingredients_router())
    app.include_router(create_prices_router())
    app.include_router(create_recipes_router())
    app.include_router(create_modifiers_router())
    app.include_router(create_categories_router())
    app.include_router(create_production_router())
    app.include_router(create_orders_router())
    app.include_router(create_sales_router())
    app.include_router(create_staff_router())
    app.include_router(create_summaries_router())
    app.include_router(create_backup_router(config.backup))
    app.include_router(create_stock_router())
    app.include_router(create_recipes_ui_router())
    app.include_router(create_production_ui_router())
    app.include_router(create_orders_ui_router())
    app.include_router(create_sales_ui_router())
    app.include_router(create_reports_ui_router())
    app.include_router(create_catalog_ui_router())
    app.include_router(create_categories_ui_router())
    app.include_router(create_staff_ui_router())
    # The shared stylesheet and script (research R9: Starlette is vendored by
    # FastAPI, so this mount adds no dependency).
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    def dashboard(request: Request, session: Annotated[Session, Depends(get_session)]):
        # T020: the landing page answers "do I need to reorder" at a glance
        # (FR-020). The low-stock count is `list_stock`'s own filtered query —
        # the same expression the stock page and the API filter use, so the
        # landing number cannot disagree with the stock page (SC-002) and no
        # second comparison path exists (FR-012). `render_page` injects
        # `currency` and the optionally-signed-in `user` (contracts/pages.md §1).
        rows = list_stock(session)
        # The shelf figures are the ones `services/summaries.py::stock_valuation`
        # already computes for the reports page and the summary endpoint: the total
        # in force now and the items with no price recorded. Printed verbatim, so
        # the landing number cannot disagree with the report (SC-002, FR-012).
        valuation = stock_valuation(session)
        # database-backup task 5.4: the backup section renders the same derived
        # object the status API serves — `derive_status` reads only the state
        # files beside the copies, never `kitchen.db` — so page and JSON cannot
        # disagree (design §"Status derivation and surfaces"). The template
        # prints the states verbatim; nothing here computes a status client-side.
        backup_status = derive_status(config.backup, datetime.now(UTC))
        return render_page(
            request,
            "dashboard.html",
            {
                "currency": config.currency,
                "low_stock_count": sum(1 for row in rows if row["is_low_stock"]),
                "total_items": len(rows),
                "stock_value": format_cents(valuation.total_cents),
                "unpriced_count": sum(1 for row in valuation.rows if row["price_unknown"]),
                "backup_status": backup_status,
            },
        )

    return app
