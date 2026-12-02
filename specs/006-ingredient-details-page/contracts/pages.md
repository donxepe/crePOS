# Ingredient Details Page — page contract (pointer)

This feature's page-contract entries were merged into the live page contract at
implementation time (clean cutover; Principle IV). The live contract is
[`specs/003-responsive-ui/contracts/pages.md`](../../003-responsive-ui/contracts/pages.md);
each section landed in:

- **§1 route entry** (`GET /ingredients/{ingredient_id}` + the `before` cursor rule) →
  [003 §1 Page routes](../../003-responsive-ui/contracts/pages.md#1-page-routes)
- **§2 page contract** (balance line, 50-per-page ledger rows, older affordance, empty
  state, display form) → [003 §9 Ingredient details page contract](../../003-responsive-ui/contracts/pages.md#9-ingredient-details-page-contract-get-ingredientsid)
- **§3 `/stock` two-diff** (removed per-row display block, added row-head link) →
  [003 §4 Markup hooks the pages expose](../../003-responsive-ui/contracts/pages.md#4-markup-hooks-the-pages-expose)
- **§4 unknown-item page** → [003 §10 Unknown-item page](../../003-responsive-ui/contracts/pages.md#10-unknown-item-page)

The JSON API contract is **not modified**: no new endpoints; `PATCH /api/ingredients/{id}`
keeps its documented payload and refusal behavior. No stale second copy of the live
contract survives here — this file is the pointer only.
