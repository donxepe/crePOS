"""The recipe entities: the dish, its immutable versions, and the lines of a version
(data-model.md §Recipe/§RecipeVersion/§RecipeLine; FR-006, FR-007, INV-3).

A recipe is a name plus a pointer to the version in force. Every save creates a new
`RecipeVersion` (1-based, strictly increasing per recipe) with its own lines; nothing
updates or deletes an existing version or line, so a production entry that references
version 3 still reports version 3's quantities forever (INV-3). Quantities are integer
minor units like every other quantity in the database (research R3): `quantity_per_batch`
for `kg` is milligrams, for `L` millilitres, for `pieces` whole pieces.

Cost is never stored on a version — it is derived from the effective-dated
`IngredientPrice` rows (research R4), which is why FR-014 requires a price row before
a line can be saved (INV-7). That check lives in `services/recipes.py::save_version`
(T028), the only save path — `cli seed-demo` calls it rather than writing rows itself.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models import utc_now
from app.models.ingredient import Ingredient


class Recipe(Base):
    """One row per dish, pointing at its current version (data-model.md §Recipe)."""

    __tablename__ = "recipe"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    # Nullable until the first version is saved; repointed on every save.
    current_version_id: Mapped[int | None] = mapped_column(ForeignKey("recipe_version.id"))

    # Two foreign keys link these tables (recipe.current_version_id and
    # recipe_version.recipe_id), so each relationship names its own.
    versions: Mapped[list["RecipeVersion"]] = relationship(
        order_by="RecipeVersion.version", foreign_keys="RecipeVersion.recipe_id"
    )
    current_version: Mapped["RecipeVersion | None"] = relationship(
        uselist=False, foreign_keys="Recipe.current_version_id"
    )


class RecipeVersion(Base):
    """An immutable snapshot of a recipe (research R6, FR-007, INV-3).

    `plates_per_batch` and `selling_price_cents` are the batch definition and the
    per-plate price; cost per plate is computed from ingredient prices at read time,
    never written here.
    """

    __tablename__ = "recipe_version"
    __table_args__ = (
        UniqueConstraint("recipe_id", "version"),  # "version strictly increases per recipe"
        CheckConstraint("version >= 1"),  # versions are 1-based
        CheckConstraint("plates_per_batch >= 1"),  # batch definition, FR-008
        CheckConstraint("selling_price_cents >= 0"),  # margin input, FR-011
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipe.id"))
    version: Mapped[int] = mapped_column()
    plates_per_batch: Mapped[int] = mapped_column()
    selling_price_cents: Mapped[int] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)

    lines: Mapped[list["RecipeLine"]] = relationship(order_by="RecipeLine.id")


class RecipeLine(Base):
    """One ingredient of one recipe version (data-model.md §RecipeLine).

    `quantity_per_batch` is in the ingredient's minor unit and MUST be > 0: an empty
    version would book a zero-cost dish (spec edge case), and a line whose ingredient
    has no `IngredientPrice` row is rejected at save time (FR-014, INV-7) — that check
    lives in the recipe service, since it needs a price lookup.
    """

    __tablename__ = "recipe_line"
    __table_args__ = (CheckConstraint("quantity_per_batch > 0"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    recipe_version_id: Mapped[int] = mapped_column(ForeignKey("recipe_version.id"))
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"))
    quantity_per_batch: Mapped[int] = mapped_column()  # minor units

    ingredient: Mapped[Ingredient] = relationship()
