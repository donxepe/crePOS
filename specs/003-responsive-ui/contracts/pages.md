# Phase 1 Contract: Staff Pages

The interface this feature changes is the browser surface, so the contract it must hold is
a page contract, not an endpoint contract. The JSON API contract is
[`specs/001-dark-kitchen-management/contracts/http-api.md`](../../001-dark-kitchen-management/contracts/http-api.md)
and is **not modified by this feature**: same routes, same payloads, same envelope, same
Origin rule, same cookie attributes. Everything below is additive to it.

## 1. Page routes

| Route | Session required | Anonymous request | Response |
|---|---|---|---|
| `GET /` | optional | renders normally | landing page: links, currency, signed-in name when a session exists, count of items below minimum, backup placeholder |
| `GET /signin` | no | renders normally | sign-in page; accepts `?next=<absolute path>` (§3) |
| `GET /stock` | yes | `Accept` includes `text/html` → `303` to `/signin?next=/stock`; otherwise `401` `UNAUTHORIZED` envelope | stock page |
| `GET /recipes` | yes | as above, `next=/recipes` | recipe catalogue |
| `GET /recipes/{id}` | yes | as above, `next=/recipes/{id}`; unknown id → page states the dish is unknown | recipe editor |
| `GET /production` | yes | as above, `next=/production` | production page |
| `GET /reports` | yes | as above, `next=/reports` (query string preserved) | reports page |
| `GET /ingredients/{ingredient_id}` | yes | as above, `next=/ingredients/{ingredient_id}`; unknown id → shared unknown-item page (`Accept` includes `text/html`) or `404` `NOT_FOUND` envelope (other Accepts) | ingredient details page |

`GET /static/app.css` and `GET /static/app.js` need no session and are cacheable.

`GET /ingredients/{id}` takes a `before` cursor: `?before=<positive integer movement id>` names the last movement already shown, and the page renders strictly older movements. Absent ⇒ newest page. A malformed value (non-numeric, ≤ 0) degrades to the newest page rather than erroring: rendered links only ever contain valid ids, and a consult-only ledger must never dead-end on a hand-typed URL. The API endpoint's strict `VALIDATION_ERROR` response is untouched (different surface).

The `Accept` negotiation is the whole change to auth behaviour (research R2): a request
that does not ask for HTML — including every API client and every existing test request,
which send no `Accept` header — keeps receiving the `401` envelope exactly as
`http-api.md §Auth` documents it. The Origin guard is untouched and still applies to every
`POST`/`PUT`/`PATCH`/`DELETE`, including the sign-in post.

## 2. Every page's shared shell

| Element | Contract |
|---|---|
| `meta name="viewport"` | `width=device-width, initial-scale=1` (already present; required on all five pages) |
| `meta name="theme-color"` + `color-scheme` | declares support for a light and a dark device theme |
| Stylesheet | exactly one link: `/static/app.css`; no page may inline a `<style>` block |
| Script | exactly one script: `/static/app.js`, `defer` |
| Header | product name, the four destinations, the current page marked with `aria-current="page"`, the signed-in display name, and a sign-out control |
| Message region | one element per page with `role="status"` that carries success and failure text |
| Heading order | one `<h1>` per page, no skipped level |
| Page title | `<page> — crePOS`, matching the today's titles |

## 3. Sign-in page contract

