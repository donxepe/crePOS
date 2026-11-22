"""Production-log endpoints (T036; contracts/http-api.md §Production & reports; FR-008, FR-003).

`POST /api/production` is a thin adapter over `services/production.py::log_production`
(T035): it converts the contract body `{recipe_id, plates}` into an integer id and a
plate count and renders the entry the service wrote. It repeats no stock check —
V-1 is validated inside the service's single `BEGIN IMMEDIATE` transaction before the
first row is written, so a refused run leaves nothing observable behind (conformance
#3), and every refusal (`NOT_FOUND` for an unknown dish, `VALIDATION_ERROR` for
`plates` that is not a whole number ≥ 1, `MISSING_PRICE` for an unpriced line,
`INSUFFICIENT_STOCK` with the per-ingredient shortfalls) reaches the client through the
shared envelope handler in `app/main.py` (contracts §Error format).

`GET /api/production?from&to` answers the log newest-first, so a cook's most recent
run is at the top (FR-008). Both bounds are inclusive and are read in UTC, the zone
`created_at` is stored in: a bare date names a whole calendar day, so a run logged at
14:03 UTC on 2026-11-22 is inside `from=2026-11-22&to=2026-11-22`, and
`from=2026-11-22T14:00:00+02:00` is the same instant as `from=2026-11-22T12:00:00Z`.
Omitting a bound leaves that side open.

No arithmetic happens here: the entry's quantities, unit costs and total are the
snapshots taken at log time and rendered by `services/production.py::production_row`,
the same renderer the production page (T037) uses, so the log a client reads and the
screen a cook sees cannot disagree (INV-5).
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.parsing import parse_count
from app.auth import current_user, get_session
from app.errors import VALIDATION_ERROR, DomainError
from app.models.production import ProductionEntry
from app.models.recipe import Recipe
from app.models.user import User
from app.services.production import list_production, log_production, production_row

DATE_LENGTH = len("2026-11-22")
END_OF_DAY = timedelta(days=1) - timedelta(microseconds=1)
PRODUCTION_FIELDS = ("recipe_id", "plates")


class ProductionLog(BaseModel):
    """`{recipe_id, plates}` (contracts §Production & reports).

    `extra="allow"` on purpose: unknown keys land in `model_extra` so the refusal can
    name the field the cook actually sent instead of returning Pydantic's 422.
    """

    model_config = ConfigDict(extra="allow")

    recipe_id: object
    plates: object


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


def _window_bound(raw: str, field: str, *, is_upper: bool) -> datetime:
    """One `from`/`to` value as a naive-UTC instant the stored timestamps compare with.

    `created_at` is written as naive UTC (`app.models.utc_now`) and rendered with an
    offset by `app.times.format_timestamp`; a bound with an offset is converted the
    other way. A bare date has no time: `from` then means the start of that day and
    `to` its last microsecond, so the day is included whole rather than cut at
    midnight (FR-008). A `+` in a query string arrives as a space unless the client
    percent-encoded it, so `T14:00:00+02:00` and `T14:00:00 02:00` are read as the same
    bound. Anything `fromisoformat` cannot read is refused with the shape a cook can
    copy.
    """
    text = raw.strip()
    value: datetime | None = None
    for spelling in (text, text.replace(" ", "+")):
        try:
            value = datetime.fromisoformat(spelling)
            break
        except ValueError:
            continue
    if value is None:
        raise DomainError(
            VALIDATION_ERROR,
            f"{field}={raw!r} is not a date or a datetime: use {field}=2026-11-22 "
            f"or {field}=2026-11-22T14:00:00+02:00",
        ) from None

    if is_upper and len(text) == DATE_LENGTH:  # a bare date includes its whole day
        value += END_OF_DAY
    return value.astimezone(UTC).replace(tzinfo=None)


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

        The service pins the version in force at this instant and never repoints it
        (INV-3), books one `PRODUCTION_USAGE` movement per line through the single
        mutation path, and refuses the whole run with `INSUFFICIENT_STOCK` naming every
        short ingredient before writing anything (V-1, conformance #3).
        """
        _reject_extra_fields(payload.model_extra)
        recipe_id = parse_count(payload.recipe_id, "recipe_id", minimum=1)
        entry = log_production(session, recipe_id, payload.plates, user_id=user.id)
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
        lower = _window_bound(from_date, "from", is_upper=False) if from_date is not None else None
        upper = _window_bound(to_date, "to", is_upper=True) if to_date is not None else None
        return list_production(session, from_at=lower, to_at=upper)

    return router
