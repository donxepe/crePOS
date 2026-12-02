# Concept: Ingredient details page (movements + display unit)

- **Slug**: ingredient-details-page
- **Created**: 2026-11-30
- **Recommended option**: B — Additive details page

## Options

### Option A — Do nothing (status quo, optional micro-tuning)
- **Sketch**: The stock overview stays exactly as shipped: balance table on top, per-item entry forms, movement history open only for below-minimum items (the R6 behavior), and the "…and N older movement(s)" link opening raw JSON. At most, a one-line tuning of what stays inline (e.g., fewer than 20 rows for low-stock items). No new route, no contract change.
- **Appetite**: small — hours, or zero.
- **Trade-offs**: Wins: zero migration cost, zero test churn, keeps the actionable low-stock history visible at a glance (SC-001/FR-009 stay intact by definition). Sacrifices: nothing from the stated goals is met — per-ingredient full-ledger consultation stays raw JSON in a browser tab, the display-unit control stays interleaved on every item row, and page length keeps scaling with ingredient count toward the ~200-item ceiling. Risk: essentially none; it is also the evidence-faithful position, since local data shows 1 ingredient / 0 movements and no production usage signal exists.
- **Rabbit holes**: "micro-tuning" invites endless variants (how many inline rows? who sees them?) — the honest version of this option is either truly nothing or exactly one small decision.

### Option B — Additive details page (recommended)
- **Sketch**: A new ingredient details page modeled on the recipe pages: full movement ledger with the existing before-cursor pagination, plus the display-unit control, reachable from each stock table row via a link. The stock overview keeps its shipped history behavior untouched; only the low-frequency display-unit form leaves the item rows (and optionally the per-item "ledger" affordance becomes the details-page link). After an entry on `/stock`, FR-012's "stored balance + history row" confirmation stays exactly where it is.
- **Appetite**: small to medium — a single new route cloning a proven in-house pattern (shell, unknown-id page, forms posting to existing API endpoints) is days-scale work; the display-unit relocation touches pinned hooks and a few tests, keeping it under one sprint. Marked uncertain: no estimate exists for the new route's contract additions.
- **Trade-offs**: Wins: directly meets goal 2 (consult an ingredient's history and display preference without navigating the full list) and turns the raw-JSON ledger into an HTML surface (success metric "full-ledger consultation"); trims per-item footprint on every row; zero amendment to the pinned in-page history behavior or FR-012, so the contract-pinned page and 25-test suite need only small additive edits. Sacrifices: the core "visually busy" complaint is only partially addressed — open panels on below-minimum items remain (they are the rows a cook must act on at a glance), and the page still grows with item count, just more slowly. Risk: low; the pattern being cloned (`/recipes/{id}`) exists and is test-pinned as precedent.
- **Rabbit holes**: scope creep of "what else belongs on the details page" (minimum edit, price history, low-stock status — all beyond the stated ask); whether the display-unit move changes any pinned hook in `contracts/pages.md` §4 or `test_stock_overview.py` more than expected; a hidden need for new read APIs if the ledger query shape doesn't fit the recipe-page convention.

### Option C — Full separation (history off `/stock` entirely)
- **Sketch**: The stock overview becomes balances + entry forms only. All movement history and display controls move to the ingredient details page: a cook at the pass passes zero history rows between forms, and owner reconciliation happens per-ingredient on the details page. This amends the shipped R6 decision (histories open below minimum), FR-012/US2-AS4 ("history row appears on `/stock` after entry"), the contract-pinned markup hooks, and a large slice of the 25-test integration suite — in one change.
- **Appetite**: medium — weeks-scale: multiple pinned acceptance behaviors are rewritten simultaneously, so it is a full spec-amendment cycle rather than an additive page. Marked uncertain: the test-suite rewrite size (684-line file) is bounded but not measured.
- **Trade-offs**: Wins: largest density win; cleanest mental model (one ingredient = one page, stock list = pure overview). Sacrifices: actionable low-stock history goes behind an extra navigation step, in tension with SC-001 and FR-009; it rewrites contract-pinned acceptance for a density benefit; and it commits to the "cook never needs inline history" assumption with no usage data supporting it — the two roles (owner reconciliation vs. cook at pass) have opposite needs and today's pain is an owner impression, not observed behavior. Risk: highest of the three against the weakest evidence.
- **Rabbit holes**: the FR-012 rewrite cascade (what confirmation does `/stock` show after an entry once history lives elsewhere?); re-deciding how below-minimum items stay actionable at a glance; discovering mid-build that real kitchens are dominated by one role or the other — with no usage data to check against.

## Recommendation

**Option B.** It is the only option that meets the problem's second stated goal — an ingredient's movement history and display preference consultable in one place — while keeping migration cost where the evidence says it should stay: additive, not contract-rewriting. The problem statement makes the cost side of this decision explicit ("verifiably cheaper to use than the status quo, justifying amendment of a contract-pinned page"), and Option B needs no such justification because it amends nothing pinned; its only changes are one new route on a proven pattern and relocating a rendering-only control. The full-ledger success metric (today: raw JSON in a browser) is met outright. Option C's bigger density win buys nothing the goals require — SC-001 stays met by the balance table under either, and no evidence distinguishes which role dominates history consultation — so it should be revisited only if usage data later shows cooks needing history off-page. Option A fails goal 2 entirely.

## Out of Scope (for the recommended option)

- Moving in-page movement history off `/stock`: R6's shipped behavior (panel open only for below-minimum items, collapsed otherwise) is preserved as-is — inherited from non-goals plus Option C's core idea, explicitly excluded here.
- Any change to FR-012 / US2 acceptance: after an entry on `/stock`, the stored balance and the movement's history row still appear there.
- Bookkeeping-semantics changes: display unit remains a rendering preference that writes no movement; movements remain the single source of stock truth (inherited non-goal).
- New accounting/reporting features — costs, COGS, purchase orders — and anything else on the details page beyond movements + display unit (minimum edit, price history, low-stock status are excluded until separately assessed) (inherited non-goal).
- Multi-location support (inherited non-goal).
- Performance engineering beyond inheriting the existing p95 ≤ 500 ms gate for ten staff sessions; speed is not the objective (inherited non-goal).

## Assumptions to Validate

- Consistency with the existing recipe-page conventions (shell, unknown-id page, forms posting to existing API endpoints) is a requirement for the new route, not merely a preference — this resolves problem.md open question 5 and keeps Option B's appetite at small.
- The existing ledger query (`GET /api/ingredients/{id}/movements` with `before=` cursor + `limit`) can back an HTML page without new read APIs; if it cannot, the route needs one modest addition, not a redesign.
- Removing the display-unit form from every `/stock` item row is unnoticeable to staff (low-frequency operation) — confirm with the owner, whose satisfaction is the only acceptance bar.
- Owner reconciliation genuinely wants an HTML full-ledger surface rather than the raw JSON link (qualitative; no timer data exists — this assumption underwrites the main new value of Option B).
- The p95 ≤ 500 ms gate holds on the new route at ten staff sessions (inherited obligation, not a goal — verified during plan/implement, expected trivial since the page reuses `list_stock` plus the existing ledger query).
