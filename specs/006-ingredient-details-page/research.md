# Phase 0 Research: Ingredient Details Page

Feature branch: `006-ingredient-details-page` | Spec: [spec.md](./spec.md)

Every entry is a Decision / Rationale / Alternatives record; the two NEEDS
CLARIFICATION items from Technical Context (route placement, cursor/paging shape)
resolve to R1 and R2. No item remains NEEDS CLARIFICATION.

## R1 — Route & module placement *(resolves "where does GET /ingredients/{id} live")*

- **Decision**: `GET /ingredients/{ingredient_id}` (+ optional query param `before`)
  added to `create_stock_router()` in `src/app/ui/stock.py`, rendered by a new
  template `ingredient.html` (shell via `base.html`). Non-HTML `Accept` for an
  unknown id raises `DomainError(NOT_FOUND)` so API clients keep the standard
  envelope (parity with the recipe editor, which does exactly this).
- **Rationale**: `stock.py` already builds every ingredient row (`list_stock`),
  owns the `DISPLAY_UNITS` context and the movement ledger; one route in an owned
  module is the boring option. No path collision: nothing serves `/ingredients/…`
  today (API lives under `/api`).
- **Alternatives considered**: new `ui/ingredients.py` modeled on `recipes.py` —
  rejected, one route does not earn a module; reusing the recipe unknown template —
  rejected in R5.

## R2 — Paging shape *(resolves "how does cursor paging work for HTML")*

- **Decision**: one extracted service function
  `services/stock.py::movements_for(session, ingredient_id, *, before=None, limit=None) -> list[dict]`
  containing the exact query from today's `GET /{id}/movements` (joinedload of both
  relations, `where(ingredient_id)`, `order_by(id DESC)`, optional `id < before`,
  optional `limit`), each entity formatted by the existing `movement_row`. The API
  route validates its own string params and then delegates (behavior unchanged,
  pinned by its suite); the page passes a fixed `limit = DETAILS_PAGE_SIZE = 50`.
- **Rationale**: single source of truth for ledger ordering/fields — SC-003 parity
  becomes structural, not aspirational. Spec assumption pre-authorizes exactly one
  modest addition.
- **Alternatives considered**: duplicate the query in the UI route (divergence); a
  new read endpoint (forbidden by spec).

## R3 — Page size & "older"/terminus behavior

- **Decision**: `DETAILS_PAGE_SIZE = 50` (module constant in `ui/stock.py`). The
  page fetches `page_size + 1` rows: it renders the first `page_size`, and shows a
  single link **"Load older movements"** → `/ingredients/{id}?before=<id of last
  rendered row>` iff the extra row exists. At the terminus (fewer than `page_size+1`
  rows fetched) the link disappears — FR-002's vanish condition, checked per fetch,
  never from a stored count. With `before` present the page also shows a plain-text
  pointer that this is an earlier slice; no forward "newer" link is rendered (browser
  back + the `/stock` row link are the affordances).
- **Rationale**: the `+1` probe is exact, needs no `COUNT(*)` and cannot go stale.
  50 renders instantly on a phone for low-hundreds ledgers; the API's max of 200
  stays untouched (different surface).
