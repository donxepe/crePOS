"""The staff-screen copy stays em-dash-lean where a cook actually reads it
(ui-display-language task 1.4, the P2 em-dash finding).

The impeccable detector's ``em-dash-overuse`` advisory is saturation-only: it
fires at **at least 8 em-dashes (— or --) at a density near one per 500
characters of body text**. The baseline scan ran over the raw templates and so
over-counted — Jinja ``{# … #}`` comments never render, which is why stock,
ingredient, catalog and categories came back as false positives. This file
pins the **rendered** text instead: each staff screen the task names must stay
below the advisory's saturation count, so the detector never fires on what a
cook reads. The count is what the detector sees — HTML comments removed, the
em-dash character counted as-is.

Isolation (Principle III): every test gets its own database in ``tmp_path``.
"""

import re

from fastapi.testclient import TestClient

BASE_URL = "http://testserver"  # TestClient's own host: the Origin the guard accepts
ORIGIN = {"Origin": BASE_URL}

# The detector's saturation count: the em-dash-overuse advisory fires only at
# eight or more em-dashes (at saturation density). Fewer than eight in the
# rendered body never trips it, whatever the density.
EM_DASH_SATURATION = 8


def rendered_em_dashes(html: str) -> int:
    """Em-dashes in the rendered body, counted the way the detector counts them.

    HTML comments are not rendered body text, so they come out first; the
    em-dash character is then counted as-is (the screens carry no ``--`` prose).
    """
    body = re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL)
    return body.count("—") + len(re.findall(r"(?<!-)--(?!-)", body))


def test_the_staff_screens_stay_within_the_em_dash_advisory(session: TestClient):
    ingredient_id = session.get("/api/ingredients", headers=ORIGIN).json()[0]["id"]
    pages = {
        "/recipes": session.get("/recipes", headers=ORIGIN).text,
        "/production": session.get("/production", headers=ORIGIN).text,
        "/stock": session.get("/stock", headers=ORIGIN).text,
        f"/ingredients/{ingredient_id}": session.get(f"/ingredients/{ingredient_id}", headers=ORIGIN).text,
    }
    for path, html in pages.items():
        count = rendered_em_dashes(html)
        assert count < EM_DASH_SATURATION, (
            f"{path} renders {count} em-dashes in its body text; the "
            f"em-dash-overuse advisory fires at {EM_DASH_SATURATION} — trim the "
            "rendered copy (commas, colons, periods or parentheses)"
        )