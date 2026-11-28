"""Staff session authentication and the Origin guard (research R7; contracts/http-api.md §Auth).

Login issues a signed session cookie — `HttpOnly`, `SameSite=Lax`, and `Secure`
when the configured base URL is `https` — naming the staff member every write is
attributed to (FR-003). The token carries its own expiry and is HMAC-signed with
the app's secret key: it stays valid for 12 hours *of inactivity*, and every
request that passes `current_user` re-issues it, so an idle browser's cookie
simply stops being accepted. There is no session table because data-model.md
defines none and the signature already is the state (Principle I). A logout
clears the cookie; a copied token is not revoked server-side before its expiry,
which is the accepted trade-off for a single-location tool with no shared-device
story.

CSRF is handled by the Origin guard: cookie auth is only safe if a request
firing from another site cannot ride on it, so every state-changing request
(POST/PUT/PATCH/DELETE) must carry an `Origin` equal to the configured base URL.
A missing or mismatched Origin is `UNAUTHORIZED` before the request reaches any
route; browsers send `Origin` on those methods, so the happy path is unaffected.

Wire-up (T013, `main.py`):

    app.state.auth = AuthConfig(base_url=..., secret_key=...)
    app.state.session_factory = session_factory(engine)
    add_origin_guard(app, app.state.auth)
    app.include_router(create_auth_router())

`current_user` is the attribution dependency every protected route uses. 401s
raised here carry the contract's error body as `HTTPException.detail` (already
the inner `{"code", "message", "details"}` object), which the shared handler
registered by `create_app` wraps as `{"error": detail}`; a string detail becomes
`{"error": {"code": "UNAUTHORIZED", "message": detail, "details": []}}`.
Without that handler FastAPI would emit `{"detail": ...}`, which is not the
contract shape.
"""

import hashlib
import hmac
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.errors import envelope
from app.models.user import User, verify_password

COOKIE_NAME = "crepos_session"
SESSION_TTL = timedelta(hours=12)  # research R7: "sessions expire after 12 h of inactivity"
STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
TOKEN_PARTS = 3  # "<user_id>:<expires_at>:<signature>"


