# Proposal

## Why

The dashboard tells managers that unpriced ingredients "carry no value in that
total — record a price under Stock", but no UI anywhere can record a price:
`POST /api/ingredients/{id}/prices` exists and works, yet no template posts to
it. The only path to a price today is implicit — recording a receipt whose
"Total cost for this delivery" appends a price row — so an ingredient nobody
has bought yet can never be priced, and a wrong price can only be corrected by
staging another delivery. The app promises a capability its screens lack.

## What Changes

- The ingredient details page (`/ingredients/{id}`) gains a price form: one
  field for the unit price per registered unit, posting `POST
  /api/ingredients/{id}/prices` — the existing endpoint (INV-1: no page-only
  write route). The price is effective immediately; backdating and scheduling
  stay API-only.
- The same page shows the ingredient's current price, read-only, in the
  registered unit — or states "no price recorded" when none is in force. The
  figure is service output (`costing.price_at` + `format_cents`); the shared
  `ingredient_row` shape and the JSON API are untouched.
- The dashboard's unpriced-items note stops sending managers to a price form
  that does not exist on `/stock`, and names where a price is actually recorded.
- Receipts keep their implicit price-append behavior unchanged; a receipt is
  still the way a delivery's cost becomes the price in force.

Out of scope: a price-history list on the details page (the ledger already
prints the cost at each entry), any price control on `/stock`, a UI for
backdated or scheduled prices, and any change to the API's price payloads or
refusals.

## Capabilities

### New Capabilities

- `ingredient-prices`: how ingredient prices are recorded and read from the
  app — a price entered from the ingredient page takes effect immediately and
  appends to the effective-dated history; the current price is visible on the
  same page; guidance about unpriced ingredients points to a surface that can
  actually record a price.

### Modified Capabilities

None. The append-only, effective-dated price semantics themselves live in the
frozen `specs/001-*` history and are unchanged; this capability owns the new
UI-facing behavior around them.

## Impact

- `src/app/ui/templates/ingredient.html` — current-price line and price form.
- `src/app/ui/stock.py` — details-route context carries the current price
  (`costing.price_at`, `format_cents`); the API row shape does not change.
- `src/app/ui/templates/dashboard.html` — the unpriced note's wording and
  target; `tests/integration/test_app_shell.py` pins the current copy and
  changes with it.
- `src/app/ui/static/` — the form reuses the shared submit core (fixed action
  plus `data-method`); styling follows the existing form-card pattern.
- Tests: `tests/integration/test_ingredient_details_ui.py` gains the price
  surface coverage; the full price flow is exercised end-to-end through the
  details page (Constitution III).
- No API, model, migration or dependency changes.