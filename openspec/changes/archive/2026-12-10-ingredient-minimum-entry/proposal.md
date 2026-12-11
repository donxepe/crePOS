# Proposal

## Why

The minimum reorder level is a property of one ingredient, yet the only UI
that changes it is the "Set a minimum" card on `/stock` — a list-level picker
that exists precisely because the minimum has no home on the ingredient's
page: `app.js` builds the endpoint from the chosen option and fills the field
with the option's `data-min`. The details page is already the home of the
ingredient's per-ingredient properties (the display-unit form, and since
ingredient-price-entry the price surface), and the stock page's own comment
argues the point: "the minimum is a property of the ingredient, not a
movement". Moving the form there deletes the picker machinery instead of
maintaining it, and finishes the details page as the home of per-ingredient
properties. The user guide's "Edit the minimum" section is already stale — it
still describes a per-row toggle from before the card era.

## What Changes

- The ingredient details page (`/ingredients/{id}`) gains a minimum form
  beside the display-unit form: one field pre-filled with the stored minimum
  in the registered unit of measure, posting `PATCH
  /api/ingredients/{id}` — the existing endpoint (INV-1: no page-only write
  route) — carrying only `min_stock_quantity` (required). The field is
  server-filled (`value=` from the row the page already prints); the client
  fill it replaces disappears with the card.
- `/stock` loses the "Set a minimum" card. The `edit-picker` sync block in
  `app.js`, the "Choose an ingredient first" guard branch, the `data-min`
  option attributes, and the `edit-picker`/`edit-status` CSS selectors are
  deleted in the same change (constitution Principle I: no dead code).
- `/stock` keeps its read-only minimum surface unchanged: the Minimum column,
  the low-stock badge, the server-computed below-minimum count, and the
  low-items-first ordering. The "Add an ingredient" form's optional minimum
  field and the movement card are untouched.
- `docs/user-guide.md`: the "Edit the minimum" section is rewritten for the
  new surface (it currently describes the pre-card per-row toggle), and the
  pages table's `/stock` row drops the card; the `/ingredients/{id}` row
  lists the page's forms, including the price form it never mentioned.
- Decision recorded (settled with the user): the card moves, it is not kept
  on both pages. Tuning a minimum costs a row → page → edit → save → back
  round-trip; accepted because minima are set-once, rarely-touched
  properties, and the reorder action itself — movements — stays on `/stock`.

Out of scope: any API change (`PATCH /api/ingredients/{id}` already accepts
`min_stock_quantity` in the registered unit), display-unit conversion in the
form (the endpoint parses the registered unit; the form stays in it, exactly
as the card it replaces), the receipts path, the dashboard's below-minimum
note, and the frozen `specs/003`/`specs/007` contracts (history — the new
behavior lands in the openspec capability spec, dish-categories precedent).

## Capabilities

### New Capabilities

- `ingredient-minimum`: how the minimum reorder level is recorded and read
  from the app — it is edited from the ingredient's page through the existing
  PATCH endpoint, takes effect immediately, the stored figure is pre-filled
  and never recomputed, and the stock overview keeps the read-only minimum,
  badge and reorder ordering it compares against.

### Modified Capabilities

None. The PATCH endpoint's semantics are unchanged; the frozen `specs/001-*`
… `specs/008-*` history (including the `pages.md` contract that pins the old
`edit-picker` hook) stays as history.

## Impact

- `src/app/ui/templates/ingredient.html` — the minimum form.
- `src/app/ui/templates/stock.html` — the card and its comments removed.
- `src/app/ui/static/app.js` — `edit-picker` sync block, guard branch and
  header-doc lines removed; `src/app/ui/static/app.css` — `edit-picker` and
  `edit-status` selectors removed, `form.minimum` + `.minimum-status` added
  mirroring the price form.
- `src/app/ui/stock.py` — docstring only: the details route already carries
  the row with `min_stock_quantity`; no context change.
- Tests: `tests/integration/test_stock_overview.py` — the card markup tests
  are replaced by "the overview carries no minimum-edit control" coverage;
  the three API-level PATCH tests (badge, no-movement, refusal) are
  page-agnostic and stay. `tests/integration/test_ingredient_details_ui.py`
  gains the minimum-form group mirroring the display-form tests. The full
  flow is exercised end-to-end through the page surfaces (Constitution III).
- `docs/user-guide.md` + `docs/changelog.md` — guide rewrite and changelog
  entry (Constitution V, user-visible).
- No API, model, migration or dependency changes.