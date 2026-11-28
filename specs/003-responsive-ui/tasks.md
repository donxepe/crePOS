---
description: Task list for feature 003-responsive-ui
---

# Tasks: Responsive Kitchen Interface

**Input**: Design documents from `specs/003-responsive-ui/`

**Prerequisites**: plan.md, spec.md, research.md (R1–R13), data-model.md, contracts/pages.md, quickstart.md

**Tests**: INCLUDED — constitution Principle II (Test-First, NON-NEGOTIABLE) requires a
failing test before every new observable behaviour. Test tasks are red-first: write the
test, prove the assertions against a throwaway stub, delete the stub, confirm the file
still fails for the missing implementation, then implement.

**Organization**: Tasks are grouped by user story so each story can be implemented and
tested independently. Phase 2 is genuinely blocking: page-auth negotiation, the shared
layout dependency and the base shell are prerequisites for every story.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: US1 sign-in, US2 stock, US3 production, US4 recipes+reports, US5 landing
- Paths are repository-relative; all UI code lives under `src/app/`, tests under `tests/integration/`

## Path Conventions

Single web service (plan.md "Structure Decision"): one process, `src/app/` with
`src/app/ui/` for pages, `tests/integration/` for the HTTP-boundary suite. No frontend tree.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: The static asset layer the constitution check pinned (research R4, R9) — one
stylesheet, one script, one mount, no new dependency.

- [X] T001 Create the single stylesheet `src/app/ui/static/app.css`: mobile-first, light+dark palettes as custom properties with `color-scheme: light dark` and a `prefers-color-scheme: dark` block at ≥ 4.5:1 text contrast in both (research R10); inputs/selects/buttons ≥ 44 px tap dimension at phone width with ≥ 2 px `:focus-visible` outlines (research R13); below ~700 px every `<tr>` restacks to a block with column labels via `td::before` content driven by `td[data-label]`, no wrapper horizontal scroll (research R5); long names wrap; `td.negative` keeps its leading `-` cue.
- [X] T002 [P] Create the shared script `src/app/ui/static/app.js` (loaded `defer`, replaces the three duplicated inline scripts): JSON form post to the endpoint in the form's `action` (sends `Origin` naturally), renders every non-2xx answer's `error.message` plus every `details` line verbatim into the page's `role="status"` region (contracts/pages.md §6); on `401` stores `{kind, ingredient_id, fields}` in `sessionStorage` keyed by page path, shows the expired-session message and links `/signin?next=<path>`, refills the matching form on the next page load and clears the entry (§7); while a request is in flight disables that form's submit control, states in the `role="status"` region that the entry is being recorded, and prevents a duplicate submission; a refused answer re-enables the control with the typed values kept (FR-024, contracts §6); stock-page name filter that toggles the `hidden` attribute on item panels/rows and never recomputes the server-computed totals (research R11).
- [X] T003 Mount Starlette `StaticFiles(directory=src/app/ui/static)` at `/static` in `src/app/main.py` inside `create_app` (research R9 — vendored by FastAPI, no dependency change).

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The one login helper, the Accept-negotiated page auth, and the shell every page inherits.

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [x] T004 Extract `authenticate(session, login_name, password) -> User` from the body of `POST /auth/login` in `src/app/auth.py`; the JSON endpoint becomes a thin caller so there is exactly one credential-verifying path (research R1, Principle IV). Behaviour, message ("Login name or password is not recognised."), cookie and Origin guard unchanged — `tests/integration/test_auth.py` must pass untouched.
- [x] T005 Create `src/app/ui/layout.py`: (a) `render_page(request, template, context)` shared render helper injecting `currency`, the signed-in `user`, and the current page for nav marking; (b) the page-auth dependency — when `Accept` contains `text/html` and there is no session, answer `303 See Other → /signin?next=<path>` (path including the query string, per contracts/pages.md §1); otherwise keep today's `401` `UNAUTHORIZED` envelope exactly (`http-api.md §Auth`; research R2). `TestClient` sends no `Accept`, so the five pinned envelope assertions stay green.
- [x] T006 [P] Create `src/app/ui/templates/base.html` (Jinja inheritance root, contracts/pages.md §2): `<head>` with viewport `width=device-width, initial-scale=1`, `theme-color` meta, exactly one stylesheet link `/static/app.css`, exactly one `defer` script `/static/app.js`, no inline `<style>`; header with product name, the four destinations (stock/recipes/production/reports) with the current page marked `aria-current="page"`, the signed-in display name, and a sign-out control (posts `/auth/logout` then navigates `/signin`, FR-005); one `role="status"` message region per page; one `<h1>`, no skipped heading level; title `<page> — crePOS`.

