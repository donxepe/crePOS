"""The dish category: the manager-curated section home dishes belong to
(dish-categories design D1/D2; spec R1/R2).

A category is never an offer — it is a dish's section home. Each dish belongs
to at most one category (`Recipe.category_id`, design D2); null means
uncategorized, and the order intake groups dishes into sections by it, in the
manager's display order (`sort_order`). Managers retire a category by
soft-hide (`hidden`, design D3) — deliberately diverging from the modifier
catalog's soft-hide: the API refuses to hide a category while dishes still
reference it, so no dish is ever silently orphaned out of a section. The
unique `name` is enforced by the database, as everywhere in this schema.
"""

from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Category(Base):
    """One manager-curated dish category (dish-categories D1)."""

    __tablename__ = "category"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)  # the section label, e.g. "Bebidas"
    # The manager-chosen display order (D1): the intake grid orders sections by
    # it (design D8); the create path appends new categories at the end (max + 1).
    sort_order: Mapped[int] = mapped_column()
    # Retirement flag (D3): a hidden category is not offered when assigning a
    # dish, and the API refuses to hide one while dishes still reference it.
    hidden: Mapped[bool] = mapped_column(default=False)