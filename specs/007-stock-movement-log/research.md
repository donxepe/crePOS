# Phase 0 Research: Stock Movement Log

Feature branch: `007-stock-movement-log` | Spec: [spec.md](./spec.md)

Every entry is a Decision / Rationale / Alternatives record. No item remains NEEDS
CLARIFICATION. The one user decision (bounding the log to 200 movements) is recorded
here as R1 and reflected in `spec.md`.

## R1 — Bounding the global log to the most recent 200 movements *(user decision)*

- **Decision**: the global movement log shows the **most recent 200 movements** (newest
  first), not every movement. The cap matches the API's existing `MAX_MOVEMENT_LIMIT = 200`
  (`src/app/api/ingredients.py:55`). Older movements remain reachable via the per-ingredient
  details pages, which are already paged at 50/page. This is a small, deliberate adjustment to
  the spec's "show every movement / no pagination" wording, recorded in `spec.md`.
- **Rationale**: the performance seed (`tests/integration/test_performance.py`) creates
  ~55,000–60,000 movements (13 recipes × 3 runs/day × ~4 lines ≈ 156 production-usage
  movements/day × 365 days, plus ~169 restock receipts). Rendering all of them on one page
  would break the inherited p95 ≤ 500 ms gate and emit a multi-MB document. A fixed 200-row
  cap is bounded, deterministic, and consistent with the number the API already caps at.
- **Alternatives considered**: render every movement (breaks the 500 ms gate at seed scale,
  multi-MB page); add pagination to the global log (explicitly out of scope in the spec, and the
  details page already provides per-ingredient paging); a per-ingredient sub-cap (defeats the
  "single global log" purpose).

## R2 — The global query shape

- **Decision**: one simple `SELECT`, not the current `union_all`/batched approach:

  ```sql
  SELECT StockMovement.id, type, quantity_signed,
         Ingredient.unit_of_measure, Ingredient.display_unit, Ingredient.name,
         StockMovement.unit_cost_cents,
         User.id, User.login_name, User.display_name,
         StockMovement.created_at, StockMovement.source_ref, StockMovement.price_unknown
  FROM StockMovement
  JOIN Ingredient ON Ingredient.id = StockMovement.ingredient_id
  JOIN User       ON User.id = StockMovement.user_id
  ORDER BY StockMovement.id DESC
  LIMIT 200
  ```

  It adds `Ingredient.name` (absent from the current `LEDGER_COLUMNS`), which the log needs
  because it is not grouped by ingredient.
- **Rationale**: a single indexed `ORDER BY id DESC LIMIT 200` over the movement table is the
  cheapest correct read and keeps one source of truth for row shape. Reading the same columns
  as plain rows (not ORM entities) avoids constructing an entity per movement — the same
  approach the current ledger uses.
