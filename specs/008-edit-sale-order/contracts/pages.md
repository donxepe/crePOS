# Edit Sale Order — page contract

**Feature**: `specs/008-edit-sale-order` | **Date**: 2026-12-03

The JSON API contract is **not modified**: `POST /api/sales` keeps its
documented payload `{lines: [{recipe_id, plates}], payment_method}` and every
refusal (empty order, unknown dish, dish without a saved version) is unchanged
— an edited order is posted exactly like a tapped one. `GET /sales` markup
grows the hooks below.

At implementation time these entries merge into the live page contract
[`specs/003-responsive-ui/contracts/pages.md`](../../003-responsive-ui/contracts/pages.md)
(clean cutover; Principle IV), replacing/extending the existing rows as noted.

## §4 (extension) — sales cart edit controls

The `sales` row of 003 §4 is extended: each cart row rendered by `renderCart()`
is a `tr.cart-line[data-recipe-id]` carrying, in addition to dish name, plate
count, and line total:

| Hook | Contract |
|---|---|
| `tr.cart-line[data-recipe-id]` | one row per pending line; row order = first-tap order, preserved across edits |
| `button.cart-dec` | decreases the line's plate count by 1; at 1 plate it **removes the line** (no zero-plate row exists); `aria-label="Decrease plates of {name}"` |
| `button.cart-inc` | increases the line's plate count by 1; `aria-label="Increase plates of {name}"` |
| `button.cart-remove` | removes the line from the order; `aria-label="Remove {name} from the order"` |
| `button.cart-clear` (in `form.sales`, `type="button"`) | empties the whole order and deletes its persisted entry (FR-010); `aria-label="Clear the whole order"`; never submits |

All four are native `<button>`s at the 44 px tap-target rule (003 research
R13), keyboard-operable, and labeled so a screen reader announces dish and
action (FR-012). The amount-to-charge cell `#sales-total` is recomputed on
every edit from the same whole-cents × whole-plates preview arithmetic (FR-004);
the amount charged remains the server's snapshot re-read after the reload
(FR-012 of feature 005, restated).

## §7 (replacement for the sales kind) — pending-cart contract

The sales kind leaves the `{kind, ingredient_id, fields}` pending-entry
mechanism. In its place:

> After **every** change to the sales cart (tap, `cart-inc`, `cart-dec`,
> `cart-remove`, `cart-clear`, payment-method change) the page writes
> `{lines: [{recipe_id, name, price_cents, plates}], payment_method}` to
> `sessionStorage` under `crepos-cart:/sales`; when the cart becomes empty the
> entry is deleted. On page load the entry is read and the cart is rebuilt from
> the stored snapshot **without** requiring the dish's button to exist (a dish
> deleted while the order waited keeps its line; recording is then refused
> server-side with the existing refusal naming the dish). A successful
> `POST /api/sales` and a `cart-clear` both delete the entry, so a recorded or
> cleared order is never restored (FR-011 scenario 4). An entry that fails to
> parse, or whose `plates` is not a whole number ≥ 1, is discarded on read.
> A non-empty restored cart states in the form's `role="status"` region that
> the pending order was recovered.

`sessionStorage` lifetime is the requirement's lifetime: survives reload and
the expired-session sign-in round-trip, dies with the browser tab (FR-008,
FR-011). The §7 envelope keeps its existing behavior for every other form
kind; the sales branch of the refill (`refillCart`, the `entry.kind ===
"sales"` path, and the 401 `savePending` for `form.sales`) is deleted with this
change — no second store of the pending order survives.