@dataclass(frozen=True)
class AuthConfig:
    """The auth settings `create_app` (T013) puts on `app.state.auth`.

    Constructing it validates immediately, so a bad base URL or an empty secret
    stops startup with an actionable message instead of failing at the first
    login attempt (constitution Quality Standards).
    """

    base_url: str
    secret_key: str
    session_ttl: timedelta = SESSION_TTL

    def __post_init__(self) -> None:
        parsed = urlparse(self.base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(
                f"base URL {self.base_url!r} is not usable: it must be a full URL such as "
                "http://127.0.0.1:8000 (set CREPOS_BASE_URL)"
            )
        if not self.secret_key:
            raise ValueError(
                "the session secret key is empty: set CREPOS_SECRET_KEY or pass secret_key to AuthConfig"
            )
        if self.session_ttl <= timedelta(0):
            raise ValueError(f"session_ttl must be positive, got {self.session_ttl}")

    @property
    def origin(self) -> str:
        """`scheme://host[:port]` of the base URL; anything after it is not part of the origin."""
        parsed = urlparse(self.base_url)
        return f"{parsed.scheme}://{parsed.netloc}"

    @property
    def secure_cookie(self) -> bool:
        """`Secure` is set only when the app is actually served over TLS."""
        return self.origin.startswith("https")


def _unauthorized(message: str, details: list[str] | None = None) -> HTTPException:
    """A 401 whose `detail` is the envelope's inner object, for the shared handler to render."""
    return HTTPException(status_code=401, detail=envelope("UNAUTHORIZED", message, details)["error"])


def _sign(payload: str, secret_key: str) -> str:
    return hmac.new(secret_key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_session_token(user_id: int, config: AuthConfig) -> str:
    """A signed token whose expiry is one `session_ttl` from now."""
    expires_at = int(time.time()) + int(config.session_ttl.total_seconds())
    payload = f"{user_id}:{expires_at}"
    return f"{payload}:{_sign(payload, config.secret_key)}"


def user_id_from_token(token: str | None, config: AuthConfig) -> int | None:
    """The user id in `token`, or None if it is absent, tampered with, or expired."""
    if not token:
        return None
    parts = token.split(":")
    if len(parts) != TOKEN_PARTS:
        return None
    user_text, expires_text, signature = parts
    try:
        user_id = int(user_text)
        expires_at = int(expires_text)
    except ValueError:
        return None
    if not hmac.compare_digest(_sign(f"{user_text}:{expires_text}", config.secret_key), signature):
        return None
    if expires_at <= int(time.time()):
        return None
    return user_id


def _set_session_cookie(response: Response, user_id: int, config: AuthConfig) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=issue_session_token(user_id, config),
        max_age=int(config.session_ttl.total_seconds()),
        path="/",
        httponly=True,
        samesite="lax",
        secure=config.secure_cookie,
    )


def _origin_matches(origin: str, config: AuthConfig) -> bool:
    """True only if `origin` is exactly the configured base URL's origin."""
    origin = origin.strip().rstrip("/")
    parsed = urlparse(origin)
    if not parsed.netloc:
        return False
    return f"{parsed.scheme}://{parsed.netloc}" == config.origin


def add_origin_guard(app: FastAPI, config: AuthConfig) -> None:
    """Reject every state-changing request whose Origin is not the base URL (R7).

    Middleware rather than a per-route dependency so no route can be mounted
    without the check. The response is written directly because middleware sits
    outside the exception handlers.
    """

    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        if request.method in STATE_CHANGING_METHODS:
            origin = request.headers.get("origin")
            if origin is None or not _origin_matches(origin, config):
                return JSONResponse(
                    status_code=401,
                    content=envelope(
                        "UNAUTHORIZED",
                        f"A state-changing {request.method} request must carry an Origin matching {config.origin}.",
                        [f"Origin received: {origin or '(none)'}"],
                    ),
                )
        return await call_next(request)


def get_auth_config(request: Request) -> AuthConfig:
    """The app's `AuthConfig`; missing wiring is a startup bug, not a client error."""
    config = getattr(request.app.state, "auth", None)
    if config is None:
        raise RuntimeError("app.state.auth is not set: create_app must attach an AuthConfig before serving requests")
    return config


def get_session(request: Request) -> Iterator[Session]:
    """Request-scoped SQLite session, opened from `app.state.session_factory`.

    The shared dependency for HTTP routes: `with`-style cleanup is handled by
    FastAPI calling the generator's `finally` after the response is built.
    """
    factory: sessionmaker[Session] | None = getattr(request.app.state, "session_factory", None)
    if factory is None:
        raise RuntimeError("app.state.session_factory is not set: create_app must attach it before serving requests")
    session = factory()
    try:
        yield session
    finally:
        session.close()


def current_user(
    request: Request,
    response: Response,
    config: Annotated[AuthConfig, Depends(get_auth_config)],
    session: Annotated[Session, Depends(get_session)],
) -> User:
    """The logged-in staff member for this request.

    Raises `UNAUTHORIZED` when the cookie is missing, tampered with, or older
    than the inactivity window, and re-issues the cookie on every successful
    call so activity keeps the session alive (R7).
    """
    user_id = user_id_from_token(request.cookies.get(COOKIE_NAME), config)
    if user_id is None:
        raise _unauthorized("No valid session: log in again.")
    user = session.get(User, user_id)
    if user is None:
        raise _unauthorized("The session belongs to an account that no longer exists.")
    _set_session_cookie(response, user.id, config)
    return user


class LoginRequest(BaseModel):
    login_name: str
    password: str


def authenticate(session: Session, login_name: str, password: str) -> User:
    """The one credential-verifying path (research R1, Principle IV).

    Returns the matching staff member, or raises `UNAUTHORIZED`. One message
    covers both failures so the response never says which half was wrong.
    """
    user = session.scalar(select(User).where(User.login_name == login_name))
    if user is None or not verify_password(password, user.password_hash):
        raise _unauthorized("Login name or password is not recognised.")
    return user


def _user_summary(user: User) -> dict[str, object]:
    return {"id": user.id, "login_name": user.login_name, "display_name": user.display_name}


def create_auth_router() -> APIRouter:
    """`/auth/login`, `/auth/logout` and `/auth/me` per contracts/http-api.md §Auth."""
    router = APIRouter(prefix="/auth")

    @router.post("/login")
    def login(
        payload: LoginRequest,
        response: Response,
        config: Annotated[AuthConfig, Depends(get_auth_config)],
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, object]:
        user = authenticate(session, payload.login_name, payload.password)
        _set_session_cookie(response, user.id, config)
        return {"user": _user_summary(user)}

    @router.post("/logout", status_code=204)
    def logout(response: Response) -> None:
        """Clear the session cookie.

        A browser drops it (`Max-Age=0`); `httpx`'s cookie jar, which FastAPI's
        `TestClient` uses, ignores `Max-Age`, so integration tests (T015) must
        clear the jar explicitly to observe the 401. The token itself is not
        revoked server-side, as stated in the module docstring.
        """
        response.delete_cookie(COOKIE_NAME, path="/")

    @router.get("/me")
    def me(user: Annotated[User, Depends(current_user)]) -> dict[str, object]:
        return {"user": _user_summary(user)}

    return router
