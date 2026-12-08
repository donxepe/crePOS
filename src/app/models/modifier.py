"""The modifier entities: the shared customization catalog dishes reference
(shared-topping-catalog design D1/D2/D4; order-modifiers spec).

A modifier is never a product: the spec requires modifiers to be "a shared
customization catalog of option groups" that each dish references, and an
option "SHALL NOT be a standalone sellable recipe or product". Each option
carries `price_delta_cents` — whole cents, the price adjustment a line
selecting it adds (0 for "No onions", +50 for "Extra cheese") — and optional
ingredient-consumption rows mirroring `RecipeLine`: an ingredient plus a
quantity in that ingredient's minor unit. An option with no rows has no stock
effect; the rows that exist deduct through the production entry once it is
linked to an order line (5.2), through the one stock path (INV-1).

Groups are defined once, globally (D1): a group is not attached to a recipe
version — `recipe_version_id` is the legacy anchor of the per-version snapshot
the catalog replaced (order-modifiers D6), left nullable and unused by the
catalog so the save path that still snapshots groups onto versions keeps
working until the rewire (3.1). Dishes reference the groups they offer through
`recipe_modifier_group` (D2), a recipe-level join a version save cannot clobber,
so editing a recipe's price or lines can never silently strip its toppings.
Catalog entries are edited live and removed by soft-hide (D4): `hidden` drops
an entry from new orders without deleting it, and order lines keep their
order-time snapshot (5.1, `app/models/order.py`), so history stays correct
without per-version immutability. An option may carry `is_substitution`: the
marker that lets it express a substitution ("Almond milk for dairy").

The CHECK constraints are the second line of defence, as in every other
entity: `quantity_per_batch > 0` mirrors `RecipeLine` — a consumption row of
zero or less is not a consumption.
"""

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.ingredient import Ingredient


class ModifierGroup(Base):
    """One customization group of the shared catalog (shared-topping-catalog D1).

    The group is the catalog unit a dish offers ("Onions"); its options are the
    choices inside it ("No onions"). It is defined once, globally — not attached
    to a recipe version — and every dish that offers it references it through
    `recipe_modifier_group` (D2). `hidden` is the soft-hide (D4): a hidden group
    drops out of new orders without being deleted, and the order lines that
    selected it keep their snapshots.
    """

    __tablename__ = "modifier_group"
    __table_args__ = (
        # One group of a given name per version — "Onions" appears once.
        UniqueConstraint("recipe_version_id", "name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # The legacy anchor of the per-version snapshot the catalog replaced
    # (order-modifiers D6): the catalog never reads it and a global group leaves
    # it null; the save path that still snapshots groups onto versions writes it
    # until the rewire (3.1).
    recipe_version_id: Mapped[int | None] = mapped_column(ForeignKey("recipe_version.id"))
    name: Mapped[str] = mapped_column()  # the group label, e.g. "Onions"
    # Soft-hide (shared-topping-catalog D4): a hidden group drops out of new
    # orders without being deleted; the lines that selected it keep snapshots.
    hidden: Mapped[bool] = mapped_column(default=False)

    options: Mapped[list["ModifierOption"]] = relationship(order_by="ModifierOption.id")


class ModifierOption(Base):
    """One choice inside one modifier group (order-modifiers spec).

    `price_delta_cents` is the whole-cent price adjustment the option adds to
    a line that selects it: 0 for "No onions" leaves the price unchanged, +50
    for "Extra cheese" adds 50 cents (spec scenarios). An option is never a
    standalone sellable recipe or product — it only exists inside its group.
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
    # Soft-hide (shared-topping-catalog D4): a hidden option drops out of new
    # orders without being deleted; the lines that selected it keep snapshots.
    hidden: Mapped[bool] = mapped_column(default=False)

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