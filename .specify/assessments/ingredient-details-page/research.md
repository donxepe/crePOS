# Idea Research: Ingredient details page (movements + display unit)

- **Slug**: ingredient-details-page
- **Created**: 2026-11-30
- **Evidence confidence (overall)**: medium

## Users & Demand

- The ask comes from the app owner, raised in chat on 2026-11-30: the stock page is "a long scroll that could be improved upon," the movement-history area is "visually busy," and the owner wants the UI to stay "efficient, but pleasant." This is a *stated* want; no tickets, interviews, or usage logs exist in the repo. — [source: `.specify/assessments/ingredient-details-page/intake.md` (captured user text)] (confidence: medium)
- There is **no observed-behavior signal**: the local `kitchen.db` contains 1 ingredient and 0 stock movements; the demo seed (`seed-demo`) loads 4 ingredients. Nothing in the repo shows a kitchen with enough volume for a long scroll to actually occur yet. — [source: `kitchen.db` queried 2026-11-30 (ingredient=1, stock_movement=0); `src/app/cli.py` DEMO_INGREDIENTS] (confidence: high for "no local data"; the absence of production data is itself a fact)
- The pain behind the idea *is* documented internally: spec 003 research R6 records that an always-open history "puts 20 movement rows between two entry forms, so on a phone a cook scrolls through history to reach the next item's receipt form." — [source: `specs/003-responsive-ui/research.md` R6] (confidence: high)
- That documented pain already has a shipped mitigation: T010/T011 changed the panel to `<details open>` **only** for below-minimum items, collapsed otherwise (git `517175c`, `23ddc8f`). Today's inline history is therefore busy *only* on low-stock items. — [source: `specs/003-responsive-ui/research.md` R6 decision; `src/app/ui/templates/stock.html` lines 212–213] (confidence: high)
- Scale ceiling for the affected screen: single location, ~10 staff accounts, <200 ingredients, <100 recipes. At that ceiling with histories collapsed, the scroll is bounded by a few hundred table rows plus per-item panels — long, but finite. — [source: `specs/001-dark-kitchen-management/plan.md` Scale/Scope; `specs/001-dark-kitchen-management/research.md` line 147] (confidence: high)

## Prior Art

- **Internal precedent for a per-entity details page exists and is proven**: `GET /recipes/{recipe_id}` — the recipe editor with its full version history underneath, same shell, unknown-id gets an HTML "unknown" page rather than a raw 404, forms post straight to API endpoints (INV-1). An ingredient details page could clone this shape exactly. — [source: `specs/003-responsive-ui/contracts/pages.md` §1; `src/app/ui/recipes.py`; `tests/integration/test_recipes_ui.py`] (confidence: high)
- **Internal prior decision on this exact problem**: R6 considered three alternatives for the history busy-ness — collapsed-everywhere, always-open, per-item server-side state. Collapsed-everywhere was explicitly rejected because it "loses the always-visible desktop history the user guide describes"; conditional open won. Moving history to a separate page is a *stronger* change than the rejected option. — [source: `specs/003-responsive-ui/research.md` R6 "Alternatives considered"] (confidence: high)
- A full-ledger access path already exists today: `GET /api/ingredients/{id}/movements` with `before=` cursor and `limit=` pagination, rendered by the same `movement_row` as every other surface. The stock page's "…and N older movement(s)" link points at it — currently opening raw JSON in a browser, not an HTML page. — [source: `src/app/api/ingredients.py` lines 447–503; `src/app/ui/templates/stock.html` line 228] (confidence: high)
- **No** single-ingredient HTML route and **no** `GET /api/ingredients/{id}` endpoint exist yet — only `PATCH /{id}` (writes display unit, minimum; no movement) and the movements sub-resource. A details page is a genuinely new route, not a rename of one. — [source: `src/app/api/ingredients.py` route list; `specs/003-responsive-ui/contracts/pages.md` §1 (route table has no ingredient page)] (confidence: high)
- No prior spec or decision document mentions an ingredient details page: grep across `specs/` and `.specify/memory/` found nothing. This idea has not been tried, scoped, or rejected in-project before. — [source: repo-wide grep 2026-11-30] (confidence: high)

## Market & Context

- This is a single-location internal tool (crepes dark kitchen); the pre-app status quo was manual stock tracking per spec 001's input ("build a dark kitchen management software … stock levels, managing costs, recipes"). There is no external market pressure; the bar is owner satisfaction and staff usability. — [source: `specs/001-dark-kitchen-management/spec.md` Input line] (confidence: high)
- Comparable commercial kitchen POS products (Lightspeed Restaurant, Square for Restaurants, Toast) present per-product detail pages with movement/purchase history — a common pattern in this category that would make the idea unexceptional if built. **[UNVERIFIED — no fetch performed; vendor doc hosts are not on the intake allowlist and no interactive confirmation was given.]** — [ASSUMPTION, general knowledge] (confidence: low)
- Cost of doing nothing is low: SC-001 ("check any ingredient in one screen under 10 seconds") is met by the balance table at the top of `/stock`, low items first; the R6 collapse already removed the worst scroll case. The idea's cost of delay is cosmetic, not functional. — [source: `specs/003-responsive-ui/spec.md` SC-001 / FR-004/FR-009; `specs/003-responsive-ui/research.md` R6] (confidence: medium)

## Data & Constraints