| Item | Contract |
|---|---|
| Fields | exactly two: `login_name` (text) and `password` (`type="password"`, `autocomplete="current-password"`), plus one submit control |
| Request | `POST /auth/login` with `content-type: application/json` and the browser-supplied `Origin`; body `{"login_name": …, "password": …}` |
| Success | `200` with `{"user": {id, login_name, display_name}}` and the session cookie → navigate to `next`, default `/` |
| Failure | `401` → the page states "Login name or password is not recognised." (the endpoint's message, unaltered), keeps the typed `login_name`, focus returns to the password field, and the page remains at `GET /signin` |
| `next` | absolute path only (§ below); an absolute or protocol-relative URL is ignored and `/` is used |
| Sign-out | `POST /auth/logout` (`204`), then navigate to `/signin` |

`next` acceptance rule — the value must begin with a single `/`, must not begin with `//`,
must contain no scheme or authority, and must not be `/signin`. This is the redirect's
guard against an open-redirect (research R3).

## 4. Markup hooks the pages expose

The rewrite keeps these hooks identical in meaning — the existing integration tests parse
them, and the stylesheet styles them. `data-label` is the only new attribute, and it is
presentation-only.

| Page | Hook | Meaning |
|---|---|---|
| stock | `tr.stock-row` (+ `is-low` on the row), `td.name`, `td.quantity`, `td.minimum`, `td.status`, `.badge.low` / `.badge.ok` | one balance row per ingredient, low items first |
| stock | `form.movement-picker[data-kind="movement"]` with a nameless `.ingredient-picker` (options carry `data-unit`) and a `.movement-type-picker` (`receipts`, `waste`, `corrections`), plus `.movement-fields[data-type]` groups whose input names are exactly that endpoint's fields | one movement card, not one per ingredient: `app.js` builds `POST /api/ingredients/{id}/{kind}` from the chosen ingredient and kind, so the page still writes through the API and never a page-only route |
| stock | `form.edit-picker[data-method="PATCH"][data-kind="edit"]` with a nameless `.ingredient-picker` (options carry `data-min`) carrying only `input[name=min_stock_quantity]` | the reorder level is editable after the ingredient exists; `app.js` builds `PATCH /api/ingredients/{id}` from the chosen ingredient and fills the field with its stored minimum; a PATCH writes no movement |
| ingredient details | `form.display[action="/api/ingredients/{id}"][data-method="PATCH"][data-kind="display"]` carrying only `select[name=display_unit]` and `.display-status[role="status"]` | the preferred display unit (a sub-unit of the registered unit) is editable on the ingredient's details page — its sole home; a PATCH changes only rendering, writes no movement and moves no stock |
| stock | `form.new-ingredient[action="/api/ingredients"]` with `input[name=name]`, `select[name=unit_of_measure]`, `input[name=min_stock_quantity]` | ingredient creation from the page, posting to the API |
| stock | `<details>` (collapsed by default, **no** `open` attribute) containing `ol.history` with `li.movement[data-movement-id][data-type]`, each carrying `span.movement-item` (an `<a href="/ingredients/{id}">` naming the ingredient), `span.movement-type`, `span.movement-quantity`, `span.movement-cost`, `span.movement-user`, `time.movement-time`, `span.movement-ref` | the global movement log: the most recent 200 movements across all ingredients, newest-first; older movements are on the per-ingredient details pages (feature 007) |
| stock | text `"{n} item(s) on file, {m} item(s) below minimum"` | server-computed counts, never recomputed client-side |
| stock | `td.name` wraps the ingredient name in exactly one `<a href="/ingredients/{id}">` | one click from any stock row to its details page (FR-006); all other row markup unchanged |
| ingredient details | `article.item[data-ingredient-id]` wrapper; ledger rows with the same classes as `/stock`'s movement `<li>`s (`li.movement[data-movement-id][data-type]`, `span.movement-type`, `span.movement-quantity`, `span.movement-cost`, `span.movement-user`, `time.movement-time`, `span.movement-ref`) | shared row semantics, so the page and the shelf print identical figures (SC-003) |
| ingredient details | `.load-older` link (the only pagination control); its `href` is `/ingredients/{id}?before=<last shown id>` | paging affordance; present only when a further row exists, gone at the terminus (FR-002) |
| recipes | `tr.dish[data-recipe-id]`, `td.count`, `td.money`; `article.version.is-current[data-version]`; `form.recipe[action][data-method]`; `div.line` with `select[name=ingredient]` and `input[name=quantity]`; the picker's `optgroup[data-kind]` ∈ `ingredient`, `recipe` | catalogue, current version, editor, one row per line — a line may nest a dish, whose `<optgroup>` tells `app.js` to send `recipe_id` instead of `ingredient_id` (feature 004) |
| production | `form.production[action="/api/production"][data-method="POST"]`, `select[name=recipe_id][data-batch]`, `input[name=plates]`, `ul.shortfall`; `tr.balance-row[data-ingredient-id]`; `article.run[data-entry-id]` with `tr.run-line` cells and `a[href="/api/production"]` | run form, deduction preview, shortfall list, balances, recent runs |
| reports | `tr.dish-row[data-recipe-id]` with `td.money` and `td.negative`; `form.window[method=get][action=/reports]` with `input[name=from|to][type=date]`; preset links `/reports?from=…&to=…`; `tr.production-row[data-dish]`, `tr.waste-row[data-item]`, `div.figure[data-type]`, `tr.stock-value-row[data-item]`, `span.badge.unpriced`, `time.movement-time` | dish costs, window, period figures, stock value |
| sales | `tr.cart-line[data-recipe-id]` with `button.cart-dec` and `button.cart-inc` in its Plates cell — native `type="button"`s labelled `aria-label="Decrease plates of {name}"` / `"Increase plates of {name}"` | one row per pending line, emitted by `renderCart()` in first-tap order and never reordered by an edit; a stepper adjusts that line's plate count by ±1, and a decrease at 1 plate removes the line — no zero-plate row exists (008 FR-007) |
| sales | `button.cart-remove[type="button"][aria-label="Remove {name} from the order"]` in the row's Line total cell | removes exactly that line from the order; the remaining lines and `#sales-total` update at once (008 FR-002, FR-004) |
| sales | `button.cart-clear[type="button"][aria-label="Clear the whole order"]` in `form.sales` | empties the whole order and deletes its persisted entry (§7); never submits — with a reload restoring the order, this is the only way to discard it (008 FR-010, FR-011) |
| landing | `#backup-status` containing a paragraph (no empty child divs), the four destination links, the signed-in name, the low-stock count as a link to `/stock` | entry point |

Form actions and field names stay exactly the JSON endpoint's payload keys
(`test_stock_overview.py:206-220`, `test_recipes_ui.py`, `test_production_ui.py:163-169`).
A page never displays a figure it computed itself (FR-012).

The stock page prints balances, minima and movement quantities in each ingredient's
preferred display unit (`row.display_unit` / `move.display_unit`), which the server
renders from the stored minor-unit integer (`app.units.format_display_quantity`).
With no preference set these equal the registered unit, so the page reads exactly as
before; the movement and minimum-entry forms still take input in the ingredient's
fixed registered unit, because that is the unit the endpoints parse.

The sales cart's edit controls are native `<button>`s at the 44 px tap-target rule
(§5 Touch targets), keyboard-operable and labelled so a screen reader announces dish
and action (008 FR-012). `#sales-total` is recomputed on every edit from the same
whole-cents × whole-plates preview arithmetic (008 FR-004); the amount charged remains
the server's snapshot re-read after the reload (005 FR-012, restated).

## 5. Responsive and accessibility contract

| Item | Contract | Source |
|---|---|---|
| Smallest viewport | 360 px wide: no horizontal scrolling on any page, table or message; nothing clipped | FR-007, SC-001 |
| Breakpoint | one layout, restacked tables below ~700 px via `td::before` labels driven by `td[data-label]`; ≥ 700 px the same rows read as table columns | research R5 |
| Touch targets | inputs, selects and buttons ≥ 44 px in the tap dimension at phone width, with visible focus | FR-008, SC-006 |
| Numeric input | decimal fields keep `inputmode="decimal"`; plate counts stay `type="number" min="1"` | FR-008, research R13 |
| Contrast | ≥ 4.5:1 for body and label text in both a light and a dark theme | FR-019, SC-007 |
| Non-colour cues | `Low stock` / `Enough` text, the `is-low` class, the leading `-` on a negative margin | FR-019 |
| Text scaling | legible and non-overlapping at a 200 % browser text zoom | spec edge case |
| Without JavaScript | every figure, table, link and the sign-in page still render; only form submission and the stock filter need JS | plan Constraints |

## 6. Refusal display contract

Any non-2xx answer from a page's own request is shown in the page's `role="status"`
region: the endpoint's message verbatim plus every `details` line, including a
multi-ingredient `INSUFFICIENT_STOCK` list and a `MISSING_PRICE` ingredient name. The
message must be fully readable at 360 px and must state that nothing was recorded
(FR-015). A `401` on a submission is additionally answered with a link to
`/signin?next=<current path>` and the pending values preserved (§7) (FR-004).

While a submission is in flight the form's submit control is disabled and the message
region states the entry is being recorded; a refused answer re-enables the control with
the typed values kept and the message replaced by the refusal (FR-024).

## 7. Pending-entry contract

On a `401` from a form submission the page stores `{kind, ingredient_id, fields}` for that
page, shows the expired-session message, and links to sign-in. Reloading that page after a
successful sign-in refills the matching form from the stored values and clears the entry.
A successful submission clears any stored entry for that page.

A `401` on `form.sales` stores no `{kind, ingredient_id, fields}` entry: the cart entry
(`crepos-cart:/sales`, below) already holds the order at 401 time, so the ordinary
load-time restore is the recovery — no second store of the pending order exists. The
envelope above keeps its existing behavior for every other form kind.

After **every** change to the sales cart (tap, `cart-inc`, `cart-dec`, `cart-remove`,
`cart-clear`, payment-method change) the page writes
`{lines: [{recipe_id, name, price_cents, plates}], payment_method}` to `sessionStorage`
under `crepos-cart:/sales`; when the cart becomes empty the entry is deleted. On page
load the entry is read and the cart is rebuilt from the stored snapshot **without**
requiring the dish's button to exist (a dish deleted while the order waited keeps its
line; recording is then refused server-side with the existing refusal naming the dish).
A successful `POST /api/sales` and a `cart-clear` both delete the entry, so a recorded
or cleared order is never restored (008 FR-011 scenario 4). An entry that fails to
parse, or whose `plates` is not a whole number ≥ 1, is discarded on read. A non-empty
restored cart states in the form's `role="status"` region that the pending order was
recovered.

