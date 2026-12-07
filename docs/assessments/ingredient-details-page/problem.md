# Problem Definition: Ingredient details page (movements + display unit)

- **Slug**: ingredient-details-page
- **Created**: 2026-11-30
- **Inputs used**: intake.md | research.md

## Problem Statement

Kitchen staff report that the stock overview has become a long, visually busy scroll: every ingredient interleaves its movement history and display-unit control with entry forms, so checking balances, entering movements, and reviewing history compete for one page. At the app's scale ceiling (~200 ingredients, 10 staff sessions) this degrades at-a-glance readability — though research shows the worst case (always-open histories) was already mitigated by shipped collapse behavior, so today's residual pain is primarily cosmetic density on low-stock items and anyone auditing an ingredient's full ledger, not functional loss.

## Affected Users & Stakeholders

- **Users**: app owner / dark-kitchen operator — raised the idea; reconciles stock and sets the "efficient but pleasant" bar for the whole tool.
- **Users**: cooks at the pass — documented in spec 003 research (R6) to scroll through inline history to reach the next item's receipt form; today only affected while an item is below minimum, since histories open only then.
- **Stakeholders**: app owner (same person as first user) — sole funder and decision-maker; single-location internal tool with no external customer or market pressure, so owner satisfaction is the only acceptance bar. [source: intake.md; research.md "Market & Context"]

## Goals

- The stock overview keeps its at-a-glance character: any ingredient's balance readable in one screen within ten seconds (SC-001), as the item list grows toward ~200 items.
- An individual ingredient's movement history and display preference can be consulted without navigating the full stock list, for whoever needs it (owner reconciliation vs. cook at the pass).
- Visual density of the stock page stops scaling one-for-one with ingredient count — entry forms are not separated from each other by inline history panels except where an item actively needs attention.
- The improvement is verifiably cheaper to use than the status quo, justifying amendment of a contract-pinned page and its 25-test integration suite (the cost side of this decision).

## Non-Goals

- No change to bookkeeping semantics: display unit remains a rendering preference that writes no movement; movements remain the single source of stock truth.
- No multi-location support — the tool stays single-location. [source: research.md "Market & Context"]
- No new accounting/reporting features (costs, COGS, purchase orders) — only what the stock-overview experience itself needs.
- No performance engineering beyond inheriting the existing p95 ≤ 500 ms gate for ten staff sessions; a denser page must not break it, but speed is not the objective.

## Success Metrics

- **Balance check time on the stock page**: any ingredient read in <10 s on one screen — baseline: met today by the top balance table (SC-001); must remain met after any change. [source: spec 003 SC-001]
- **Scroll length of the stock list at ceiling**: vertical height (viewport-heights) of the ingredient list rendered with ~200 seeded ingredients — baseline: *not measured* (local `kitchen.db` has 1 ingredient, 0 movements; a demo-seed measurement is needed before and after).
- **History rows between entry forms**: count of inline history rows a cook passes while entering movements for consecutive items — baseline: 0 on at-minimum items (R6 shipped behavior), up to ~20 per below-minimum item.
- **Full-ledger consultation**: time/effort to review one ingredient's complete movement history — baseline: qualitative friction; the "…and N older movement(s)" link opens raw JSON in a browser today, no HTML surface exists (labelled qualitative — no timer data).
- **Owner satisfaction with page feel**: "efficient but pleasant" — qualitative, explicitly the owner's stated bar and the only customer bar.

## Cost of Inaction

Low and cosmetic: SC-001 stays met by the balance table at the top of `/stock`, low items first, and R6's collapse already removed the worst scroll case (histories open only for below-minimum items). If nothing is built, the stock page keeps growing monotonically with ingredient count toward the ~200-item ceiling; inline histories and display-unit controls keep interleaving with entry forms on every low-stock item; and the full movement ledger remains reachable only as raw JSON, so owner reconciliation means exporting or scrolling an API response. No correctness, data-integrity, or availability cost accrues from delay — this is a readability/usability debt that compounds slowly with catalog size, not a live incident. [source: research.md "Evidence Against the Idea", "Market & Context"]

## Open Questions

- [NEEDS CLARIFICATION: should any movement history stay inline on the stock overview — at least for below-minimum items, which today are the only ones rendered open — or move entirely off the page? This decides whether the shipped R6 behavior is preserved, amended, or reverted.]
- [NEEDS CLARIFICATION: what else belongs with a single ingredient's detail (price history, minimum edit, low-stock status) — and does FR-012's pinned behavior "after an entry, the page shows the stored balance and the movement's history row" stay on `/stock` or move with the history? Moving it rewrites pinned acceptance tests, not just markup.]
- [NEEDS CLARIFICATION: who actually consults movement history in the running kitchen (owner reconciliation vs. cook at the pass)? The roles have opposite needs — full ledger in one place vs. zero history between forms — and no usage data exists to say which dominates.]
- [NEEDS CLARIFICATION: is there any real-kitchen evidence of the long scroll (movement volume, complaints, screen recordings) before committing? Local data shows 1 ingredient / 0 movements, so today's pain is an impression from the owner, not an observed behavior.]
- [NEEDS CLARIFICATION: should a new per-ingredient surface follow the established recipe-page conventions (shell, unknown-id page, forms posting to existing API endpoints) rather than introducing new patterns — i.e., consistency-with-existing is a requirement or merely a suggestion?]
