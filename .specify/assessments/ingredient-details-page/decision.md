# Decision: Ingredient details page (movements + display unit)

- **Slug**: ingredient-details-page
- **Decided**: 2026-11-30
- **Verdict**: go
- **Artifacts reviewed**: intake.md | research.md | problem.md | concept.md

## Scorecard

| Criterion | Rating | Justification |
|-----------|--------|---------------|
| Problem validity | adequate | Residual gap is real but soft: the worst case (always-open histories) was already fixed by shipped R6 collapse behavior, so today's pain is cosmetic density on low-stock items plus a concrete usability hole — the full ledger is only reachable as raw JSON in a browser tab. |
| Evidence strength | adequate | Internal facts are abundant and high-confidence (code, page contract, 25-test suite, R6 prior decision, scale ceiling); demand rests on one owner statement with zero usage data, explicitly flagged as such. The recommendation leans only on strongly-evidenced cost/risk facts, not on unverified demand claims. |
| Value vs. inaction | adequate | Building narrowly beats doing nothing: full-ledger consultation gets an HTML surface, per-row footprint shrinks, and page growth slows — but the cost of delay is cosmetic with no correctness or availability loss, so the margin is modest. |
| Feasibility / appetite | strong | Option B clones the proven `/recipes/{id}` pattern (shell, unknown-id page, forms posting to existing endpoints); days-scale to under one sprint; additive only — amends nothing pinned in `contracts/pages.md` or `test_stock_overview.py`. |
| Strategic fit | strong | Matches constitution Principle I (boring proven design; YAGNI enforced by the explicit out-of-scope list), stays additive so pinned contracts are untouched (Principle IV clean cutover applies only to the small display-unit relocation, migrating call sites in the same change), and is squarely test-first/integration-testable (Principles II–III). |
| Risk posture | adequate | Key risks identified and contained: scope creep (out-of-scope list), display-unit hook churn (bounded, test-pinned), hidden read-API need (flagged as plan-time assumption to validate against the existing `before=` cursor ledger endpoint). The largest risk — building on an owner impression without usage data — is mitigated by option cheapness and reversibility, not eliminated. |

## Verdict & Rationale

**Go**, with Option B from `concept.md` (additive details page). It satisfies every requirement of the go bar: problem validity is adequate+, evidence strength is adequate+ (no criterion rests on an unknown score), and a recommended option exists. The decisive logic: among the three shaped options, only B meets the problem's core new goal — consulting one ingredient's full movement ledger and display preference in one place — without amending contract-pinned behavior or pinned acceptance tests (R6 shipped history behavior, FR-012/US2-AS4, `contracts/pages.md` §4). Option A fails that goal outright; Option C buys a bigger density win that the goals do not require while rewriting pinned acceptance against the weakest evidence of the three. Honest caveat acknowledged: there is no production usage signal (local DB: 1 ingredient, 0 movements) and the scroll-length baseline has never been measured — so this is a go on low-cost, additive work for the owner's stated bar, not on observed behavior. The handoff below front-loads the two demand-side confirmations (owner wants an HTML ledger; display-unit relocation is unnoticeable) precisely because that evidence gap exists.

## If go — Handoff to `/speckit.specify`

- **Problem**: Per-ingredient movement ledgers and the display-unit control are scattered across `/stock` (per-row form + a "…and N older movements" link that opens raw JSON), so an ingredient's full history cannot be consulted in one place without navigating or reading an API response, and page density grows with catalog size toward the ~200-item ceiling.
- **Chosen approach**: Option B — additive ingredient details page modeled on the recipe pages: new GET route (shell, unknown-id page, forms posting to existing API endpoints), full movement ledger backed by the existing `GET /api/ingredients/{id}/movements` (`before=` cursor + `limit`) pagination, display-unit form relocated there; reachable from each stock table row. `/stock` keeps shipped R6 history behavior and FR-012 confirmation untouched.
- **In scope / out of scope**:
  - In: one new HTML route + template on the recipe-page pattern; contract additions in `contracts/pages.md`; additive integration tests (test-first per constitution); display-unit form relocation off `/stock` rows with all call-site/test migration in the same change; inherited obligations (one stylesheet, one deferred script, nav, message region, p95 ≤ 500 ms at ten staff sessions).
  - Out: moving in-page history off `/stock` (R6 preserved as-is); any FR-012 / US2 acceptance change; minimum edit, price history, or low-stock status on the details page (beyond movements + display unit); bookkeeping-semantics changes (display unit writes no movement); multi-location; performance engineering beyond the inherited gate.
- **Success metrics**: (1) SC-001 remains met — any ingredient's balance readable in one screen < 10 s after the change; (2) stock-list vertical height at ~200 seeded ingredients measured before and after (baseline currently *unmeasured* — capture it before work); (3) history rows between entry forms unchanged (0 for at-minimum items); (4) full-ledger consultation has an HTML surface replacing the raw-JSON link; (5) owner satisfaction with "efficient but pleasant" page feel (the sole customer bar).
- **Carried-forward open questions**:
  - Confirm early: owner reconciliation genuinely wants an HTML full-ledger surface rather than the raw JSON link — this assumption underwrites Option B's main new value.
  - Confirm with owner: removing the display-unit form from every `/stock` row is unnoticeable (low-frequency operation).
  - Validate in plan: the existing ledger query shape backs an HTML page without new read APIs; if not, one modest addition only.
  - Treat consistency with recipe-page conventions (shell, unknown-id page, direct-to-API forms) as a requirement, per concept.md assumption 1.
  - Capture the baseline scroll-length measurement before implementation so "verifiably cheaper than status quo" can be proven after the fact.
