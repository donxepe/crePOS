# Design

## Context

See proposal.md — Why. The revenue ledger already exists and is complete:
settlement (`services/orders.py::settle_order`) writes a `Sale` per paid
order carrying `total_cents` (Σ line totals − Σ comp amounts, computed by
`charged_total_cents`, never stored on the order), and the legacy counter
path pins its own `SaleLine`s. `ix_sale_created_at` already indexes the
window read. What is missing is only a reader.

Constraints that shape the design:

- `contracts/http-api.md` lives in frozen Spec Kit history (`specs/001…`)
  and its four-section `period` payload guarantee (conformance #1) is
  cited by `services/summaries.py` as the reason it answers "and nothing
  else". The frozen contract may not be revised, and the period payload may
  not grow a fifth section.
- Comps are events, not line mutations: `OrderEvent` carries
  `comp_order_line_id` (null = whole order) and `comp_amount_cents`; the
  service refuses any comp beyond the scope's un-comped remainder, so a
  line-scoped comp never exceeds its line's charge.
- The reports page's identity rule (SC-002): the page renders the same
  service functions the API answers with; no figure is computed in a route
  or a template.

## Goals / Non-Goals

**Goals:** one `sales_summary` service function; one endpoint; one reports-page
section; the reconciliation identity enforced by construction and tested.

**Non-goals:** no change to `period_summary`, the period endpoint, the sales
list endpoint, the `/sales` page, the order lifecycle, or any schema. No new
access gate (the page keeps `require_session`, any signed-in user, as today).
No per-clerk or per-user revenue breakdown — the ask is the kitchen's money,
not the staff's.

## Decisions

### D1: A new service function in `services/sales.py`, not `services/summaries.py`

`sales_summary(session, from_at, to_at)` joins `services/sales.py`, the read
and render half of the sale record — revenue is a question about sales, and
`sale_row`/`list_sales` already own the window grammar and the money
renderers. `services/summaries.py` stays exactly the frozen contract's four
sections; its docstring's "and nothing else" remains true without amendment.
Alternative considered: a fifth section on `period_summary` — rejected, it
would silently break the conformance #1 guarantee the frozen contract makes.

### D2: Window = `Sale.created_at`, both recording paths ride on it

Every revenue row is a `Sale`; windowing by `sale.created_at` (inclusive
bounds, open bounds, `parse_window_bound` at the HTTP layer — the same rule
`list_sales` already uses) covers settled orders and legacy counter sales
alike, with no second clock to reconcile. The index already exists.

### D3: Per-dish figures merge the two paths by dish name, comps netted by scope

One query per path, merged in Python keyed by `Recipe.name` (the same
grouping key `_production_by_dish` uses, so a dish reads as one name
everywhere):

- legacy path: `SaleLine` rows of sales in the window (no comps exist on
  this path — comps are an order-lifecycle concept);
- settled path: `OrderLine` rows of the orders those sales settled, joined
  through `Sale.order_id`.

A line-scoped comp (`comp_order_line_id` set) reduces the dish that line
belongs to. A whole-order comp (`comp_order_line_id` null) is unattributable
to any dish, so it is reported as its own deduction figure
(`order_level_comp`). The identity then holds by construction:
`total_revenue = Σ dish revenue − order_level_comp`, because
`Sale.total_cents = Σ line totals − Σ line comps − Σ order comps` and dish
revenue nets exactly the line comps. The service guarantees comps never
exceed a scope's remainder, so no dish row goes negative. Alternative
considered: absorbing whole-order comps pro-rata into dishes — rejected, it
would invent a split the ledger never recorded and break the "figures are
snapshots" rule.

### D4: Breakdowns are fixed-key, zero-filled

`by_payment_method` lists all four `PaymentMethod` values and `by_channel`
lists the three `OrderChannel` values plus `unattributed` (sales whose
`order_id` is null — the legacy counter path), each zero-filled when unused.
Fixed keys keep the template and clients free of "key missing" branches and
make "sums to the total" checkable without special cases.

### D5: Endpoint `GET /api/summaries/sales`, page section reads the same call

The endpoint sits on the existing `/api/summaries` router next to `/period`,
with the same `current_user` dependency and the same bound-parsing block
(copied shape, not shared mutation). The reports route calls
`sales_summary` once and passes the result to the template; the template
grows a "Sales & revenue" section between the period summary and the stock
value. Page and endpoint cannot disagree because they are the same function
over the same window — the SC-002 pattern the page already runs on.

### D6: Money renders through the existing renderers

`format_cents` for every money figure and `format_plates` for plate counts —
the 2 dp / 3 dp decimal strings the rest of the report uses (research R3).
No float arithmetic anywhere; the figures are sums of already-stored
integers.

## Risks / Trade-offs

- **Two-path merge is the delicate part.** The settled path must join
  through `Sale.order_id` and must not double-count a legacy sale's lines
  (settlement sales carry no `SaleLine`s — `services/sales.py` says so — but
  a test must pin it, since the merge's correctness rests on that
  invariant). Mitigation: a reconciliation test asserting the identity on a
  ledger containing both paths, comps of both scopes, and a fully comped
  order.
- **`unattributed` may surprise.** An owner reading "unattributed" for
  counter sales predating orders could misread it as missing data. The
  section labels it as sales with no recorded order, and the count stays
  correct either way.
- **No refund/void concept exists.** A cancelled order never wrote a `Sale`,
  so the ledger has no negative rows; the report does not invent one. If
  refunds ever ship, this capability grows a requirement — noted, not built.