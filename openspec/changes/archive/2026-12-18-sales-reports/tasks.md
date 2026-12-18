# Tasks

## 1. Sales summary service — totals and breakdowns

- [x] 1.1 RED: add failing unit tests for `sales_summary` in `services/sales.py`: total revenue and sale count for a window (settled orders plus legacy counter sales, windowed by `sale.created_at`); every payment method listed with zero when unused; channel breakdown with `unattributed` for sales whose `order_id` is null; per-method and per-channel figures each summing to the total; an empty window answering zeros and empty breakdowns; a price change after the fact leaving the window's figures unchanged; verify the new tests fail against current code.
- [x] 1.2 GREEN: implement `sales_summary`'s totals and breakdowns as SQL-grouped reads over the `sale` table (fixed keys, zero-filled, `format_cents` rendering, no float), leaving `services/summaries.py` untouched; verify the new tests pass and the full suite is green.

## 2. Per-dish revenue and the reconciliation identity

- [x] 2.1 RED: add failing unit tests for the per-dish section: a dish sold by both a settled order and a legacy counter sale showing merged plates and net revenue; a line-scoped comp reducing only its dish; a whole-order comp reported as its own deduction figure; the identity `total = Σ dish revenue − whole-order deduction` holding on a ledger mixing both paths, both comp scopes, and a fully comped order; no dish figure negative; rows ordered by revenue desc with dish name as tie-break; verify the tests fail.
- [x] 2.2 GREEN: implement the per-dish merge (settled orders' lines via `Sale.order_id`, legacy `SaleLine`s, comps netted by `OrderEvent` scope) so the identity holds by construction; verify the unit tests pass and the full suite is green.

## 3. Sales endpoint

- [x] 3.1 RED: add failing contract tests for `GET /api/summaries/sales?from&to`: the payload shape (totals, breakdowns, per-dish rows, whole-order deduction); inclusive bounds and open bounds through the shared bound parser; an unreadable bound refused with the 400 envelope naming the field; an anonymous caller refused with the standard unauthorized envelope; the same window answering identical figures to what the service returns; verify the tests fail.
- [x] 3.2 GREEN: implement the endpoint on the existing summaries router as a thin adapter over `sales_summary` with the same `current_user` dependency and bound-parsing shape as `/period`; verify the contract tests pass and the full suite is green.

## 4. Reports page section

- [x] 4.1 RED: add failing integration tests through the UI surface: the reports page shows a sales-and-revenue section whose figures equal what the endpoint answers for the same window (page = API); the quick-window picker re-renders the section for the chosen window; a signed-in clerk and an anonymous visitor experience the page exactly as before (no new gate); verify the tests fail.
- [x] 4.2 GREEN: add the section to the reports route and template, reading `sales_summary` once and rendering no figure of its own; verify the new tests pass and the full suite is green.

## 5. Docs and integration checks

- [x] 5.1 Update `docs/user-guide.md` with the sales-and-revenue section of the reports page (totals, payment-method and channel breakdowns including unattributed legacy sales, per-dish revenue, comps handling) and add the changelog entry; verify both documents describe the shipped behavior and no older claim contradicts it.
- [x] 5.2 Run `mise run test` and `mise run lint`; confirm both exit 0, no schema change and no new runtime dependency were introduced, the frozen period payload is byte-identical to before this change, and every behavior named in the delta spec has a test at the surface its user uses; verify the commands exit 0.