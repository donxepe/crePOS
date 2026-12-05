# Edit Sale Order — page contract (pointer)

This feature's page-contract entries were merged into the live page contract at
implementation time (clean cutover; Principle IV). The live contract is
[`specs/003-responsive-ui/contracts/pages.md`](../../003-responsive-ui/contracts/pages.md);
each section landed in:

- **§4 extension** (cart-row edit controls: `tr.cart-line[data-recipe-id]`,
  `button.cart-dec` / `cart-inc` / `cart-remove` / `cart-clear`, the `#sales-total`
  recomputation, and the tap-target/labelling rules) →
  [003 §4 Markup hooks the pages expose](../../003-responsive-ui/contracts/pages.md#4-markup-hooks-the-pages-expose)
- **§7 replacement for the sales kind** (pending-cart contract: the
  `crepos-cart:/sales` snapshot, load-time restore, discard rules, and the deletion of
  the sales pending-entry branch) →
  [003 §7 Pending-entry contract](../../003-responsive-ui/contracts/pages.md#7-pending-entry-contract)

The JSON API contract is **not modified**: `POST /api/sales` keeps its documented payload
`{lines: [{recipe_id, plates}], payment_method}` and every refusal — an edited order is
posted exactly like a tapped one. No stale second copy of the live contract survives here
— this file is the pointer only.