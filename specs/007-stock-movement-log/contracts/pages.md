# Stock Movement Log — page contract (pointer)

This feature's page-contract entries were merged into the live page contract at
implementation time (clean cutover; Principle IV). The live contract is
[`specs/003-responsive-ui/contracts/pages.md`](../../003-responsive-ui/contracts/pages.md);
each section landed in:

- **§4 stock movement log** (the new collapsed-by-default global log that replaces the old
  per-ingredient history panels) → [003 §4 Markup hooks the pages expose](../../003-responsive-ui/contracts/pages.md#4-markup-hooks-the-pages-expose).
  This replaces the existing stock row that documented
  `article.item[data-ingredient-id]` holding `details` / `ol.history` / `li.movement` "one history
  panel per ingredient, newest 20, rest linked" (003 §4, the row beginning `article.item[data-ingredient-id]`
  "holding `details`"). The new row documents:

  > `stock` | `<details>` (collapsed by default, **no** `open` attribute) containing `ol.history` with
  > `li.movement[data-movement-id][data-type]`, each carrying `span.movement-item` (an
  > `<a href="/ingredients/{id}">` naming the ingredient), `span.movement-type`,
  > `span.movement-quantity`, `span.movement-cost`, `span.movement-user`, `time.movement-time`,
  > `span.movement-ref` | the global movement log: the most recent 200 movements across all
  > ingredients, newest-first; older movements are on the per-ingredient details pages

- **§4 stock balance-table link** (`td.name` wraps the ingredient name in exactly one
  `<a href="/ingredients/{id}">`) → [003 §4](../../003-responsive-ui/contracts/pages.md#4-markup-hooks-the-pages-expose).
  This row already exists in the live contract (003 §4, the row "`td.name` wraps the ingredient
  name in exactly one `<a href="/ingredients/{id}">`"). The current code did not match it (the link
  lived in the removed history heading); 007 makes the code match the contract. No contract change —
  the code is brought into line with the documented intent.

- **§4 ingredient details page** (unchanged) → [003 §4](../../003-responsive-ui/contracts/pages.md#4-markup-hooks-the-pages-expose).
  The details page's ledger rows keep the same `li.movement` / `span.movement-*` classes as the
  global log, so the two surfaces print identical figures (SC-003). **Note**: the live contract's
  details-page row refers to an `article.item[data-ingredient-id]` wrapper, but the shipped
  `ingredient.html` uses `<h1>` / `<p class="balance">` instead — a pre-existing discrepancy that
  007 does not touch (the details page is out of scope here).

The JSON API contract is **not modified**: no new endpoints; the movement POST routes and
`GET /api/ingredients/{id}/movements` keep their documented payload and behavior. The global log is
a read-only page surface over the same stored movements. No stale second copy of the live contract
survives here — this file is the pointer only.
