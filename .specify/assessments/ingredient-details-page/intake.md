# Idea Intake: Ingredient details page (movements + display unit)

- **Slug**: ingredient-details-page
- **Created**: 2026-11-30
- **Source**: pasted text (chat idea about this repo's stock overview, spec 001/003)
- **Type**: improvement

## Idea (as captured)

> would it make sense to move the mmovement history and the change display unit into a separate ingredient page (similar to recipes)? add a link on the Stock overview table that takes you to a ingredient details page, there you could see the movements for that particular ingredient and change its display unit. I think that would help making the movement history session leaner (less visually busy) maybe we could even collapse that session by default. What do you think/suggest? it's important that the UI/UX is efficient, but pleasant and right now the stock page is a long scroll that could be improved upon.

## Restated

Move each ingredient's movement history and its display-unit control off the stock overview onto a dedicated ingredient details page (modeled on the existing recipe pages), reachable via a link from the stock table row; optionally collapse the movements section by default so the stock page is shorter and less busy.

## Origin & Context

- **Raised by**: user, via `/assess` intake on 2026-11-30
- **Trigger**: perception that the stock overview has become a long scroll and the movement history area is visually busy; the user wants the UI to stay efficient and pleasant.
- **Repo context (factual, from spec/code)**: the stock overview (`src/app/ui/templates/stock.html`, tasks T023/T010) renders one `article.item[data-ingredient-id]` per ingredient, each holding a `details` history panel (`ol.history`, newest 20 `li.movement`, rest linked; `open` only while the item is below its minimum) and a display-unit toggle (`form.display` with `select[name=display_unit]`, PATCH-only, writes no movement). Recipe pages already exist as a detail-page precedent. Spec 003 research already noted that an always-open history puts ~20 rows between entry forms and hurts at-a-glance readability (SC-001).

## First-Glance Unknowns

- [NEEDS CLARIFICATION: is this a brand-new ingredient details route/page, and does it reuse the recipe page's layout/conventions rather than introducing a new pattern?]
- [NEEDS CLARIFICATION: what volume of movement history (ingredients × movements/day) actually drives the long scroll — enough to justify pagination/limits on the new page, or just visual density on one page?]
- [NEEDS CLARIFICATION: should any movement history stay inline on the stock overview (e.g., for below-minimum items), or move entirely off the page?]
- [NEEDS CLARIFICATION: besides movements and display unit, what else belongs on the details page (price history, minimum edit, low-stock status) — scope boundary vs. keeping one concern per page.]
- [NEEDS CLARIFICATION: what is "collapse that session by default" relative to today's behavior — the `details` panel is already collapsed for at-minimum items and open only for below-minimum ones; is the busy state coming from low-stock items, or from something else on the page?]