- **Alternatives considered**: `COUNT(*)` to size the affordance (extra query, two
  sources of truth); reusing API defaults (its no-limit default would render the
  whole ledger — rejected by FR-002's explicit paging requirement); a "newer" link
  (YAGNI; browser back covers it).

## R4 — Balance & ingredient fetch

- **Decision**: `services/stock.py::get_ingredient_row(session, ingredient_id) -> dict | None`
  — the single-row join behind today's `list_stock` rows, formatted by the same
  `ingredient_row`, so the page prints name/balance exactly as `/stock` and the API
  do. `None` drives the unknown-id branch (HTML → unknown page; non-HTML → 404).
- **Rationale**: one helper, zero new fields; reuse of `ingredient_row` guarantees
  identical display formatting.
- **Alternatives considered**: filter `list_stock()` (loads the whole ~200-item
  catalog for one id); hand-joined ORM code in the route (second copy).

## R5 — Unknown-id page

- **Decision**: new template `ingredient_unknown.html`, sibling of the existing
  `recipe_unknown.html` (same `base.html` shell, nav and message region; text names
  the ingredient id and links back to `/stock`).
- **Rationale**: FR-007's "shared unknown-item page" is a same-shell/message-region
  requirement, which `base.html` already provides; per-domain siblings match the
  established pattern exactly.
- **Alternatives considered**: reuse `recipe_unknown.html` verbatim (message says
  "Recipe"); generic `unknown.html` refactor of both pages (out of scope).

## R6 — Display-unit relocation (FR-004)

- **Decision**: delete from `stock.html` the `<button class="display-toggle">` +
  `<div class="display-forms" hidden>` block per row; render on `ingredient.html` an
  always-visible `<form class="display" action="/api/ingredients/{id}"
  data-method="PATCH" data-kind="display">` with the same select markup
  (`name="display_unit"`, options from `DISPLAY_UNITS[row.unit_of_measure]`,
  selected = stored `display_unit`) and a `.display-status` status line. No toggle:
  disclosure only earns its keep when N rows share one page. Delete the now-dead
  `.display-toggle` wiring in `app.js` (and any CSS rule whose last use was the
  toggle) in the same change — constitution Principle I, no dead code. Migrate the
  display-form test hooks out of `test_stock_overview.py` into the new details test;
  a refusal check (PATCH with an invalid sub-unit → non-2xx, select unchanged after
  reload) carries over to the new location against the same endpoint.
- **Rationale**: FR-004 + clean-cutover principle: one home, zero shims, every
  call site and assertion moved in one change.
- **Alternatives considered**: keep a second copy on `/stock` (violates FR-004);
  JS-only display save (breaks INV-1 no-JS-required posture).

## R7 — The row link & the untouched raw-ledger link (FR-006)

- **Decision**: wrap the row head name in `stock.html` (`<h3>`) in a single
  `<a href="/ingredients/{{ row.id }}">`; that is the only added markup per row.
  The existing `p.older` "...and N older movements" link to the raw API response is
  **not** touched — FR-006 permits exactly two `/stock` changes and the spec's Out
  of Scope explicitly defers repointing that affordance as a separate decision.
- **Rationale**: additive, testable ("exactly one new link per row"), preserves all
  shipped `/stock` hooks the suite pins.

## R8 — Empty-ledger state (FR-002)

- **Decision**: `p.empty` per the shared convention (as stock.html's empty states),
  naming the first action: record a movement for this ingredient in the shared card
  on `/stock` (with a link there). Rendered iff `movements_for` returns `[]`.
- **Rationale**: same pattern already accepted at feature 003 review; zero-movement
  ingredients exist (balances start at 0.000 and only movements add rows).

## R9 — Test surface & performance gate

- **Decision**: new `tests/integration/test_ingredient_details_ui.py` (seeded tmp
  db: ingredient with >50 movements to prove paging, a zero-movement ingredient for
  the empty state, an unknown id); migrate `/stock` display hooks and add the row-link
  assertion in `test_stock_overview.py`; add a `_burst` p95 ≤ 500 ms test for
  `GET /ingredients/{id}` to `tests/integration/test_performance.py` (the suite's
  pattern: `sessions` fixture, ten concurrent clients) — FR-010 "inherits the gate".
  SC-002 baseline (pre-change `/stock` height at ~200 seeded ingredients) is captured
  once before implementation per quickstart.md.
- **Rationale**: deterministic, isolated, full-suite-safe per Principle III; every
  numbered acceptance criterion in the spec maps to a named check.
- **Alternatives considered**: unit tests around route functions (rejected —
  Principle III requires the seeded end-to-end flow); measuring SC-002 only by eye
  (rejected — baseline must be recorded).