**Checkpoint**: Shell, auth negotiation and login helper exist — user stories can now proceed independently.

---

## Phase 3: User Story 1 - Sign In From the Phone Without Help (Priority: P1) 🎯 MVP

**Goal**: A real sign-in screen; every page reached without a session sends the browser to it and returns the staff member to the page they asked for (FR-001–FR-005).

**Independent Test**: With no session, request `/stock` with `Accept: text/html` → 303 to `/signin?next=/stock`; sign in as `chef` → `/stock` renders with the name in the header; wrong password → the refusal message with the login name kept; sign out → back at `/signin`.

### Tests for User Story 1 (red-first) ⚠️

- [x] T007 [US1] Write `tests/integration/test_signin_ui.py` covering contracts/pages.md §3, quoting the pinned rules in the module docstring: `GET /signin` → `200` with exactly two fields (`login_name`, `password` with `autocomplete="current-password"`) plus one submit control; `GET /stock`/`/recipes`/`/production`/`/reports` with `Accept: text/html` and no session → `303` with `Location` `/signin?next=<that path>` (`/reports` preserves its query string); the same requests without `Accept` → `401` `UNAUTHORIZED` envelope unchanged; `?next=https://evil.example` and `?next=//evil.example` (and `?next=/signin`) fall back to `/` and the page still renders `200` (research R3); full flow via `POST /auth/login` → cookie set → `GET /stock` → `200` with the display name; bad credentials → `401` whose message is exactly "Login name or password is not recognised."; after `POST /auth/logout` a browser page request again `303`s to `/signin`. Prove assertions against a throwaway stub of `app/ui/signin.py`, delete the stub, confirm the file is red.

### Implementation for User Story 1

- [x] T008 [US1] Create `src/app/ui/signin.py`: `GET /signin` route rendering the page, with the `next` validation pinned in the test (accepts only an absolute path beginning with a single `/`, not `//…`, no scheme or authority, not `/signin` itself; rejected values fall back to `/`), mounted in `src/app/main.py` via `create_signin_router()` (research R1 — posts go to the existing `/auth/login`, no second login path).
- [x] T009 [US1] Create `src/app/ui/templates/signin.html` extending `base.html`: the two fields, the validated `next` as a hidden field/JS constant URL-encoded, the `role="status"` refusal region that keeps the typed `login_name` and returns focus to the password field on failure (FR-003); renders without JavaScript.

**Checkpoint**: Sign-in works end-to-end; the JSON 401 path is proven untouched; sign-out returns to the screen.

---

## Phase 4: User Story 2 - Read Stock and Record a Movement on a Phone (Priority: P2)

**Goal**: The stock page readable at 360 px — one item panel per ingredient, filter, entry forms, history open only for low items (FR-009–FR-013, R6, R11).

**Independent Test**: On 360 px, filter to one ingredient, record a receipt (`10.000` at `0.60`), confirm the new stored balance and history row (price, `Chef`, timestamp) with no horizontal scrolling.

### Tests for User Story 2 (red-first) ⚠️