- The page prints the **20 newest** movements per item inline (`RECENT_MOVEMENTS = 20`, `src/app/ui/stock.py:53`); older ones are linked to the API ledger. So each item's inline footprint is bounded at ~20 rows regardless of history length — the long-scroll driver is *item count*, not history depth. — [source: `src/app/ui/stock.py`; `specs/003-responsive-ui/spec.md` FR-013] (confidence: high)
- The current layout is **contract-pinned and test-pinned**: `contracts/pages.md` §4 fixes `article.item[data-ingredient-id]`, `details` (+`open` only below minimum), `ol.history`, `li.movement[...]` hooks; `tests/integration/test_stock_overview.py` (684 lines, 25 tests) parses exactly those hooks and asserts every stored movement is printed with quantity/type/user/time. Relocating the history off-page means amending the page contract plus rewriting a large slice of that suite. — [source: `specs/003-responsive-ui/contracts/pages.md` §4; `tests/integration/test_stock_overview.py`] (confidence: high)
- FR-012 pins that after a successful entry the page "MUST show the stored balance and the movement's history row," and US2 acceptance scenario 4 asserts exactly this on `/stock`. A page where new entries appear *elsewhere* changes pinned acceptance behavior, not just markup. — [source: `specs/003-responsive-ui/spec.md` FR-012, US2 AS4] (confidence: high)
- The display-unit control writes no movement (`PATCH /api/ingredients/{id}` with only `display_unit`; "a rendering preference, not a movement") — low-risk, low-frequency to relocate to a details page without touching bookkeeping. — [source: `src/app/ui/templates/stock.html` lines 186–204 comment; `src/app/api/ingredients.py` `patch_ingredient`] (confidence: high)
- Performance gate exists: p95 ≤ 500 ms hold at ten staff sessions (commits `024846d`, `6a4c9bd`). A new page adds no query burden beyond `list_stock` + the existing ledger query, but any added route inherits the shell/contract obligations (one stylesheet, one deferred script, nav, message region). — [source: git log; `specs/003-responsive-ui/contracts/pages.md` §2] (confidence: high)

## Evidence Against the Idea

- **The problem it solves is mostly solved already.** R6's shipped fix leaves inline history open *only* for below-minimum items — precisely the rows a cook must act on at a glance. Removing those too would put actionable information behind an extra navigation, in tension with SC-001 (one-screen check < 10 s) and FR-009 (balance readable at a glance). — [source: `specs/003-responsive-ui/research.md` R6; `specs/003-responsive-ui/spec.md` SC-001, FR-009] (confidence: high)
- **No production pain is evidenced.** Zero movements in the local database; the "long scroll" is a projection from item count (<200 ceiling) with histories already collapsed for healthy items. Building a page on a stated impression, with no usage data, inverts the evidence order. — [source: `kitchen.db` query 2026-11-30; `intake.md`] (confidence: medium)
- **Migration cost is real and contract-level**: the page contract's markup hooks plus a 25-test integration file are pinned to the in-page history, and FR-012/US2-AS4 pin "history row appears on `/stock` after entry." Moving history elsewhere rewrites both — for an improvement whose benefit is density, not correctness. — [source: `specs/003-responsive-ui/contracts/pages.md` §4; `tests/integration/test_stock_overview.py`; spec FR-012] (confidence: high)
- **A cheaper version of the idea exists and was already chosen.** The intake's own fallback ("maybe we could even collapse that session by default") is close to R6's shipped behavior (collapsed unless low). If the goal is a shorter stock page, tuning what stays inline needs no new route, contract amendment, or test-suite rewrite. — [source: `intake.md` Idea; `specs/003-responsive-ui/research.md` R6] (confidence: high)

## Gaps & Open Questions

- [NEEDS CLARIFICATION: is a brand-new ingredient details route acceptable as an addition to the 003 page contract, and should it copy the `/recipes/{id}` conventions (shell, unknown-id page, direct-to-API forms) rather than introduce new ones?]
- [NEEDS CLARIFICATION: what actual movement volume (ingredients × movements/day in the real kitchen) justifies a paginated ledger on the new page — the local DB has none to measure against; do we need usage data from the running kitchen first?]
- [NEEDS CLARIFICATION: should any history stay inline on `/stock` — at least for below-minimum items, which today are the only ones rendered open — or move entirely off the page?]
- [NEEDS CLARIFICATION: what else belongs on the details page (price history via `GET /api/ingredients/{id}`-style data, minimum edit, display unit) — and does FR-012's "history row after entry" move with it or stay pinned to `/stock`?]
- [NEEDS CLARIFICATION: who in the kitchen actually opens a movement history today (owner reconciliation vs. cook at the pass)? The two roles have opposite needs: one wants the full ledger in one place, the other wants zero history between forms.]

## Sources

- `.specify/assessments/ingredient-details-page/intake.md` (local file, no fetch)
- `specs/003-responsive-ui/spec.md`, `research.md` (R6), `contracts/pages.md`, `plan.md` (local files, no fetch)
- `specs/001-dark-kitchen-management/spec.md`, `plan.md`, `research.md` (local files, no fetch)
- `src/app/ui/stock.py`, `src/app/ui/templates/stock.html`, `src/app/ui/recipes.py` (local files, no fetch)
- `src/app/api/ingredients.py` (local file, no fetch)
- `src/app/cli.py` (local file, no fetch)
- `tests/integration/test_stock_overview.py`, `tests/integration/test_recipes_ui.py` (local files, no fetch)
- `kitchen.db` (local SQLite, queried read-only 2026-11-30)
- git log for `src/app/ui/stock.py`, `stock.html`, `test_stock_overview.py` (local repo, no fetch)
