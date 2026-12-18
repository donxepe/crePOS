# Proposal

## Why

The reports page answers "what did it cost to run the kitchen" — dish costs,
waste, movement totals, stock value — but says nothing about "what came in".
Every peso the kitchen charged is already recorded: settlement writes a `Sale`
per paid order (`Sale.total_cents` = Σ line totals − Σ comp amounts, snapshotted
at write time, INV-5), and the legacy counter path pins its own `SaleLine`s.
An owner opening `/reports` today cannot see revenue, cannot attribute it by
payment method or channel, and cannot see which dishes earned it — the money
side of the ledger exists, the report just never reads it.

## What Changes

- New capability `sales-reports`: a period sales-and-revenue report over the
  `Sale` ledger — total revenue and sale count for a window, broken down by
  payment method and by order channel (legacy counter sales with no order are
  reported as unattributed), plus per-dish revenue merging both recording
  paths (settled orders' lines and legacy `SaleLine`s) with line-level comps
  netted against their dish and whole-order comps kept as a separate
  deduction so the figures always reconcile to `Σ Sale.total_cents`.
- New endpoint `GET /api/summaries/sales?from&to` — the same window grammar
  as `GET /api/summaries/period` (inclusive UTC bounds through
  `parse_window_bound`, open bounds, 400 envelope naming the field), same
  auth as every other report read. The frozen period payload is untouched:
  `contracts/http-api.md` is frozen Spec Kit history and its four-section
  guarantee stands, so the sales figures live in their own endpoint and a new
  service function in `services/sales.py`, never a fifth section on
  `period_summary`.
- The `/reports` page grows a "Sales & revenue" section reading the same
  service function the endpoint uses, so page and API cannot disagree
  (SC-002 pattern). No new access gate: the page keeps today's
  `require_session`, any signed-in user sees what any signed-in user sees.
- No schema change: every figure reads existing `sale`, `sale_line`,
  `order_line`, `order_event` and `order` rows; `ix_sale_created_at` already
  indexes the window read.

## Capabilities

### New Capabilities
- `sales-reports`: the period sales-and-revenue report — what the ledger
  charges say about revenue for a window, on the API and on the reports page.

### Modified Capabilities

(none — the frozen period-summary contract, the order lifecycle, and the
sales record's read endpoints are all unchanged; this capability only reads
what they already write.)