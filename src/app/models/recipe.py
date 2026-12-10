"""The recipe entities: the dish, its immutable versions, the lines of a version, and
the catalog groups a dish references (data-model.md §Recipe/§RecipeVersion/§RecipeLine;
FR-006, FR-007, INV-3; shared-topping-catalog D2).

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
from app.models.category import Category
from app.models.ingredient import Ingredient
from app.models.modifier import ModifierGroup


class Recipe(Base):
    """One row per dish, pointing at its current version (data-model.md §Recipe)."""

    __tablename__ = "recipe"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    # Nullable until the first version is saved; repointed on every save.
    current_version_id: Mapped[int | None] = mapped_column(ForeignKey("recipe_version.id"))
    # The category section this dish appears under (dish-categories D2): null
    # means uncategorized — the dish groups into the trailing section.
    category_id: Mapped[int | None] = mapped_column(ForeignKey("category.id"))

    # Two foreign keys link these tables (recipe.current_version_id and
    # recipe_version.recipe_id), so each relationship names its own.
    versions: Mapped[list["RecipeVersion"]] = relationship(
        order_by="RecipeVersion.version", foreign_keys="RecipeVersion.recipe_id"
    )
    current_version: Mapped["RecipeVersion | None"] = relationship(
        uselist=False, foreign_keys="Recipe.current_version_id"
    )
    # The dish's category section (dish-categories D2): the relationship reads
    # the live row, so the catalog can report the category's current name (D5).
    category: Mapped[Category | None] = relationship()


class RecipeVersion(Base):
    """An immutable snapshot of a recipe (research R6, FR-007, INV-3).

    `plates_per_batch` and `selling_price_cents` are the batch definition and the
    per-plate price; cost per plate is computed from ingredient prices at read time,
    never written here. Its lines may name other recipes (`RecipeLine`), whose own
    versions are snapshotted here, so a saved version is costable on its own.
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

    # Two foreign keys link these tables (a version's own lines, and the lines that
    # nest another version as a sub-recipe), so each relationship names its own.
    lines: Mapped[list["RecipeLine"]] = relationship(
        order_by="RecipeLine.id", foreign_keys="RecipeLine.recipe_version_id"
    )
    # `Recipe` links twice (this version's dish, and the dish a line nests), so the
    # relationship names the column that points at the dish this version belongs to.
    # Read-only: the dish is chosen by setting `recipe_id`, never by assigning here.
    recipe: Mapped["Recipe"] = relationship(foreign_keys="RecipeVersion.recipe_id", viewonly=True)


class RecipeLine(Base):
    """One component of one recipe version (data-model.md §RecipeLine).

    A line names either a purchased ingredient or another recipe — the "crepa base" a
    "morra basica" is built on. Exactly one of `ingredient_id` and `recipe_version_id`
    is set (the CHECK below is the second line of defence; `services/recipes.py::save_version`
    refuses the other shapes before a row is written).

    `quantity_per_batch` is a quantity, never a unit-free count: for an ingredient line
    it is in that ingredient's minor unit, and for a sub-recipe line it is a whole
    number of *plates* of the dish it names (`app.units.PLATES`). It MUST be > 0: an
    empty version would book a zero-cost dish (spec edge case).

    A sub-recipe line points at a specific `RecipeVersion`, not at the dish. That is
    the snapshot that makes INV-3 hold for nesting: saving a parent records the
    sub-recipe's version in force then, so editing the sub-recipe afterwards cannot
    silently reprice a version that was already saved, exactly as a price row cannot
    (FR-010). It also makes the nesting graph acyclic by construction — a version can
    only reference versions that were created before it.

    A line whose ingredient has no `IngredientPrice` row is rejected at save time
    (FR-014, INV-7); for a sub-recipe line the same check runs over every leaf
    ingredient it expands to, so a dish can never be costed from a price nobody
    recorded, however deep the nesting. That check lives in the recipe service, since
    it needs a price lookup.
    """

    __tablename__ = "recipe_line"
    __table_args__ = (
        CheckConstraint("quantity_per_batch > 0"),
        # Exactly one source: a line is either an ingredient or a sub-recipe, never
        # both (which quantity would be deducted?) and never neither (an empty line).
        # `recipe_version_id` is the line's own version and is always set.
        CheckConstraint(
            "(ingredient_id IS NOT NULL AND sub_recipe_version_id IS NULL) "
            "OR (ingredient_id IS NULL AND sub_recipe_version_id IS NOT NULL)"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    recipe_version_id: Mapped[int] = mapped_column(ForeignKey("recipe_version.id"))
    ingredient_id: Mapped[int | None] = mapped_column(ForeignKey("ingredient.id"))
    # The sub-recipe version in force when this line was saved; null for an ingredient line.
    sub_recipe_version_id: Mapped[int | None] = mapped_column(ForeignKey("recipe_version.id"))
    quantity_per_batch: Mapped[int] = mapped_column()  # minor units, or plates of a sub-recipe

    ingredient: Mapped[Ingredient | None] = relationship()
    sub_recipe_version: Mapped["RecipeVersion | None"] = relationship(
        uselist=False, foreign_keys="RecipeLine.sub_recipe_version_id"
    )


class RecipeModifierGroup(Base):
    """One catalog group a dish references (shared-topping-catalog design D2).

    The join is recipe-level and mutable, not part of the immutable version: a
    version save (price/lines) appends a new version and cannot touch these
    rows, so editing a recipe can never silently strip its toppings — the
    carry-forward trap stays fixed. A dish references whole groups; a subset of
    a group is its own group (design Non-Goals). One reference of a group per
    dish: the UNIQUE constraint refuses a duplicate, as every other entity's
    does.
    """

    __tablename__ = "recipe_modifier_group"
    __table_args__ = (
        # One reference of a group per dish — a reference, not a quantity.
        UniqueConstraint("recipe_id", "modifier_group_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipe.id"))
    modifier_group_id: Mapped[int] = mapped_column(ForeignKey("modifier_group.id"))

    recipe: Mapped["Recipe"] = relationship()
    group: Mapped[ModifierGroup] = relationship()
