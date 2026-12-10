"""Integration coverage for the intake grid's category sections (dish-categories 5.1).

The dish-categories spec delta and design pin the contract these tests encode:

* "The order intake screen SHALL present dishes grouped by their category, in
  the manager's display order, and SHALL present dishes with no category
  grouped together after all categorized dishes." (spec R3) — its two
  scenarios: categorized dishes appear under their category's section,
  sections in display order, and uncategorized dishes appear together in one
  section after all categorized sections.
* Design D8: "Intake grid sections reuse Change 1's section-ready markup.
  Dish cards are wrapped in per-section containers by category, sections
  ordered by `sort_order`, the uncategorized section last. No change to
  Change 1's card/payload mechanics." — Change 1's D7 is what made the grid
  section-ready for exactly this: "Cards render in catalog order inside one
  container. The next change adds `Recipe.category` and wraps cards in
  per-section containers — no rework needed here."
* Design D5: the catalog's `category` key carries `sort_order` precisely so
  "the intake grid [can] order sections without a second read".

The tests pin:

* the start form's dish grid renders one section per category that has
  dishes, in `sort_order` display order — a category created first but
  re-displayed later renders after the one created second — with each
  categorized dish's radio card inside its own category's section;
* the uncategorized dishes — the seeded one and a new one — together in one
  trailing section after all categorized sections, titled "Uncategorized";
* Change 1's card mechanics inside the sections: one `name="recipe_id"` radio
  group across all sections, every dish exactly once, exactly one checked
  radio — the first dish with a saved version in DOM order — and the
  version-less dish's disabled card, stating its reason, inside its
  category's section;
* the add-line form renders the same sectioned grid as the start form (the
  parity 1.2 established for the flat grid);
* a category with no dishes renders no section, and a menu with no
  uncategorized dishes renders no uncategorized section — the trailing
  section exists exactly when uncategorized dishes do;
* the migration landing (design D9's "no backfill"): a menu where every dish
  is uncategorized — the state every existing dish starts in — lands in the
  one trailing "Uncategorized" section.

The categories and dishes are set up over the manager API — the endpoints the
manager screens post to — and the grid is read off the rendered `GET /orders`
page, as the clerk's browser sees it: every assertion stays on the wire.

RED until dish-categories 5.2 exists: `order_intake.html`, fed by the
`GET /orders` route, must render — inside each `fieldset.dish-group`, the
start form's and the add-line form's alike — one `<section
class="dish-section">` per category that has dishes, in `sort_order` order:
a categorized section carries `data-category-id="{category id}"` and an
`<h3 class="dish-section-title">{category name}</h3>`, and wraps its dish
cards in a `div.dish-grid` exactly as today's flat grid does. The trailing
section — rendered only when uncategorized dishes exist — carries no
`data-category-id`, is titled `Uncategorized`, and holds every
uncategorized dish's card. A category with no dishes renders no section.
The card mechanics stay Change 1's: one `name="recipe_id"` radio group across
all sections, one card per dish, the first-versioned-checked and
disabled-card rules untouched.
"""

import re
from pathlib import Path
from typing import TypedDict

from fastapi.testclient import TestClient
from helpers import ORIGIN

from app.db import build_engine, session_factory
from app.models import create_schema
from app.models.recipe import Recipe

HTML_ACCEPT = {"Accept": "text/html"}

DISH = "Crêpe Classique"  # the dish the quickstart demo seeds
BEBIDAS = "Bebidas"
POSTRES = "Postres"
TOSTADAS = "Tostadas"
FLAN = "Flan Casero"
AGUA = "Agua de Jamaica"
CAFE = "Café con Leche"
MYSTERY = "Mystery Special"
CHURROS = "Churros"
UNCATEGORIZED = "Uncategorized"

# The seeded dish's own lines, restated so the test's save re-saves the dish
# as it stands (quickstart.md §Demo seed data — the test_recipe_categories
# precedent).
CREPE_LINES = (("Flour", "1.000"), ("Milk", "0.400"), ("Butter", "0.200"), ("Sugar", "0.100"))