- [x] T010 [US2] Update `tests/integration/test_stock_overview.py`: keep every existing assertion (markup hooks `tr.stock-row`/`is-low`/`td.name|quantity|minimum|status`, `article.item[data-ingredient-id]`, `form.movement[data-kind]` field sets, `li.movement` rows, the text `"{n} item(s) on file, {m} item(s) below minimum"`), and add: `<details>` carries `open` only when the item is below its minimum, collapsed otherwise (research R6); a stock filter control exists on the page; the low-stock-first ordering stays. Red on current markup, green after the rewrite.

### Implementation for User Story 2

- [x] T011 [US2] Rewrite `src/app/ui/templates/stock.html` extending `base.html`: one `article.item[data-ingredient-id]` per ingredient with its row cells carrying `data-label` attributes; three forms (`data-kind` ∈ `receipts`, `waste`, `corrections`, field names exactly the endpoint payload keys); decimal inputs keep `type="text" inputmode="decimal"` (research R13); `<details open>` only for below-minimum items; newest 20 movements plus the existing link to the remainder (FR-013); the reconciliation statement stays; empty state names the first action ("add the first ingredient") instead of an empty table (FR-021); route/context in `src/app/ui/stock.py` unchanged except wiring `layout.render_page`.

**Checkpoint**: Stock usable one-handed; the ledger contract proven by the existing suite.

---

## Phase 5: User Story 3 - Log a Production Run One-Handed (Priority: P3)

**Goal**: Dish chooser, plate count and deduction preview usable at once at 360 px; shortfalls listed in full (FR-014, FR-015).

**Independent Test**: On 360 px, log a run for Crêpe Classique, 30 plates; the quantities shown before submitting equal the stock-history quantities afterwards.

### Tests for User Story 3 (red-first) ⚠️

- [x] T012 [US3] Update `tests/integration/test_production_ui.py`: keep every existing hook assertion (`form.production[action="/api/production"][data-method="POST"]`, `select[name=recipe_id][data-batch]`, `input[name=plates]` with `type="number" min="1"`, `ul.shortfall`, `tr.balance-row[data-ingredient-id]`, `article.run[data-entry-id]`, `tr.run-line`); add the plates field keeps `min="1"` and the deduction preview is server-rendered markup (never browser-computed). Red on current markup, green after the rewrite.

### Implementation for User Story 3

- [x] T013 [US3] Rewrite `src/app/ui/templates/production.html` extending `base.html`: chooser + plate field + submit visible together at 360 px with no horizontal scrolling; the deduction preview lists every ingredient and quantity before submit; `ul.shortfall` renders every short ingredient with required and available quantity, fully readable at phone width, plus "nothing was deducted"; a dish with no saved version is stated, not offered (US3 scenario 5); empty state points at adding a dish (FR-021); route/context in `src/app/ui/production.py` unchanged except `layout.render_page`.

**Checkpoint**: One-handed run logging works; balances shown are stored balances (FR-012).

---

## Phase 6: User Story 4 - Edit a Recipe and Read Reports on a Phone (Priority: P4)

**Goal**: Recipe editor and six-column cost tables readable at 360 px; new version with cost/margin; negative margin identifiable without colour (FR-016–FR-019, R10).

**Independent Test**: On 360 px, add an ingredient line, save, confirm the new version's cost per plate and margin appear in the reports dish table with every column readable.

### Tests for User Story 4 (red-first) ⚠️

