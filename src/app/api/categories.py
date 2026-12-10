"""The dish categories: manager-gated create, rename/reorder, and the guarded
retire (dish-categories 2.2; spec R1/R4/R5, design D1/D3).

Categories are the manager-curated section homes dishes group into. This is the
API half of the change: the manager screen (4.2) drives these endpoints, and
the recipe save path (3.2) assigns a dish through
`services/categories.py::assignable_category`. The retire here deliberately
diverges from the modifier catalog's soft-hide: hiding a category while dishes
still reference it is refused, so no dish is ever silently orphaned out of its
section (design D3 — do not "fix" it back).
"""

from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import current_user, get_session
from app.db import begin_immediate
from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models.category import Category
from app.models.recipe import Recipe
from app.models.user import User, UserRole

CREATE_FIELDS = ("name",)
PATCH_FIELDS = ("name", "sort_order")


class CategorySave(BaseModel):
    """A category payload: `name` and/or `sort_order`, parsed by hand like every
    other payload here, so a wrong type is the request's mistake, not a 422."""

    model_config = ConfigDict(extra="allow")

    name: object | None = None
    sort_order: object | None = None


def manager_refusal(user: User) -> DomainError:
    """Categories are manager territory (spec R1): the refusal, built in one
    place so the screen's own gate (4.2) states exactly what the endpoints
    answer."""
    return DomainError(
        VALIDATION_ERROR,
        f"managing the dish categories requires a manager — user {user.id} is a {user.role.value}",
    )


def manager_only(user: Annotated[User, Depends(current_user)]) -> User:
    """The categories are manager territory: a clerk is refused before any write
    happens."""
    if user.role is not UserRole.MANAGER:
        raise manager_refusal(user)
    return user


def _reject_extra_fields(extra: Mapping[str, object] | None, *, endpoint: str, allowed: tuple[str, ...]) -> None:
    """Name every field this payload does not accept, instead of ignoring it."""
    if not extra:
        return
    sent = ", ".join(sorted(extra))
    raise DomainError(
        VALIDATION_ERROR,
        f"{endpoint} accepts only {', '.join(allowed)}; {sent} is not a field of this request",
        [f"sent: {sent}"],
    )


def _clean_name(raw: object, what: str) -> str:
    """A category name: a non-empty string, stripped (design D1)."""
    if not isinstance(raw, str) or not raw.strip():
        raise DomainError(
            VALIDATION_ERROR, f"{what} must be a non-empty string, got {type(raw).__name__} ({raw!r})"
        )
    return raw.strip()


def _sort_order(raw: object) -> int:
    """The manager-chosen display order (D1): a whole number; a float or a bool
    is the request's mistake, not something to round away."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise DomainError(
            VALIDATION_ERROR, f"sort_order must be a whole number, got {type(raw).__name__} ({raw!r})"
        )
    return raw


def _category_row(category: Category) -> dict[str, object]:
    """One category as a client sees it."""
    return {
        "id": category.id,
        "name": category.name,
        "sort_order": category.sort_order,
        "hidden": category.hidden,
    }


def create_categories_router() -> APIRouter:
    router = APIRouter(prefix="/api/categories")

    @router.post("", status_code=201)
    def create_category(
        payload: CategorySave,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Create a category (spec R1). Names are unique (D1); a new category
        appends at the end of the display order (`sort_order` = max + 1), so the
        manager's curated order starts as the creation order."""
        _reject_extra_fields(payload.model_extra, endpoint="creating a category", allowed=CREATE_FIELDS)
        name = _clean_name(payload.name, "a category name")
        with begin_immediate(session):
            if session.scalar(select(Category.id).where(Category.name == name)) is not None:
                raise DomainError(VALIDATION_ERROR, f"a category named {name!r} already exists")
            last = session.scalar(select(func.max(Category.sort_order)))
            category = Category(name=name, sort_order=(last or 0) + 1)
            session.add(category)
            session.flush()
            return _category_row(category)

    @router.patch("/{category_id}")
    def edit_category(
        category_id: int,
        payload: CategorySave,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Rename and/or reorder a category (spec R1): one PATCH carries `name`
        and/or `sort_order`, and the new display order is recorded in the
        database. Renaming to the category's own name is not a collision."""
        _reject_extra_fields(payload.model_extra, endpoint="editing a category", allowed=PATCH_FIELDS)
        if payload.name is None and payload.sort_order is None:
            raise DomainError(VALIDATION_ERROR, "editing a category needs a name, a sort_order, or both")
        name = _clean_name(payload.name, "a category name") if payload.name is not None else None
        sort_order = _sort_order(payload.sort_order) if payload.sort_order is not None else None
        with begin_immediate(session):
            category = session.get(Category, category_id)
            if category is None:
                raise DomainError(NOT_FOUND, f"category {category_id} does not exist")
            if name is not None and name != category.name:
                if (
                    session.scalar(
                        select(Category.id).where(Category.name == name, Category.id != category_id)
                    )
                    is not None
                ):
                    raise DomainError(VALIDATION_ERROR, f"another category is already named {name!r}")
                category.name = name
            if sort_order is not None:
                category.sort_order = sort_order
            return _category_row(category)

    @router.post("/{category_id}/hide")
    def hide_category(
        category_id: int,
        session: Annotated[Session, Depends(get_session)],
        _: Annotated[User, Depends(manager_only)],
    ) -> dict[str, object]:
        """Retire a category (spec R4, design D3): the row stays, `hidden` is
        true — but only when no dish references it. This is the deliberate
        divergence from the modifier catalog's soft-hide: a category is a dish's
        section home, and silently orphaning dishes out of a section is worse
        than refusing. Move the dishes to another category or leave them
        uncategorized (the recipe save's `category_id`) first. For a category
        nothing references it is idempotent — hiding twice is still hidden."""
        with begin_immediate(session):
            category = session.get(Category, category_id)
            if category is None:
                raise DomainError(NOT_FOUND, f"category {category_id} does not exist")
            references = session.scalar(
                select(func.count()).select_from(Recipe).where(Recipe.category_id == category_id)
            )
            if references:
                raise DomainError(
                    VALIDATION_ERROR,
                    f"category {category_id} is still referenced by {references} dish(es); move them "
                    "to another category or leave them uncategorized before retiring it",
                )
            category.hidden = True
            return _category_row(category)

    return router