- **Alternatives considered**: reuse the per-ingredient `movements_for` and merge in Python
  (loads every ingredient's history, more memory, no single ordering); an ORM `select(StockMovement)`
  with `joinedload` (constructs ~200 entities + relations for a read-only page — more work than
  plain columns); a `COUNT`-driven approach (extra query, two sources of truth).

## R3 — The new service helper

- **Decision**: `services/stock.py::global_movements(session, limit=200) -> list[dict]`, placed
  next to `movements_for`. It runs the query above, formats each row with the existing
  `movement_fields(...)`, then adds `name` and `ingredient_id` to each row dict so the template
  can render the ingredient name as a link to `/ingredients/{id}`. `movement_fields` itself is
  **not** changed (it is shared by the API and the details page).
- **Rationale**: keeps the global read path in the same module that owns movement formatting and
  the per-ingredient query, so the log, the details page, and the API all format through
  `movement_fields` and cannot diverge (SC-003/SC-004 parity).
- **Alternatives considered**: build the query in the UI route (second copy of the query); a
  dedicated new endpoint (forbidden by spec); extending `movement_fields` to take an optional
  name (would change a shared contract for one caller).

## R4 — Where the details link lives (`td.name`)

- **Decision**: wrap `{{ row.name }}` in the balance table row (`stock.html` line 104) in a single
  `<a href="/ingredients/{{ row.id }}">{{ row.name }}</a>`, and remove the details link from the
  history section heading (line 186, which is removed entirely with the section).
- **Rationale**: the live page contract (`specs/003-responsive-ui/contracts/pages.md` §4 line 75)
  already documents that "`td.name` wraps the ingredient name in exactly one `<a href="/ingredients/{id}">`".
  The current code does not match this (the link lives in the history heading instead), so 007 makes
  the code match the contract. This is the natural home for the link now that the history section —
  its only current home — is removed.
- **Alternatives considered**: keep the link in the history heading (impossible — the section is
  removed); add a separate link column (violates FR-007 "balance table columns unchanged"); link the
  whole row (changes the row markup beyond the permitted single link).

## R5 — Dead-code removal

- **Decision**: remove the per-ingredient ledger machinery that becomes dead once the history
  section is gone — `ledger()`, `_recent_movements()`, `LEDGER_COLUMNS`, `RECENT_MOVEMENTS`,
  and `LEDGER_BATCH` in `src/app/ui/stock.py`, plus the `article.item[data-ingredient-id]`
  selectors in `app.js` (`highlightSelector`, `unitOf`, `applyStockVisibility`) and the dead CSS
  rules `.item`, `.item h3`, `.item h3 .balance`, and `.badge.older`.
- **Rationale**: constitution Principle I (no dead code). The balance table keeps `td.name`/
  `tr.stock-row`, the details page keeps `ol.history`/`li.movement`, and the global log reuses
  `ol.history`/`li.movement` — so only the per-ingredient panel-specific selectors and rules die.
  `article.item` is used only by the stock history panels (verified: `stock.html:185` is the only
  template use; the details page uses `<h1>`/`<p class="balance">`), so the `.item` CSS rules are
  safe to remove.
- **Alternatives considered**: leave the dead code for a future feature (violates Principle I,
  and the constitution is strict); keep `.item` CSS in case of a future panel (YAGNI — nothing else
  uses it).

## R6 — The ingredient name in a log entry

- **Decision**: each log entry renders the ingredient name as a link,
  `<a class="movement-item" href="/ingredients/{{ move.ingredient_id }}">{{ move.name }}</a>`.
  This reuses the existing `.movement-item` class, which is the established convention for the
  ingredient name in a movement list (see `reports.html:185`). It renders muted with the browser's
  default underline, so it reads as a link without any new CSS.
- **Rationale**: consistency with the existing movement-list convention and with the spec's
  assumption that log entries link the ingredient name to its details page; zero new CSS.
- **Alternatives considered**: a plain `<a>` without a class (loses the semantic convention); a new
  dedicated class (adds CSS for one element); making the name bold like `.movement-type` (would
  fight the existing convention and add CSS).

## R7 — Test surface & performance gate

- **Decision**: migrate the per-ingredient history assertions in
  `tests/integration/test_stock_overview.py` to the global log (parse the single `ol.history`
  instead of per-panel `_items`/`_history`); rewrite the "long ledger" test to assert the 200-cap
  (create >200 movements, assert only the newest 200 print, assert the oldest is reachable via the
  details page); convert the "item head links its ingredient" test to a balance-table `td.name` link
  check; remove the per-item `<details open>` test (no per-item panels remain). The performance
  suite is unchanged — its `GET /stock` burst already exercises the global log at the ~55,000-movement
  seed.
- **Rationale**: every numbered acceptance criterion in the spec maps to a named check; the
  performance gate is already in place and covers the new read (Principle III).
- **Alternatives considered**: unit tests around the route functions (rejected — Principle III
  requires the seeded end-to-end flow); adding a new performance test for the log (the existing
  `/stock` burst already covers it; a duplicate would be noise).