def page(client: TestClient) -> str:
    response = client.get("/orders", headers=HTML_ACCEPT)
    assert response.status_code == 200, response.text
    return response.text


def create_category(client: TestClient, name: str) -> dict:
    response = client.post("/api/categories", json={"name": name}, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()


def reorder_category(client: TestClient, category: dict, sort_order: int) -> dict:
    response = client.patch(f"/api/categories/{category['id']}", json={"sort_order": sort_order}, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.json()


def ingredient_id(client: TestClient, name: str) -> int:
    rows = client.get("/api/ingredients").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"seeded ingredient {name!r} missing from the stock list"
    return by_name[name]["id"]


def create_dish(client: TestClient, name: str, category_id: int | None = None) -> int:
    """A dish with a saved version, created over the recipe API (the save path
    3.2 carries the category through) — optionally in a category."""
    body: dict[str, object] = {
        "name": name,
        "plates_per_batch": 10,
        "selling_price": "4.00",
        "lines": [{"ingredient_id": ingredient_id(client, "Flour"), "quantity_per_batch": "0.500"}],
    }
    if category_id is not None:
        body["category_id"] = category_id
    response = client.post("/api/recipes", json=body, headers=ORIGIN)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def add_versionless_recipe(db_path: Path, name: str, category_id: int | None = None) -> int:
    """A dish with no saved version in a category, written straight to the
    database."""
    engine = build_engine(db_path)
    create_schema(engine)
    try:
        with session_factory(engine)() as session:
            recipe = Recipe(name=name, category_id=category_id)
            session.add(recipe)
            session.commit()
            return recipe.id
    finally:
        engine.dispose()


def dish_id(client: TestClient, name: str) -> int:
    rows = client.get("/api/recipes").json()
    by_name = {row["name"]: row for row in rows}
    assert name in by_name, f"dish {name!r} missing from the catalog"
    return by_name[name]["id"]


def setup_menu(client: TestClient, db_path: Path) -> dict[str, int]:
    """The menu tests 1 and 2 read: two categories created in one order and
    re-displayed in the other (`Bebidas` first created, its `sort_order` moved
    to 9, so the display order Postres-then-Bebidas is not the creation
    order), one dish per category, the seeded dish and a new one
    uncategorized, and a version-less dish in the category created first."""
    bebidas = create_category(client, BEBIDAS)  # sort_order 1
    postres = create_category(client, POSTRES)  # sort_order 2
    reorder_category(client, bebidas, 9)
    return {
        "bebidas": bebidas["id"],
        "postres": postres["id"],
        "flan": create_dish(client, FLAN, postres["id"]),
        "agua": create_dish(client, AGUA, bebidas["id"]),
        "cafe": create_dish(client, CAFE),
        "crepe": dish_id(client, DISH),
        "mystery": add_versionless_recipe(db_path, MYSTERY, bebidas["id"]),
    }


# The section markup the tests read (5.2's interface): the dish-group
# fieldset, its sections in DOM order, and the radios and card text inside.


DISH_GROUP_RE = re.compile(r'<fieldset class="dish-group">([\s\S]*?)</fieldset>')
SECTION_RE = re.compile(r'<section class="dish-section"([^>]*)>([\s\S]*?)</section>')
CATEGORY_ID_RE = re.compile(r'data-category-id="(\d+)"')
TITLE_RE = re.compile(r'<h3 class="dish-section-title">([^<]+)</h3>')
GRID_RE = re.compile(r'<div class="dish-grid">([\s\S]*?)</div>')
RADIO_RE = re.compile(r'<input type="radio" name="recipe_id"[^>]*>')


class DishSection(TypedDict):
    """One rendered section of the dish grid (5.2's contract), as the tests
    read it: the category the section is for (`None` for the uncategorized
    section), its heading's text, the dish ids its radios carry, and the
    grid's markup."""

    category_id: int | None
    title: str
    dishes: list[int]
    grid: str


def dish_sections(body: str) -> list[DishSection]:
    """The page's dish sections in DOM order. The parsers read the contract
    5.2 must render; anything else on the page is invisible here."""
    group = DISH_GROUP_RE.search(body)
    assert group is not None, "the page renders no dish-group fieldset"
    sections = []
    for attrs, inner in SECTION_RE.findall(group.group(1)):
        category = CATEGORY_ID_RE.search(attrs)
        title = TITLE_RE.search(inner)
        grid = GRID_RE.search(inner)
        assert title is not None, f"a dish section renders no title: {inner[:160]!r}"
        assert grid is not None, f"a dish section renders no dish-grid: {inner[:160]!r}"
        dishes = []
        for tag in RADIO_RE.findall(grid.group(1)):
            value = re.search(r'value="(\d+)"', tag)
            assert value is not None, f"a section radio carries no value: {tag}"
            dishes.append(int(value.group(1)))
        sections.append(
            DishSection(
                category_id=int(category.group(1)) if category is not None else None,
                title=title.group(1),
                dishes=dishes,
                grid=grid.group(1),
            )
        )
    return sections


def radio_tag(grid: str, dish: int) -> str:
    """The one `recipe_id` radio valued `dish` in a section's grid."""
    matches = [tag for tag in RADIO_RE.findall(grid) if f'value="{dish}"' in tag]
    assert len(matches) == 1, f"expected exactly one radio for dish {dish}, found {len(matches)}"
    return matches[0]


def card_text(grid: str, dish: int) -> str:
    """The visible text of the dish card holding dish `dish`'s radio: the
    label wrapping it, tags stripped — the card's text, as the clerk reads
    it."""
    match = re.search(
        rf'<label\b[^>]*>(?:(?!</?label\b)[\s\S])*?name="recipe_id"(?:(?!</?label\b)[\s\S])*?'
        rf'value="{dish}"(?:(?!</?label\b)[\s\S])*?</label>',
        grid,
    )
    assert match is not None, f"no dish card renders a radio for dish {dish}"
    return re.sub(r"<[^>]+>", " ", match.group(0))


def expected_sections(menu: dict[str, int]) -> list[tuple[int | None, str, list[int]]]:
    """The sections tests 1 and 2 expect, in display order: Postres (created
    second, displayed first), Bebidas (created first, re-displayed at 9),
    then the uncategorized dishes together last."""
    return [
        (menu["postres"], POSTRES, [menu["flan"]]),
        (menu["bebidas"], BEBIDAS, [menu["agua"], menu["mystery"]]),
        (None, UNCATEGORIZED, [menu["cafe"], menu["crepe"]]),
    ]


def assert_sections(sections: list[DishSection], expected: list[tuple[int | None, str, list[int]]]) -> None:
    """R3's contract over the parsed sections: one section per entry, in
    order, carrying the category id and title expected, holding its dishes —
    every dish of the menu exactly once, and nothing else."""
    assert len(sections) == len(expected), (
        f"expected {len(expected)} sections ({[entry[1] for entry in expected]}), "
        f"got {len(sections)} ({[section['title'] for section in sections]})"
    )
    seen: list[int] = []
    for section, (category_id, title, dishes) in zip(sections, expected, strict=True):
        assert section["category_id"] == category_id, (
            f"the {title!r} section must carry category id {category_id}, got {section['category_id']!r}"
        )
        assert section["title"] == title, (
            f"the section for category {category_id!r} must be titled {title!r}, got {section['title']!r}"
        )
        for dish in dishes:
            assert dish in section["dishes"], f"dish {dish} must render inside the {title!r} section"
        seen.extend(section["dishes"])
    assert sorted(seen) == sorted(dish for entry in expected for dish in entry[2]), (
        "every dish renders exactly once across the sections"
    )


def test_the_start_form_groups_dishes_into_category_sections_in_display_order(
    manager: TestClient, db_path: Path
) -> None:
    """R3 + D8 on the start form: the dish grid renders one section per
    category with dishes, in the manager's display order — not the creation
    order — with each dish's card in its own category's section and the
    uncategorized dishes together in the trailing "Uncategorized" section.
    RED until `order_intake.html` renders the sections (5.2)."""
    menu = setup_menu(manager, db_path)
    sections = dish_sections(page(manager))
    assert_sections(sections, expected_sections(menu))

    # The card mechanics are Change 1's inside the sections: the card's text
    # carries name, price, and plate unit ...
    bebidas = next(section for section in sections if section["category_id"] == menu["bebidas"])
    assert f"{AGUA} — 4.00 EUR / plate" in bebidas["grid"]
    uncategorized = sections[-1]
    assert f"{DISH} — 3.00 EUR / plate" in uncategorized["grid"]

    # ... the version-less dish's disabled card states its reason inside its
    # category's section ...
    assert "disabled" in radio_tag(bebidas["grid"], menu["mystery"])
    assert "no saved version" in card_text(bebidas["grid"], menu["mystery"])

    # ... and exactly one radio is checked — the first dish with a saved
    # version in DOM order, the Postres section's Flan: one RadioNodeList
    # group across the sections, as Change 1's D1/D3 built it.
    checked = [tag for section in sections for tag in RADIO_RE.findall(section["grid"]) if "checked" in tag]
    assert len(checked) == 1, f"exactly one dish radio is checked, got {len(checked)}"
    assert f'value="{menu["flan"]}"' in checked[0]


def test_the_add_line_form_groups_dishes_into_the_same_category_sections(
    manager: TestClient, db_path: Path
) -> None:
    """With an order in progress, the add-line form renders the start form's
    sectioned grid (the parity 1.2 established for the flat grid): the same
    sections, in the same display order, holding the same dishes. RED until
    `order_intake.html` renders the sections (5.2)."""
    menu = setup_menu(manager, db_path)
    started = manager.post(
        "/api/orders",
        json={"channel": "counter", "lines": [{"recipe_id": menu["crepe"], "plates": 1}]},
        headers=ORIGIN,
    )
    assert started.status_code == 201, started.text
    body = page(manager)
    assert f'<form class="order order-add" action="/api/orders/{started.json()["id"]}/lines">' in body
    assert_sections(dish_sections(body), expected_sections(menu))


def test_a_category_without_dishes_renders_no_section(manager: TestClient) -> None:
    """A category with no dishes renders no section, and the trailing
    uncategorized section exists exactly when uncategorized dishes do: every
    dish categorized here, so the page renders only the two categories that
    have dishes — in display order — and no "Uncategorized" section, while
    the empty category appears nowhere on the page. RED until
    `order_intake.html` renders the sections (5.2)."""
    tostadas = create_category(manager, TOSTADAS)  # sort_order 1, left empty
    bebidas = create_category(manager, BEBIDAS)  # sort_order 2
    postres = create_category(manager, POSTRES)  # sort_order 3
    crepe = dish_id(manager, DISH)
    churros = create_dish(manager, CHURROS, postres["id"])

    # The seeded dish moves into Bebidas, so no dish is left uncategorized.
    moved = manager.put(
        f"/api/recipes/{crepe}",
        json={
            "plates_per_batch": 20,
            "selling_price": "3.00",
            "lines": [
                {"ingredient_id": ingredient_id(manager, name), "quantity_per_batch": quantity}
                for name, quantity in CREPE_LINES
            ],
            "category_id": bebidas["id"],
        },
        headers=ORIGIN,
    )
    assert moved.status_code == 201, moved.text

    body = page(manager)
    assert_sections(
        dish_sections(body),
        [(bebidas["id"], BEBIDAS, [crepe]), (postres["id"], POSTRES, [churros])],
    )
    assert f'data-category-id="{tostadas["id"]}"' not in body
    assert TOSTADAS not in body, "an empty category renders nowhere on the page"


def test_an_all_uncategorized_menu_lands_in_one_trailing_section(session: TestClient) -> None:
    """The migration landing (design D9's "no backfill"): with no categories,
    every dish is uncategorized — the state every existing dish starts in —
    and the grid renders the one trailing "Uncategorized" section holding
    them all. RED until `order_intake.html` renders the sections (5.2)."""
    extra = create_dish(session, CAFE)
    sections = dish_sections(page(session))
    assert len(sections) == 1, f"an all-uncategorized menu renders one section, got {len(sections)}"
    assert sections[0]["category_id"] is None
    assert sections[0]["title"] == UNCATEGORIZED
    assert sorted(sections[0]["dishes"]) == sorted([dish_id(session, DISH), extra])