- [x] T014 [P] [US4] Update `tests/integration/test_recipes_ui.py`: keep every existing hook (`tr.dish[data-recipe-id]`, `td.count`/`td.money`, `article.version.is-current[data-version]`, `form.recipe[data-method]`, `div.line` with `select[name=ingredient]`/`input[name=quantity]`); add: `GET /recipes/{unknown-id}` with `Accept: text/html` renders a page stating the dish is unknown and links back to the catalogue (data-model validation table) instead of a raw envelope, while the same request without `Accept` keeps the `404` JSON envelope.
- [x] T015 [P] [US4] Update `tests/integration/test_reports_ui.py`: keep every existing hook (`tr.dish-row[data-recipe-id]`, `td.money`/`td.negative` — the negative-margin cell's text comparison must stay exact, no appended label inside the cell, research R10 — `form.window[method=get][action=/reports]`, `input[name=from|to][type=date]`, preset links, `tr.production-row`/`tr.waste-row`/`div.figure[data-type]`/`tr.stock-value-row`, `span.badge.unpriced`); add the date window stays rendered with its bounds stated.

### Implementation for User Story 4

- [x] T016 [US4] Rewrite `src/app/ui/templates/recipes.html` extending `base.html`: catalogue rows restacked at phone width; editor line rows show the ingredient's unit and current price ("no price recorded" when absent); plates/selling-price fields usable at 360 px; versions list keeps older versions visible; `src/app/ui/recipes.py` gains the HTML branch for unknown ids (page, not envelope) per T014 and `layout.render_page` wiring.
- [x] T017 [P] [US4] Rewrite `src/app/ui/templates/reports.html` extending `base.html`: dish table restacked via `td[data-label]`, every column readable at 360 px; date-window form and presets usable at phone width with the window bounds stated; negative margins read with their leading `-` plus the `is`-style non-colour cue from `app.css`; stock-value table restacked; empty states name the first action (FR-021); route/context in `src/app/ui/reports.py` unchanged except `layout.render_page`.

**Checkpoint**: Recipe edit → saved version → reports figure verified on a phone; five-column cost tables no longer clip.

---

## Phase 7: User Story 5 - Land on a Page That Says What Needs Attention (Priority: P5)

**Goal**: The landing page shares the shell and states name, currency, low-stock count (linking to `/stock`), backup placeholder (FR-020; research R7 — 002 is stubs, so an honest paragraph replaces the four empty divs).

**Independent Test**: Signed in on 360 px, `/` shows the four destinations, the signed-in name, the currency, the low-stock count as a link to `/stock`, and the backup paragraph — no empty divs, no sideways scrolling.

### Tests for User Story 5 (red-first) ⚠️

- [x] T018 [US5] Update `tests/integration/test_app_shell.py`: keep existing assertions; add — `#backup-status` contains exactly one paragraph stating backups are not configured yet and no child divs (research R7); the signed-in display name and the currency render; the low-stock count is shown as a link to `/stock`; `GET /static/app.css` and `GET /static/app.js` return 200 without a session; every page ships exactly one stylesheet link `/static/app.css` and one `defer` script `/static/app.js` and no inline `<style>` block (contracts/pages.md §2).

### Implementation for User Story 5

- [x] T019 [US5] Rewrite `src/app/ui/templates/dashboard.html` extending `base.html`: the four destinations as clear actions, signed-in name, currency, low-stock count linking to `/stock`, the `#backup-status` placeholder paragraph (`id` kept so feature 002 can replace it), no-data state pointing at adding the first ingredient (FR-021).
- [x] T020 [US5] Extend the dashboard route in `src/app/main.py` to pass `user`, `currency` and the low-stock count into the template context, reusing `services/stock.py::list_stock` (no new query — the performance limit in `tests/integration/test_performance.py` must hold), via `layout.render_page`.

**Checkpoint**: All five pages share one shell; landing answers "do I need to reorder" at a glance.

---

## Phase 8: Polish & Cross-Cutting Concerns

- [x] T021 [P] Rewrite `docs/user-guide.md` §2: delete the "no login form on any page" sentences, describe signing in from the app, add `/signin` to the pages table, extend the unauthenticated-page sentence with the browser redirect case, keep the curl login as the API path (Principle V, quickstart §5).
- [x] T022 [P] Add the `docs/changelog.md` entry: the shared layout, `/signin`, the Accept-negotiated redirect, the low-stock-only open history, the backup placeholder (Principle V Definition of Done).
- [x] T023 Run the full gates: `mise run lint` and `mise run test` — `test_auth.py`, `test_performance.py` (500 ms p95 `/stock`) and the unchanged-flow suites green; confirm the four UI files' hook assertions and figure-vs-JSON comparisons pass, which is the FR-022/SC-010 no-regression proof.
- [x] T024 Manual browser pass per quickstart §3: walk steps 1–11 at 360 px, then 768/1280 px in light and dark themes; record SC-001/SC-006/SC-007 observations (no horizontal scrolling, ≥ 44 px controls, ≥ 4.5:1 contrast); session-expiry check (FR-004) and landing-page check (FR-020) from §3.
- [X] T025 Quickstart §4 reconciliation re-run: balances equal history sums, dish costs match the hand calculation, period summary matches `GET /api/summaries/period` — identical values before/after the rewrite.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: no dependencies.
- **Foundational (Phase 2)**: T004 independent; T005 depends on nothing; T006 needs T001/T002 (links the assets). Blocks every story.
- **US1 (Phase 3)**: needs T004 (login helper), T005 (redirect), T006 (shell).
- **US2–US5**: need Phase 2 only; independent of US1 and of each other.
- **Polish (Phase 8)**: needs all shipped stories.

### Within Each User Story

- Tests red-first before implementation (Principle II).
- Template rewrite wires the story's router to `layout.render_page` in the same task.

### Parallel Opportunities

- T001 ∥ T002 (different files).
- T004 ∥ T005 ∥ T006 within Phase 2.
- After Phase 2: US1, US2, US3, US4, US5 run fully in parallel (disjoint files: `signin.py`/`signin.html`, `stock.html`, `production.html`, `recipes.py`+`recipes.html`/`reports.py`+`reports.html`, `main.py`+`dashboard.html`). Note US1's T008 and US5's T020 both touch `src/app/main.py` that T003 already edited — serialise only the `main.py` touches (T003 → T008 → T020).
- T014 ∥ T015; T016 ∥ T017; T021 ∥ T022.

---

## Parallel Example: After Phase 2

```bash
# Launch all story phases together (disjoint files):
Task: "T008+T009 signin.py + signin.html (US1)"
Task: "T011 stock.html rewrite (US2)"
Task: "T013 production.html rewrite (US3)"
Task: "T016+T017 recipes.html + reports.html (US4)"
Task: "T019 dashboard.html (US5)"  # T020 main.py edit after T008 mounted signin router
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Phase 1: static layer + mount.
2. Phase 2: login helper, page-auth negotiation, shell — CRITICAL.
3. Phase 3: `/signin` page and tests green.
4. **STOP and VALIDATE**: quickstart §3 steps 1–2 and 11 on a 360 px viewport.

### Incremental Delivery

1. Setup + Foundational → shell ready.
2. US1 → phone sign-in works → MVP deploy.
3. US2 (stock) → US3 (production) → US4 (recipes/reports) → US5 (landing), each independently testable, each keeping the five UI hook files green as the no-regression proof.
4. Polish: docs, changelog, full suite, browser pass, reconciliation.

---

## Notes

- Red-first protocol per skill `crepos-red-first-test-task`: quote the pinned contract text in the test module docstring, prove assertions against a throwaway stub, delete the stub, keep the file red until its implementation task lands.
- `data-label` is presentation-only; no test asserts it (research R5).
- Never recompute a figure in the browser (FR-012); every number is service output.
- `mise run test` appends to the whole suite; narrow runs use `mise exec -- python -m pytest -q <file>` (quickstart §2).
- Commit after each task or logical group; stop at any checkpoint to validate independently.

---

## Phase 9: Convergence

- [X] T026 Delete the unused `recent_limit` context keys passed by `create_stock_router()` (`src/app/ui/stock.py`) and `create_production_ui_router()` (`src/app/ui/production.py`): no template reads them — `stock.html` and `production.html` derive the "older movement(s)/run(s)" counts from `totals`/`total_entries` directly — so they are dead code a change made obsolete. Remove the keys only; the route figures and markup are untouched. `mise run lint` and `mise exec -- python -m pytest -q tests/integration/test_stock_overview.py tests/integration/test_production_ui.py` stay green. (Constitution I — no dead code)