`sessionStorage` lifetime is the requirement's lifetime: survives reload and the
expired-session sign-in round-trip, dies with the browser tab (008 FR-008, FR-011).
The snapshot's `name`/`price_cents` are display-only values that never leave the
device — the posted payload stays `{lines: [{recipe_id, plates}], payment_method}`
(008 FR-009).

## 8. Unchanged guarantees

- Figures are the stored values: balances, movement quantities, costs, margins, totals are
  printed exactly as the services produce them, in the configured currency (spec 001
  exactness, FR-022, SC-010).
- Attribution: every movement and run names the staff member who entered it.
- The `HttpOnly` cookie stays unreadable by the page's own script; the script never
  handles credentials beyond posting the sign-in form.
- `GET /stock` stays under 500 ms p95 at 10 concurrent staff sessions
  (`tests/integration/test_performance.py:600-603`).

## 9. Ingredient details page contract (`GET /ingredients/{id}`)

| Item | Contract |
|---|---|
| Shell | exactly the shared shell (§2): viewport meta, one stylesheet `/static/app.css`, one deferred `/static/app.js`, marked nav, one `<h1>` (the ingredient name), page title `Ingredient — crePOS`, message region `role="status"` |
| Balance line | name + current stored balance as `get_ingredient_row` formats it (same string `/stock` prints for the row) — no computed figure appears on this page (FR-003/SC-002) |
| Ledger rows | each movement exactly as `movement_row` renders it today: type, signed quantity with sign cue, who entered it, when (local time), cost or price-unknown marker, source ref; newest first, 50 per page (`DETAILS_PAGE_SIZE = 50`) |
| Older affordance | single link **`Load older movements`** → `/ingredients/{id}?before=<id of last rendered row>` iff the probe fetch returned a further row; it disappears at the terminus — checked per fetch, never from a stored count (FR-002) |
| Empty ledger | `p.empty` naming the first action: record a movement for this ingredient in the shared card on `/stock`, with a link there (shared empty-state convention, FR-002) |
| Display form | one always-visible `<form class="display" action="/api/ingredients/{id}" data-method="PATCH" data-kind="display">`: select `name="display_unit"` whose options are the applicable sub-units of the ingredient's registered unit (same option set and order as the relocated `/stock` markup), selected option = stored `display_unit` (registered unit when unset), submit, and `.display-status[role="status"]` |
| Writes | no page-only write route (INV-1): the form is the only writer on this page and posts to the existing endpoint with body `{"display_unit": <str>}`; on refusal the status line carries the endpoint's message and the select keeps its previous value after reload |

## 10. Unknown-item page

The unknown-item page is a shared surface: an unknown id answers with a page that
states the item is unknown and links back, instead of a raw 404 (parity with
`GET /recipes/{id}`, which uses `recipe_unknown.html`).

| Item | Contract |
|---|---|
| Shell/nav | identical shell (§2), same navigation, title states the id is unknown |
| Body | states that ingredient `{id}` is not known; links back to `/stock` |
| Status | `404` for HTML requests on an unknown id; other Accepts get the standard `NOT_FOUND` envelope |
