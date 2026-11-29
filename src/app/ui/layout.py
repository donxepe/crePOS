"""Shared page plumbing: the render helper and the Accept-negotiated page auth (T005).

Two pieces, used by every page route once its story wires it (research R2,
contracts/pages.md §1):

1. `render_page` is the single render entry point. It injects what every shell
   needs — the configured `currency`, the signed-in `user` (None when there is
   no session), and `page`, the nav section the request belongs to, so
   `base.html` can mark the current destination with `aria-current="page"`.
   Values already present in the caller's context are left alone: a route that
   resolved its own user (the landing page, whose session is optional per
   contracts/pages.md §1) keeps its value.

2. `require_session` is the page-auth dependency for the auth-gated routes
   (`/stock`, `/recipes`, `/recipes/{id}`, `/production`, `/sales`,
   `/sales/{id}/ticket`, `/reports`). It
   delegates the credential-and-token check to `app.auth.current_user` — the
   one session-verifying path (research R1) — and adds only the negotiation
   R2 pins: when `Accept` contains `text/html` and there is no valid session,
   answer `303 See Other → /signin?next=<path>` with the path including the
   query string (contracts/pages.md §1); otherwise the `401` `UNAUTHORIZED`
   envelope from `http-api.md §Auth` is returned exactly as today, because the
   exception comes from `current_user` untouched. `TestClient`/`httpx` sends no
   `Accept` header, so the five pinned envelope assertions
   (`test_stock_overview.py`, `test_recipes_ui.py`, `test_production_ui.py`,
   `test_reports_ui.py`, `test_app_shell.py`) stay green.

   The redirect is raised as `RedirectToSignin` and turned into the 303 by the
   handler `add_page_auth` registers on the app — FastAPI ≥ 0.104 no longer
   honours a `Response` returned from a dependency, and raising a
   `StarletteHTTPException(303)` would be rewritten into a JSON envelope by the
   app-wide handler in `app.main.register_error_handlers`. Story wiring tasks
   call `add_page_auth(app)` in `create_app` alongside the route wiring.

The `next` value is percent-encoded: `/reports?from=X&to=Y` must arrive at the
sign-in page as one parameter, not as two (an unencoded `&` inside the value
would split it on the browser's query parse — the same open-redirect hygiene
R3 guards against).
"""

from typing import Annotated
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from sqlalchemy.orm import Session
from starlette.responses import RedirectResponse

from app.auth import (
    COOKIE_NAME,
    AuthConfig,
    current_user,
    get_auth_config,
    get_session,
    user_id_from_token,
)
from app.models.user import User

SessionDep = Annotated[Session, Depends(get_session)]
AuthConfigDep = Annotated[AuthConfig, Depends(get_auth_config)]

SIGNIN_PATH = "/signin"


class RedirectToSignin(Exception):
    """Raised by `require_session` when an HTML request has no valid session."""

    def __init__(self, next_path: str) -> None:
        self.next_path = next_path


def _wants_html(request: Request) -> bool:
    """True when the caller asked for HTML — a browser navigation always does.

    Matching the substring, not the parsed media type list: the contract (R2)
    defines the switch as "Accept contains text/html", and requests without an
    `Accept` header (every API client, every existing test) must keep the JSON
    envelope.
    """
    return "text/html" in request.headers.get("accept", "")


def _next_path(request: Request) -> str:
    """This request's path-and-query, the value the sign-in page returns to.

    The query string is preserved so a filtered view (`/reports?from=…&to=…`)
    survives the round trip (contracts/pages.md §1).
    """
    if request.url.query:
        return f"{request.url.path}?{request.url.query}"
    return request.url.path


def add_page_auth(app: FastAPI) -> None:
    """Register the handler that turns `RedirectToSignin` into the 303.

    Called once in `create_app` (story wiring). A dedicated exception class
    keeps the redirect out of the JSON-envelope handler: `http-api.md §Auth`
    pins the envelope for refusals, and a redirect is not a refusal.
    """

    @app.exception_handler(RedirectToSignin)
    def handle_redirect_to_signin(
        request: Request, exc: RedirectToSignin
    ) -> RedirectResponse:
        return RedirectResponse(
            f"{SIGNIN_PATH}?next={quote(exc.next_path, safe='')}", status_code=303
        )


def require_session(
    request: Request,
    response: Response,
    config: AuthConfigDep,
    session: SessionDep,
) -> User:
    """The logged-in staff member for a page route, or the sign-in redirect.

    Delegates to `current_user`, which verifies the signed token, loads the
    account and re-issues the cookie so activity keeps the session alive (R7).
    When that check fails: HTML callers get `RedirectToSignin` — rendered as
    `303 → /signin?next=…` by `add_page_auth` (FR-002) — and everyone else
    gets `current_user`'s `401` `UNAUTHORIZED` envelope verbatim
    (`http-api.md §Auth`). On success the user is recorded on `request.state`
    so `render_page` can inject it without a second lookup.
    """
    try:
        user = current_user(request, response, config, session)
    except HTTPException:
        # Only auth refusals negotiate; anything else (a DB fault) must still
        # surface as its own error, not as a sign-in redirect.
        if _wants_html(request):
            raise RedirectToSignin(_next_path(request)) from None
        raise
    request.state.user = user
    return user


def _current_page(request: Request) -> str:
    """The nav section this request belongs to.

    `/recipes/7` marks `/recipes`, not itself; `/` and `/signin` are their own
    sections. The destinations in the header (contracts/pages.md §2) are the
    top-level segments, so the first segment is the whole rule.
    """
    path = request.url.path
    if path in ("", "/"):
        return "/"
    return f"/{path.strip('/').split('/')[0]}"


def _resolve_optional_user(request: Request) -> User | None:
    """The signed-in user if a valid session cookie exists, else None.

    Reads `request.state.user` first — `require_session` records it there — so
    auth-gated pages never re-query. Routes with an optional session (the
    landing page, contracts/pages.md §1) get a real answer here without
    importing the auth machinery themselves.
    """
    state_user = getattr(request.state, "user", None)
    if state_user is not None:
        return state_user
    config = getattr(request.app.state, "auth", None)
    factory = getattr(request.app.state, "session_factory", None)
    if config is None or factory is None:
        return None
    user_id = user_id_from_token(request.cookies.get(COOKIE_NAME), config)
    if user_id is None:
        return None
    session = factory()
    try:
        return session.get(User, user_id)
    finally:
        session.close()


def render_page(request: Request, template: str, context: dict[str, object]):
    """Render a page template with the shell's shared context injected.

    Adds `currency` (from `app.state.config`), `user` (the signed-in staff
    member, or None) and `page` (the nav section for `aria-current` marking)
    unless the caller already supplied them. Every page route in this feature
    renders through here so no template has to remember the shell's variables.
    """
    ctx: dict[str, object] = dict(context)
    ctx.setdefault("currency", request.app.state.config.currency)
    ctx.setdefault("user", _resolve_optional_user(request))
    ctx.setdefault("page", _current_page(request))
    return request.app.state.templates.TemplateResponse(request, template, ctx)
