"""The modifier entities: customization groups and their options, attached to
a recipe version (order-modifiers spec; design D6).

A modifier is never a product: the spec requires "a group of options attached
to a recipe version", and an option "SHALL NOT be a standalone sellable recipe
or product". Each option carries `price_delta_cents` — whole cents, the price
adjustment a line selecting it adds (0 for "No onions", +50 for "Extra
cheese") — and optional ingredient-consumption rows mirroring `RecipeLine`:
an ingredient plus a quantity in that ingredient's minor unit. An option with
no rows has no stock effect; the rows that exist deduct through the production
entry once it is linked to an order line (5.2), through the one stock path
(INV-1).

Groups and options belong to the version's snapshot: they hang off
`recipe_version_id` and are never repointed — editing a modifier creates a new
recipe version, leaving earlier versions and the order lines that reference
them unchanged (INV-3, D6). The save path snapshots them onto the version
(2.1); the order lines that select them record their choices — and the price
delta snapshotted at intake — in `OrderLineModifier` (5.1,
`app/models/order.py`), and an option may carry `is_substitution`: the marker
that lets it express a substitution ("Almond milk for dairy").

The CHECK constraints are the second line of defence, as in every other
entity: `quantity_per_batch > 0` mirrors `RecipeLine` — a consumption row of
zero or less is not a consumption.
"""

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.ingredient import Ingredient


class ModifierGroup(Base):
    """One customization group of one recipe version (order-modifiers spec).

    The group is the catalog unit a dish offers ("Onions"); its options are
    the choices inside it ("No onions"). It is attached to a version, not to
    the dish, so a saved group is part of that version's immutable snapshot
    (INV-3): editing it creates a new version (D6).
    """

    __tablename__ = "modifier_group"
    __table_args__ = (
        # One group of a given name per version — "Onions" appears once.
        UniqueConstraint("recipe_version_id", "name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # The version this group is snapshotted onto; never repointed (INV-3).
    recipe_version_id: Mapped[int] = mapped_column(ForeignKey("recipe_version.id"))
    name: Mapped[str] = mapped_column()  # the group label, e.g. "Onions"

    options: Mapped[list["ModifierOption"]] = relationship(order_by="ModifierOption.id")


class ModifierOption(Base):
    """One choice inside one modifier group (order-modifiers spec).

    `price_delta_cents` is the whole-cent price adjustment the option adds to
    a line that selects it: 0 for "No onions" leaves the price unchanged, +50
    for "Extra cheese" adds 50 cents (spec scenarios). An option is never a
    standalone sellable recipe or product — it only exists inside its group,
    on a version.
    """

    __tablename__ = "modifier_option"
    __table_args__ = (
        # One option of a given name per group.
        UniqueConstraint("modifier_group_id", "name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    modifier_group_id: Mapped[int] = mapped_column(ForeignKey("modifier_group.id"))
    name: Mapped[str] = mapped_column()  # "No onions", "Extra cheese", "Almond milk for dairy"
    # Whole cents, never a float; 0 is allowed and means "no price change".
    price_delta_cents: Mapped[int] = mapped_column()
    # The substitution marker (order-modifiers spec): an option marked so
    # expresses a substitution — removing one component and adding another
    # ("Almond milk for dairy") — and an order line records the substitution
    # by recording its selection of the option (5.1).
    is_substitution: Mapped[bool] = mapped_column(default=False)

    # overlaps="options": ModifierGroup.options already writes this FK; declaring
    # the back-reference is the pair's business, not this side's.
    group: Mapped["ModifierGroup"] = relationship(overlaps="options")

    ingredients: Mapped[list["ModifierOptionIngredient"]] = relationship(
        order_by="ModifierOptionIngredient.id"
    )


class ModifierOptionIngredient(Base):
    """One ingredient an option consumes when the dish is produced (design D6).

    Mirrors `RecipeLine`: an ingredient plus `quantity_per_batch` in that
    ingredient's minor unit (research R3). The rows are optional — an option
    with none ("No onions") has no stock effect — and the rows that exist
    deduct through the production entry once it is linked to an order line
    (5.2), through the one stock path (INV-1).
    """

    __tablename__ = "modifier_option_ingredient"
    __table_args__ = (
        # Mirrors RecipeLine: a consumption row is a positive quantity.
        CheckConstraint("quantity_per_batch > 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    modifier_option_id: Mapped[int] = mapped_column(ForeignKey("modifier_option.id"))
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient.id"))
    # Minor units of the ingredient, per batch of the version (R3).
    quantity_per_batch: Mapped[int] = mapped_column()

    ingredient: Mapped[Ingredient] = relationship()