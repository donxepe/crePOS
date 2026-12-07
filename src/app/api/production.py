"""Production-log endpoints (T036; contracts/http-api.md §Production & reports; FR-008, FR-003).

`POST /api/production` is a thin adapter over `services/production.py::log_production`
(T035): it converts the contract body `{recipe_id, plates}`, plus the optional
`order_line_id` that links the run to the line of an order (5.2), into integer ids
and a plate count, and renders the entry the service wrote. It repeats no stock check —
V-1 is validated inside the service's single `BEGIN IMMEDIATE` transaction before the
first row is written, so a refused run leaves nothing observable behind (conformance
#3), and every refusal (`NOT_FOUND` for an unknown dish, `VALIDATION_ERROR` for
`plates` that is not a whole number ≥ 1, `MISSING_PRICE` for an unpriced line,
`INSUFFICIENT_STOCK` with the per-ingredient shortfalls) reaches the client through the
shared envelope handler in `app/main.py` (contracts §Error format).

`GET /api/production?from&to` answers the log newest-first, so a cook's most recent run
is at the top (FR-008). Both bounds are inclusive and read in UTC through the shared
`app.api.parsing.parse_window_bound`, so a bare date names a whole calendar day and
`from=2026-11-22T14:00:00+02:00` is the same instant as `from=2026-11-22T12:00:00Z`.
Omitting a bound leaves that side open.

No arithmetic happens here: the entry's quantities, unit costs and total are the
snapshots taken at log time and rendered by `services/production.py::production_row`,
the same renderer the production page (T037) uses, so the log a client reads and the
screen a cook sees cannot disagree (INV-5).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.parsing import parse_count, parse_window_bound
from app.auth import current_user, get_session
from app.errors import VALIDATION_ERROR, DomainError
from app.models.production import ProductionEntry
from app.models.recipe import Recipe
from app.models.user import User
from app.services.production import list_production, log_production, production_row

PRODUCTION_FIELDS = ("recipe_id", "plates", "order_line_id")


class ProductionLog(BaseModel):
    """`{recipe_id, plates}` plus the optional `order_line_id` (contracts §Production & reports; 5.2).

    `extra="allow"` on purpose: unknown keys land in `model_extra` so the refusal can
    name the field the cook actually sent instead of returning Pydantic's 422.
    """

    model_config = ConfigDict(extra="allow")

    recipe_id: object
    plates: object
    # 5.2: the order line this run is logged against; absent (None) is an ordinary batch log.
    order_line_id: object = None


def _reject_extra_fields(extra: dict[str, object] | None) -> None:
    """Name every field this payload does not accept."""
    if not extra:
        return
    sent = ", ".join(sorted(extra))
    raise DomainError(
        VALIDATION_ERROR,
        f"logging production accepts only {', '.join(PRODUCTION_FIELDS)}; {sent} is not a field of this request",
        [f"sent: {sent}"],
    )


def _entry_row(session: Session, entry: ProductionEntry) -> dict[str, object]:
    """The entry the logger just wrote, rendered like every other entry in the log.

    The dish name is the one lookup the caller does not already have: the entry pins a
    version, and the version's dish is a join the list query carries.
    """
    name = session.scalar(select(Recipe.name).where(Recipe.id == entry.recipe_version.recipe_id))
    return production_row(entry, name)


def create_production_router() -> APIRouter:
    """`/api/production`: log a run, read the log."""
    router = APIRouter(prefix="/api/production")

    @router.post("", status_code=201)
    def log_run(
        payload: ProductionLog,
        session: Annotated[Session, Depends(get_session)],
        user: Annotated[User, Depends(current_user)],
    ) -> dict[str, object]:
        """Log `plates` plates of the dish's current version (FR-008, FR-003).

        `order_line_id`, when sent, links the run to the line of an order (5.2): the
        entry then pins the version the line ordered and its consumption includes the
        selected options' ingredient rows (design D6).

        The service pins the version it logged against and never repoints it
        (INV-3), books one `PRODUCTION_USAGE` movement per line through the single
        mutation path, and refuses the whole run with `INSUFFICIENT_STOCK` naming every
        short ingredient before writing anything (V-1, conformance #3).
        """
        _reject_extra_fields(payload.model_extra)
        recipe_id = parse_count(payload.recipe_id, "recipe_id", minimum=1)
        order_line_id = (
            parse_count(payload.order_line_id, "order_line_id", minimum=1)
            if payload.order_line_id is not None
            else None
        )
        entry = log_production(session, recipe_id, payload.plates, user_id=user.id, order_line_id=order_line_id)
        return _entry_row(session, entry)

    @router.get("")
    def production_log(
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[object, Depends(current_user)],
        from_date: Annotated[str | None, Query(alias="from", description="ISO-8601 date or datetime, inclusive")] = None,
        to_date: Annotated[str | None, Query(alias="to", description="ISO-8601 date or datetime, inclusive")] = None,
    ) -> list[dict[str, object]]:
        """The production log, newest first, optionally bracketed by `from`/`to` (FR-008).

        Each entry carries the version it pinned, the plate count, the cook who logged
        it, its line costs and its `total_cost` — all entry-time snapshots, so a price
        change after the run cannot alter what the log reports (INV-5).
        """
        # An empty bound (`from=`, what the reports form submits for an untouched date
        # field) leaves that side open, exactly as leaving the parameter out does.
        lower = parse_window_bound(from_date, "from", is_upper=False) if from_date else None
        upper = parse_window_bound(to_date, "to", is_upper=True) if to_date else None
        return list_production(session, from_at=lower, to_at=upper)

    return router
