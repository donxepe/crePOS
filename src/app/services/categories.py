"""The dish-category guard the recipe save path assigns through (dish-categories 2.2).

Design D7 gives categories no attach endpoint: the recipe save path (task 3.2)
is the only assignment, and it calls `assignable_category` — the one gate that
keeps spec R5 ("a retired category SHALL NOT be selectable when assigning a
dish") true no matter which save carries the category. Retirement itself is
guarded at the API (`api/categories.py` refuses to hide a category dishes still
reference, design D3), so a hidden category is never offered and a dish can
only ever be assigned into a visible one.
"""

from sqlalchemy.orm import Session

from app.errors import NOT_FOUND, VALIDATION_ERROR, DomainError
from app.models.category import Category


def assignable_category(session: Session, category_id: int) -> Category:
    """The category a dish may be assigned to (spec R5, design D3/D7).

    Answers the row for a visible category; refuses a retired one
    (`VALIDATION_ERROR`) and a missing one (`NOT_FOUND`) in the contract's own
    vocabulary, so the recipe save path never has to translate a service
    failure into an envelope itself."""
    category = session.get(Category, category_id)
    if category is None:
        raise DomainError(NOT_FOUND, f"category {category_id} does not exist")
    if category.hidden:
        raise DomainError(
            VALIDATION_ERROR, f"category {category_id} is retired and cannot be assigned to a dish"
        )
    return category
