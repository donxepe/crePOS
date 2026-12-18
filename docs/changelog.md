# Changelog

User-visible changes, newest first (constitution: Definition of Done).

## The reports page answers what came in: a Sales & revenue section over the sale ledger

- The `/reports` page grows a fourth section, **Sales & revenue**, between the
  period summary and the stock value: the window's total revenue and sale
  count, revenue by payment method, revenue by channel, and revenue by dish.
  The quick-window picker re-renders it with the rest of the page, and no new
  gate appears — the page keeps its standing session rule, and a signed-in
  clerk sees the section exactly as every other section.
- The breakdowns are fixed-key and zero-filled: every payment method (`CASH`,
  `CARD`, `TRANSFER`, `PLATFORM`) and every channel (`whatsapp`, `uber_eats`,
  `counter`) is listed even at `0.00`, and sales that settled no order — the
  legacy counter path — are reported under `unattributed` rather than dropped
  or guessed, so each breakdown sums to the total.
- Per-dish revenue merges both recording paths keyed by dish name: a settled
  order's lines and the legacy counter sales' own `SaleLine`s read as one row
  per dish, ordered by revenue. A comp scoped to a line nets against that
  dish; a comp scoped to a whole order is its own deduction figure
  (`order_level_comp`), never absorbed into a dish — and the identity
  `total revenue = Σ dish revenue − whole-order deduction` holds by
  construction. Every figure is read from the amounts settlement wrote, so a
  later price change cannot rewrite a past window; an empty window answers
  zeros, not absence.
- `GET /api/summaries/sales?from&to` serves the same figures: a thin adapter
  over the one `sales_summary` service the page reads, with the period
  endpoint's window grammar (inclusive UTC bounds through the shared bound
  parser, open bounds, the 400 envelope naming an unreadable field) and the
  same sign-in rule. The frozen period payload keeps exactly its four
  sections — the revenue report lives on its own endpoint, never a fifth
  section on `period_summary`.
- `docs/user-guide.md` describes the section and the endpoint (§10, §14), the
  page table's `/reports` row names it, and the guide's captures came from a
  real kitchen run through the order endpoints plus one legacy counter sale.
- Verification: 23 tests pass — 12 unit (the service's totals, fixed-key
  breakdowns, two-path per-dish merge, both comp scopes and the reconciliation
  identity), 7 contract (the endpoint's payload shape, window grammar, the 400
  and 401 envelopes, service parity), and 4 page integration (page = API for
  the same window, the picker re-renders the section, a clerk and an anonymous
  visitor experience the page exactly as before).

## Staff accounts are manageable: `init`'s manager, the `staff` commands, the `/staff` page

- `crepos init` creates its account with the `manager` role and says so
  truthfully (`admin account 'admin' created (display name 'Administrator',
  role manager)`); re-running `init` over an existing database changes
  neither role nor password, and the output says so. Kitchens initialized
  since the 1.3 roles migration had their only account as a clerk — locked
  out of the manager gates the order-lifecycle specs already gate on — and
  the user guide's promote-first sqlite backfill instruction is gone.
- The new `crepos staff` family manages accounts host-side, against the
  resolved database path with no server running: `list` (login name, display
  name, role), `add` (a duplicate login name is refused naming the existing
  account), `set-role` (accepts `clerk`/`manager` only — anything else is
  refused naming the accepted values), and `reset-password` (the new
  password authenticates at sign-in immediately, the old is rejected).
  Passwords follow `init`'s prompt-or-flag pattern and are stored only as
  the project's PBKDF2 hash — never echoed by a command, endpoint, or page.
- The last-manager rule holds on every surface: a role change that would
  leave zero `manager` accounts is refused naming the situation, while
  adding a `manager` account is never blocked. A clerk-only kitchen recovers
  with `crepos staff set-role <login> manager` — the UI page is
  manager-only, so a clerk cannot self-promote through it.
- The manager-only staff API — `GET /api/staff`, `POST /api/staff`,
  `PUT /api/staff/{id}/role`, `PUT /api/staff/{id}/password` — runs over one
  shared staff service that the CLI and the page inherit: anonymous callers
  get the standard unauthorized envelope, clerks get the shared
  `manager_refusal` validation envelope naming the manager gate (the same
  refusal catalog and categories give), and role changes honor the
  last-manager rule.
- The manager-only `/staff` page (nav entry) lists every account with its
  role and offers role-change and password-reset forms posting to the
  endpoints above, re-reading the database after every write. A signed-in
  clerk gets the refusal page in words ("Managing the staff accounts
  requires a manager — your account is a clerk.") with no account data
  rendered; an anonymous visitor gets the `/signin` redirect as on every
  auth-gated page.
- `docs/user-guide.md` gains the Staff accounts section (§11) and the staff
  endpoints (§14); the catalog and categories sections no longer tell
  readers to promote the `admin` account first.
- Verification: 38 staff tests pass — unit (the shared service's rules,
  15), contract (the API envelopes, 9), CLI integration (8), page
  integration (5), and one end-to-end flow (1): fresh `init`, sign in as
  the init manager, add a clerk through the API (the page has no add
  control), reset its password and promote it from the page, confirm the
  manager-only transition is refused for the clerk at `fired`, and confirm
  the same transition succeeds after the promotion. The CLI outputs quoted
  in the guide were captured from the real commands against a scratch
  database.

## The kitchen database now takes scheduled, verified backups

- The `database-backup` change ships the capability the docs previously only
  claimed: with `CREPOS_BACKUP_DIR` configured, an in-process scheduler takes
  a backup cycle at the persisted cadence (`CREPOS_BACKUP_CADENCE`: `daily`
  default, `hourly` accepted); boundaries missed while the app is down are
  recorded as `missed` runs with reason `app-not-running`, and an unconfigured
  kitchen takes no copies and says so.
- One shared `run_cycle()` path (scheduler, `backup-now`, and
  `python -m app.backup.cycle`) runs under an exclusive lock: an online SQLite
  snapshot while the kitchen keeps serving writes, verified by `PRAGMA
  integrity_check`, before/after source row counts, per-table row-count
  comparison, and streamed SHA-256 — only a verified copy enters the manifest.
  Retention keeps the newest 7 daily + 4 weekly + 12 monthly copies and never
  prunes the newest local or offsite copy. State lives in atomic `state.json`
  and append-only `runs.jsonl` beside the copies, outside `kitchen.db`.
- With `CREPOS_OFFSITE` set, the kept set (copies plus the state records) is
  mirrored with `rsync -a --delete` to the one fixed destination and verified
  (local SHA-256, or remote checksum dry-run); an offsite failure leaves local
  protection current and reports `fully_protected: false` honestly. The shipped
  image does not carry `rsync` yet — `docs/backup.md` names this gap and the
  fix before the mirror can be enabled.
- The dashboard's Backup status section and the authenticated API
  (`GET /api/backup/status`, `GET /api/backup/runs`, and
  `PUT /api/backup/config` for the deliberate cadence change) render the real
  derived state — healthy, behind, failed, missed, no-backup-yet,
  not-configured, unreadable-state — with last good backup, next due, and
  local-vs-offsite protection, server-rendered with no client computation.
- The CLI gains the commands the restore runbook names: `backup-now` (one
  manual cycle through the same path), `backup-status` (state records only —
  it never opens `kitchen.db`, so it works when the database is lost), and
  `backup-verify <file>` (the restore check: integrity, row counts against
  the recorded reference, and the stock-reconciliation invariant, with exit
  codes that name the previous good copy to restore). `docs/backup.md` is now
  the shipped restore runbook built on the real commands.
- Verification: all 104 backup tests pass — `pytest -q` over the unit,
  integration, and contract backup suites (config, state, status, retention,
  offsite, scheduler, snapshot/verify, cycle, restore check, API, CLI) — and
  `scripts/smoke-test.sh` checks `GET /api/backup/status` as an authenticated
  200 that accepts `not-configured` as a valid state.

## The dashboard and docs no longer claim backups are configured

- Truth correction first (database-backup tasks 1.1–1.2): the dashboard's
  Backup status section no longer treats a configured `CREPOS_BACKUP_DIR` as
  evidence that automatic backups run — the repository has no backup cycle —
  and now states that automatic backups are not running for this kitchen and
  no copies of the kitchen database are being taken.
- `README.md`, `PRODUCT.md`, `docs/deployment-lxc.md`,
  `docs/homelab-agent-prompt.md`, `docs/user-guide.md`, `.env.example` and
  `docs/backup.md` no longer claim automatic backups are configured or
  running. `docs/backup.md` is an interim runbook: the offsite `rsync` timer
  and the nonexistent `backup-verify` instruction are removed, and the only
  safe interim recovery point is a manual online `sqlite3 .backup` copy.
- Governance: `openspec/config.yaml` now records `specs/002-db-backup` as the
  frozen drafted design reference owned by the `database-backup` change, not
  as already-implemented history.
- Verification: `pytest -q tests/integration/test_app_shell.py
  tests/integration/test_ui_feedback.py` passes — a configured backup
  directory no longer reads as running backups, and the env example no longer
  promises that setting it "can configure automatic backups".

## The staff screens gain interaction depth, and the order intake reads its lifecycle as a heat-coded chip

- The visual polish pass lands the interaction states the screens were
  missing: primary and ghost buttons darken on hover and press on active,
  inputs show a focus ring derived from the focus token via `color-mix`, card
  surfaces carry a subtle `--card-shadow` elevation (light and dark values),
  the sign-in form is a constrained column with generous field spacing, the
  header breathes with wider spacing, and nav links shift to full text color
  on hover. No behavior, API envelope, stored value, or payload key changes —
  the crêpe caramel brand, the 44 px tap bar, and the lifecycle heat language
  are preserved.
- The order intake screen now renders the order status inside a heat-coded
  chip (`<span class="chip chip-{{ status }}">`): cool while the order waits,
  warm while the kitchen is on it, green when the plate is done, grey once it
  has left, red when cancelled. The word always rides with the hue (FR-019's
  non-colour rule), and the machine hook carries the stored status name, so
  `ui-display-language` requirement 2 is satisfied, not modified.
- Governance: this change (`ui-display-polish`) retroactively supplies the
  spec/task reference and changelog entry the constitution's Definition of
  Done requires for user-visible changes. It declares `skip_specs: true` —
  no spec-level behavior changes; the heat-coding boundary is deferred to a
  follow-up governance rule.
- Verification: the full suite passes (1003 tests) and `ruff check src tests`
  is clean. The rendered `/signin` page at 1440×900 and 390×844 confirms the
  polish (`.impeccable/shots/`).

## The sales page reads its payment in kitchen words, and every staff timestamp carries its hook (pre-archive closure)

- Closes the two spec divergences design.md's Risks list flagged for archive
  (ui-display-language):
  - `/sales` printed the stored payment enum (`CASH`) on every sale heading. It
    now renders `payment_label` — "Cash", "Card", "Transfer" — while the API
    echo stays raw (contracts/http-api.md untouched). The two integration
    assertions that pinned the stored form (`test_sales_ui.py`,
    `test_sales_flow.py`) now pin the kitchen word.
  - Four staff screens printed a kitchen timestamp with no `<time datetime>`
    hook — the `/orders` header, the `/production` log, the `/recipes/{id}`
    version cards and the `/sales` listing — so those instants never hydrated
    to the reader's zone while the movement log beside them did. Each now wraps
    as stock's movement log already does: `<time datetime="{{ … | iso_time }}">`
    around the `human_time` text. One integration test per screen pins the hook
    against the API's own instant (`iso_time`/`human_time` from
    `app.ui.display`). The hydration script is unchanged — `app.js` selects
    `time[datetime]` generically.
- `.env.example` names `CREPOS_BACKUP_DIR` with the quickstart's value
  (`/backups/crepos`): the compose file mounts that directory, so an operator
  on the documented deploy path now learns the variable exists instead of the
  dashboard saying "not configured" forever. Pinned by
  `test_the_env_example_names_the_backup_variable`.
- Verification: RED-first (constitution Principle II) — seven tests failed
  against the pre-fix code (five new pins, two flipped assertions); after the
  fix the full suite passes (1002 tests) and `ruff check src tests` is clean.

## The recipes, production, stock and ingredient copy reads lean of em-dashes (1.4)

- P2 fix: the impeccable detector's `em-dash-overuse` advisory fired on the
  staff screens, but the baseline scan ran over the raw templates and so
  over-counted: Jinja `{# … #}` comments never render, which is why catalog and
  categories (and the bulk of stock and ingredient) came back as false
  positives. Checked against the rendered text, the real saturation was two
  screens — the recipes picker rendered 13 em-dashes and the production page 8,
  at or above the advisory's saturation count of 8. The rendered copy now leans
  on commas, colons and parentheses: the recipe picker's ingredient and
  nested-dish options read "Flour, kg, 0.60 EUR/unit" and "Crêpe Classique, v1,
  0.10 EUR/plate", and the production intro and deduction-preview paragraphs
  drop their em-dashes ("…the quantities that actually left the shelf: the same
  rows…", "…(never a whole batch rounded up)…"). Stock and ingredient already
  rendered a single em-dash (the shared page title), so their copy is unchanged.
  `impeccable detect` on the four rendered pages reports no em-dash findings.
- Pinned test-first (constitution Principle II):
  `tests/integration/test_staff_copy_emdash.py` renders the four screens and
  pins that each stays below the advisory's saturation count — RED against the
  pre-fix templates (`/recipes renders 13 em-dashes`), GREEN after. The two
  picker assertions that pinned the old em-dash option labels now pin the comma
  labels (`test_recipes_ui.py`, `test_nested_recipes_flow.py`).
- Verification: the full suite passes (996 tests) and `ruff check src tests`
  is clean.

## The dashboard's unpriced note pluralizes its count (1.3)

- F14 fix: the dashboard's unpriced note used to read "1 item(s) have no
  price recorded, so they carry no value in that total" — a pluralization hack
  that reads wrong at every count. Its count phrase now agrees with its count:
  one unpriced item reads "1 item has no price recorded, so it carries no
  value in that total"; several read "N items have no price recorded, so they
  carry no value in that total". The guidance half of the note is unchanged
  (ingredient-price-entry R3): it still says prices are recorded on the
  ingredient's page and links to /stock, and the count still comes from
  `stock_valuation`, printed verbatim.
- Pinned test-first (constitution Principle II):
  `tests/integration/test_app_shell.py` gains
  `test_the_unpriced_note_pluralizes_its_count` — it renders `/` with one
  unpriced ingredient and then two, pinning the singular form ("1 item has …,
  so it carries …") and the plural form ("2 items have …, so they carry …"),
  and asserting neither state carries the "item(s)" hack. The two pre-existing
  unpriced-note tests (both scenarios have exactly one unpriced item) now pin
  the singular wording. All three were RED against the pre-fix template and
  are GREEN after the fix.
- Verification: the full suite passes (995 tests) and `ruff check src tests`
  is clean.

## The dashboard's Backup status section states the shipped truth (1.2)

- F7 fix: the dashboard's `#backup-status` paragraph used to promise a future
  feature ("automatic database backups will appear here once feature 002
  provides them"). It now states the shipped truth of the backup
  configuration: whether automatic backups are configured now. With no
  `CREPOS_BACKUP_DIR` set — the default — it reads "Automatic backups are not
  configured for this kitchen — no copies of the kitchen database are being
  taken."; with a usable `CREPOS_BACKUP_DIR` set at startup it reads
  "Automatic backups are configured for this kitchen."
- `CREPOS_BACKUP_DIR` joins the startup configuration (`AppConfig.backup_dir`,
  optional; unset keeps backups off). Set, it is validated at startup: a
  missing or unwritable directory aborts the app with an actionable message
  naming the variable and the fix (constitution Quality Standards; the
  variable name and the validation rule are the ones
  `specs/002-db-backup`'s quickstart already names). The `/` route passes
  `backup_configured` to the template; the section keeps its `id` and its one
  paragraph (research R7, contracts/pages.md §4) so feature 002 can grow it
  into the full backup state. The section reports the configuration state;
  running the scheduled cycle itself stays feature 002's delivery —
  `docs/backup.md`'s implementation checklist tracks it.
- Pinned test-first (constitution Principle II): both states are pinned in
  `tests/integration/test_app_shell.py` —
  `test_the_backup_section_states_not_configured_without_a_future_promise`
  (the default state, also pinning that no "feature …"/"will …" promise
  remains) and
  `test_the_backup_section_states_configured_when_the_backup_dir_is_set`
  (the configured state) — plus the two startup-validation tests
  (`test_an_unusable_backup_dir_fails_startup_naming_the_variable` and
  `test_an_unwritable_backup_dir_fails_startup_naming_the_variable`). All
  four were RED against the pre-fix code and are GREEN after the fix; the
  pre-existing one-paragraph/no-dead-divs test passes unchanged.
- Verification: the full suite passes (994 tests) and `ruff check src tests`
  is clean.

## The stock page's headings run in unbroken level order (1.1)

- F9 fix: the stock page's "Add an ingredient" form used to open at `<h3>`
  directly below the page's `<h1>` — a skipped level that assistive
  technology and outline readers hear as a missing rung. It now opens at
  `<h2>`, the same level as the "Record a movement" card and the "Movement
  log" section below it, so the rendered headings read h1 → h2 → h2 → h2
  with no skip. `app.css`'s row-placement rule for the form heading moves
  from `form.new-ingredient h3` to `form.new-ingredient h2` with the
  element; the heading otherwise takes the page's shared `h2` styling.
- Pinned test-first (constitution Principle II):
  `tests/integration/test_stock_overview.py` gains
  `test_the_stock_page_headings_run_in_unbroken_level_order` — it renders
  `/stock` and pins the exact heading sequence ((1, "Stock overview"),
  (2, "Add an ingredient"), (2, "Record a movement"), (2, "Movement log"))
  plus the general invariant that no heading skips a level going down. RED
  against the pre-fix template (`(3, 'Add an ingredient') != (2, 'Add an
  ingredient')`), GREEN after the fix.
- Verification: the full suite passes (990 tests) and `ruff check src tests`
  is clean; the other `/stock` readers (`test_signin_ui.py`,
  `test_ingredient_details_ui.py`) are unaffected.

## Catalog group creation works on an upgraded kitchen (catalog-group-creation-fix)

Creating a topping group now works on a kitchen whose database predates the
shared-topping-catalog rewire. Until this fix, **Create group** on `/catalog`
answered a server error on exactly those kitchens — the screen rendered and
listed "0 group(s) on file", but no manager could add a group, and the
order-intake topping picker stayed empty for every dish. Freshly installed and
test kitchens were never affected, which is why the suite did not catch it.

- **The startup migration heals the legacy column.** `modifier_group` shipped
  with `recipe_version_id NOT NULL` (groups were per-version snapshots). The
  rewire made the column nullable in the model but SQLite cannot drop a `NOT
  NULL` in place, so an upgraded kitchen kept refusing every global group:
  `POST /api/modifier-groups` failed with an `IntegrityError` and the request
  answered 500. `create_schema` now rebuilds that table in place when the
  inspector still reports the anchor `NOT NULL` — the current shape (nullable
  `recipe_version_id`, `name`, `hidden`, `UNIQUE (recipe_version_id, name)`),
  rows copied with their ids preserved, then `PRAGMA foreign_key_check` and
  `foreign_keys` restored.
- **No manual production SQL.** The rewire's migration had deferred this detach
  to a hand-run step on the live database, and that step never ran — the
  reason the defect reached a kitchen at all. It is now part of startup, so
  deploying the fix heals the live database on the next restart. Foreign keys
  are switched off around the rebuild because `recipe_modifier_group`
  references the table, and any referential violation aborts startup with an
  actionable message rather than leaving a half-healed schema.
- **Existing rows are untouched.** Every group keeps its id, name, version
  anchor and `hidden` flag, and every dish reference and order-line snapshot
  keeps resolving. A legacy version-scoped group stays version-scoped: it is an
  immutable snapshot and is not promoted into the global catalog listing.
- **No spec change and no new endpoint.** `order-modifiers` already requires
  that "Managers SHALL be able to create, edit, and hide modifier groups and
  options"; this restores that promised behavior on upgraded databases. The API
  surface, payloads and the `/catalog` screen are unchanged, and
  `docs/user-guide.md` §5 already documented group creation as working.

Coverage: `tests/unit/test_modifier_group_migration.py` (3) builds both shapes
an upgraded kitchen can carry — the pure pre-rewire table, and the live shape
where the `hidden` column arrived but the detach never did — and asserts the
heal, the surviving rows and references, and idempotence;
`tests/integration/test_catalog_group_creation.py` drives the endpoint the
catalog screen's form posts to on a migrated legacy database and checks the new
group is listed. The full suite (975 tests) and `ruff check src tests` are green.

## The minimum is recorded from the ingredient's page (ingredient-minimum-entry)

The minimum reorder level is now recorded from the ingredient's details page
— the home of the ingredient's per-ingredient properties — and `/stock`
keeps the read-only minimum surface it compares against: the Minimum column,
the low-stock badges, the below-minimum count and the low-first ordering
stay, while the card that used to edit the minimum from the overview is gone.
Delivered task by task (1.1–3.1); this entry is the change's user-visible
summary (constitution Principle V).

- **The page records a minimum.** The **Save minimum** form on the
  ingredient's page posts the reorder level through
  `PATCH /api/ingredients/{id}` — the existing endpoint, no page-only write
  route (INV-1) — carrying only the required `min_stock_quantity` input and
  its status line. The recorded minimum is in force the moment it is
  recorded: the stock overview's badge and below-minimum count follow it on
  the next read, no movement is written, and a refused minimum shows the
  endpoint's refusal in the status line and changes nothing (spec R1).
- **The form reflects the stored minimum.** The field is pre-filled
  server-side with the stored minimum as the row prints it, labelled with
  the registered unit of measure — the page never computes or converts the
  figure, and the label never follows the display-unit preference (spec R2).
- **The card leaves /stock.** The overview carries no minimum-edit control —
  no `edit-picker` form, no "Save minimum" button — while the read-only
  minimum surface stays, and every stock row's name opens the ingredient's
  page, where the minimum is recorded (spec R3). The card's machinery leaves
  with it (constitution Principle I): the `edit-picker` sync block and its
  `data-min` attributes, the `edit-picker`/`edit-status` selectors in
  `app.css` and the `highlightSelector` branch for the PATCH endpoint —
  `rg 'edit-picker|edit-status|data-min|data-kind="edit"'` finds nothing in
  `src/`.
- **The guide matches.** `docs/user-guide.md`'s "Edit the minimum" section
  describes the delivered surface — the minimum is recorded from the
  ingredient's page, in force immediately, not a stock movement — and the
  pages table drops "set-a-minimum" from `/stock` and lists the ingredient
  page's forms.

No schema change and no new endpoint: the page writes through the existing
`PATCH /api/ingredients/{id}` — the endpoint the card used — and the API's
row shape is unchanged. Coverage:
`tests/integration/test_ingredient_details_ui.py` (22) pins the form and
`tests/integration/test_stock_overview.py` (30) pins the read-only overview
— 52 passed.

## The guide's minimum section describes recording from the ingredient's page (3.1)

- `docs/user-guide.md`'s "Edit the minimum" section (§3 Stock) now describes
  the delivered surface (ingredient-minimum spec R1/R2): the minimum reorder
  level is recorded from the ingredient's details page — its **Save minimum**
  form posts `min_stock_quantity` through `PATCH /api/ingredients/{id}`, the
  same call a script uses — pre-filled server-side with the stored minimum as
  the row prints it and labelled with the registered unit of measure, never
  computed or converted. A recorded minimum is in force immediately and is not
  a stock movement: no balance changes and no movement is written; the badge
  and the "N item(s) below minimum" count follow on the next read (the
  comparison is still made by the server), and a refused minimum shows the
  endpoint's refusal in the status line and changes nothing.
- `/stock` keeps the read-only minimum surface — the Minimum column, the
  badge and the low-items-first ordering, with no control that changes a
  minimum — and the API PATCH is described as the path that remains for
  scripts (the curl block is kept, its output still valid).
- The pages table: the `/stock` row drops "set-a-minimum" (it now lists
  balances, the low-stock badge, the add-ingredient form, the
  record-a-movement card and the movement log); the `/ingredients/{id}` row
  lists the page's forms — record a price, change the display unit and edit
  the minimum — including the price form it never mentioned.
- Verified: no stale reference to the pre-card per-row toggle or the card
  remains (`rg -i "edit minimum|set-a-minimum|edit-picker|Save minimum"` —
  the only "Save minimum" hit is this section's description of the page's
  form; the file's `toggle` hits are the recipes page's topping-group
  toggles); every claim cross-checked against the delivered
  `ingredient.html` form and `/stock`'s read-only surface. Docs-only change;
  no code touched.

## The card leaves /stock — GREEN (2.2)

- `/stock` no longer carries the "Set a minimum" card (ingredient-minimum
  R3): the overview keeps its read-only minimum surface — the Minimum
  column, the low-stock badges, the below-minimum count and the low-first
  ordering — and the minimum is recorded from the ingredient's page, where
  the 1.2 form lives. The 2.1 absence test is GREEN: the page carries no
  `edit-picker` form, no `data-kind="edit"` form and no "Save minimum"
  button.
- The card's machinery leaves with it (constitution Principle I): the
  `edit-picker` sync block and its `data-min` option attributes in the
  template, the `edit-picker`/`edit-status` selectors in `app.css`, and the
  picker mentions in the `app.js` header docs, the `isEndpointForm`
  docstring and the `ui/stock.py` module docstring —
  `rg 'edit-picker|edit-status|data-min|data-kind="edit"'` finds nothing
  in `src/`.
- The "Choose an ingredient first" guard is narrowed, not deleted: the
  movement card keeps it — the task's guard-branch removal lands on the
  edit card only, the proposal leaves the movement card untouched, and
  without the guard an unchosen submit would post to the page URL instead
  of being refused.
- The `highlightSelector` branch for `PATCH /api/ingredients/{id}` leaves
  with the card too: it was introduced with it (66f98db) to mark the
  balance row after a page-side minimum edit, and highlights are
  page-local (keyed by pathname) — with the card gone, the only pages
  that patch that endpoint are the ingredient's page forms, which carry
  no balance row to mark.
- Verification: the 2.1 absence test and the three API-level minimum tests
  (badge, no-movement, refusal) pass; the focused run is 498 passed
  (`test_stock_overview.py`, `test_ingredient_details_ui.py`,
  `test_stock_contract.py`, `tests/unit`); `ruff check src tests` and
  `node --check app.js` clean. Walked in a real browser: `/stock` renders
  with no console errors and no card, the movement card's guard still
  refuses an unchosen submit ("Choose an ingredient first.", no request),
  its picker still builds the endpoint from the choice, and a recorded
  movement flows end to end — balance and log follow on the reload.

## RED: the stock overview carries no minimum-edit control (2.1)

- `tests/integration/test_stock_overview.py` pins spec R3 "The stock overview
  keeps the read-only minimum surface" before 2.2 lands (constitution
  Principle II): `test_the_overview_carries_no_minimum_edit_control` replaces
  the card-markup test — the overview carries no `edit-picker` form, no
  `data-kind="edit"` form and no "Save minimum" button, while the Minimum
  column, the badges and the low-first ordering stay pinned by the
  balance-table tests. The `EDIT_CARD_RE`/`EDIT_OPTION_RE` helpers leave with
  the test that used them.
- The FR-007 regression test keeps what survives the card: the filters and
  the movement card stay pinned in the renamed
  `test_the_filter_controls_and_the_movement_card_are_unchanged` (the minimum
  card is gone from `/stock`); the stale file-header paragraph — it still
  described per-item `form.edit` minima — and the section comments now
  describe the read-only surface.
- RED by design: the absence test fails against the current page — the card
  still exists — until 2.2 removes it from `stock.html` and `app.js`.
  Assertions proven by temporarily removing the card from the template
  (30/30 passed), template then restored byte-for-byte; the file's other 29
  tests pass and `ruff check src tests` is clean.

## The minimum form on the ingredient details page — GREEN (1.2)

- `ingredient.html` now carries the minimum form the 1.1 tests pinned: a
  fixed action on `PATCH /api/ingredients/{id}` — the existing endpoint
  (INV-1: no page-only write route) — carrying only the required
  `input[name=min_stock_quantity]` and its status line (spec R1). The field
  is pre-filled server-side with the stored minimum as the row prints it,
  labelled with the registered unit of measure — never computed or converted,
  even when the display unit changes (spec R2). A recorded minimum takes
  effect immediately: `/stock`'s badge and below-minimum count follow it on
  the next read, and a refused minimum shows the endpoint's message and
  changes nothing.
- The form follows the display-form pattern on the page: the shared submit
  core posts the one field as JSON to the form's own action — the `/api/`
  action is the hook, so `app.js` is unchanged — and its own
  `data-kind="minimum"` keeps it distinguishable from the display form,
  which patches the same endpoint for the same ingredient (the session-expiry
  refill key). `app.css` gives the form the shared form-card styling and its
  status line its own row, with the error/ok colours every other entry form's
  status has. The `/stock` minimum card is untouched until group 2.
- Verification: the five 1.1 tests pass (GREEN) — 22/22 in
  `test_ingredient_details_ui.py`, including the no-collision check (unique
  `data-kind` per form, each form sending only its own keys); the PATCH API
  tests stay GREEN (`test_stock_contract.py`); the stock overview's card and
  API-level minimum tests are untouched and still pass
  (`test_stock_overview.py`); `ruff check src tests` is clean.

## RED tests for the minimum form on the ingredient details page (1.1)

- `tests/integration/test_ingredient_details_ui.py` pins the minimum-form
  surface before 1.2 lands (constitution Principle II; ingredient-minimum-entry
  spec R1/R2): the details page carries a minimum form with a fixed action on
  `PATCH /api/ingredients/{id}` — the existing endpoint, INV-1: no page-only
  write route — `data-method="PATCH"` and its own `data-kind` (the
  session-expiry refill key that keeps the page's price and display forms
  distinguishable, since the display form patches the same endpoint for the
  same ingredient), carrying only `input[name=min_stock_quantity]` (required)
  and its status line.
- The pre-fill tests pin R2 "the form reflects the stored minimum": the field
  holds the stored minimum byte-for-byte as the row prints it, labelled with
  the registered unit of measure — and when the display unit changes the
  figure never converts: the registered-unit string stays, never the
  display-unit one.
- The saved scenario posts the payload the shared submit core sends
  (`{"min_stock_quantity": "2.000"}`) to the action parsed from the page's own
  markup: the API row, /stock's Minimum cell, the badge, the below-minimum
  count and the page's own pre-fill all follow on the next read, and the
  ledger gains no movement (a PATCH is not a movement).
- The refused scenario posts `{"min_stock_quantity": "-1.000"}` through the
  same action: the endpoint's 400 VALIDATION_ERROR names `min_stock_quantity`
  — the message the status line shows verbatim — and the stored minimum, the
  page's pre-fill, /stock's row and the ledger all stand unchanged.
- RED by design: all five tests fail against the current page — it carries no
  minimum form — until 1.2 implements it following the display-form pattern.
  Assertions proven against a throwaway stub of the pinned markup (22/22
  passed), stub then removed; the file's other 17 tests still pass and
  `ruff check src tests` is clean.

## Prices are recorded from the ingredient's page (ingredient-price-entry)

The ingredient's details page is now where prices are recorded: it shows the
price in force, carries the form that records a new one, and the dashboard's
note about unpriced items points at a surface that can actually record a
price. Delivered task by task (1.1–3.2); this entry is the change's
user-visible summary (constitution Principle V).

- **The page records a price.** The **Record price** form posts the unit cost
  through `POST /api/ingredients/{id}/prices` — the existing endpoint, no
  page-only write route (INV-1) — carrying only the required `unit_cost`
  input and its status line. The price is in force the moment it is recorded:
  the form carries no `effective_from` control, so backdating and scheduling
  remain API-only. The recorded price becomes the price in force — the
  previous one stays in the append-only history — and a refused price shows
  the endpoint's message in the status line and appends no row (spec R1).
- **The page shows the price in force.** `Price in force: 3.50 EUR per kg`
  per the registered unit of measure — the price service's own output
  (`costing.price_at` + `format_cents`), never recomputed for the display
  unit — or `Price in force: no price recorded`, never a zero or a blank
  (spec R2). The shared `ingredient_row`/API shape is unchanged.
- **The dashboard's unpriced guidance is truthful.** The note keeps its
  count — "N item(s) have no price recorded, so they carry no value in that
  total" — and says prices are recorded on the ingredient's page, linking to
  Stock as the surface that reaches those pages: every stock row's name opens
  the ingredient's details page (spec R3).
- **The guide matches.** `docs/user-guide.md`'s Prices paragraph describes the
  delivered surface: a price is recorded from the ingredient's page,
  effective immediately; the API path remains for backdated or scheduled
  prices.

No schema change and no new endpoint: the page writes through the existing
price endpoint and reads through the existing price service. Coverage:
`tests/integration/test_ingredient_details_ui.py` pins the price line and the
form (17 tests), `tests/integration/test_app_shell.py` pins the dashboard
note.

## The dashboard's unpriced note points at the ingredient's page (3.2)

- The landing page's note for items with no price recorded no longer sends
  managers to a price form that does not exist under Stock: it says prices are
  recorded on the ingredient's page and links to Stock as the surface that
  reaches those pages — every stock row's name opens the ingredient's details
  page, where the price is recorded (ingredient-price-entry spec R3).
- The note keeps its count — "N item(s) have no price recorded, so they carry
  no value in that total" — and the unpriced figure itself is unchanged: still
  `stock_valuation`'s number, printed verbatim.

## RED tests for truthful unpriced guidance on the dashboard (3.1)

- `tests/integration/test_app_shell.py` pins the landing note before 3.2 lands
  (constitution Principle II; ingredient-price-entry spec R3): the unpriced
  note must keep counting — "N item(s) have no price recorded" — but say
  prices are recorded on the ingredient's page, and link to `/stock`: the
  surface that reaches the ingredient pages, since every stock row's name
  links to `/ingredients/{id}` — instead of sending managers to a price form
  that does not exist under Stock.
- The note is read as `<p class="note">`: the count phrase stays, the words
  "ingredient" and "page" must appear in it, its only link must be `/stock`,
  and the old directive "record a price under Stock" must be gone.
- RED by design: the test fails against the current note — it still presents
  `/stock` as the place a price is recorded — until 3.2 rewords the note and
  its link; the unpriced count itself is unchanged. Assertions proven against
  a throwaway stub of the pinned wording (22/22 passed), stub then removed;
  the file's other 21 tests still pass and `ruff check src tests` is clean.

## The user guide's Prices paragraph describes the delivered price surface (2.3)

- `docs/user-guide.md`'s Prices paragraph (§3 Stock) now describes the delivered
  surface (ingredient-price-entry spec R1/R2): a price is recorded from the
  ingredient's details page — the **Record price** form posts the unit cost
  through the same endpoint a script uses and the price is in force the moment
  it is recorded, the form carrying no date because backdating and scheduling
  remain API-only — and the page's price line shows it per the registered unit
  (`Price in force: 0.60 EUR per kg`) or states `Price in force: no price
  recorded`, never recomputed for the display unit. A refused price shows the
  endpoint's refusal in the form's status line and appends no row.
- `POST /api/ingredients/{id}/prices {unit_cost, effective_from?}` is described
  as the API path that remains for backdated or scheduled prices; without
  `effective_from` the server stamps the moment of recording, which is what
  makes the page's price effective immediately. The receipt, waste/correction
  and append-only-history facts of the paragraph are unchanged.
- The quoted lines were captured live against a seeded database: Flour's price
  line, an ingredient created without a price stating `no price recorded`, the
  recorded price (12.50 EUR per kg) replacing it, and the refusal of a
  money-finer-than-a-cent figure appending no row.
- User-visible behavior (constitution Principle V): managers record prices from
  the ingredient's page, effective immediately; the API path remains for
  backdated and scheduled prices.

## The price form on the ingredient details page — GREEN (2.2)

- `ingredient.html` now carries the price form the 2.1 tests pinned: a fixed
  action on `POST /api/ingredients/{id}/prices` — the existing endpoint
  (INV-1: no page-only write route) — carrying only the required
  `input[name=unit_cost]` and its status line (spec R1). The price is
  effective immediately, so the form carries no `effective_from` control:
  backdating and scheduling remain API-only. The field carries no numeric
  placeholder — every figure on the page stays service output (FR-012).
- The form follows the display-form pattern on the page: the shared submit
  core posts the field as JSON to the form's own action — the `/api/` action
  is the hook, so `app.js` is unchanged — shows the endpoint's refusal
  message verbatim in the form's status line, and reloads to re-read the
  figures after a recorded price. `app.css` gives the form the shared
  form-card styling and its status line its own row, with the error/ok
  colours every other entry form's status has.
- Verification: the three 2.1 tests pass (GREEN) — 17/17 in
  `test_ingredient_details_ui.py` — the price API tests stay GREEN
  (`test_costing_flow.py`, `test_missing_price.py`), the full suite runs
  965 passed, and `ruff check src tests` is clean.

## RED tests for the price form on the ingredient details page (2.1)

- `tests/integration/test_ingredient_details_ui.py` pins the price-form
  surface before 2.2 lands (constitution Principle II; ingredient-price-entry
  spec R1): the details page carries a price form with a fixed action on
  `POST /api/ingredients/{id}/prices` — the existing endpoint, INV-1: no
  page-only write route — carrying only `input[name=unit_cost]` (required)
  and its status line, with no `effective_from` control (backdating and
  scheduling remain API-only).
- The recorded-price scenario posts the payload the shared submit core sends
  (`{"unit_cost": "4.25"}`) to the action parsed from the page's own markup:
  the price takes effect immediately — the newest-first history's first row
  is the recorded 4.25 — the page then shows it as the current price, and
  the "no price recorded" statement is gone.
- The refused scenario posts `{"unit_cost": "not-a-price"}` through the same
  action: the endpoint's 400 VALIDATION_ERROR names `unit_cost` — the message
  the status line shows verbatim — the price history gains no row, and the
  page still states "no price recorded".
- RED by design: all three tests fail against the current page — it carries
  no price form — until 2.2 implements it following the display-form pattern.
  Assertions proven against a throwaway stub of the pinned markup (17/17
  passed), stub then removed; the file's other 14 tests still pass and
  `ruff check src tests` is clean.

## The current price on the ingredient details page — GREEN (1.2)

- `GET /ingredients/{id}` now carries the price in force in its context —
  `costing.price_at(session, id, utc_now())` rendered with
  `units.format_cents` — and `ingredient.html` prints it read-only: "3.50 EUR
  per kg" for a priced ingredient, "no price recorded" for one with no price
  row in force (ingredient-price-entry spec R2). The figure is the price
  service's own output per the registered unit of measure, never recomputed
  for the display unit, and a zero price is never printed in its place.
- The shared `ingredient_row`/API shape is unchanged: the price read is the
  page's own, through the same `price_at` the recipe picker already uses, and
  the seeded prices already reach `/stock` through its movement log — so the
  details page still prints no figure `/stock` does not (FR-012/SC-003).
- Verification: both 1.1 tests now pass (GREEN) — 14/14 in
  `test_ingredient_details_ui.py` — the stock contract and overview tests
  (43) stay GREEN, the full suite runs 962 passed, and `ruff check src
  tests` is clean.

## RED tests for the current price on the ingredient details page (1.1)

- `tests/integration/test_ingredient_details_ui.py` pins the current-price
  surface before 1.2 lands (constitution Principle II; spec R2): the details
  page shows the price in force per registered unit of measure for an
  ingredient that has one, and states "no price recorded" for an ingredient
  that has none.
- The priced scenario records the price through `POST
  /api/ingredients/{id}/prices` with no receipt — the ingredient nobody has
  bought — so the empty ledger proves the printed figure comes from the price
  line, not a movement row: the page must print the price history's
  newest-first first row byte-identically (the `format_cents` output, 3.50 EUR
  per kg) and must not print 0.0035, the per-gram recomputation of the same
  price that showing it per the display unit would look like.
- The unpriced scenario reads its precondition from the API (an empty price
  history), then requires the page to state "no price recorded" and to carry
  no standalone "0.00" figure — a zero price is exactly what the spec refuses
  ("rather than showing a zero or blank price").
- RED by design: both tests fail against the current page — it prints no
  current price at all — until 1.2 carries `costing.price_at` +
  `format_cents` in the details route's context and `ingredient.html` prints
  it read-only. Assertions proven against a throwaway stub of the pinned
  interface (14/14 passed), stub then removed; the file's other 12 tests
  still pass and `ruff check src tests` is clean.

## Dish categories reach the user guide (5.3)

- `docs/user-guide.md` gains **§6 "Dish categories"** between the topping
  catalog and production: the manager's `/categories` screen (create with the
  unique-name refusal, rename/reorder by PATCH, the guarded retire), the recipe
  forms' category picker with the explicit-null move-out the guarded retire
  needs, the catalog's additive `category` key, and the intake screen's
  category sections — one section per category that has dishes in the
  manager's display order, the uncategorized dishes together in the trailing
  "Uncategorized" section, and the add-line form rendering the same sections.
  The contents, pages table, refusals table and endpoint reference carry the
  new screen, the three `/api/categories` endpoints and the catalog's new key.
- Every output quoted was captured live against a seeded database: the section
  order the manager curated (Postres reordered behind Bebidas), the retire
  refusal while a dish references the category, the move-out-then-retire path,
  the retired category refused as assignable, and the clerk's refusal on every
  endpoint and on the screen itself.
- User-visible behavior (constitution Principle V): managers group dishes into
  curated categories; clerks order from the intake grid's category sections.

## RED tests for the intake grid's category sections (5.1)

- The file pins the intake grid's category sections before 5.2 lands
  (constitution Principle II; spec R3, design D8): the order intake screen
  presents dishes grouped by their category, in the manager's display order,
  with dishes with no category grouped together after all categorized dishes.
- One `<section class="dish-section">` per category that has dishes, in
  `sort_order` display order — the fixture creates Bebidas at sort_order 1 and
  re-displays it at sort_order 9, Postres at sort_order 2, so the page must
  show Postres first: display order, not creation order. Each dish's radio
  card sits inside its own category's section; a category without dishes
  renders no section.
- Uncategorized dishes (the seeded Crêpe Classique at 3.00 EUR / plate and the
  new Café con Leche at 4.00 EUR / plate) land together in one trailing
  section titled "Uncategorized" — a section that exists exactly when
  uncategorized dishes do, including when the D9 no-backfill migration lands.
- Change 1's card mechanics stay pinned inside the sections: one
  `name="recipe_id"` radio group across all sections, every dish exactly once,
  exactly one checked radio (the first versioned dish in DOM order), and the
  version-less dish's disabled card inside its category's section.
- Add-line parity (1.2): the order's add-line form renders the same category
  sections as the start form.
- RED by design: the 4 tests fail against today's flat grid until 5.2 wraps
  the cards in per-section containers. The assertions were proven against a
  throwaway stub of the pinned markup (all 4 passed against it, plus the 23
  existing intake tests; the stub was then removed).
- `ruff check src tests` clean.

## The recipe forms' category picker lands (4.3)

- Both recipe forms now carry the **category picker** (design D4, D7):
  "Uncategorized" first, then every non-retired category in the manager's
  display order — the same ordering the categories screen lists them in —
  with the dish's current category selected in the editor. A retired
  category is never offered (spec R5), and the picker is there from the
  first dish.
- The picker is the unblock path the guarded retire needs (D4): choosing
  "Uncategorized" and saving moves the dish out of its category, so the
  category can then be retired. The shared `/static/app.js` posts the empty
  choice as an explicit `category_id: null` — an omitted key would leave the
  category alone (3.2) — and a chosen category rides the save as its id,
  through the same `POST /api/recipes` / `PUT /api/recipes/{id}` endpoints an
  API client uses (INV-1): no page-only write path.
- Verification: group 4.1's 6 picker tests pass (GREEN) — display order with
  no retired category offered, the current category selected, "Uncategorized"
  from the first dish, a chosen category moving the dish on save, the
  move-out-then-retire path end to end through the screens' own forms, and
  the new-dish form creating in the chosen category or uncategorized. The
  file's 10 screen tests stay GREEN; the full suite runs 956 passed — the
  4.2 baseline of 950 plus those 6 — with no failures left;
  `ruff check src tests` clean; `node --check app.js` clean.

## The manager's categories screen lands (4.2)

- `GET /categories` is the manager-only categories screen (design D6,
  parallel to the toppings catalog): every category in the manager's display
  order — retired ones included, badged "retired", because the guarded retire
  keeps the row (design D3) — each naming the dishes that reference it, so a
  manager sees what a retirement will reach before attempting it. The gate
  and the manager-only nav link mirror the catalog screen's: a clerk's
  navigation gets the refusal page in words with a link back, every other
  caller the endpoints' own `manager_refusal` envelope.
- Every control is a form posting JSON to the manager-gated endpoint that
  owns the operation (`/api/categories…`, 2.2), via the shared
  `/static/app.js` — no second write path (INV-1): create, rename (live on
  every dish's catalog row, design D5), reorder (`sort_order` carried as a
  whole number, beside `NUMERIC_FIELDS` — the endpoint refuses a string), and
  the guarded retire, which keeps the endpoint's own refusal — a category a
  dish still references is refused in the endpoint's terms until the dishes
  are moved out through the recipe editor (design D4).
- Verification: group 4.1's 10 screen tests pass (GREEN) — gate, listing and
  CRUD through the screen's own forms. The file's 6 picker tests stay RED by
  design — the pinned "the recipe form carries the category picker (D7)"
  assertion — until 4.3 lands the picker. The full suite runs at 950 passed
  with those 6 the only failures (the 3.2 baseline of 940 plus the 10 screen
  tests), and `ruff check src tests` is clean.

## Categories screen and recipe-page category picker tests (4.1)

- `tests/integration/test_categories_ui.py` pins the manager-only categories
  screen before 4.2 lands (constitution Principle II): the gate (anonymous
  navigation → sign-in, clerk → the refusal page in words and the endpoints'
  `manager_refusal` envelope, manager-only nav link), the listing
  (`category_listing` answers every category in display order, retired
  entries included with `hidden`, each row exactly
  `{id, name, sort_order, hidden, referenced_by}` with the referencing dish
  names), and CRUD through the screen's own forms — create, rename (live on
  the dish's catalog row, design D5), reorder (`sort_order` carried as a
  whole number, the page re-rendering in the new order), and the guarded
  retire: an empty category hides with the row staying, a referenced category
  is refused in the endpoint's own terms, leaving the dish's reference
  intact (spec R1/R4, design D3/D6).
- The picker on both recipe forms is pinned before 4.3 lands (design D4/D7):
  "Uncategorized" first, then the non-retired categories in display order,
  the dish's current category `selected`, no retired category offered — and
  the saves built from it: the editor's "Uncategorized" sends an explicit
  `category_id: null` (an omitted key would leave the category alone), the
  move-out path that unblocks retiring a referenced category, end to end
  through the screen's own forms.
- RED by design: the file fails at collection (`ModuleNotFoundError:
  app.ui.categories`) until 4.2 lands the screen and 4.3 the picker. The
  assertions were proven against a throwaway stub of the pinned interface
  (16/16 passed), then the stub was removed; `ruff check src tests` clean.

## Recipe saves carry the category; the catalog reports it — GREEN (3.2)

- Both saves now carry the category (design D7): `POST /api/recipes` creates
  a dish in a category when `category_id` names one, and `PUT
  /api/recipes/{id}` moves a dish to a category — an explicit `category_id:
  null` moves it out again, the unblock path that lets a retired category be
  emptied (design D4). A `PUT` that omits the field leaves the dish's
  category alone, so a price-only save never strips it.
- Every assignment rides the one guard `services/categories.py::assignable_category`
  (spec R5): a retired category is refused in the guard's own terms — the
  refusal names the retired category — before anything is written, leaving no
  dish behind from the POST and the dish's category untouched by the PUT; an
  unknown category is `NOT_FOUND`.
- Each catalog row reports the dish's category as the additive `category`
  key (design D5): the category's live row `{id, name, sort_order}` — a
  rename is reflected on every dish's entry, never a snapshot — or `null`
  when uncategorized (spec R6). The header keeps every contract key, so the
  subset-asserted catalog contract tests stay valid.
- Verification: group 3.1's 8 tests now pass (GREEN) — the saves carry the
  category and the catalog reports it — the full suite (940 tests) passes,
  and `ruff check src tests` is clean.

## Recipe saves carry the category; the catalog reports it (3.1)

- `tests/integration/test_recipe_categories.py` pins the recipe save path and
  the catalog before 3.2 lands (constitution Principle II): `POST
  /api/recipes` and `PUT /api/recipes/{id}` accept `category_id` — a new dish
  can be created in a category, a save moves a dish to a category, and an
  explicit `category_id: null` moves it out again (design D4's unblock path)
  — with every assignment observable on `GET /api/recipes` (spec R2/R6,
  design D7).
- Each catalog row carries an additive `category` key (design D5): the
  category's live row `{id, name, sort_order}` — a rename is reflected on
  every dish's entry — or `null` when uncategorized (spec R6), while the
  header keeps every contract key, so the subset-asserted catalog contract
  tests stay valid.
- The retired-category guard rides on the saves (spec R5, design D7): both
  saves refuse a retired category in the guard's own terms — the refusal names
  the retired category, not an unknown field — leaving no dish behind from the
  POST and the dish's category untouched by the PUT; an unknown category is
  `NOT_FOUND`, the vocabulary `assignable_category` answers (2.1).
- RED by design: all 8 tests fail today — the saves refuse `category_id` as
  an unknown field, the catalog has no `category` key — until 3.2 carries the
  category through the save path and adds the catalog key. The assertions were
  proven against a throwaway stub of the pinned interface (8/8 passed), then
  the stub was removed; `ruff check src tests` clean.

## The dish categories API lands, with the guarded retire (2.2)

- The manager-gated category endpoints exist: `POST /api/categories` creates a
  category (unique, trimmed name; new categories append at the end of the
  display order), `PATCH /api/categories/{id}` renames and/or reorders, and
  `POST /api/categories/{id}/hide` retires. Every answer is the row
  `{id, name, sort_order, hidden}`, every refusal is the contract's error
  envelope, and a clerk is refused at every endpoint before any write (spec
  R1/R4/R5).
- The retire is guarded (design D3 — the deliberate divergence from the
  modifier catalog's soft-hide): hiding a category a dish still references is
  refused, leaving the category visible and the dish's reference intact, so no
  dish is ever silently orphaned out of its section. A retired category is not
  assignable: `services/categories.py::assignable_category` answers the row for
  a visible category and refuses a retired one (`VALIDATION_ERROR`) or a
  missing one (`NOT_FOUND`); the recipe save path (3.2) assigns through this
  guard.

## The category API contract pinned before it lands (2.1)

- `tests/integration/test_category_api.py` pins the dish-categories category
  API before any implementation lands (constitution Principle II): the
  manager-gated create answers the row `{id, name, sort_order, hidden}` with
  the name trimmed and never blank, new categories append at the end
  (`sort_order` grows), and a duplicate name is refused at create and at
  rename; one PATCH carries `name` and/or `sort_order` and the new display
  order is recorded in the database; retire (`POST /api/categories/{id}/hide`)
  hides an empty category — the row stays, hiding twice is idempotent — while
  retiring a category a dish references is refused, leaving the category
  visible and the dish's reference intact (spec R1/R4/R5, design D3 — the
  deliberate divergence from the modifier catalog's soft-hide the risk
  register pins).
- The "a retired category is not assignable" guard (spec R5) is pinned as a
  service function — `assignable_category(session, category_id) -> Category`,
  refusing a hidden category with `VALIDATION_ERROR` and a missing one with
  `NOT_FOUND` — because design D7 gives categories no attach endpoint: the
  recipe save path (3.2) is the only assignment, and it will call this guard.
- RED by design: the file fails at collection (`ModuleNotFoundError:
  app.services.categories`) until task 2.2 lands the endpoints and the guard.
  The assertions were proven against a throwaway stub of the pinned interface
  (13/13 passed), then the stub was removed; `ruff check src tests` clean.

## The `Category` model and the dish link land (1.2)

- `src/app/models/category.py` adds the `Category` entity (design D1): a
  manager-curated section home with `id`, a database-enforced unique `name`,
  the manager-chosen `sort_order`, and the `hidden` retirement flag. Unlike
  the modifier catalog's soft-hide, retiring a category is guarded by dish
  references at the API (design D3) — recorded here so the divergence is not
  "corrected" back later.
- `Recipe` gains the nullable `category_id` FK (design D2): null means
  uncategorized, so no existing dish changes behaviour and the addition is
  purely additive.
- `create_schema` registers the idempotent `ALTER TABLE … ADD COLUMN`
  addition for existing kitchens (design D9), reusing the order-lifecycle
  idiom: the `REFERENCES` clause may name the new `category` table before
  `create_all` builds it. The 1.1 schema tests are GREEN, and a second
  `create_schema` run still changes nothing.

## Dish category schema contract (`category`, `recipe.category_id`) (1.1)

- `tests/unit/test_category_schema.py` pins the schema contract of the
  dish-categories change before any implementation lands (constitution
  Principle II): a fresh database gets the `category` table with the columns
  design D1 names (`id`, unique `name`, `sort_order`, `hidden`) and `recipe`
  gains `category_id`; a category round-trips with its name and display
  order and a duplicate name is refused by the database; a dish references
  one category (`recipe.category_id`, design D2) and an uncategorized dish
  has none; `create_schema` is idempotent — a second run changes nothing —
  and an existing kitchen gains both additions without losing its rows
  (design D9).
- The upgrade-path test rebuilds the `recipe` table to simulate a pre-change
  kitchen: SQLite refuses `DROP COLUMN` on a column named in a table-level
  `FOREIGN KEY` clause — the same constraint the repo's own migrations work
  around with a table rebuild.
- RED by design: the file fails at collection (`ModuleNotFoundError:
  app.models.category`) until task 1.2 lands the `Category` model and the
  idempotent additions. The assertions were proven against a throwaway stub
  of the pinned interface (6/6 passed), then the stub was removed.

## Correction: the browser's native validation gates the channel choice (3.3)

Task 3.3 of the tap-first-dish-grid change (browser verification, constitution
Principle III) settled the channel gate empirically and corrected two claims —
the 2.5 entry below and the change's design D3/D6:

- Submitting **Start an order** with no channel checked is blocked with nothing
  written — no `POST /api/orders`, zero order rows in the database — and the
  clerk sees why: the browser's own validation bubble (Chrome: "Please select
  one of these options."; WebKit: "Select one of these options"). Observed at
  360 px on both engines with real taps, with a positive control (tap a channel
  → `POST /api/orders` 201, order created) proving the block is the channel
  gate specifically.
- The gate is the browser's **native interactive validation** on the required
  channel control: the pre-change `required` select and the post-change radio
  group are both natively invalid until one is chosen, so the tap-level
  behavior is unchanged by this change. The app's `Fill in channel.` message
  only appears when a submit event actually fires — a real tap cannot reach it
  on a form without `novalidate` — so the `missingRequired` radio branch is the
  app-level enforcement (stubbed-form harness, 2.3; handler chain intact under
  a labeled synthetic dispatch, 3.3), not the on-screen message the 2.5 entry
  implied. Design D3/D6 amended to name the native gate.

## User guide: the tap-to-select intake screen (2.5)

Task 2.5 of the tap-first-dish-grid change (constitution Principle V — the
user-visible change reflected in the guide and here): §7's orders walkthrough
now tells the clerk's flow as delivered, covering the dish cards and the
channel/payment radios:

- The dishes stand as a grid of tapable cards on both the **Start an order**
  and **Add a line** forms — one card per dish, each carrying its name, its
  price, and the plate unit (`Crêpe Classique — 3.00 EUR / plate`) — the first
  dish with a saved version checked on load, a version-less dish a disabled
  card stating its reason. Tapping a card selects the dish and its toppings
  appear below the cards; the plate count is set, and **Start the order** /
  **Add line** confirms, the page reloading to re-read the order from the
  database. The topping-picker section's "below the select" wording and the
  "changing the dish" swap follow the cards.
- The channel section gains the start form's visible choices — nothing checked
  until one is tapped, and the form refuses to submit naming what is missing
  (`Fill in channel.`); the settlement section gains the settle form's payment
  radios — one per method, the first checked — while uber_eats still settles
  through the platform with no control.
- Verified by the guide's own standard: every quoted string was captured
  against a live server (`crepos serve`) on a freshly seeded database — the
  start form's cards and legends (the version-less card's reason included, a
  dish written straight to the database as the intake tests' fixture does),
  the add-line form's grid, and the settle form's payment radios over an
  order carried to `handed_off`; `Fill in channel.` comes from app.js's own
  message template. The server was stopped and the temp database removed.

## Dish cards and radio groups get their stylesheet (2.4)

Task 2.4 of the tap-first-dish-grid change (design D8): the 2.1 radio markup
on the intake screen now carries its card-grid CSS in
`src/app/ui/static/app.css`:

- `.dish-grid` lays the cards out with `repeat(auto-fill, minmax(8.5rem, 1fr))`:
  at a 360 px viewport the body's 0.75rem side margins and the entry card's 1rem
  padding leave 302 px and the fieldsets' own chrome about 284, so two 8.5rem
  tracks plus the 0.5rem gap fit — cards render two-per-row on a phone. Every
  card is a ≥ 44 px tap target (research R13); the card's text wraps inside the
  card and long dish names break rather than push it wide (R5).
- The group fieldsets take the codebase card chrome instead of the browser's
  groove border and take a row of their own, so the tracks size against the
  viewport instead of the form's content. The checked card carries the
  focus-colour border cue; the version-less dish is a dashed, muted card
  stating its reason (D5), mirroring the disabled option and the pre-6.2
  unavailable dish button.
- The card's radio rides as a bare glyph beside the name instead of the global
  field chrome — the bordered 44 px box belongs to text fields and pickers, not
  to a card's radio. The channel and payment options get the same treatment in
  a ≥ 44 px row: visible choices, not a picker (D6).
- The dish-picker option-width workaround (app.css:450) is superseded for
  intake — card text wraps inside the card, so no option text can widen the
  form — and stays for production: it is scoped to `form.production`, whose
  dish picker is still a `<select>` and stays as-is (the change's non-goal).
  Removing it was proven a regression in a browser: /production's scrollWidth
  goes 360 → 804 at a 360 px viewport without it.

Verification: at 360 px in a browser, both intake forms render the cards
two-per-row (138 px and 155 px tracks) with ≥ 44 px targets and no horizontal
scroll (scrollWidth = 360); tapping a non-first card selects it, and the
submitted line is the tapped dish. The asset-boundary suites (shell, feedback)
pass unchanged.

## Radio-aware shared payload helpers (2.3)

Task 2.3 of the tap-first-dish-grid change (design D3): the two shared form
helpers in `src/app/ui/static/app.js` stop reading radios as single-value
fields — the fix the 2.1 radio markup needs, behavior-neutral everywhere
else:

- `scalarPayload` skips unchecked radios (`element.type === "radio" &&
  !element.checked`): every radio of a group carries its own value, so
  `payload[name]` used to end up as the last radio in DOM order regardless
  of which card was tapped — `order-add` (and the 401 pending save) would
  post the wrong dish. The payload now carries the checked radio's value;
  the RadioNodeList paths (`orderPayload`, the refill) keep working
  unchanged.
- `missingRequired` treats a radio group as required as a group: it names
  the group when nothing in it is checked. An unchecked radio's own value is
  never empty, so the value check alone let the whole channel group slip
  past — D6's "nothing checked until chosen" is now enforced on the spot:
  "Fill in channel." The group's first radio names it once, not once per
  radio.
- The radio branch is a no-op without radios: the stock, recipes, and
  catalog forms render none, so their payloads and validation are unchanged.

Verification: the full integration suite passes — 303 passed. The new
branches proven at logic level by a throwaway stubbed-form harness (checked
dish wins over the last radio, empty channel group named once, radio-less
forms unchanged), deleted; `node --check` clean. The browser proofs are
tasks 3.2/3.3.

## Topping picker re-pointed at the dish radio group (2.2)

Task 2.2 of the tap-first-dish-grid change (design D4): the intake screen's
topping swap follows the dish from its `<select>` to its radio group — a
behavior-neutral re-point; the clerk sees the same picker:

- `src/app/ui/static/app.js` re-points `syncToppings` at the radio group:
  each intake form reads `form.elements.recipe_id` — a RadioNodeList whose
  value is the checked card's dish id — and listens for the group's bubbled
  `change` once, re-syncing only when a `recipe_id` radio changes (the
  topping checkboxes carry no name, the channel group differs). The chosen
  dish's `.order-toppings[data-recipe-id]` block shows; every other block
  hides and its `.order-topping` checks clear, so a check never rides a line
  for a dish that does not own it. The sync still runs on load, so the dish
  the radios start on — and the 401 refill's restored dish — shows its block.
- The `.order-toppings` blocks and `.order-topping` checkboxes keep their
  markup: `toppingIds`, the block-parsing tests, and the hidden-block
  behavior are unchanged.

Verification: the topping-block suites pass without modification —
`tests/integration/test_order_intake_ui.py`, `test_shared_catalog_e2e.py`,
`test_order_modifier_chain.py`, `test_recipe_topping_groups_ui.py`,
`test_catalog_ui.py`, plus the app.js source pins (`test_production_ui.py`,
`test_ui_feedback.py`): 65 passed. Proven in a browser over a seeded
kitchen: on load the checked dish's block shows; checking a topping and
tapping another dish's card hides the block and clears the check; tapping
back re-shows it. `node --check` clean.

## Tap-first dish cards and channel/payment radios on the intake screen (2.1)

Task 2.1 of the tap-first-dish-grid change: the intake screen renders the
radio markup tasks 1.1-1.3 pin (constitution Principle II):

- `src/app/ui/templates/order_intake.html` replaces the dish `<select>` on
  both intake forms — start order and add line — with a radio-card grid: one
  `<input type="radio" name="recipe_id">` per dish, the label wrapping the
  radio, the name, the price, and the plate unit — `Crêpe Classique — 3.00
  EUR / plate` (design D1/D8). The first dish with a saved version is
  checked on load, matching the select's default: a disabled option is never
  the default, so a version-less first dish does not take the checked spot.
- A dish with no saved version is a disabled radio card stating its reason
  (D5), mirroring the disabled `<option>`; the API's 409 stands, the card
  only prevents the dead tap.
- The channel select becomes a radio group with nothing checked until chosen
  (D6 — the placeholder's job, kept); the settle form's `payment_method`
  select becomes radios with the first method checked (D6), when two or more
  methods exist. uber_eats still settles through the platform with no
  control.
- The topping blocks, plate steppers, payloads, and write paths are
  untouched — `syncToppings` and the shared helpers are re-pointed in
  2.2/2.3; the card-grid CSS lands in 2.4.

GREEN: group 1's tests pass — `tests/integration/test_order_intake_ui.py`
and `tests/integration/test_shared_catalog_e2e.py` go from 4 failed to
24 passed (the start-form, add-line-form, settle-radio, and E2E
dish-lookup pins all pass against the new markup); the four other suites
rendering `/orders` stay green (23 passed); `ruff check src tests` clean.
The version-less-first-dish ordering — disabled card first, the first
versioned dish checked — proven by a throwaway render check, deleted.

## RED radio-card dish lookup for the shared-catalog E2E (1.3)

Task 1.3 of the tap-first-dish-grid change: the end-to-end dish lookup reads
the radio-card markup before any radio code exists (constitution Principle II):

- `tests/integration/test_shared_catalog_e2e.py` replaces `DISH_OPTION_RE`
  with `DISH_CARD_RE`: the lookup (`dish_card`, formerly `dish_option`) finds
  the start form's dish card — the label wrapping the dish's `recipe_id`
  radio — reading the id from the radio's value and the plate price from the
  card text (`Crêpe Classique — 3.00 EUR / plate`, design D1/D8), the figure
  the order is charged from.

RED by design: the regex requires the radio input itself, so the lookup
cannot pair the current `<select>`'s `name="recipe_id"` with its option
values — against today's markup it finds no card and the E2E fails at its
first step, exactly task 2.1's implementation scope. The flow assertions
stay unchanged: the milk substitution (+0.25), the 3.00 + 0.50 + 0.75 +
0.25 = 4.50 charge with its 0.50 order-time snapshot, the ticket, and the
stock deductions — proven by the lookup passing against a throwaway
radio-card template patch, reverted byte-identical.

## RED radio-markup tests for the add-line form's dish cards (1.2)

Task 1.2 of the tap-first-dish-grid change: the add-line form gets the same
failing dish-radio pin before any radio code exists (constitution Principle
II):

- `tests/integration/test_order_intake_ui.py` adds
  `test_the_add_line_form_offers_the_same_dish_radio_group`: with an order in
  progress, the add-line form renders the start form's dish radio group — one
  radio per dish, the card text carrying name, price, and plate unit
  (`Crêpe Classique — 3.00 EUR / plate`), and a dish with no saved version a
  disabled radio whose card states the "no saved version" reason (design
  D1/D5) — reusing task 1.1's four radio-parsing helpers.

RED by design: the new test fails against the current `<select>` markup —
the radio group parses empty — exactly task 2.1's implementation scope. The
file's 20 green tests stay green regression nets, and the pin was proven
satisfiable against a throwaway radio-markup template patch, reverted
byte-identical.

## RED radio-markup tests for the tap-first intake screen (1.1)

The tap-first-dish-grid change has its failing markup pins before any radio
code exists (constitution Principle II):

- `tests/integration/test_order_intake_ui.py` rewrites the start form's pins
  from `<select>` markup to radio markup: the channel is a radio group of
  `whatsapp`, `uber_eats`, and `counter` with nothing checked until chosen
  (design D6); one dish radio per dish, the card text carrying name, price,
  and plate unit — `Crêpe Classique — 3.00 EUR / plate` — with the first dish
  checked by default; a dish with no saved version is a disabled radio whose
  card states the "no saved version" reason (D5); the plates input keeps
  `min="1"`.
- The settle form's pin becomes `payment_method` radios — `CASH`, `CARD`,
  `TRANSFER` — exactly one checked and it the first, when two or more methods
  exist; uber_eats keeps settling as PLATFORM with no control.
- Radio parsing lives in four helpers (`radios`, `radio_value`, `radio_tag`,
  `dish_card`): a group's tags in DOM order, one radio's value, one radio's
  tag, and one dish card's visible text — task 1.2 reuses them for the
  add-line form.

RED by design: the two rewritten tests fail against the current `<select>`
markup — the radio groups parse empty — exactly task 2.1's implementation
scope. The file's other 20 tests are green regression nets, and the pins were
proven satisfiable against a throwaway radio-markup template patch, reverted
byte-identical.

## End-to-end through the screens: the whole topping flow proved on the UI (7.1)

- `tests/integration/test_shared_catalog_e2e.py` drives the whole feature
  through the screens, per the constitution's Principle III user-vantage guard
  (no API-only setup): the manager defines the Toppings and Milk groups on the
  catalog screen (the group-new and option-new forms), attaches both to the
  Crêpe Classique on the recipe page's Topping-groups toggle, and the clerk's
  start form renders the picker — Dairy as an explicit +0.00 default beside the
  paid Almond milk (+0.25, substitution) — before an order with Extra cheese,
  Whipped cream and Almond milk charges 3.00 + 0.50 + 0.75 + 0.25 = 4.50.
- The placed order keeps its order-time snapshot (the manager's later catalog
  edit to +0.90 leaves it at 4.50 with its 0.50 delta), the fired ticket prints
  the dish, one plate and the three selections with no money, and the
  production screen's run deducts the recipe's exact shares for one plate of a
  20-plate batch — Flour 9.950 kg, Milk 3.980 L, Butter 1.990 kg and Sugar
  0.995 kg on hand.
- Screen-gap note (the guard's "flag steps with no path"): an option's
  ingredient consumption and a production run's order-line link have no screen
  path — the catalog option form carries the name, the delta and the
  substitution check only, and the run form the dish and the plates only — so
  their deduction is proven at the wire by 6.2's chain test; this test's stock
  proof is the recipe's own exact deduction through the production screen.

## User guide: attaching groups to a dish and ordering with toppings and a milk (6.3)

- The user guide documents the two flows this change lands: the recipe page's
  **Topping groups** section (§4) — every catalog group listed in name order,
  hidden entries badged, the Add/Remove toggle attaching or detaching the group
  through the reference endpoints, any signed-in staff able to toggle — and
  **ordering with a milk substitution** (§7): the Milk block beside the
  toppings with Dairy (+0.00) as the explicit default, the paid alternative
  adding its delta at intake, the line recording the substitution, the fired
  ticket printing the selection, and the dairy default charging nothing.
- §4's option-id dump now quotes the catalog the guide's walkthrough builds
  (Banana, Whipped cream, Dairy, Almond milk for dairy), so the attach and
  order examples' ids derive from it; the `/recipes` row of the page table
  names the topping-groups section.
- Verified by the guide's own standard: every quoted output was run against a
  live server (`crepos serve`) on a freshly seeded database — the toggles driven
  through the recipe page in a browser as the clerk (Add and Remove in both
  directions, the page reloading to the opposite control), the intake picker
  showing both blocks with signed deltas, the almond-milk order charging
  3.00 + 12.00 + 0.25 = 15.25 with the substitution recorded on the line, the
  dairy default charging 3.00 unchanged, the ticket printing the selection with
  no money, and the settlement carrying 15.25.

## Modified-line chain confirmed: picker, charge, snapshot, ticket, stock (6.2)

- The chain a modified line travels through the kitchen is confirmed end to
  end in `tests/integration/test_order_modifier_chain.py` (2 tests), driven
  over the wire on the seeded Crêpe Classique (3.00 a plate, 20 a batch):
  the intake picker offers exactly the dish's referenced **visible** options
  with their signed deltas — `Extra cheese (+0.50)` and `No onions (+0.00)` —
  and a hidden option is not offered; an order with the modified line charges
  the delta, 3.00 + 0.50 = **3.50**, the selection recorded on the line with
  its snapshotted delta; a later catalog edit reaches new orders only — the
  option re-costed to +0.80 leaves that order at 3.50 with its 0.50 snapshot
  while a newer order charges **3.80**; the fired order's ticket prints the
  dish, its plate count and the selection with no money figure on it; and the
  production run linked to the line deducts the option's consumption — the
  Extra cheese row (0.020 kg per batch) books 1,000 mg of cheese for one plate
  of a 20-plate batch on top of the recipe's own quarter-batch, leaving flour
  9.950, milk 3.980, butter 1.990, sugar 0.995 and cheese 0.499.
- The fixture is built entirely over the wire — the ingredient and its
  receipt, the manager-gated catalog create and hide, the dish's group
  reference, the order intake, the ticket page and the linked production run —
  so what is proven is the flow the kitchen actually walks, with the manager
  and the clerk on their own sessions.
- No production code change: the chain (the picker's reference read, the
  delta charge, the order-time snapshots, the ticket's selection lines, the
  option-ingredient production deduction) shipped under tasks 1.x–5.x and the
  archived order-modifiers work; 6.2 delivers the confirmation the task names
  as an integration test covering charge, snapshot, ticket and stock.

## Recipe page: topping groups section (6.1)

- The recipe editor (`/recipes/{id}`) grows a **Topping groups** section: every
  catalog group in name order — hidden entries included, badged "hidden" (D4) —
  with its visible option count and whether this dish references it, and a toggle
  that attaches or detaches the group. The section says so in words when no
  catalog group exists yet, and its note states what the design promises: the
  reference belongs to the dish, not its version (a price or lines save never
  strips toppings, D2/D5), and a hidden group offers nothing until shown again.
- Every toggle is a form posting JSON to the reference endpoint that owns the
  operation (`POST`/`DELETE /api/recipes/{id}/modifier-groups`, 2.2) — attach posts
  the group id its `data-group-id` carries, detach carries it in its URL — so the
  page has no second write path (INV-1) and reloads after every write to re-read
  the dish from the database (FR-012). The toggle's gate is the recipe save's own:
  any signed-in staff member may attach or detach, while the catalog entries
  themselves stay manager territory.
- `/static/app.js` gained the group-reference payload builder
  (`groupReferencePayload`) and the flash micro-feedback for the toggled group's
  row; `app.css` gives the section's rows the catalog screen's card layout.
- Verified in `tests/integration/test_recipe_topping_groups_ui.py` (5 tests): the
  editor lists the catalog in name order with each group's reference state,
  toggling a group on the page changes `recipe_toppings` and the intake picker
  offers the group's options with signed deltas, toggling off drops them both, a
  hidden group stays listed badged but offers nothing, and a clerk can toggle too.
  The whole suite (909 tests) and `ruff check src tests` are green, and the toggle
  was driven through the screen in a browser against a running instance: the Add
  control posts the reference, the page reloads to the Remove control, the intake
  picker offers the group's options, and detaching drops them again.

## User guide: managing the topping/substitution catalog (5.2)

- The user guide grows a **The topping catalog** section — new §5, between
  Recipes and Production — documenting the manager-only `/catalog` screen as a
  walkthrough that runs as written: what the listing shows (signed deltas,
  substitution markers, hidden badges, the dishes that reference each group),
  the manager prerequisite, and every control — create, rename, add options,
  edit in place, soft-hide — plus the clerk refusal. The guide's screens renumber
  (§6–§12), with the contents list, the page table, the §4 catalog paragraph and
  the endpoint-reference intro updated to match.
- The guide's own standard holds: every quoted output was run against a live
  server (`crepos serve`) on a freshly seeded database, and the screen was driven
  in a browser over the same instance — the manager listing and create, rename,
  add, edit and hide through the screen's own forms (hidden badge and gone Hide
  control included), and the clerk's manager-only nav and refusal page, all as
  documented.

## Manager catalog screen: list, create, edit, and hide groups and options (5.1)

- `GET /catalog` is the manager-only screen that curates the shared
  customization catalog (shared-topping-catalog 5.1, D5): every catalog group
  with its options — hidden entries included, badged "hidden" — each option's
  signed price delta, its substitution marker, what it consumes, and the dishes
  that reference it, so a manager sees what an edit will reach. Every edit is
  labelled as applying live to every referencing dish for new orders.
- Every control is a form posting JSON to the manager-gated endpoint that owns
  the operation (`/api/modifier-groups…`, 2.1) — group create, rename and hide,
  option create, edit and hide — so the page has no second write path (INV-1),
  and reloads after every write to re-read the catalog from the database.
  `/static/app.js` gained the catalog payload builder: the whole-cent delta
  rides as a whole number and the substitution check as a boolean, present even
  unticked so saving an option can clear the marker.
- The screen is manager territory end to end: a clerk navigating here gets a
  page stating the refusal in words and linking back, and an API-shaped request
  keeps the endpoints' own `VALIDATION_ERROR` refusal — built by the same
  `manager_refusal` the endpoints raise. The nav link is manager-only, so a
  clerk is never offered the screen.
- Hiding is soft and proven through both screens: a hidden option or group drops
  out of the order-intake picker for new orders while it stays listed in the
  catalog, badged hidden, and its database row is untouched.
- Verified in `tests/integration/test_catalog_ui.py` (11 tests): the gate
  (anonymous redirect, clerk refusal page and envelope, manager-only nav link),
  the listing (state, signed deltas, consumption, referenced dishes), CRUD
  through the rendered forms' own actions, and the soft-hide proofs — the picker
  drops the hidden entry, the catalog keeps it, the row stays. The full suite
  (904 tests) and `ruff check src tests` are green; a browser pass over a
  running instance drove the same walk: create, edit, hide from the screen, the
  picker and the clerk refusal as documented.

## Recipe save: version fields append a new version, group references upsert in place (3.1)

- The recipe save is split (shared-topping-catalog D5): price and lines still
  append version N+1 (INV-3), and the save's new `modifier_groups` field — the
  catalog group ids the dish references — upserts them into the recipe-level
  join in place: an id the dish does not reference yet is attached, one it
  already references is left alone, and a save never strips a reference, so the
  carry-forward trap stays fixed. A save writes no modifier definitions of its
  own; the inline `modifiers` payload is removed and refused by name.
- Intake selection follows the references: a line can only select the options of
  the groups its dish references — the same set the intake picker renders from
  (`recipe_toppings`) — and hidden entries drop out of new orders (D4). The
  version-pinned rule is gone with the immutable-per-version requirement it
  operationalized; order lines still snapshot the delta at intake (INV-5), so
  history is unaffected by later catalog edits.
- An unknown group id in the save is a `NOT_FOUND` naming it; a non-whole id or
  a non-list is refused in the request's own terms, and the save's transaction
  rolls back — no version appended, no reference written.
- Verified in `tests/integration/test_dish_group_references.py` (a version save
  appends a version and leaves the references untouched; the save upserts in
  place and never strips), `tests/contract/test_recipes_contract.py` (the save
  carries references; bad references and the removed `modifiers` field are
  refused, writing nothing), and the intake, ticket, flow, production, and
  order-modifiers suites rewired to the catalog fixture. The full suite (890
  tests) and `ruff check src tests` are green.
- The user guide's recipe section now documents `modifier_groups`, and the
  order section's selection rule follows the references.

## Dish group references: attach and detach catalog groups to dishes (2.2)

- Dishes reference catalog groups over the API (shared-topping-catalog D2/D5):
  `POST /api/recipes/{id}/modifier-groups` (`{modifier_group_id}`) attaches a
  group — the dish immediately offers its visible options through the same
  `recipe_toppings` the intake picker renders from — and
  `DELETE /api/recipes/{id}/modifier-groups/{group_id}` detaches it. Both
  answer with the dish's reference set in group order: `{"recipe_id": ...,
  "modifier_groups": [{"id", "name", "hidden"}]}`.
- The reference is recipe-level and mutable, outside the immutable version:
  saving a recipe again — a new price, new lines, even an inline `modifiers`
  snapshot — appends a version and cannot touch the join, so a save can never
  strip the dish's toppings; the carry-forward trap stays fixed until the
  recipe-save upsert (3.1) lands.
- Attaching is refused when the dish already references the group
  (`VALIDATION_ERROR` naming the dish and the group, the UNIQUE constraint
  being the second line of defence); detaching is idempotent — a group the
  dish never referenced is still success, the reference simply is not there
  to remove. An unknown recipe or group is a `NOT_FOUND`, an unknown payload
  field is refused by name, and a non-whole `modifier_group_id` is refused in
  the request's own terms.
- The gate is the recipe save's own: any signed-in staff member may attach or
  detach — the catalog entries are manager territory (2.1), the dish's
  references are the recipe screen's.
- Verified in `tests/integration/test_dish_group_references.py` (9 tests):
  attaching makes the group's options appear in `recipe_toppings` with signed
  deltas, a version save leaves the references untouched (the inline snapshot
  feeds nothing), detaching drops the group from the picker and is idempotent,
  duplicate attaches are refused, unknown ids are 404s, unknown fields and
  non-whole ids are refused, a dish can reference more than one group, and any
  staff member may manage references. The full suite (896 tests) and
  `ruff check src tests` are green.
- The endpoint reference now lists the two endpoints. In the product flow the
  join gains its screen toggle with the recipe page (6.1).

## Manager-gated catalog endpoints: create, edit, and soft-hide groups and options (2.1)

- Managers shape the customization catalog over the API (D3): under
  `/api/modifier-groups` a manager creates a group (`{name}`), renames it, and
  soft-hides it, and adds an option (`{name, price_delta_cents, ingredients?,
  is_substitution?}`), edits an option's name, whole-cent delta, substitution
  flag, or consumption rows, and soft-hides an option. Every endpoint is
  manager-gated — a clerk is refused with `VALIDATION_ERROR`, "managing the
  customization catalog requires a manager" — and a refused request changes
  nothing.
- The catalog is global (D1), so edits are live: a renamed group, a new delta, or
  a new option reaches every dish that references it for new orders, read through
  the same `recipe_toppings` the picker renders from, with no dish edit. Option
  consumption rows resolve through the recipe save's own converter — an unknown
  ingredient is a `NOT_FOUND` naming it — and `ingredients` replaces wholesale,
  an empty list clearing them.
- Nothing is ever deleted (D4): hide is a soft flag — a hidden group drops out
  whole and a hidden option drops out of its group, so the picker stops offering
  them for new orders while the rows themselves stay in the database.
- Refusals follow the envelope: unknown fields are named in the message,
  duplicate group names and duplicate option names within a group are refused,
  an empty edit is refused, and an unknown group or option id is a `NOT_FOUND`.
  The endpoint reference and the refusal table in the user guide now list the
  catalog endpoints and the manager gate.
- Verified in `tests/integration/test_modifier_catalog.py`: manager
  create/edit/hide at the HTTP boundary, live edits read back through
  `recipe_toppings`, soft-hide semantics (the row stays, the picker drops it),
  the clerk refusal at every endpoint, unique names, whole-cent deltas, wholesale
  ingredient replacement, and the validation and 404 refusals. The documented
  calls were proven with curl against a seeded server — every endpoint above,
  the clerk refusal, and the hidden rows staying in the database. The full suite
  (887 tests) and `ruff check src tests` are green.
- In the product flow the dish↔group join is still written only by tests and
  fixtures until the dish-reference endpoint (2.2) and the recipe-save upsert
  (3.1) land.

## The intake picker follows the groups a dish references, visible-only (1.2)

- `recipe_toppings` now reads the catalog a dish references, not the version it
  snapshots (shared-topping-catalog D3): the read joins `recipe_modifier_group`
  — the recipe-level join a dish uses to reference the groups it offers (D2) —
  instead of the version's modifier groups. A version's snapshot rows feed
  nothing: the save path still writes them until the recipe-save rewire (3.1),
  but the picker no longer reads them.
- The soft-hide takes effect here (D4): a hidden group drops out whole and a
  hidden option drops out of its group, so the picker offers exactly what the
  catalog currently shows for new orders; order lines keep their order-time
  snapshots, so history stays correct. A referenced group whose options are all
  hidden offers none, and a dish that references no group offers nothing and
  appears under no key — the spec's "dish without referenced groups offers no
  customizations".
- The read's shape is unchanged (intake-topping-picker D1): keyed by recipe id,
  each dish's groups with their options — id, name, and the signed money-string
  delta ("+10.00", "+0.00", "-0.50") — in dish-name, group, option order, so the
  intake screen renders exactly what it rendered before, fed by references
  instead of versions. `src/app/ui/orders.py`'s header now describes the read it
  feeds.
- Verified in `tests/unit/test_recipe_toppings.py`: a dish referencing a group
  returns its options with signed deltas; a hidden group or option is excluded —
  including a group whose options are all hidden; a dish with no references
  returns nothing; a version snapshot alone no longer feeds the picker; and two
  dishes referencing the same group each offer it (the catalog is defined once,
  referenced many). The intake integration fixture now references its group
  through the join, so the picker still renders for it. The full suite and
  `ruff check src tests` are green.
- In the product flow, nothing writes the join until the dish-reference API
  (2.2) and the recipe-save upsert (3.1) land, so a dish saved today references
  no group and offers nothing — the integration fixture writes the reference
  directly, and 6.2 re-verifies the picker flow end to end.

## Global modifier catalog, soft-hide flags, and the dish-reference join (`hidden`, `recipe_modifier_group`) (1.1)

- `src/app/models/modifier.py` detaches the catalog from recipe versions
  (shared-topping-catalog D1): `ModifierGroup.recipe_version_id` becomes the
  nullable legacy anchor of the per-version snapshot the catalog replaced
  (order-modifiers D6) — the catalog never reads it, a global group leaves it
  null, and the save path that still snapshots groups onto versions keeps
  writing it until the recipe-save rewire (3.1). Both catalog tables gain
  `hidden` (D4): the soft-hide flag — a hidden group or option drops out of new
  orders without being deleted, and the order lines that selected it keep their
  order-time snapshots, so history stays correct without per-version
  immutability.
- `src/app/models/recipe.py` adds `RecipeModifierGroup(recipe_id,
  modifier_group_id)` (D2): the recipe-level join a dish uses to reference the
  catalog groups it offers. It is mutable and lives outside the immutable
  version, so a version save (price/lines) appends a new version and cannot
  touch these rows — editing a recipe can never silently strip its toppings,
  the carry-forward trap stays fixed. One reference of a group per dish: the
  UNIQUE constraint refuses a duplicate, as every other entity's does.
- The entities are registered in `app.models`, so `create_schema` builds
  `recipe_modifier_group` additively — an existing database gains it on the
  next run and a second run changes nothing. `_migrate_modifiers` gains the two
  `hidden` columns for an existing kitchen, idempotent and `NOT NULL DEFAULT 0`,
  so every catalog entry a shipped kitchen already carries reads back visible
  and ordinary; `recipe_version_id` keeps its NOT NULL on an existing table —
  SQLite cannot drop it in place, and production carries zero modifier rows, so
  the detach is a manual schema step there (design Migration Plan).
- Verified in `tests/unit/test_modifier_schema.py`: a fresh database gets the
  global catalog shape — the join, the soft-hide flags on both tables, and the
  detached, nullable version anchor; a global group needs no version and a dish
  references it through the join; and a duplicate group reference is refused
  with nothing stored. `tests/unit/test_order_modifiers.py` pins the migration:
  an existing kitchen gains both `hidden` flags with its rows intact, and a
  second run changes nothing.
- RED by design: nothing reads the join or the hidden flags yet — the
  `recipe_toppings` rewire (1.2), the catalog API (2.1), the dish references
  (2.2), and the recipe-save rewire (3.1) come later; the full suite (865
  tests) and `ruff check src tests` are green.

## The order intake screen offers toppings as checkable checkboxes (1.4)

- Choosing a dish on the **Start an order** or **Add a line** form now reveals
  that dish's toppings: one checkbox per option, labelled with its name and its
  price delta ("Banana (+10.00)"), the group's name as the legend. Every figure
  is server-rendered like the rest of the page — the picker adds no figure of
  its own — and a dish without a toppings group shows no block at all.
- Changing the dish swaps the blocks: the previous dish's toppings hide and
  uncheck, so a checked topping never rides a line for a dish that does not own
  it. The checked options ride the line's existing `modifiers` field — the same
  selections, validation, and per-plate pricing any API client's choices get.
- A selection prices per plate, delta included: one plate of Crêpe
  Constructible (4.00) with Banana and Whipped cream is 21.50, and Strawberry ×2
  adds 28.00. The kitchen ticket prints the toppings like any other selection.
- The picker's edges are the API's edges: no cap in the screen (the menu's
  "at most five" stays a convention the group holds), toppings on an added line
  stay as recorded (line editing stays plates-only — remove and re-add the line
  inside the edit window to correct one), and a recipe re-saved between page
  load and submit supersedes the checked ids, which the API refuses — reload and
  re-pick.
- Verified: the guide's own standard holds — every quoted figure came from a
  live server over a throwaway seed-demo database (both forms render one
  checkbox per option, the blockless dish renders no block, the two priced
  lines above, the ticket prints all three toppings). The picker is the screen's
  surface for behavior the write path already had: no API, service, database,
  or spec change. The user guide's Orders section grows a **The topping
  picker** note.

## Orders, their lifecycle, modifiers, cancel and comp are documented for users (6.3)

- The user guide grows an **Orders** section that walks the whole order in
  user terms: the three channels, the received → accepted → fired → ready →
  handed_off path one step at a time, the edit window and the freeze firing
  brings, the kitchen ticket, cancel with its role gate, comp with its
  recorded reason and amount, and settlement that follows the channel's
  payment method. Every quoted response is the app's own, from a live run.
- Modifiers are documented where they live: the recipe save that offers them
  (including the database read of the option ids, which no endpoint lists
  yet), the order line that selects them with per-plate deltas and the
  duplicate/unknown-option refusals, and the linked production run that
  deducts the extra ingredients — "Extra cheese" deducts cheese.
- The **Sales** section is rewritten to the record the page became in 6.2:
  it reads settled sales, prints the order's dishes and selections on the
  ticket with no prices, and the old write endpoint is gone — its refusal is
  quoted. The endpoint reference gains the eleven order endpoints and loses
  the sale-write row; the page table gains `/orders` and `/sales`.
- Verified: the guide's own standard holds — every quoted output came from a
  live server over a throwaway seed-demo database (intake → modifiers → fire
  → kitchen ticket → linked production → cancel → comp → settle → sales
  record). The change is docs-only: no code and no tests moved.

## The sales page is the sales record; recording happens on the order intake screen (6.2)

- The **Sales** page is now the record of what the kitchen has charged, newest
  first: each sale with its total, its payment method, and a link to its
  kitchen ticket. The tap-to-order cart and the "record a sale" form are gone
  from it — it writes nothing.
- Recording a sale happens where the order is built. On the **Orders** screen,
  settle the order and the settlement writes the sale: one path, one number, and
  the amount charged is the order's own total, less anything comped on it.
- A settled sale's ticket prints the order's dishes and plate counts, with no
  prices, exactly as before. The sale row no longer keeps its own copy of the
  lines, so the order's record is the single source of truth for what was sold —
  the order, its lines, and its event log already say it, twice over.
- The direct "record a sale" endpoint is gone: the sales API now only reads, and
  a request that tries to write a sale there is refused. Anything that still
  pointed at it — the sales page's own form and its browser-side cart — is gone
  with it, with no compatibility shim left behind.
- Verified: the sales page lists a settled sale with its total, method, and
  ticket; the ticket prints the ordered dishes and carries no prices; the old
  write endpoint is refused and records nothing. `tests/integration/
  test_sales_ui.py` (11 tests), `tests/integration/test_sales_flow.py` (6),
  `tests/contract/test_sales_contract.py` (6), and `tests/unit/test_sales.py`
  (5) pin the migrated surface; the whole suite is 855 passed and
  `ruff check src tests` is clean.

## The order intake screen builds, fires, and settles orders (`/orders`) (6.1)

- New **Orders** page: the clerk's order in progress — the newest one they
  hold that is not settled, cancelled, or closed — or the start form when
  they hold none. One page carries the whole lifecycle: build, edit, fire,
  cancel, comp, settle.
- Building the order: choose the channel (whatsapp, uber_eats, counter),
  the first dish, and its plate count. Then add dishes, step plate counts
  up and down (the minus is disabled at one plate), and remove lines. Every
  figure on the screen is re-read from the server after each write — the
  screen holds no order state of its own, and a reload shows the truth.
- The lifecycle continues on the same page: accept, fire to the kitchen,
  mark ready, hand off to the customer, then settle. Firing freezes the
  order's lines (the same freeze a comped line gets), and the cancel form
  is offered only to those who may cancel — the clerk before firing, the
  manager from firing up to ready, never after hand-off. Comp is the
  manager's while the order is unpaid, and a line that is already comped
  hides its comp control.
- Settling follows the channel: whatsapp and counter settle with a
  payment-method choice (CASH, CARD, TRANSFER); uber_eats settles through
  the platform — no choice is offered, the platform collects the money,
  and the clerk only records that it did.
- The order belongs to the clerk's account, not the session: reload the
  page or sign in again and the same order comes back. A session that
  expires mid-entry keeps the start form's values and refills them after
  signing in again.
- The screen links each order's kitchen ticket (5.3), so the cook's view
  is one click away.
- Verified in a browser walkthrough — intake → add/adjust/remove lines →
  fire → ready → hand off → settle, plus the clerk's cancel, the kitchen
  ticket, and the expired-session refill — and an axe accessibility audit
  of the screen reports zero violations.
  `tests/contract/test_orders_lines_contract.py` (35 tests) and
  `tests/integration/test_order_intake_ui.py` (19 tests) pin the line
  endpoints' envelopes and the screen's contract; the order-domain suites
  and the two new 6.1 suites are 353 passed in total, the whole suite is
  923 passed, and `ruff check src tests` is clean.

## The kitchen ticket carries the modifiers each line selected (5.3)

- The kitchen ticket — `GET /orders/{order_id}/ticket` — now prints, for
  every line of an order, the dish, its plate count, and the modifier
  options the customer selected on that line ("Extra cheese", "No onions",
  a substitution by its option name), so the cook makes the dish exactly
  as ordered.
- The ticket is still a work order, not a bill: no price or delta appears
  on it — the dish, the plates, and the customizations only — so the
  kitchen never sees (or leaks) what a customer was charged.
- What the ticket shows is exactly what the order recorded at intake: the
  selections print in the order they were recorded, each line keeps its
  own (the same dish twice with different customizations prints twice),
  and an unmodified line prints its dish alone. A later catalog change
  cannot rewrite what the kitchen sees.
- The sale ticket prints the same shape with no modifiers — a sale records
  no selections — and both tickets keep the print hook and the dated
  ticket header they already had.
- Verified in `tests/unit/test_order_ticket.py` (6 tests) and
  `tests/integration/test_order_ticket_ui.py` (5 tests): a fired modified
  order's ticket shows the dish name and its selected modifiers, an
  unmodified line prints its dish alone, the same dish twice keeps each
  line's selections, a substitution prints by name, an empty order tickets
  no dishes, and an unknown order is the `NOT_FOUND` refusal; over the
  wire the page carries the negotiation (sign-in redirect, 401 envelope)
  and no money figure. The touched sales, order, modifier, contract, and
  persistence suites are 308 passed in total, the whole suite is 869
  passed, and `ruff check src tests` is clean.

## Production entries deduct the ingredients the customer selected (`order_line_id`) (5.2)

- Production can now be logged against a specific order line: the
  `POST /api/production` body takes an optional `order_line_id`, and the
  logged run is linked to that line of the order — a `ProductionEntry`
  gains an `order_line_id`, null for an ordinary batch log.
- A linked run deducts what the customer actually ordered: the recipe's
  lines plus every selected modifier option's ingredient rows — an
  "Extra cheese" option consumes cheese on top of the recipe's own
  flour and milk. Each option row scales by the same round-up batch rule
  the recipe's lines follow (INV-6), two options consuming the same
  ingredient merge into one line of the entry, and the entry pins the
  recipe version the line ordered — a recipe edit saved after intake
  cannot rewrite what was fired.
- An option that consumes no ingredient ("no onions") has no stock
  effect: the linked run's lines, quantities and total are exactly what
  the same plates log unlinked, and unlinked batch production is
  unchanged.
- The link is validated before anything is written: an `order_line_id`
  naming no order line is a 404, a line of another recipe is a 404, a
  malformed id is a 400 naming the field — every refusal leaves no
  entry, no lines, no movements, no balance change (conformance #3).
  The run's ordinary guards cover the option's ingredients too: a short
  ingredient is a 409 naming it, an unpriced one a 400 (FR-014).
- The production log and the production page render `order_line_id`
  next to the version the entry pinned; the production UI itself is
  unchanged (batch logging posts no line id).
- Verified in `tests/unit/test_production.py` (36 tests, 11 new):
  "extra cheese" deducts cheese through the linked entry, "no onions"
  deducts nothing extra, option consumption rounds up per plate, two
  options on one ingredient book one line, a short or unpriced option
  ingredient refuses with nothing stored, an unknown or foreign line
  refuses, a substitution deducts its new ingredient, and the entry pins
  the version the line ordered. The touched production, order, modifier,
  contract, and persistence suites are 367 passed in total, the whole
  suite is 858 passed, and `ruff check src tests` is clean.

## Modifier selections on order lines, priced at intake (`order_line_modifier`) (5.1)

- Order lines now record the modifiers the customer picked: each line
  carries its selected modifier options as rows of their own
  (`order_line_modifier`), each holding the option's price delta as it
  stood at intake. A later change to the option — a re-costed version —
  can never rewrite a recorded line (INV-5), and the same dish can
  appear twice on one order with different selections.
- The selections join the charge: a line's total is the unit price plus
  the selected deltas, times the plates — exact whole cents (research
  R3) — and the charged total, comps, and the settled `Sale` all carry
  the deltas through. A +50-cent option raises the total, a zero-delta
  option ("no onions") changes nothing.
- A substitution is recorded on the line by recording the selection of
  the substitution option: modifier options gain an `is_substitution`
  flag, set when the version is saved ("Almond milk for dairy"), and an
  order line records the substitution by selecting it.
- Selections are validated before anything is written: an option must
  exist and be a modifier of the version the line pins (an option of
  another dish, or of an earlier version, is a 404), the same option
  twice on one line is a 400 (a selection is a choice, not a quantity),
  and selections that drive the line's charge below zero are a 400 —
  every refusal leaves no order, no lines, no events, no selection rows
  (conformance #3).
- The edit window treats selections like any part of a line: an added
  line can carry selections, an adjusted line recomputes its total from
  the snapshotted deltas and the new plate count, and a removed line
  takes its selections with it. The rendered order row lists each
  line's selections — option, group, snapshotted delta, substitution
  flag.
- Kitchen databases upgrade in place: `create_schema` adds
  `modifier_option.is_substitution` (existing options read back as not
  substitutions) and fills in the `order_line_modifier` table; the
  recipe-save endpoint passes `is_substitution` through on the option
  payload and refuses a non-boolean.
- Verified in `tests/unit/test_order_modifiers.py` (28 tests): the
  +50-cent option raises the total, the zero-delta option does not,
  the substitution is recorded on the line with its flag, the delta is
  snapshotted, every refusal leaves nothing stored, the edit window and
  comp and settlement carry the deltas, and the migration gains the
  column with its rows surviving. The touched order, recipe, modifier,
  schema, migration, contract, and persistence suites are 327 passed in
  total, and `ruff check src tests` is clean.

## Open orders survive a reload and a session expiry (`GET /api/orders/open`) (4.2)

- The open order lives only on the server now: `GET /api/orders/open`
  answers the signed-in clerk's order in progress, found by the account
  — never by the session — so a page reload and a session expiry
  followed by signing in again both restore the same order exactly as
  it was left, lines, event log, and charged total included (D8,
  replacing 008's client-side cart that died with the tab).
- "Open" is D7's edit window: an order is open while it is `received`
  or `accepted` — the states whose dish lines can still be edited. An
  order that has moved on (`fired` onward), been cancelled, or been
  settled is no longer the intake screen's to restore.
- A clerk with no open order is a 404 `NOT_FOUND`, not an empty order —
  the answer an unknown order id gives — and one clerk's open order
  never answers another's: the restore is keyed by the account.
- `src/app/services/orders.py` adds `open_order_row` — the newest open
  order of a clerk, rendered by the same `order_row` every other read
  answers — and the endpoint is registered before `/{order_id}` so the
  literal `open` never reaches the id path's integer parse.
- Verified in `tests/integration/test_orders_persistence.py` (7 tests):
  a reload restores the edited order as it was left; an expired session
  plus signing in again restores the same order; an order that moved on
  or was cancelled is no longer restorable; a clerk with none is 404;
  clerks are isolated from each other's orders; and the read requires a
  session — all at the HTTP boundary over a throwaway database. The
  contract suite gains `TestOpenOrder` (5 tests) pinning the shape and
  the refusals. The focused run of the two order suites and
  `tests/unit/test_orders.py` is 260 passed, and `ruff check src tests`
  is clean.


## Order comp: manager-gated, unpaid only (`comp_order`) (3.5)

- `src/app/services/orders.py` adds `comp_order` — the operation the
  order-lifecycle spec describes for comps (D5): a manager zeroes the
  charge of one line or of the whole order while the order is unpaid,
  recording the reason and the actor. A comp is not a transition and not
  a mutation of the line: it appends exactly one `OrderEvent` carrying
  the comped scope — the line, or the whole order when
  `comp_order_line_id` is null — and the amount, in the same `BEGIN
  IMMEDIATE` transaction, and the lines keep their intake snapshots
  (INV-5).
- The charged total is computed, never stored: `charged_total_cents`
  returns the sum of line totals minus the sum of comp amounts — the
  figure settlement (3.6) will write onto the `Sale`. The receipt shows
  the comp rather than hiding it.
- The gates: only a manager can comp (D3); only while the order is
  unpaid — every state before `paid` takes a comp, and `paid`, `closed`,
  and `cancelled` refuse it. The comped amount is whatever is still
  chargeable in the scope, so a scope already fully comped is refused
  and the charged total can never go negative. A comped line is frozen
  against the edit window: it can be neither adjusted nor removed, so
  the figure the log records stays true.
- Every refusal leaves the order and its event log exactly as they were
  (conformance #3): a missing, blank, or non-text reason (400), an
  unknown order (404), an unknown actor (400), a clerk (400, naming the
  manager gate), an order at `paid` (400) or `closed`/`cancelled` (400),
  a line that is not a line of this order (404), and a line or order
  already comped (400).
- Verified in `tests/unit/test_orders.py` (23 tests): a manager comps a
  line in every unpaid state and the whole order, the charged total
  tracks the log, comped lines freeze against edits, and every refusal
  above — each leaving the order and its log untouched. The unit suite
  (368 tests), the contract suite (81), and `ruff check src tests` are
  green. No endpoint or screen mounts this yet: the order endpoints
  (4.1) and the intake screen (6.1) come later.


## Order cancellation: required reason, role-gated actor (`cancel_order`) (3.4)

- `src/app/services/orders.py` adds `cancel_order` — the operation that
  takes an order out of the forward path (spec: cancellation with reason
  and permission). An order that has not reached `handed_off` can be
  cancelled: a clerk cancels only before the order is `fired`, and at or
  after `fired` only a manager can (D3); at or after `handed_off` the
  order is the customer's, so cancellation is refused, as it is from the
  terminal `cancelled`.
- The reason is required free text: a cancellation submitted without one
  is refused with a 400 — the reason is what makes the event worth
  auditing. It is stored as given, without surrounding whitespace, and
  validated before the first row is written.
- The allowed cancellation appends exactly one `OrderEvent` — actor,
  reason, `from_status` → `cancelled`, timestamp — in the same `BEGIN
  IMMEDIATE` transaction as the state change, so the log records why the
  order was cancelled and by whom. The order's lines stay as the record
  of what was cancelled, and a `cancelled` order is frozen for edits (D7).
- Every refusal leaves the order and its event log exactly as they were
  (conformance #3): a missing, blank, or non-text reason (400), an unknown
  order (404), an unknown actor (400), a clerk at or after `fired` (400,
  naming the manager gate), an order at or after `handed_off` (400), and
  re-cancelling an already `cancelled` order (400).
- Verified in `tests/unit/test_orders.py` (22 tests): a clerk cancels
  before firing, a manager cancels at or after firing (and before it too),
  the lines stay, and every refusal above — each leaving the order and its
  event log untouched. The unit suite (345 tests), the contract suite (81),
  and `ruff check src tests` are green. No endpoint or screen mounts this
  yet: the order endpoints (4.1) and the intake screen (6.1) come later.


## Order transitions: one event per allowed forward step (`transition_order`) (3.3)

- `src/app/services/orders.py` adds `transition_order` — the state machine
  the order-lifecycle spec describes (D2): an order moves one step at a
  time along `received → accepted → fired → ready → handed_off → paid →
  closed`, and nothing else. Each allowed step appends exactly one
  `OrderEvent` — actor, `from_status` → `to_status`, timestamp — in the
  same `BEGIN IMMEDIATE` transaction as the state change, the append-only
  pattern `StockMovement` established, so the log is the audit trail
  behind `Order.status`.
- Everything off the path is refused with a 400 and leaves the order and
  its log exactly as they were (conformance #3): a skipped state (an order
  in `received` moved directly to `paid` stays in `received`), a backward
  move, a repeat of the current state, any move from the terminal
  `cancelled` or `closed`, a target that is not a state (the refusal names
  the set), an unknown order (404), and an unknown actor. `cancelled` is
  not a transition target: cancellation is 3.4's operation, carrying the
  reason, the actor, and the permission gate.
- The target arrives as its spec name (the string the API will carry) or
  its `OrderStatus`, exactly as the channel does at intake. No endpoint or
  screen mounts this yet: the order endpoints (4.1) and the intake screen
  (6.1) come later.
- Verified in `tests/unit/test_orders.py` (34 tests): each of the six
  allowed steps, a full walk of the path recording all six transitions in
  order, the string target, and every refusal above — each leaving the
  order and its event log untouched. The unit suite (323 tests), the
  contract suite (81), and `ruff check src tests` are green.


## Open order lines are editable until fired (`add_order_line`, `adjust_order_line`, `remove_order_line`) (3.2)

- While an order is `received` or `accepted`, its dish lines are editable
  (design D7 — 008's edit behavior carried onto the server-side order): a
  clerk can add a dish line, remove a line, or change a line's plate count.
  An added line snapshots the recipe version in force at the moment it is
  added and its `selling_price_cents` (INV-3, INV-5) — a dish re-costed
  after intake is priced at the new price on the added line, while the
  lines already on the order keep their own snapshots.
- Adjusting a line changes only the plate count: the line keeps the price
  snapshot taken when it was recorded, and its `line_total_cents` is the
  exact product of that snapshot and the new count, so the order's charged
  total reflects the edit. Removing the last line is allowed — an open
  order is work in progress, and the clerk can add the dish back.
- Once the order has left the window — `fired` onward, and `cancelled` —
  every edit is refused with a 400 naming the rule: after firing, only the
  manager-gated comp and cancellation (3.4, 3.5) can adjust an order. An
  edit is not a transition, so no `OrderEvent` is appended — the event log
  records transitions (3.3).
- Verified in `tests/unit/test_orders.py` (38 tests): adjust, add, and
  remove in `received` and `accepted`; the snapshot rules; and every
  refusal — the frozen states past the window for each operation, unknown
  orders, lines belonging to another order, plate counts below one, and
  unknown or unpriced dishes — each leaving the order exactly as it was.
  The unit suite (289 tests), the contract suite (81), and `ruff check src
  tests` are green. No endpoint or screen mounts these yet: the order
  endpoints (4.1) and the intake screen (6.1) come later.


## Order intake: `received` orders with channel and snapshot lines (`intake_order`) (3.1)

- `src/app/services/orders.py` adds `intake_order` — the only write path
  into the order tables — recording an intake as an `Order` in the
  `received` state (D2): its channel (`whatsapp` / `uber_eats` / `counter`,
  D4 — stored, not inferred), the submitting staff account, and one
  `OrderLine` per submitted dish line, pinned to the recipe version in
  force at intake and its `selling_price_cents` snapshot (INV-3, INV-5),
  with `line_total_cents` the exact product of the snapshot price and the
  plate count. Unlike a sale, intake merges nothing: an order is mutable
  work, and the same dish may appear twice with different selections (5.1).
- Every rule is checked before the first row, inside one `BEGIN IMMEDIATE`
  transaction, so a refused intake stores nothing (conformance #3): an
  unknown channel is refused naming the allowed set, and an empty order, a
  plate count below one (or not a whole number), a malformed line, an
  unknown dish, a dish with no saved version to price, and an unknown
  staff account are all refused — including when the refusal comes after
  good lines, which leave nothing behind.
- No `OrderEvent` on intake: the event log records transitions (3.3), and
  intake is not one. Nothing writes a `Sale` here — revenue is the
  settlement written when the order reaches `paid` (3.6, D1). No endpoint
  or screen mounts this yet: the order endpoints (4.1) and the intake
  screen (6.1) come later.
- Verified in `tests/unit/test_orders.py` (26 tests): all three channels
  take the same happy path; the version and price in force at intake are
  pinned and a later price change cannot rewrite a recorded line; the same
  dish twice stays two lines; and each refusal — unknown channel (naming
  the set), empty order, plate count below one or not whole, malformed
  line, unknown dish, dish with no saved version, unknown staff account —
  stores no order, line, or event. The unit and contract suites (332
  tests) and `ruff check src tests` are green.

## Modifier groups and options on recipe-version saves (`modifiers` on the recipe save payload) (2.1)

- `POST /api/recipes` and `PUT /api/recipes/{recipe_id}` accept an
  optional `modifiers` field: the customization groups a dish offers —
  each group has a `name` and `options`, each option a `name`, a
  `price_delta_cents` (whole cents, any sign), and optionally the
  `ingredients` it consumes (`ingredient_id` plus
  `quantity_per_batch`, the same 3-dp string a recipe line uses, in the
  ingredient's unit). Unknown fields at any level are refused by name;
  an unknown ingredient id is a 404; a zero or non-positive consumption
  quantity, a float delta, or a duplicate group/option name is a 400 —
  all before anything is written.
- The groups and options are snapshotted onto the version that was
  saved and never repointed: editing a modifier is a save, so earlier
  versions keep their own snapshot and the order lines that reference
  them are untouched (order-modifiers spec, design D6, INV-3). Modifier
  consumption is exempt from the FR-014 price rule — design D6 keeps it
  out of costing, so a modifier may name an ingredient with no price row.
- The read shapes (`version_summary`, version history) do not render
  modifiers yet — no consumer needs them yet; 5.x/6.x define the shape.
- Verified in `tests/unit/test_recipes.py` (a saved version snapshots
  its groups and options; an edit leaves the earlier snapshot and an
  order line pinned to it unchanged; unknown ingredient, zero quantity,
  duplicate group name, and float delta are refused without a trace)
  and `tests/contract/test_recipes_contract.py` (the payload round-trips
  to the snapshot; bad payloads are the error envelope and write
  nothing); the unit and contract suites (306 tests) and
  `ruff check src tests` are green.

## User role, order links, and the platform payment method (`user.role`, `sale.order_id`, `production_entry.order_line_id`) (1.3)

- `src/app/models/user.py` adds `User.role` — the staff role (D3):
  `clerk` / `manager` (`UserRole`), the gate for the manager-only
  transitions — cancelling an order at or after `fired`, and comping
  (3.4, 3.5); every other transition is a clerk's. New accounts default
  to `clerk`; the 1.3 migration backfills every pre-change account to
  `manager`, so no current user is locked out. The stored text is the
  enum member's name — what SQLAlchemy's `Enum` persists and resolves —
  so the backfill writes `MANAGER`, not the value `manager`; the API
  renders the lowercase value.
- `src/app/models/sale.py` gains the nullable `order_id` foreign key →
  `order` (D1): the settlement link a `Sale` written at `paid` carries.
  The sales that predate orders keep `NULL` and stay valid — the
  migration adds the column and never rewrites a row. `PaymentMethod`
  gains `PLATFORM` (D5), the uber_eats settlement method; the enum
  column carries no CHECK constraint, so an upgraded database accepts it
  without a table rebuild.
- `src/app/models/production.py` gains the nullable `order_line_id`
  foreign key → `order_line` (D6): the link 5.2 uses to expand a linked
  entry's consumption with the selected options' ingredient rows.
  Unlinked batch production keeps `NULL` and is unchanged.
- `app.models._migrate_order_lifecycle` adds the three columns to an
  existing kitchen, idempotently — a column that already exists is left
  alone, and all three ALTERs run in one transaction. The `REFERENCES`
  clauses resolve once `create_all` builds `order` and `order_line`;
  existing rows are never checked against them.
- Verified in `tests/unit/test_order_lifecycle_migration.py`: an
  existing database gains the three columns with its accounts backfilled
  to `manager` and its sale and production entry staying valid; a fresh
  database gets the same shape with new accounts defaulting to `clerk`;
  `create_schema` is idempotent; the role enum holds exactly {clerk,
  manager}; a `PLATFORM` sale round-trips on a migrated database; and
  the new foreign keys refuse a dangling link while allowing NULL.
- RED by design: nothing reads `role` yet — the permission gates (3.4,
  3.5) come later; nothing links a sale to an order yet — the settlement
  (3.6) and the order endpoints (4.1) come later; nothing links a
  production entry to an order line yet — 5.2 comes later; the full
  suite (545 tests) and `ruff check src tests` are green.

## Order, order line, and order event tables (`order`, `order_line`, `order_event`) (1.2)

- `src/app/models/order.py` adds the three entities the order-lifecycle
  spec and design D1/D2/D4/D5 describe, so orders have a home before the
  intake service (3.1–3.6) and the order endpoints (4.1) that write and
  read them:
  - `Order`: `channel` (`whatsapp` / `uber_eats` / `counter`, D4 — stored,
    not inferred), `status` (the `received → accepted → fired → ready →
    handed_off → paid → closed` lifecycle, plus terminal `cancelled`, D2),
    the submitting clerk (`user_id`), and `created_at`. No money column on
    the order itself: revenue is the settlement `Sale` written at `paid`
    (D1), so a later edit can never rewrite it.
  - `OrderLine`: the version in force at intake, `plates`
    (`CHECK (plates >= 1)`), and the price snapshot taken at intake —
    `unit_price_cents` and `line_total_cents`, both non-negative (INV-5).
    Lines are editable while the order is `received` or `accepted` and
    frozen at `fired` (D7, service-enforced); the line carries its own id
    because a production entry (1.3/5.2) and modifier selections (5.1)
    link to one line, and the same dish can appear twice with different
    selections.
  - `OrderEvent`: the append-only log — actor, reason, `from_status` →
    `to_status`, timestamp — one row per transition, appended in the same
    transaction as the state change (D2). A comp is an event, not a line
    mutation: `comp_order_line_id` (null for the whole order) and
    `comp_amount_cents` (non-negative) carry the comped scope and amount
    (D5); the charged total is Σ line totals − Σ comp amounts at
    settlement.
- The entities are registered in `app.models`, so `create_schema` builds
  the three tables additively — an existing database gains them on the
  next run and a second run changes nothing. No migration function is
  needed: the tables are pure additions.
- Verified in `tests/unit/test_order_schema.py`: a fresh database gets
  the three tables with the columns the spec names; an existing database
  gains them without losing its rows; `create_schema` is idempotent; the
  channel and status enums hold exactly the spec's sets; an order
  round-trips with its lines, a transition event, and a comp event; and a
  row that breaks a CHECK — a zero-plate line, negative money, a negative
  comp amount — is refused with nothing stored.
- RED by design: nothing reads or writes these tables yet — the intake
  service (3.1–3.6), the endpoints (4.1), and the production link
  (1.3/5.2) come later; the full suite (535 tests) and `ruff check src
  tests` are green.

## Modifier group and option tables (`modifier_group`, `modifier_option`, `modifier_option_ingredient`) (1.1)

- `src/app/models/modifier.py` adds the three entities the order-modifiers
  spec and design D6 describe, so modifiers have a home before the recipe
  save path (2.1) that snapshots them and the order lines (5.1) that select
  them:
  - `ModifierGroup`: `recipe_version_id` fk → `recipe_version` — the group is
    part of that version's immutable snapshot and is never repointed (INV-3);
    `name`, unique per version ("Onions" appears once).
  - `ModifierOption`: `modifier_group_id` fk → `modifier_group`, `name`, and
    `price_delta_cents` — whole cents, the price adjustment a line selecting
    the option adds (0 for "No onions" leaves the price unchanged, +50 for
    "Extra cheese" adds 50 cents); never a standalone sellable product.
  - `ModifierOptionIngredient`: mirrors `RecipeLine` — `ingredient_id` fk
    plus `quantity_per_batch` in the ingredient's minor unit (research R3),
    with `CHECK (quantity_per_batch > 0)` as the second line of defence. The
    rows are optional: an option with none ("No onions") has no stock effect,
    and the rows that exist deduct through the production entry once it is
    linked to an order line (5.2, INV-1).
- `RecipeVersion.modifier_groups` exposes the snapshot; the entities are
  registered in `app.models`, so `create_schema` builds the three tables
  additively — an existing database gains them on the next run and a second
  run changes nothing. No migration function is needed: nothing existing is
  rewritten, the tables are pure additions.
- Verified in `tests/unit/test_modifier_schema.py`: a fresh database gets the
  three tables with the columns the spec names; an existing database gains
  them without losing its rows; `create_schema` is idempotent; a group
  attaches to a version with its delta and optional consumption rows; and a
  zero-quantity consumption row is refused.
- RED by design: nothing reads or writes these tables yet — the save path
  (2.1), the order lines (5.1), and the production link (5.2) come later;
  the full suite (526 tests) and `ruff check src tests` are green.

## Edit the pending order on `/sales` before recording it (feature 008, T016)

The Definition of Done record (Principle V) for feature 008: the counter can
now correct a pending order instead of discarding it, and the order survives
the interruptions that used to lose it.

- Every cart row carries its ±1 steppers and remove control; **Amount to
  charge** recomputes after every edit, a decrease at 1 plate removes the
  line, and an emptied order still shows the empty state and the on-screen
  refusal with nothing sent (FR-004, FR-006, FR-007).
- **Clear order** discards the whole order at once — the discard path the
  reload recovery made necessary (FR-010).
- A reload and an expired-session sign-in restore the edited order exactly as
  left — counts, removals, payment method — from the single `sessionStorage`
  entry; a recorded or cleared order is never restored, and closing the tab
  ends recovery (FR-008, FR-011).
- Nothing moved server-side: the posted payload stays
  `{lines: [{recipe_id, plates}], payment_method}`, the charged amount stays
  the server's price snapshot at recording, and every existing refusal stands
  (FR-005, FR-009).

Docs: `docs/user-guide.md` §6 (Sales) gains the **Edit the pending order**
subsection — the steppers, remove, clear, and both recovery paths, quoting
the shipped status messages. Coverage: the T002/T006/T010/T012 pins in
`tests/integration/test_sales_ui.py` and `tests/integration/test_sales_flow.py`.

## The §7 sales branch is gone — one store for the pending order (T014)

On `/sales` an expired session no longer keeps a second copy of the order:
the recovery after signing back in is the ordinary load-time restore, exactly
as T012's deletion pins required (feature 008, research R2):

- A 401 while recording a sale no longer writes the `{kind, ingredient_id,
  fields}` pending entry — the cart entry (`crepos-cart:/sales`) already
  holds the order at that moment, so the sign-in round-trip lands on the
  cart's own load-time restore and the order comes back exactly as left
  (FR-008).
- `refillCart` and the `entry.kind === "sales"` branch of `refill()` are
  deleted as a clean cutover (Principle IV): no dead symbol, no second
  restore path, no double-restore on sign-in.
- The §7 envelope keeps its exact behaviour for every other form kind —
  production, recipe, and the stock pickers still store on 401 and refill
  after sign-in — and the expired-session message with the "Sign in again"
  link is unchanged for all forms.

## The explicit "Clear order" control (T013)

The sales page now ships the one-tap discard that FR-011's reload recovery
made necessary — a reload restores the order, so clearing is the only way to
discard it:

- `form.sales` carries `button.cart-clear[type="button"]`, labelled
  `aria-label="Clear the whole order"` (§4, FR-010/FR-012) — a native button
  that never submits the order.
- Pressing it routes through the shared edit core (`clearOrder`, T004): the
  whole cart empties at once, the rows re-render, `#sales-total` recomputes
  (FR-004), and the persisted entry is deleted — a cleared order is never
  restored after a reload (FR-011 scenario 4).
- `button.cart-clear` joins the 44 px tap-target rule beside `cart-dec` /
  `cart-inc` / `cart-remove` (003 research R13) — the seat T009 left it.
- The hook is documented in the `sales.html` markup-hook comment block.

## RED recovery tests for the pending order, and the clear-order control (T012)

User Story 3 of feature 008 now has its failing tests before any client code
exists (Constitution II):

- `tests/integration/test_sales_ui.py` pins, against the shipped
  `/static/app.js` and the `/sales` page: on page load the persisted snapshot
  is restored — the edited counts, not the original taps, and not empty
  (FR-011); a line whose dish button no longer exists is restored from the
  snapshot's own fields (§7); an entry that fails to parse, or whose `plates`
  is not a whole number ≥ 1, is discarded on read; recovery states itself in
  the form's `role="status"` region; and a recorded (or cleared) order is
  never restored — a successful `POST /api/sales` and a `cart-clear` both
  delete the persisted entry (FR-011 scenario 4).
- The same file pins that `form.sales` ships
  `button.cart-clear[type="button"]` with `aria-label="Clear the whole order"`
  (§4, FR-010), wired to the shared edit core `clearOrder()`, and that the §7
  sales refill branch is gone as a clean cutover — `refillCart` and the
  `entry.kind === "sales"` path deleted (T014's scope).
- `tests/integration/test_sales_flow.py::TestRestoredOrderRecordsVerbatim`
  pins the recorded half at the HTTP boundary: the order read back from the
  persisted shape records exactly it — the payload carries `{recipe_id,
  plates}` per line, never the display-only fields (FR-009), and the stored
  sale is the server's arithmetic over it (FR-005, FR-011 scenario 3).

RED by design: the four failing pins (`TestClearOrderControl`,
`TestSection7SalesBranchDeleted`) are exactly the T013/T014 implementation
scope. The restore/discard/status/recorded-delete pins are green regression
nets — the T005 foundation already landed the load-time restore, and they pin
that the cutover keeps it — and the flow pin is green per research R5 (the
write contract already accepts the edited payload).

## Line removal on the editable pending order (T011)

Every cart row on `/sales` now carries its remove control (feature 008 US2,
closing the RED pins T010 wrote):

- `renderCart()` renders `button.cart-remove` in the row's Line total cell —
  a native `type="button"`, because the cart lives inside `form.sales` —
  labelled `aria-label="Remove {name} from the order"` (§4, FR-012).
- The button delegates from `form.sales` like the steppers and routes through
  the shared edit core (`removeLine`, T004): exactly the named line is
  deleted, the rows re-render, `#sales-total` recomputes at once (FR-004),
  and the edited snapshot persists (§7). The empty-state toggles —
  `#sales-cart-empty` back, cart table hidden — and the on-screen empty-order
  refusal ship from T004/T005; the button is what reaches them.
- `button.cart-remove` joins the 44 px tap-target rule beside `cart-dec` /
  `cart-inc` (003 research R13) — the family T009 left it a seat in.

## RED line-removal tests for the editable pending order (T010)

User Story 2 of feature 008 now has its failing tests before any client code
exists (Constitution II):

- `tests/integration/test_sales_ui.py::TestLineRemoval` pins, against the
  shipped `/static/app.js` and `/sales` page: every `tr.cart-line` carries
  native `button.cart-remove` — `type="button"`, because the cart lives inside
  `form.sales` — with `aria-label="Remove {name} from the order"` (§4,
  FR-012); the wiring delegates from `form.sales` and routes through the
  shared `removeLine` core, which deletes exactly the named line — the other
  line and its count survive — re-renders the amount (FR-004) and persists the
  edited snapshot (§7); an emptied cart shows `#sales-cart-empty` ("Nothing
  tapped yet") and hides the cart table; and the on-screen empty-order refusal
  ("Tap at least one dish…") stands, returning before any request is sent
  (FR-006).
- `tests/integration/test_sales_flow.py::TestRemovedLineRecordedVerbatim`
  pins the recorded half at the HTTP boundary: a payload with one of two lines
  removed records only the remaining dish at its tapped count (FR-002/FR-005/FR-009),
  and an order edited down to nothing is still refused with `VALIDATION_ERROR`
  and nothing stored (FR-006).

**RED by design**: the three failing tests are the `cart-remove` button, its
label, and its wiring — they do not exist in the shipped assets until T011
lands them. The rest are green pins on behavior that already ships: the
shared `removeLine` core and the empty-state toggles exist since T004/T005,
and the write contract already accepts exactly what an edited order produces
and still refuses an empty order (research R5), which is why the task's scope
guard needs no server change. The assertions were proven satisfiable against a
throwaway stub — a `cart-remove` button in `renderCart()` plus its delegation
wiring — with all 6 `TestLineRemoval` cases passing, then reverted.

## Tap-target bar for the cart edit controls (T009)

The plate steppers on every cart row now carry the app's tap-target bar as an
explicit rule (feature 008 US1, closing the contract pin T002 left RED):

- `button.cart-dec` and `button.cart-inc` name `min-height: 2.75rem` and
  `min-width: 2.75rem` — the 44 px bar at every width (feature 003 research
  R13), the same values the dish buttons already get.
- The steppers already inherited the bar from the generic `button` rule; the
  explicit rule keeps the guarantee if that shared rule ever changes. The
  US2/US3 controls (`cart-remove`, `cart-clear`) join the family when they ship.

## Plate steppers wired through the shared edit core (T008)

The steppers rendered on every cart row now act on the order (`/sales`,
feature 008 US1):

- `button.cart-inc` adds a plate, `button.cart-dec` takes one off, routed
  through the shared edit core (`changePlates`, T004): every step re-renders
  the rows, recomputes `#sales-total` immediately (FR-004), and persists the
  pending-order snapshot, so a reload restores the edited count (FR-011).
- A decrease at 1 plate removes the line from the cart — no zero-plate row
  ever exists (FR-007).
- The handlers delegate from `form.sales`, because `renderCart()` rebuilds
  the buttons on every edit; re-tapping a dish still increments the single
  existing line (`addPlate`, FR-003 — existing behavior, not forked).

## Plate steppers on every cart row (T007)

Every pending line on `/sales` now carries its two edit steppers, as the page
contract §4 promises:

- `renderCart()` renders `button.cart-dec` and `button.cart-inc` inside each
  `tr.cart-line`, in the Plates cell beside the count they adjust — native
  `<button>`s, keyboard-operable and focusable for free (FR-012), carrying
  `type="button"` so a stepper tap can never submit `form.sales`, and
  `aria-label="Decrease plates of {name}"` / `"Increase plates of {name}"` so
  a screen reader announces the dish and the action (§4).
- The `sales.html` markup-hook comment block documents both hooks.

The ±1 behaviour arrives with T008's handler wiring through the shared edit
core; T009 owns the 44 px tap-target CSS rule.

## RED steppers for the editable pending order (T006)

User Story 1 of feature 008 now has its failing tests before any client code
exists (Constitution II):

- `tests/integration/test_sales_ui.py::TestPlateSteppers` pins, against the
  shipped `/static/app.js` and `/sales` page: every `tr.cart-line` carries
  native `button.cart-dec` / `button.cart-inc` with `type="button"` (the cart
  sits inside `form.sales` — a stepper without it would submit the order) and
  `aria-label="Decrease plates of {name}"` / `"Increase plates of {name}"`
  (§4, FR-012); both steppers move one plate through the shared `changePlates`
  core, a decrease at 1 plate removes the line, and no control on the page can
  carry a zero, negative, or fractional count (FR-007).
- `tests/integration/test_sales_flow.py::TestEditedOrderRecordedVerbatim`
  pins the recorded half at the HTTP boundary: an edited payload (`plates`
  lowered 3 → 2) records exactly the edited lines and total — the server's
  arithmetic over it — and a price change while the order waits is charged at
  the snapshot in force at recording, never the tapped price (FR-005/FR-009).

**RED by design**: 3 of the 6 new tests fail against the current shipped assets
(the stepper buttons and their ±1 wiring do not exist yet) and go green when
T007/T008 land; T009 still owns the pre-existing tap-target CSS failure. The
other 3 are green pins against already-shipped behavior: no free-text count
control on the page, and the write contract already accepting exactly what an
edited order produces (research R5) — which is why the T006 scope guard needs
no server change. The assertions were proven satisfiable against a throwaway
stub before committing.

## RED foundational tests for the editable pending order (T002)

`tests/integration/test_sales_ui.py` now pins the feature 008 foundational
hooks at the shipped-asset boundary (the `test_ui_feedback.py` style —
`TestClient` runs no JavaScript), before any markup or script change lands:

- §4 row hook: every pending line renders as `tr.cart-line[data-recipe-id]`,
  emitted by iterating the cart `Map` (insertion order = first-tap order) with
  no sorting — edits never reorder lines.
- §7 pending-cart store: the script writes the snapshot
  `{lines: [{recipe_id, name, price_cents, plates}], payment_method}` to
  `sessionStorage` under `crepos-cart:/sales` after a tap and after a
  payment-method change, and deletes the entry when the cart becomes empty
  (`cart.size === 0`).
- The cart edit controls (`cart-dec`, `cart-inc`, `cart-remove`, `cart-clear`)
  carry the 44 px tap-target rule (`min-height`/`min-width: 2.75rem`, feature
  003 research R13).

**RED by design**: 7 of the 8 new tests fail against the current shipped
assets; they go green when T003/T005 (and T009/T013 for the CSS rule)
implement the pinned interface. The assertions were proven satisfiable against
a throwaway stub before committing.

## One collapsed movement log on the stock overview (feature 007)

The stock page ended with a per-ingredient "Movement history" section that
repeated the ingredient list sitting above it and showed one ingredient's
movements at a time. It is gone. The overview now ends with a single
**Movement log** — the kitchen's recent activity in one chronological feed —
and each ingredient's name in the balance table links straight to its details
page.

- **One log, not a panel per ingredient.** The log lists the newest 200
  movements across every ingredient, newest first, each exactly once: the
  ingredient (as a link to its details page), the type, the signed quantity in
  the display unit, the unit cost at entry (or `no price recorded`), who
  recorded it, the timestamp, and the source reference when one exists (a
  production run, say). Rows go through the same `movement_fields` formatter
  the API and the details page use, so the three surfaces cannot disagree
  (SC-003/SC-004 parity).
- **Collapsed by default.** The log starts closed, so the overview's initial
  view is still the balance table, the filter and the entry cards; expanding
  reveals the list and collapsing hides it again. At the performance seed
  scale the collapsed page measures 2,504 px against the 5,614 px baseline
  recorded before the change (SC-003).
- **Older movements are not lost.** The log is capped at the newest 200; an
  ingredient's full ledger stays on its details page — 50 per page with a
  **Load older movements** link.
- **The details link moved into the table.** Each balance row's ingredient
  name is now a link to `/ingredients/{id}`, exactly one per row, so the
  details page is one click from the shelf without scrolling to a history
  section (SC-002).
- **No movements yet says what to do first.** With nothing recorded the log's
  empty state points at the "Record a movement" card instead of showing a
  blank list.
- **Nothing else moved.** The balance table's columns and low-stock badges,
  the filter controls, and the movement-entry and minimum cards are unchanged
  by this feature (FR-007); recording a movement still posts to the same three
  endpoints (FR-009).

Coverage: `tests/integration/test_stock_overview.py` (the log's ordering and
parity with stored rows, the collapsed default, the empty state, the table
name links, and the unchanged-layout regressions). The live page contract
`specs/003-responsive-ui/contracts/pages.md` §4 carries the new markup hooks.

## The stock page now fetches one global movement log (route wiring)

`GET /stock` no longer builds a per-ingredient history map. The route calls the new
`services/stock.py::global_movements` — one indexed newest-first query capped at the
200 most recent movements across every ingredient — and passes that single list to
the page. The old per-ingredient machinery (`ledger`, the batched compound SELECT,
and their constants) is deleted; nothing outside the module referenced it.

- **The log reads identically everywhere.** Rows go through the same `movement_fields`
  formatter the API and the details page use, so the page cannot disagree with them
  (SC-003/SC-004 parity).

## An ingredient's details page with its full movement ledger

Each ingredient now has its own page at `/ingredients/{id}`, reached by clicking the
ingredient's name on `/stock`. It shows the balance and the ingredient's full movement
ledger, and it is the only place the display unit can be changed.

- **The full ledger, paged.** The page lists every movement for the ingredient, newest
  first, 50 per page. A **Load older movements** link appears only when there are more
  rows to show, and it disappears at the terminus. The page never dead-ends on a
  hand-typed `?before=` value — malformed cursors fall back to the newest page.
- **The balance is the same figure as the shelf.** The balance line prints exactly what
  `/stock` shows for the row (the same stored value in the chosen display unit); no
  figure is computed on the page.
- **The display unit moved to its sole home.** The **Change display unit** form is now
  on the details page; the per-row toggle on `/stock` is gone. It posts to the same
  `PATCH /api/ingredients/{id}` endpoint, and a refused choice leaves the select
  unchanged and shows the endpoint's message in the status region.
- **One click from the shelf.** Each `/stock` row's name is now a link to its details
  page.
- **Unknown ids get a page, not a raw 404.** An unknown ingredient id renders the shared
  unknown-item page (404 for HTML; the standard `NOT_FOUND` envelope for other Accepts),
  with a link back to `/stock`.
- **An empty ledger points at the first action.** An ingredient with no movements shows
  an empty state that links to the shared movement card on `/stock`.
- **The shelf got shorter.** Removing the per-row display forms and adding a single
  row-head link brought `/stock` down to 11,028 px at phone width (360×800), under the
  12,615 px baseline recorded before the change (SC-002).

Coverage: `tests/integration/test_ingredient_details_ui.py` (the details page: balance,
paged ledger, older affordance, empty state, display form, unknown id),
`tests/integration/test_stock_overview.py` (the removed per-row display block and the
added row-head link), `tests/contract/test_stock_contract.py` (the shared cursor-paged
`movements_for`), and `tests/integration/test_performance.py` (the new ledger burst).

The owner bar (SC-005) was met in the manual browser pass at phone width (360×800,
`admin/admin`): one live full-ledger consultation (a 56-movement ingredient, paged 50 +
6 with the "Load older movements" link to the terminus) and one display-unit change
(kg → g) were completed entirely through the details page, with no API response or raw
data view opened at any point.

## A preferred display unit for each ingredient

An ingredient is registered in one fixed unit (kg, L or pieces) and that never
changes — it is what stock is stored and priced in. You can now choose a smaller
unit to **show** its quantities in: an item registered in litres can be read in
millilitres, and an item registered in kilograms in grams.

- **A display preference is rendering only.** It changes nothing that is stored:
  the balance, the minimum and every movement stay in the ingredient's fixed
  registered unit. `PATCH /api/ingredients/{id}` now accepts `display_unit`, and
  the shelf carries a **Change display unit** toggle that posts to that same
  endpoint (INV-1 — no page-only write route). Setting it back to the registered
  unit clears the preference.
- **The choice is bounded by the registered unit.** A kg item can be shown in
  grams, never in litres; an L item in millilitres; pieces stay pieces. A display
  unit that is not a sub-unit of the registered one is refused with
  `VALIDATION_ERROR` and changes nothing.
- **The numbers stay exact.** The smaller unit always divides the stored value
  exactly (a gram for kg, a millilitre for L), so `10.000 kg` shows as `10000 g`
  and `0.750 L` as `750 mL` — never a rounded figure. The balance, the minimum and
  the movement history all print in the chosen unit.
- **With no preference set, nothing changes.** An ingredient that has never opted
  in reads exactly as before, at the registered unit.

Coverage: `tests/unit/test_units.py` (the display registry and exact rendering),
`tests/unit/test_ingredient_models.py` (the CHECK refusing a non-sub-unit),
`tests/contract/test_stock_contract.py` (the new response fields, default equal to
the registered unit), and `tests/integration/test_stock_overview.py` (the form on
the shelf, a balance shown in grams, no movement written, a refused choice leaving
the row alone, and the history printing in the chosen unit).

## Editing an ingredient's minimum from the shelf

A minimum could always be set when an ingredient was created, and `PATCH
/api/ingredients/{id}` has always accepted `min_stock_quantity` — but the only way
to reach it was curl. `/stock` now carries an **Edit minimum** toggle on every
item, so a manager can change the reorder level without leaving the screen.

- **The form posts `PATCH /api/ingredients/{id}` itself**, the same call a script
  uses (INV-1 — no page-only write route). It carries exactly one field,
  `min_stock_quantity`, and starts with the stored value so the cook sees what they
  are changing.
- **A minimum is not a movement.** Editing it writes no stock movement and changes
  no balance; the balance still moves only through a receipt, waste or correction.
  The unit of measure stays fixed for the ingredient's lifetime.
- **The badge follows the new minimum, decided by the server.** Raising a minimum
  flags items that were fine; lowering it clears items that were flagged. The
  "N item(s) on file, M item(s) below minimum" line and the reorder order are
  re-read from the database after the edit — nothing is recomputed in the browser
  (FR-004, FR-012).
- **A refused edit changes nothing.** A negative or malformed minimum comes back in
  the contract envelope with the message shown on the page, and the printed minimum
  stays as it was.

Coverage: `tests/integration/test_stock_overview.py` (one PATCH form per item,
the badge moving with the minimum, no movement written, a refused edit leaving the
row alone). The endpoint itself was already pinned by
`tests/contract/test_stock_contract.py`.

## Sales recording and kitchen tickets (feature 005)
The counter can now record orders and hand the kitchen a printable ticket.

- **`POST /api/sales` records an order.** Body `{lines: [{recipe_id, plates}],
  payment_method}`; `plates` is a whole number ≥ 1, repeated dishes merge into
  one line, and `payment_method` is exactly one of `CASH`, `CARD`, `TRANSFER` —
  anything else is refused naming the set. `GET /api/sales?from&to` reads the
  list newest-first in a UTC window, and `GET /api/sales/{id}` reads one sale.
- **The amount charged is a snapshot.** Each line pins the recipe version in
  force at sale time and copies its `selling_price_cents`; the sale's `total`
  sums the stored line values. A later recipe save with a new price cannot
  rewrite a recorded sale (INV-3, INV-5) — the same guarantee production costs
  have. Money needs no rounding here: whole cents × whole plates is exact.
- **Sales never touch stock.** Plates leave the shelf when they are *made*
  (`POST /api/production`, FR-008); a sale is a revenue record, so it writes no
  movement and changes no balance. The ticket is what tells the kitchen to make
  them.
- **`/sales` is a tap-to-order screen.** Every costed dish is a button; one tap
  adds a plate, the cart previews the amount from server-printed prices, and
  recording posts to the same API a script uses (no second write path). A dish
  with no saved version is stated and disabled, never sold. The recent-sales
  list prints the newest 20 with totals, payment methods and print links.
- **`/sales/{id}/ticket` prints a kitchen ticket.** Ticket number, time, and
  each dish with its plate count — no money anywhere, so the kitchen never sees
  what a customer was charged. The print button opens the browser dialog and
  `@media print` strips the navigation from the sheet.
- **Refusals write nothing.** Malformed lines, empty orders, unknown dishes,
  uncosted dishes, unknown payment methods and unknown sale ids all come back in
  the contract envelope, and the sales list is identical before and after
  (conformance #3).

Coverage: `tests/unit/test_sales.py` (snapshot rules, merge, validation,
rendering), `tests/contract/test_sales_contract.py` (HTTP boundary, envelope,
conformance #3/#5), `tests/integration/test_sales_flow.py` (order → ticket →
price change → ledger untouched) and `tests/integration/test_sales_ui.py`
(sign-in negotiation, tap markup, ticket, empty state).

## Recipes can take other recipes (feature 004)

A recipe line may now name another recipe instead of a stock ingredient, so a kitchen
can define a base once and reuse it: a **Crepa base** of flour, milk and eggs, then a
**Morra básica** built on 8 plates of it plus strawberries and nutella.

- **`recipe_line` gained a second source.** `ingredient_id` is now nullable and
  `sub_recipe_version_id` points at the nested dish's version. Exactly one of the two
  is set, enforced by a CHECK constraint. An existing database is migrated in place by
  `create_schema` (SQLite cannot add a CHECK or relax a NOT NULL to a live table); every
  existing row keeps its id, version, ingredient and quantity.
- **A nested dish is counted in plates.** A recipe is not stock — no balance, no price
  history — so "how much of it" is expressed as whole plates of it, rendered as
  `unit_of_measure: "plates"`. API lines carry `kind: "ingredient" | "recipe"`, and a
  nested line also carries `recipe_id` and `sub_recipe_version`.
- **Nesting is expanded everywhere it matters.** Cost, `POST
  /api/recipes/{id}/requirements` and `POST /api/production` all resolve a dish to the
  leaf ingredients it is made of, so a Morra plate is charged flour, milk, eggs,
  strawberries and nutella; the projection equals what logging deducts (INV-6) and the
  shelf still reconciles with the movement ledger (INV-1). An ingredient reached both
  directly and through a nested dish is summed into one requirement and one deduction.
- **The nested version is snapshotted, not followed.** Saving a parent records the
  sub-recipe's version in force, so editing the base afterwards cannot reprice a parent
  version that already exists (FR-007, INV-3) — the same guarantee a price row gives.
  Nesting is therefore acyclic by construction, and expansion is capped at 10 levels.
- **FR-014 holds at every depth.** A dish whose nested base hides an ingredient nobody
  has bought is refused naming that ingredient, and nothing is written. A nested dish
  must already be saved; a line naming both an ingredient and a recipe, or neither, is
  refused.
- **The editor offers dishes in the same picker as ingredients**, in an
  `<optgroup data-kind="recipe">` labelled `Recipes (a dish this recipe is built on)`,
  each showing the cost of one plate today. Existing option markup is unchanged, so the
  page's contract hooks (`select[name=ingredient]`, `option[value][data-unit]`) still
  hold; `app.js` reads the group's kind to send `recipe_id` instead of `ingredient_id`.

Coverage: `tests/unit/test_nested_recipes.py` (save rules, expansion, rounding at each
level, snapshot, id-space collision, CHECK), `tests/unit/test_recipe_line_migration.py`
(the in-place rebuild against the shipped pre-feature DDL), and
`tests/integration/test_nested_recipes_flow.py` (API and editor end to end, including a
run short on a nested ingredient blocking the whole entry).

## Browser pass fixes: tap targets, deduction wording, dead add-line button (T024)

The quickstart §3 integration pass (360 px steps 1–11, then 768/1280 px in
light and dark) found three defects and fixes them:

- **Header links now meet the 44 px tap minimum.** The `crePOS` brand link
  and the four nav links were text-height targets at phone width, so SC-006
  failed on the shell itself. `app.css` gives `header .product` and `nav a`
  `display: inline-flex` with `min-height: 2.75rem`; the audit of every page
  at 360 px (light and dark) now finds zero controls under 44 px.
- **The production page no longer promises batch rounding.** Its copy said a
  run of *N* plates deducts `ceil(N ÷ plates per batch)` whole batches, but
  `services/production.py` deducts each line's exact share,
  `ceil(line quantity × N ÷ plates per batch)` (INV-6) — the UI and the API
  disagreed about what a typed run costs. The paragraph now states the rule
  the server actually applies.
- **"Add ingredient line" works on the recipe editor again.** The
  `<template id="line-row">` that `app.js` clones for new lines and for the
  expired-session refill was rendered only inside the catalogue branch of
  `recipes.html`, so on `/recipes/{id}` the button silently did nothing.
  The template now renders on both branches; the editor's cloned row carries
  the same ingredient options and unit naming as a server-printed one.

Verified on the served app with demo data: sign-in redirect and landing
(SC-002/SC-003), receipt and production flows with exact server-rendered
figures (SC-004/SC-005), shortfall refusal listing every short ingredient
(SC-009), negative margin reading `-0.06 EUR` with its leading minus
(FR-019), version 2 created with recomputed cost while version 1 stays
listed (FR-017), session-expiry keep-and-refill (FR-004), and the landing
page's four destinations, name, currency, low-stock link and single backup
paragraph (FR-020). No page scrolls sideways at 360/768/1280 px (SC-001);
minimum measured contrast is 6.15:1 light and 7.91:1 dark (SC-007).

## Responsive UI wave closes: shared shell, `/signin`, Accept-negotiated redirects (T022)

Closing entry for specs/003-responsive-ui; per-task detail lives in the entries
below. Five user-visible changes now hold together across the whole app:

- **Shared layout.** `src/app/ui/layout.py::render_page` is the single render
  entry point: it injects the configured `currency`, the signed-in `user`
  (None without a session) and `page`, so `templates/base.html` marks the
  current destination with `aria-current="page"`. Every page — `/`, `/signin`,
  `/stock`, `/recipes`, `/recipes/{id}`, `/production`, `/reports` — extends
  `base.html`: exactly one `/static/app.css` link, exactly one `defer`
  `/static/app.js`, the message region, and no inline `<style>`/`<script>`
  anywhere (contracts/pages.md §2). Both static assets answer 200 with no
  session, so the shell renders and works with JavaScript disabled.
- **`/signin`.** `GET /signin` renders for anyone and holds exactly two
  fields — `login_name` and `password` (`autocomplete="current-password"`) —
  posting to the existing `POST /auth/login`: still exactly one
  credential-verifying path in the app (research R1). The open-redirect guard
  runs server-side before render — `?next=` is accepted only as an absolute
  same-origin path (single leading `/`, no `//`, no scheme or authority, not
  `/signin` itself), anything else falls back to `/` and never reaches the
  page (research R3).
- **Accept-negotiated redirect.** A browser navigation without a session to
  `/stock`, `/recipes`, `/recipes/{id}`, `/production` or `/reports` now gets
  `303 → /signin?next=<path>`, query string percent-encoded so
  `/reports?from&to` survives whole; the same request without `Accept:
  text/html` keeps the `401` `UNAUTHORIZED` envelope verbatim (research R2,
  contracts/pages.md §1). `layout.require_session` delegates the token check
  to `app.auth.current_user` — no second session-verifying path — and
  `layout.add_page_auth` (registered in `create_app`) renders the 303. An
  unknown recipe id splits the same way: HTML gets a page stating the dish is
  unknown and linking back to the catalogue; every other caller keeps the
  `404` `NOT_FOUND` envelope.
- **Low-stock-only open history.** The stock page's `<details>` panels carry
  `open` exactly when the item is below its minimum (research R6); collapsed
  panels still hold every movement `<li>` in the DOM, and low-stock items
  sort first — a cook on a phone sees the reorder list, not forty closed
  panels.
- **Backup placeholder.** The dashboard's `#backup-status` replaces the four
  empty divs with one honest server-rendered paragraph stating backups are
  not configured yet (research R7); the `id` is kept so feature 002 can
  replace it, and no script fills it.

Every claim above is pinned by tests, not prose: `test_app_shell.py` (20),
`test_signin_ui.py` (18), `test_stock_overview.py`, `test_recipes_ui.py`,
`test_production_ui.py` and `test_reports_ui.py` hold the shell, sign-in,
redirect and envelope contracts, and the four UI files' hook assertions plus
figure-vs-JSON comparisons keep the no-regression proof (FR-022, SC-010).
Full-suite and browser gates run in T023–T025.

## Landing page rewritten on the shared shell (T019 + T020)

- `src/app/ui/templates/dashboard.html` now extends `base.html`: no inline
  `<style>`/`<script>`, the shell supplies the nav with `aria-current`, the
  message region, `/static/app.css` and the defer `/static/app.js`; the page
  title is `Dashboard — crePOS` (contracts/pages.md §2). The four
  destinations render as a clear action list (FR-020), and the page still
  works with JavaScript disabled.
- The signed-in display name and the configured currency render (FR-020);
  the count of items below minimum is a link to `/stock`
  (contracts/pages.md §4) — the number comes from
  `services/stock.py::list_stock`'s own `is_low_stock` flag, the same
  expression the stock page and the API filter use, so the two can never
  disagree (SC-002, FR-012). When nothing is below minimum the page says so.
- `#backup-status` keeps its `id` for feature 002 and replaces the four
  empty divs with one honest server-rendered paragraph stating backups are
  not configured yet (research R7); no script fills it.
- With no ingredients on file the page states the first action — add the
  first ingredient — instead of showing nothing (FR-021).
- `src/app/main.py` (T020): the dashboard route renders through
  `layout.render_page` (injects `currency` and the optionally-signed-in
  `user`, contracts/pages.md §1) and passes `low_stock_count` and
  `total_items` computed from one `list_stock` call — no new query, no
  second comparison path.
- Verified: `tests/integration/test_app_shell.py` 20/20 (was 16/20); full
  suite 320 passed, the 2 `test_signin_ui.py` reports-redirect reds are
  pre-existing (reports route not yet on `require_session`). Browser check
  at 360/768/1280 px: zero horizontal overflow, signed-in name, currency,
  "1 item(s) below minimum" linking to `/stock`, one backup paragraph no
  child divs, empty state on a fresh database.

## Landing page and shared-shell tests (T018)

- `tests/integration/test_app_shell.py` keeps its 16 existing assertions and
  adds 5, all RED until T019 rewrites `dashboard.html` on the shared shell:
  `#backup-status` must hold exactly one paragraph saying backups are not
  configured yet and no child `div`s (research R7 — the four empty divs are
  dead markup); the signed-in display name renders in the header
  (contracts/pages.md §2); the low-stock count is a link to `/stock` (§4);
  `GET /static/app.css` and `GET /static/app.js` answer 200 with no session
  (§1); every page (`/`, `/signin`, `/stock`, `/recipes`, `/production`,
  `/reports`) ships exactly one `/static/app.css` link, exactly one `defer`
  `/static/app.js`, and no inline `<style>` (§2).
- RED-by-design: proven satisfiable against a throwaway stub of the pinned
  interface (route renders through `layout.render_page` with a `low_stock`
  count; template extends `base.html`), stub deleted; the file now fails 4,
  passes 16. The 2 pre-existing reds in `test_signin_ui.py` (Accept-negotiated
  redirect wiring) are untouched.

## Reports page rewritten on the shared shell (T017)

- `src/app/ui/templates/reports.html` now extends `base.html`: no inline
  `<style>`/`<script>` (contracts/pages.md §2); the shell supplies the nav
  with `aria-current`, the message region, `/static/app.css` and the defer
  `/static/app.js`. Every figure, table, link and the window picker render
  without JavaScript.
- Dish, production, waste and stock-value tables restack to labelled blocks
  at phone width via `td[data-label]` (research R5, FR-007, FR-018); the same
  rows read as table columns from 700 px up. Verified at 360 px: no
  horizontal scrolling, every column readable; at 1280 px the tables render
  as ordinary columns again.
- The window picker keeps `form.window[method=get][action=/reports]` with
  `input[name=from|to][type=date]` echoing the bounds just read, and the
  preset links `/reports?from=…&to=…` (contracts/pages.md §4, SC-005); the
  shared `form.window` row in `app.css` gives ≥ 44 px inputs and button at
  phone width (FR-008, R13), and the page states the window bounds in words
  beside it.
- A negative margin keeps its server-printed leading `-` plus the
  `negative` class — the minus is the load-bearing non-colour cue (R10); no
  label is appended inside the cell, so the exact-text assertions
  (`test_reports_ui.py`) hold.
- Empty states name the first action (FR-021): "No dishes yet — add one
  under Recipes", "Nothing was produced in this window. Log a batch under
  Production", "No waste was recorded in this window. Record it under
  Stock", "No ingredients on file — add one under Stock".
- Unpriced rows print as unpriced, never `0.00` (data-model.md): waste
  items, shelf rows and the movement list name the item, quantity and
  booking time; the totals exclude them.
- `src/app/ui/reports.py` wires the route through `layout.render_page`
  (shell `currency`, `user`, `page` injected); route context and figures are
  otherwise unchanged — the page still prints the same payloads
  `GET /api/recipes` and `GET /api/summaries/period` return (SC-002,
  FR-012).
- RED-by-design note: none — this task restyles an implemented page; all 12
  tests in `tests/integration/test_reports_ui.py` pass after the rewrite.

## Recipe pages rewritten on the shared shell (T016)

- `src/app/ui/templates/recipes.html` now extends `base.html`: no inline
  `<style>`/`<script>` (contracts/pages.md §2); the shell supplies the nav,
  the message region, `/static/app.css` and the defer `/static/app.js`, which
  owns submission, refusal display, in-flight disabling (FR-024), line
  add/remove with unit naming, and the expired-session refill (§7).
- Catalogue rows restack to labelled blocks at phone width via
  `td[data-label]` (research R5, FR-007); the same rows read as table columns
  from 700 px up. Verified at 360 px: no horizontal scrolling on catalogue,
  editor or the unknown-dish page.
- Each editor line now prints the ingredient's unit and the price in force
  beside the picker — "no price recorded" when nobody has bought it — so the
  cook sees an FR-014 refusal coming before submitting. The price comes from
  the same `price_at` the picker prints (`ui/recipes.py::editor_header`), so
  line and option cannot disagree.
- Every version stays rendered and visible (no collapsing): the history is
  the audit trail (FR-007, INV-3). Verified through the UI: saving flour
  1.000 → 1.200 appended version 2, marked it current, and version 1 stayed
  readable with its original quantities.
- `src/app/ui/recipes.py` wires both routes through `layout.render_page` and
  `layout.require_session`: a browser navigation without a session gets
  `303 → /signin?next=…` (contracts/pages.md §1, research R2) while API
  clients keep the `401` envelope. An unknown id now splits on `Accept`:
  HTML gets the new `recipe_unknown.html` page stating the dish is unknown
  and linking back to the catalogue (data-model validation table); every
  other caller keeps the `404` `NOT_FOUND` envelope verbatim.
- All markup hooks the integration tests parse are kept identical in meaning
  (contracts/pages.md §4): `tr.dish[data-recipe-id]` with `td.count`/`td.money`,
  `article.version.is-current[data-version]`, `form.recipe[action][data-method]`,
  `div.line` with `select[name=ingredient]`/`input[name=quantity]`, the picker
  option labels, and `type="number" min="1"` plate counts (research R13).
  `tests/integration/test_recipes_ui.py`: 11/11 green, including the T014
  red-first unknown-dish test.

## Reports window-picker tests (T015)

- `tests/integration/test_reports_ui.py` pins the window picker as the markup contract
  the T017 rewrite must keep (contracts/pages.md §4, research R5):
  `form.window[method=get][action=/reports]` with exactly two `type=date` inputs named
  `from`/`to` that echo the bounds the page just read, and the page names the window it
  read in words — `"{from} to {to}"`, `"from {bound} onward"`, `"up to {bound}"`, or
  `"the whole ledger"` (`src/app/ui/reports.py::window_label`, route-side, untouched by
  T017).
- The negative-margin cell keeps its exact-text comparison (research R10): a label
  appended inside a money cell would break the API-vs-page equality, so the non-colour
  cue stays the leading `-` plus the `negative` class.
- Green by design: unlike T014, these are no-regression pins (FR-022/SC-010), not
  red-first behaviour — the current template already renders the picker and states the
  bounds, and the rewrite must not drop them. All existing hooks (dish/production/waste
  rows, `div.figure[data-type]`, stock-value rows, `span.badge.unpriced`, presets) are
  kept verbatim.

## Unknown-dish HTML page tests (T014)

- `tests/integration/test_recipes_ui.py` pins the data-model validation table row
  "Unknown recipe id | `NOT_FOUND` 404 | For an HTML request the page still must not
  show a raw envelope: states the dish is unknown and links back to the catalogue"
  (specs/003-responsive-ui/data-model.md, contracts/pages.md §1): `GET /recipes/{id}`
  with `Accept: text/html` and an unknown id must render a `200` HTML page stating the
  dish is unknown and linking to `/recipes`.
- The existing no-`Accept` assertion is kept verbatim — research R2 pins it as one of
  the five envelope assertions that must stay green: the same request keeps the `404`
  `NOT_FOUND` JSON envelope.
- RED by design: the new test fails today (the route raises `DomainError(NOT_FOUND)`);
  assertions were proven against a throwaway HTML branch that was then removed. Green
  when T016 adds the HTML branch to `src/app/ui/recipes.py::recipe_editor`.

## Production page rewritten on the shared shell (T013)

- `src/app/ui/templates/production.html` now extends `base.html`: no inline
  `<style>`/`<script>` (contracts/pages.md §2); the shell supplies the nav,
  the message region, `/static/app.css` and the defer `/static/app.js`, which
  owns submission, the shortfall list, in-flight disabling (FR-024) and the
  expired-session refill (§7).
- Deduction preview (FR-014, FR-012): server-rendered `tr.preview-line`
  rows — one per line of every dish's current version, carrying the stored
  `quantity_per_batch` and unit exactly as `GET /api/recipes` reports them —
  printed before any submit; the page computes nothing in the browser.
- A dish with no saved version is stated, not offered (US3 scenario 5): its
  picker option is disabled and says to save a version first, so a run that
  would deduct nothing silently cannot be chosen.
- Empty state names the first action (FR-021): "No dishes yet — add the
  first dish on the recipe page".
- `app.css`: the run form's labels shrink below their intrinsic content so
  the dish picker's longest option no longer forces horizontal scrolling at
  360 px (FR-007, US3 scenario 1); chooser, plate field and submit sit
  together on one row; the message region and `ul.shortfall` each take a
  full row.
- `src/app/ui/production.py`: wired through `layout.render_page` and
  `layout.require_session` — a browser navigation without a session gets
  `303 → /signin?next=/production` (FR-002, R2) while API-shaped requests
  keep the `401` envelope; the ingredient→unit map the old inline script
  needed is gone (`app.js` reads the unit a shortfall row is quoted in from
  the on-hand strip's printed text, §4).
- All §4 hooks kept: `form.production[action="/api/production"]
  [data-method="POST"]`, `select[name=recipe_id][data-batch]`,
  `input[name=plates][type=number][min=1]`, `ul.shortfall`,
  `tr.balance-row[data-ingredient-id]`, `article.run[data-entry-id]` with
  `tr.run-line` cells, the full-log link, Scenario B/H figures.
- `tests/integration/test_production_ui.py`: the `const UNITS` assertion — a
  pin on the removed inline script — replaced with the observable contract:
  the `ul.shortfall` hook inside the form and each short ingredient's unit
  printed on its on-hand row (the text `app.js` quotes the shortfall line in).
- Verified: full integration suite 126 passed (3 pre-existing reds:
  `/recipes` and `/reports` 303 wiring, owned by T016/T017), ruff clean;
  browser pass at 360 px: no horizontal scrolling, 44 px controls, preview
  rows server-rendered, a 30-plate run logs 3.06 EUR and drops Flour to
  8.500 kg, a 201-plate run refused with all four shortfall lines and
  "Nothing was recorded." leaving the log untouched; anonymous HTML request
  redirects to `/signin?next=/production`, API request keeps the `401`
  envelope; empty-state page points at the recipe page.

## Production-page tests: plate-field minimum, server-rendered deduction preview (T012)

- `tests/integration/test_production_ui.py` gains the specs/003-responsive-ui
  contract on the production page while keeping every existing hook assertion
  (`form.production[action="/api/production"][data-method="POST"]`,
  `select[name=recipe_id][data-batch]`, `input[name=plates]`, `ul.shortfall`,
  `tr.balance-row[data-ingredient-id]`, `article.run[data-entry-id]` with
  `tr.run-line` cells, the full-log link, Scenario B/H figures):
  - research R13 / contracts/pages.md §5: the plate field keeps
    `type="number" min="1"` through the responsive rewrite;
  - FR-014 / FR-012 / contracts/pages.md §4: the deduction preview must be
    markup in the `GET /production` response itself — `tr.preview-line` rows
    keyed `data-recipe-id`/`data-ingredient-id` with `td.name`/`td.quantity`
    cells, one per line of every dish's current version, equal to the
    quantities `GET /api/recipes` reports from `recipe_catalog`. `TestClient`
    runs no JavaScript, so a browser-assembled preview cannot pass.
- Red by design: the preview test fails on today's markup (no preview exists);
  the plate-field check passes and guards the rewrite. Green against a
  throwaway preview block added to `production.html`, block reverted.
  RED until T013 lands.

## Stock overview rewritten on the shared shell (T011)

- `src/app/ui/templates/stock.html` now extends `base.html`: no inline
  `<style>`/`<script>` (contracts/pages.md §2); the shell supplies the nav,
  the message region, `/static/app.css` and the defer `/static/app.js`.
- Every markup hook the integration tests parse keeps its meaning
  (contracts/pages.md §4): `tr.stock-row` (+ `is-low`), `td.name|quantity|minimum|status`,
  `article.item[data-ingredient-id]`, three `form.movement[action][data-kind]`
  (`receipts`, `waste`, `corrections`) whose input names are exactly the
  endpoint payload keys (`quantity/unit_cost/supplier`, `quantity/reason`,
  `delta/reason`), `details`/`ol.history`/`li.movement` with its span/time
  cells, the newest-20 ledger plus the link to the remainder (FR-013), and
  the server-computed `"{n} item(s) on file, {m} item(s) below minimum"` line.
- Research R6: `<details>` carries `open` only for items below their minimum;
  collapsed panels still hold every movement `<li>` in the DOM.
- Research R11: a `#stock-filter` search input; `app.js` hides non-matching
  rows and panels client-side and never touches the counts line.
- Research R5: row cells carry presentation-only `data-label` attributes for
  the restacked phone layout.
- Research R13: decimal fields keep `type="text" inputmode="decimal"`.
- FR-021: the empty state names the first action ("add the first ingredient")
  instead of rendering an empty table.
- FR-012: the reconciliation statement ("the sum of these quantities is the
  balance above") stays in each history summary.
- `src/app/ui/stock.py` context and figures are unchanged; the route is wired
  through `layout.render_page` (shared `currency`/`user`/`page`) and
  `layout.require_session`, so an anonymous browser navigation gets
  `303 → /signin?next=/stock` (contracts/pages.md §1, research R2) while API
  clients still get the `401` envelope. `src/app/main.py` registers
  `layout.add_page_auth` so `RedirectToSignin` renders that 303.
- Test regexes in `test_stock_overview.py`, `test_recipes_ui.py`,
  `test_production_ui.py` and `test_reports_ui.py` that pinned `<td class="…">`
  attribute order are relaxed to attribute-order-agnostic patterns: the class
  capture and cell text are the contract, the new `data-label` placement is
  not.
- Verified: 45 stock/recipes/production/reports UI tests + 130 unit tests
  green, ruff clean; browser run on a seeded demo DB confirmed the 303 for
  anonymous HTML, low-stock-first ordering with only the low item's history
  open, the filter hiding non-matching rows while the counts line stays, a
  receipt posting through the page (balance + history update on reload), a
  refused negative quantity printing the contract error verbatim with the
  balance untouched, and the empty state naming the first action.

## Stock-page tests: low-stock-only open history, filter control (T010)

- `tests/integration/test_stock_overview.py` gains the specs/003-responsive-ui
  contract on the stock page while keeping every existing hook assertion
  (`tr.stock-row`/`is-low`, `td.name|quantity|minimum|status`,
  `article.item[data-ingredient-id]`, `form.movement[data-kind]` field sets,
  `li.movement` rows, `"{n} item(s) on file, {m} item(s) below minimum"`,
  low-stock-first ordering):
  - research R6 / contracts/pages.md §4: `<details>` carries `open` exactly when
    the item is below its minimum, collapsed otherwise, and a collapsed panel
    still holds every movement `<li>` in the DOM;
  - FR-010 / research R11: a `<input type="search">` filter control must exist
    on the page (hiding is browser-side; the constitution's recorded relaxation
    pins only the markup — quickstart §3 covers the behaviour).
- Red by design: 2 new assertions fail on today's markup (unconditional
  `<details open>`, no filter) and the 10 existing tests pass; green against a
  throwaway stub of the T011 rewrite, stub removed. RED until T011 lands.

## Sign-in route mounted: `GET /signin` validates `next` (T008)

- `GET /signin` now exists and renders for anyone — no session required — through
  the shared `layout.render_page` helper. The page posts to the existing
  `POST /auth/login` (research R1): the route touches no credentials, so there is
  still exactly one credential-verifying path in the app.
- The open-redirect guard (research R3, contracts/pages.md §3) runs server-side
  before rendering: `?next=` is accepted only as an absolute same-origin path —
  a single leading `/`, no `//`, no scheme or authority, and not `/signin`
  itself — and anything else falls back to `/`. A rejected value never reaches
  the page, so a crafted link cannot send a cook off the kitchen's own origin.
- The template (`signin.html`, T009) and the browser-side redirect wiring for the
  four page routes (T011/T013/T016/T017) are still pending, so the pinned
  `test_signin_ui.py` assertions stay red by design until those tasks land.

## Sign-in page tests: the two fields, the Accept-negotiated redirect, the `next` guard (T007)

- `tests/integration/test_signin_ui.py` (18 tests) pins contracts/pages.md §3 before
  the page exists — RED by design (Principle II): `GET /signin` answers 404 until
  T008/T009, and the four page routes answer `401` to a browser until they adopt
  `layout.require_session` (research R2 wiring, carried by T011/T013/T016/T017).
- Pinned rules: `GET /signin` shows exactly two fields — `login_name` (text) and
  `password` (`type="password"`, `autocomplete="current-password"`) — plus one
  submit control, posting to the existing `POST /auth/login` (research R1, no
  second login path); an anonymous request with `Accept: text/html` answers `303`
  to `/signin?next=<path>` with `/reports`' query string preserved, while the same
  request without `Accept` keeps the `401` `UNAUTHORIZED` envelope verbatim
  (`http-api.md §Auth`, research R2); `?next=https://evil.example`,
  `?next=//evil.example` and `?next=/signin` fall back to `/` and the page still
  renders 200 (research R3 open-redirect guard); a valid `next` is kept; login →
  cookie → `/stock` renders the display name; a bad password answers exactly
  "Login name or password is not recognised."; after `POST /auth/logout` a browser
  page request `303`s back to `/signin`.
- Proven, not asserted blindly: against a throwaway stub implementing exactly the
  pinned interface (router mounted, `add_page_auth` registered, routers wired), all
  18 tests here and the whole integration suite (125 tests) passed; the stub was
  deleted and the file confirmed red.

## Environment config moves into a per-environment mise file

- The three `serve`-required settings — the base URL, the currency and the
  session-signing key — moved out of shell exports into `mise.development.local.toml`
  (`[env]`), a per-environment config mise loads for every command. A committed
  `.miserc.toml` selects the `development` environment, so a bare `mise run crepos …`
  works; a different deployment uses `mise -E <env>` and its own `mise.<env>.local.toml`.
  `.gitignore` now excludes `mise.local.toml` and `mise.*.local.toml`, so the signing
  key never lands in version control — `mise.toml` stays tooling-only.
- `docs/user-guide.md` §1 documents the file and the per-environment selection; `mise
  run crepos serve` reads the same four variables and fails fast naming the missing
  one. Nothing is exported by the caller anymore.
- Config-only change: no code moved, no test added. Verified with `mise config ls`
  (the file loads), `mise exec -- sh -c` (the values reach the task's environment)
  and a live `mise run crepos serve` startup (`crePOS listening on
  http://127.0.0.1:8000`).

## The staff-facing user guide: stock, recipes, production, reports (T051)

- `docs/user-guide.md` is now the entry point for a cook or an owner: how to run the
  app, how a session is obtained, then one section each for **Stock**, **Recipes**,
  **Production** and **Reports**, followed by "why the numbers are exact" (integer
  cents, integer minor units, quantities round up, money rounds half up) and the
  refusal table (`UNAUTHORIZED`, `VALIDATION_ERROR`, `NOT_FOUND`, `MISSING_PRICE`,
  `INSUFFICIENT_STOCK`) with what to do about each.
- Every command and output in it was executed against a served app on a fresh
  `seed-demo` database (`app.cli serve --port 8010`) rather than written from the
  spec: login, `POST /api/ingredients` for Dark Chocolate, the `MISSING_PRICE` that
  its recipe save raises before it is bought, the receipt that sets its first price,
  the 30-plate run at `"3.06"`, the 200-plate `409` naming all four shortfalls, the
  7-plate requirement projection, `GET /api/summaries/period` (`received 24.40`,
  `produced 3.06`, shelf `22.19`), the duplicate-line and 0.0005 kg refusals, the
  `from=Nov 2026` bound refusal, and the unit-of-measure PATCH refusal. `/stock`,
  `/reports?from&to` and `/production` were also opened in a browser after login to
  confirm the pages render as described.
- Three behaviours the guide makes explicit because they were only implicit before:
  **there is no login page** — the session cookie comes only from `POST /auth/login`,
  so an unauthenticated page returns the `UNAUTHORIZED` envelope instead of HTML;
  **prices are recorded by receipts** — the stock page has no price form, and
  `POST /api/ingredients/{id}/prices` is the only way to move a price without stock
  arriving; and **window bounds are whole UTC days**, inclusive, so a local-date
  window on a non-UTC host reads an empty period.
- The guide does not promise backup commands: `crepos` still accepts only
  `init | seed-demo | serve` and `GET /api/backup/status` is not mounted, so
  database protection is documented by pointing to `docs/backup.md`.
- Docs only; `mise run test` → 292 passed, `mise run lint` → clean.

## Quickstart scenarios A–H run end to end on a seeded kitchen (T049)

- `specs/001-dark-kitchen-management/quickstart.md` was executed in scenario order
  against a fresh database (`crepos init` + `crepos seed-demo`) served by
  `crepos serve` on `http://127.0.0.1:8000`, with curl through the real HTTP
  boundary and the seeded `chef` session cookie. Every hand-computed figure
  matched, with no code change needed:
  - **A**: flour `"10.000"`, no item flagged low; the ingredient's only movement
    is one `RECEIPT` of `10.000`, and that sum is the balance (INV-1).
  - **B**: 30 plates → 201, `total_cost "3.06"`, balances
    `8.500 / 3.400 / 1.700 / 0.850`.
  - **C**: 200 plates → 409 `INSUFFICIENT_STOCK` naming all four items
    (flour `needs 10.000, has 8.500`); the balances, the movement list and the
    entry list are identical afterwards.
  - **D**: 0.500 kg butter wasted → balance `"1.200"`, `is_low_stock: true`,
    booked at the then-current `5.00` = `2.50`.
  - **E**: `POST /api/ingredients/3/prices {"unit_cost":"5.50"}` makes
    `GET /api/recipes` read `2.14` / `0.11` / `2.89` while
    `GET /api/production` still reports the Scenario B entry at `3.06`
    (`GET /api/recipes/1/versions` costs version 1 at its own instant: `2.04`).
  - **F**: same UTC day → dish `3.06`, waste `2.50`, totals
    `20.40 / 3.06 / 2.50 / 0.00`, `ending_stock_value "15.44"`.
  - **G**: the `PUT` appends version 2; the earlier entry still pins version 1
    (flour line `1.500`, `total_cost "3.06"`) and the summary figures are
    unchanged.
  - **H**: 1 plate of a 3-plate batch books `33334` mg of flour
    (`production_line.quantity_used = 33334`, `stock_movement.quantity_signed = -33334`,
    line cost 2 cents) leaving `8466666` mg = `10000000 − 1500000 − 33334`; the
    rendered `"0.033"` kg is the same integer at 3 dp, and every balance still
    equals the sum of its movements.
  - **FR-014**: an unpriced new ingredient makes `POST /api/recipes` answer 400
    `MISSING_PRICE` naming "Dark Chocolate", and its balance stays `0.000`.
- Two gaps in the guide itself, fixed in the same pass because the scenario as
  written could not be verified as printed: Scenario H's 33334 mg residue is
  invisible in the JSON (3 dp renders 33333 mg and 33334 mg identically), so the
  scenario now carries the two `sqlite3` queries that read the stored integers;
  Scenario F now says the bounds are whole UTC days, since a local-date window on
  a UTC−06:00 host returns `[]` for the runs booked today.
- Suite and lint unchanged: `mise run test` → 288 passed, `mise run lint` → clean.

## The reads hold 500 ms at ten staff sessions (T048)

- `tests/integration/test_performance.py` pins plan.md's Performance Goal as a
  measurement: a seeded kitchen at research R8's ceiling (32 ingredients, 13 dishes, a
  year of history, ~1 170 production entries in the last 30 days), hit by ten logged-in
  `TestClient` sessions at once, 200 timed requests per endpoint. It asserts the 95th
  percentile of `GET /stock`, `POST /api/production` and
  `GET /api/summaries/period?from&to` (30 days) stays under 500 ms and that every
  measured response carries the status the contract names (a fast 409 is not a page).
  A fixture guard asserts the scale first — 30-day entry count, a year-deep ledger, and
  every balance equal to the sum of its movements (INV-1) — so the latency assertions
  cannot pass vacuously against an empty database.
- The measurement found real costs, and they are fixed here rather than hidden by a
  weaker test:
  - `src/app/ui/stock.py::ledger` ranked the newest `RECENT_MOVEMENTS` rows per
    ingredient in SQL and hydrated only those; it previously loaded the whole ledger
    (56 000 rows in the fixture) to print twenty per item. One `/stock` request went
    from ~0.57 s to ~0.035 s.
  - `src/app/services/summaries.py` now aggregates the waste section and the four
    movement totals in SQL, with the per-row half-up expression
    `(cost × |quantity| + scale // 2) // scale` — the exact integer rule
    `units.round_half_up` applies — instead of returning thousands of movement rows to
    sum in Python. `stock_valuation` reads the price in force for every ingredient in
    one windowed query rather than one query per ingredient. The 30-day summary went
    from ~24 ms to ~6 ms single-threaded, and the 500 ms p95 gate now passes under
    ten-way contention.
  - `units.round_half_up` is exact integer arithmetic now, with the same
    halves-away-from-zero result, so the summarising hot path allocates no `Decimal`.
- `ix_stock_movement_created_at` is added to `StockMovement.__table_args__`: the period
  report asks for "every movement between two instants" across the whole kitchen, and
  `EXPLAIN QUERY PLAN` now reports `SEARCH stock_movement USING INDEX
  ix_stock_movement_created_at` instead of a full scan.
- Fixtures in the new test also correct the traps the earlier attempts hit: historical
  price rows use an explicit past `effective_from` (otherwise past entries cannot be
  costed), piece-unit recipe lines are whole pieces, waste is only booked against
  stocked items, and every fixture date comes from `datetime.now(UTC).date()`, never
  the host's local clock.
- Verified: `pytest -q tests` → 288 passed; `ruff check src tests` → clean.

## The ledger reads are indexed (T047)

- `create_schema` now creates `ix_stock_movement_ingredient_id_id`,
  `ix_ingredient_price_ingredient_id_effective_from` and `ix_production_entry_created_at`.
  SQLite indexes nothing on a bare foreign key, so an ingredient's movement history,
  the "price in force at this instant" lookup and a production date window each walked
  the whole table — over a year of history that is what makes the 30-day report slow
  (research R8, FR-012).
- Schema init is idempotent in the way that matters here: opening a database created
  before this change adds the three indexes on startup, so an existing `kitchen.db`
  upgrades without a migration or a re-seed.
- Verified with `EXPLAIN QUERY PLAN`: the history cursor, the price lookup and the
  period window all report `SEARCH ... USING INDEX` on the new indexes.

## `GET /reports`: the owner's report page (T046)

- `src/app/ui/reports.py` mounts `GET /reports` over `src/app/ui/templates/reports.html`:
  a per-dish table (plates per batch, selling price, cost per batch, cost per plate,
  margin per plate), a period picker (`from`/`to` dates plus one-click **Last 7 days**,
  **Last 30 days** and **Whole ledger** links), the window's production by dish, waste
  and four movement totals, and the stock on the shelf right now, item by item. It is
  linked from the dashboard and from every page's nav, and it needs a session like the
  rest of the app (Principle III). SC-005's 30-day report is now one click, not a
  spreadsheet.
- Every figure is the ledger's, not the template's (SC-002): the dish table is
  `services/recipes.py::recipe_catalog` — the same call `GET /api/recipes` now uses,
  which replaces the production page's private `dishes()` — the window is
  `services/summaries.py::period_summary`, and the shelf is
  `services/summaries.py::stock_valuation`. No arithmetic happens in the route, the
  template or the browser.
- Unpriced rows are named, not zeroed (data-model.md `price_unknown`):
  `services/summaries.py::unpriced_movements` lists every movement in the window booked
  without a price — type, item, quantity, the moment it was entered — the waste table
  prints those rows as `unpriced` instead of a value, and `stock_valuation` returns rows
  with `price_unknown: True` and no `value`, so the shelf total is the sum of the priced
  rows only and the page says which items carry no value.
- `ending_stock_value` is now `stock_valuation(...).total_cents` rendered, one
  computation feeding both the total and the item rows, so the printed total can be
  checked line by line.
- Correction while proving the page: the unpriced list prints movement types as the enum
  names (`CORRECTION`, `WASTE`), exactly as `services/stock.py::movement_row` prints them
  in an ingredient's history — the test expected a page-local lowercase, which would have
  been a second spelling of the same event. The `<time>` element carries
  `app.times.format_timestamp`'s offset-bearing ISO-8601 string, as every other timestamp
  does.
- An empty bound (`from=`, which the form submits for an untouched date field) leaves that
  side open in `/reports`, `/api/production` and `/api/summaries/period`, the same as
  omitting the parameter.
- Verified live against the seeded fixture on a served app: the dish table is
  `GET /api/recipes` verbatim (Crêpe Classique 2.14 / 0.11 / 2.89); a dish sold at 0.10
  against 1.000 kg of flour prints `-0.20 EUR` margin in red; `from=today&to=today` reads
  30 plates at `3.06 EUR`, waste `0.500 kg` butter at `2.50 EUR`, totals
  `20.40 / 3.06 / 2.50 / 0.00` and shelf `15.44 EUR`; a sea-salt jar nobody ever priced
  prints `unpriced` in the waste table and `no price recorded` on the shelf, with its two
  unpriced movements listed (quantity and booking time) and adding nothing to the totals;
  `to=banana` is a 400 `VALIDATION_ERROR` naming the field; `from=2026-11-20&to=2026-11-21`
  prints "Nothing was produced in this window". Suite: 283 passed, 0 failed.

## `GET /api/summaries/period` answers the period report (T045)

- `src/app/api/summaries.py` mounts `GET /api/summaries/period?from&to` over
  `services/summaries.py::period_summary` (T044), so a cook or an owner reads
  production cost by dish, waste quantity and value, the four movement totals and the
  current stock value straight from the ledger — SC-005's 30-day report needs no
  spreadsheet. Omitting a bound leaves that side open: no parameters is the whole
  ledger.
- The `from`/`to` parsing moved from `api/production.py`'s private `_window_bound` into
  `app.api.parsing.parse_window_bound` (one convention, Principle IV): bare date =
  whole UTC day at both ends, an offset is converted to UTC, an unparseable bound is a
  400 envelope naming the field and the two accepted spellings. `api/production.py` now
  calls the same function, so the log and the summary cannot disagree about what a day
  contains.
- `waste.quantity_by_item` rows are keyed `name`, the same key `GET /api/ingredients`
  uses for an ingredient, so a client joining the summary against the stock list needs no
  translation.
- Bound correction: a bound written without an offset (`from=2026-11-22`,
  `from=2026-11-22T01:00:00`) is already a UTC wall clock and is now used unchanged.
  Before this, `parse_window_bound` ran `astimezone(UTC)` on it, which re-zoned the naive
  value through the machine's own timezone — on this UTC−06:00 box `from=2026-11-22`
  became 06:00 UTC and `to=2026-11-22` became 2026-11-23 05:59:59.999999, so
  `GET /api/production` and `GET /api/summaries/period` both dropped every run booked
  before 06:00 UTC and swallowed the following day's. `created_at` is stored as naive UTC
  (`app.models.utc_now`), so the comparison had to be wall-clock to wall-clock; only a
  bound that carries an offset is converted. Pinned by `tests/unit/test_window_bounds.py`,
  and the summary/integration fixtures now ask for the UTC day
  (`datetime.now(UTC).date()`), not the local one, for the same reason.
- Verified live against the seeded fixture (recovery run, with a run backdated 12 days):
  `from=<today-30>&to=<today>` → `80 plates, "8.16"`, waste `0.500` kg butter at `"2.50"`,
  totals `20.40 / 8.16 / 2.50 / 0.00`, ending stock `"9.74"`; appending a `5.50`/kg butter
  price leaves every dish, waste and total figure identical (INV-5) and only moves the
  shelf value to `"10.09"`; `from=<today>&to=<today>` reads 30 plates / `"3.06"`, the
  backdated day alone reads 50 plates / `"5.10"`, no bounds reads the whole ledger,
  `to=banana` is a 400 `VALIDATION_ERROR`, and an unauthenticated request is a 401.
  Suite: 273 passed, 0 failed.
- Verified live against the seeded fixture: `from=<today-30>&to=<today>` returns
  `{Crêpe Classique, 50 plates, "5.10"}` (a run booked 12 days earlier plus today's),
  waste `0.800` kg butter at `"4.00"`, totals `20.40 / 3.06 / 4.00 / 0.00` and ending
  stock `14.84`; the same state read for `from=<today>&to=<today>` reports `2.50` wasted
  and 30 plates only, and `from=Nov 2026` is refused with
  `VALIDATION_ERROR`, not an empty period. Suite: 267 passed, 0 failed (the 18
  summary failures from T044 are now green).

## The period summary is computed in `services/summaries.py` (T044)

- `period_summary(session, from_at=…, to_at=…)` returns exactly the four contract
  sections — `production_cost_by_dish` (`{dish, plates, cost}` per dish, biggest cost
  first), `waste` (`{quantity_by_item, total_value}`), `movement_totals` (`received`,
  `produced`, `wasted`, `corrected`) and `ending_stock_value` (FR-012). Every dish,
  waste and total figure is read from the row's stored snapshot — `ProductionEntry.total_cost_cents`
  and `StockMovement.unit_cost_cents` — never from today's price table, so the same
  window reads the same numbers after a price row is appended (INV-5). Only
  `ending_stock_value` re-prices, via `costing.price_at` at `utc_now()`.
- Boundary decisions, pinned in the module docstring rather than invented per caller:
  movement totals are **money, unsigned** (5 kg cannot be added to 3 L, and a −0.200 kg
  correction is 1.00 of stock that moved, not −1.00); each row is rounded with
  `round_half_up(unit_cost_cents × |quantity| ÷ UNIT_SCALE)` before anything is summed
  (research R3); bounds are naive-UTC instants, inclusive both sides, and a missing bound
  leaves that side open — the bare-date → whole-day conversion is the route's job, the
  `parse_window_bound` now shared in `api/parsing.py` (T045); `quantity_by_item` is a list
  of `{name, unit_of_measure, quantity, value, price_unknown}` rows, one per item actually
  wasted, so an unpriced (`price_unknown`) waste row is reported as unpriced instead of
  as a free 0.00 (data-model §StockMovement), and it adds nothing to `total_value`.
- Verified against the seeded fixture with the service called directly (the route is
  T045): Scenario B + D gives one dish row `{Crêpe Classique, 30, "3.06"}`, waste
  `0.500` butter at `2.50` plus `0.200` sugar at `0.16` = `2.66`, totals `20.40` /
  `3.06` / `2.66` / `0.00`, and ending stock `14.68`; two corrections (`+0.500`,
  `−0.200` at 5.00/kg) read `corrected: 3.50` and move only the stock value, to `16.18`;
  appending a 9.00/kg butter price leaves the dishes, the waste section and all four
  totals byte-identical while the shelf reads `22.18` (INV-5); a window with no activity
  returns `[]`, `0.00` totals and an empty waste list; the second dish appears as its own
  row at its own `0.02`.
- Suite state unchanged: 249 passed / 18 failed, every failure still on the missing
  `GET /api/summaries/period` route that T045 wires to this payload.

## Recipe endpoints read their cost from `services/costing.py` (T043)

- `GET /api/recipes` and `GET /api/recipes/{id}/versions` answer with `cost_per_batch`,
  `cost_per_plate` and `margin` (FR-010, FR-011): the header at the prices in force now
  (`utc_now()`), every history row at its own `created_at`, so version 1 still reads the
  flour price it was saved at after a later price row (contracts §Recipes, research R4).
- Migration, not an addition — there is no second payload builder or cost formula. Both
  endpoints call `services/recipes.py::version_summary`, which delegates the arithmetic to
  `services/costing.py::version_cost` (T041 cut over `api/recipes.py`'s own
  `_version_summary`/`_recipe_header`, removed in T030, plus `stock.price_in_force` and
  `production._line_cost_cents`); the recipe editor page and the `PUT` response use the
  same function, so the screen and the JSON cannot disagree (Principle IV, SC-002). No
  endpoint selects `IngredientPrice` directly anymore — only `costing.price_at` and the
  entry-time snapshots in `stock`/`production`.
- A recipe row with no version — unreachable through the API, since a dish is created with
  version 1 in the same transaction — still carries the contract's cost keys as `0.00`
  instead of omitting them, so the header's shape never varies.
- Verified on the running demo database (`app.cli serve --port 8010`): the seeded
  `Crêpe Classique` header reads `2.04` / `0.10` / `2.90`; after
  `POST /api/ingredients/3/prices {"unit_cost":"5.50"}` the header reads `2.14` / `0.11` /
  `2.89` while `GET /api/recipes/1/versions` still reports version 1 at `2.04` / `0.10` /
  `2.90` (INV-5).
- Suite state: `tests/contract/test_recipes_contract.py` and `tests/unit/test_costing.py`
  green (30 passed); the whole suite is 249 passed / 18 failed, every failure on
  `GET /api/summaries/period` — the RED state T044/T045 must close.

## Costing-flow integration tests: a new price moves today, never history (T040)

- `tests/integration/test_costing_flow.py` (9 tests) runs quickstart Scenarios E and F
  in the order the quickstart runs them, at the HTTP boundary only (no service call, no
  SQL), on the state Scenarios B and D create — the 30-plate run and the 0.500 kg butter
  waste — because E and F read exactly those figures:
  - Scenario E: `POST /api/ingredients/{butter}/prices` with `"5.50"` moves the current
    cost of the dish from `2.04`/`0.10`/`2.90` to `2.14`/`0.11`/`2.89`
    (`60 + 36 + 110 + 8 = 214` cents; `round_half_up(214 ÷ 20) = 11`), while
    `GET /api/production` still reports the Scenario B entry at `3.06` with the same lines
    (INV-5), the price history keeps the seeded row byte-for-byte and answers newest-first
    (INV-2), and version 1 of the recipe is still costed `2.04` at its own `created_at`
    (contracts §Recipes, research R4);
  - Scenario F, same UTC day: production by dish `3.06`, waste value `2.50` (0.500 kg at
    the 5.00 snapshot, not at today's 5.50) and `ending_stock_value` `15.44`
    (8.500×0.60 + 3.400×0.90 + 1.200×5.50 + 0.850×0.80), cross-checked row by row against
    the movement ledger the client can already read — the shelf is priced now, the loss
    then, and the only difference between the two readings is `1.200 kg × 0.50 = 0.60`.
- Boundary decisions pinned instead of guessed: the price row is posted with only
  `unit_cost`, so `effective_from` defaults to now (which is what makes the INV-5 and
  version-history assertions meaningful); `movement_totals` are unsigned money at
  entry-time snapshots; the window is the whole inclusive UTC day;
  `waste.quantity_by_item`'s shape is not enumerated by the contract, so a mapping, a
  mapping to rows, or a list of rows are all accepted and only the figures are pinned.
- Fixture correction found while proving the file: `_stock_value_cents` returns integer
  cents, so the INV-5 cross-check had to compare `Decimal(format_cents(...))` against the
  payload's money string — a raw `str()` of the cent total asserted `15.44 == 1544`.
- RED by design (Principle II): 8 of the 9 fail today, all on the two endpoints that do
  not exist yet — `POST/GET /api/ingredients/{id}/prices` (T042) and
  `GET /api/summaries/period` (T044, T045) — inside the contract's 404 envelope; the one
  green test is the seeded recipe header, already costed by T029. All 9 pass against a
  throwaway stub of those endpoints, which was then removed; the stub is not part of the
  source tree.

## Period summary contract tests: the four figures of a period (T039)

- `tests/contract/test_summaries_contract.py` (12 tests) pins
  `GET /api/summaries/period?from&to` at the HTTP boundary before `src/app/api/summaries.py`
  exists (T044, T045), using only endpoints the contract already guarantees
  (`GET /api/ingredients`, `GET /api/ingredients/{id}/movements`, `GET /api/production`)
  plus the integer primitives in `app.units`:
  - the payload is exactly `{production_cost_by_dish, waste, movement_totals,
    ending_stock_value}` — dish rows exactly `{dish, plates, cost}`, `waste` exactly
    `{quantity_by_item, total_value}`, `movement_totals` exactly
    `{received, produced, wasted, corrected}` (conformance #1), every money figure a 2 dp
    string and every quantity a 3 dp one;
  - FR-012, hand-checked against the seeded demo: the opening receipts total `20.40`,
    30 plates of Crêpe Classique cost `3.06`, two losses are `2.66` (0.500 kg butter @
    5.00 + 0.200 kg sugar @ 0.80), two corrections total `3.50` (0.500 kg and 0.200 kg at
    the price in force), and the stock left on the shelf is `14.68`
    (8.500×0.60 + 3.400×0.90 + 1.200×5.00 + 0.650×0.80);
  - waste quantity and value are their own buckets: the butter a run consumed (0.200 kg)
    never appears in `waste.quantity_by_item` (0.500 kg), the dish row keeps its recipe
    cost of `3.06`, and no reported figure is `3.06 + 2.66 = 5.72` (spec edge case
    "Waste vs usage");
  - INV-5: appending a 9.00/kg butter price after the window opens leaves the dish rows,
    the waste section and `received`/`produced`/`wasted`/`corrected` byte-identical, while
    `ending_stock_value` re-prices to `28.48`;
  - boundary decisions the contract leaves open, pinned explicitly rather than guessed:
    `movement_totals` are entry-time values in money (quantities cannot be summed across
    kg and L), unsigned; a bare date is a whole UTC day, inclusive at both ends; only
    items actually wasted appear in `waste.quantity_by_item`; a window with no activity
    reports empty sections and `0.00` totals; a mistyped bound is a 400 `VALIDATION_ERROR`
    envelope naming the bound, and an anonymous request is a 401.
- RED by design (Principle II): all 12 currently fail with the contract's 404 envelope.
  They were proved internally sound against a throwaway stub of the endpoint, which was
  then removed; the stub is not part of the source tree.
- Unpriced movements (`price_unknown`) are not pinned here: the contract's summary shape
  names no unpriced field, so surfacing them is T046's job on the reports page.

## Costing unit tests: the batch total, the plate share, the margin (T038)

- `tests/unit/test_costing.py` (16 tests, 22 cases) pins the arithmetic research R3/R4
  and data-model.md state, before any costing module exists:
  - `cost_per_batch = Σ round_half_up(unit_cost_cents × quantity_per_batch ÷ UNIT_SCALE)`
    — the quickstart batch (1.000 kg flour @ 0.60, 0.400 L milk @ 0.90, 0.200 kg butter
    @ 5.00, 0.100 kg sugar @ 0.80) comes to 204 cents, and each line is rounded to whole
    cents *before* it is summed: two half-cent lines are 2 cents, not `round_half_up(1.0)`
    = 1. Half a cent rounds up, 0.499999 rounds down, and each line is divided by its own
    scale (kg 1 000 000, L 1 000, pieces 1): 0.400 L @ 0.90 + 3 pieces @ 0.25 = 111.
    Costing prices the stored `quantity_per_batch` — it never applies the round-up rule
    that production deduction uses (INV-6 keeps the two rules separate).
  - `cost_per_plate = round_half_up(cost_per_batch ÷ plates_per_batch)`, parametrized:
    204/20 → 10, 210/20 → 11 (the half goes up), 199/20 → 10, 1/20 → 0, 7/7 → 1.
  - `margin = selling_price_cents − cost_per_plate`, and a loss is shown as a loss:
    3.00 selling against a 10-cent plate is 290; 0.05 selling against a 25-cent plate is
    −20, not 0 (FR-011).
  - Which price is read: the current one is the greatest `effective_from`, the historical
    one the greatest `effective_from` at or before the instant named, that boundary being
    inclusive; two rows sharing an instant resolve to the one appended later (INV-2,
    rows are never updated or deleted); no rows at all is `None`, and a line whose
    ingredient has no price in force raises `MISSING_PRICE` naming that ingredient
    (FR-014, INV-7).
  - Costing is a read: `price_at` and `version_cost` leave the price table identical,
    write no movement and no version, and appending a new price leaves an earlier
    instant's answer unchanged — 204 at the version's own date, 214 after butter moves
    from 5.00 to 5.50 (quickstart Scenario E, INV-5).
- Interface pinned for T041: `price_at(session, ingredient_id, at) -> int | None` and
  `version_cost(session, recipe_version, at) -> VersionCost(batch_cents, plate_cents,
  margin_cents)`, with `at` a naive UTC datetime as `effective_from` is stored.
  `services/recipes.py::version_cost` already computes the batch and plate halves of
  this; T041 must move that math into `services/costing.py` and have the recipe service
  call it rather than keep a second formula (Principle IV).
- RED by design: `src/app/services/costing.py` (T041) does not exist, so the file fails
  at collection with `ModuleNotFoundError`. All 22 cases were run against a throwaway
  stub of that interface and passed, then the stub was deleted — the gap is the missing
  module, not the fixtures.
- Fixture detail: every test builds its own dish (`Recipe.name` is unique) and attaches
  its lines through the `RecipeVersion.lines` relationship, so the version's id exists
  before the lines flush.

## Production entry page `GET /production` (T037)

- `src/app/ui/production.py` mounts `GET /production` on `create_app`; the dashboard,
  stock and recipe nav now link to it. There is no page-only write route: the form's
  submit handler posts JSON to `POST /api/production` (T036), the same endpoint an API
  client hits, so a run is checked and booked by
  `services/production.py::log_production` and its V-1 check inside one `BEGIN
  IMMEDIATE` transaction like any other client's (FR-008, FR-003, INV-1).
- Nothing is computed in the browser or in the template. The picker rows are
  `services/recipes.py::recipe_header` (the objects `GET /api/recipes` prints, costed at
  the prices in force now), the log cards are `services/production.py::production_row`
  (the rows `GET /api/production` returns), and the on-hand strip is
  `services/stock.py::list_stock` — so the quantity a cook reads is the quantity the
  `StockMovement` booked, at 3 dp, never a display rounding (INV-5, INV-6). After a
  successful run the page reloads and re-reads from the database instead of echoing the
  posted payload.
- A 409 is listed, not swallowed: the contract's `details` rows (`ingredient_id`,
  `name`, `available`, `required`) are printed as "Flour: needs 10.050 kg, only 8.500 kg
  on hand", the unit coming from `ingredient_units` in the page module; the log is
  untouched because nothing was written.
- The page prints the 20 most recent runs (`RECENT_ENTRIES`) and names the rest with a
  link to `/api/production` rather than dropping them (FR-008).
- Fixture corrections found while proving the file: `SCENARIO_B_LINES` had milk at
  `"0.300"` — 30 plates of the 20-plate batch is 1.5 batches of 0.400 L, so the booked
  line is `0.600 L`; the constant now carries the unit the page prints. The shortfall
  assertion indexes `const UNITS` with `str(ingredient_id)` because `tojson` emits JSON
  keys as strings (JS coerces the numeric lookup on the page), and the line-cost cents
  sum parses the number out of `"0.90 EUR"` rather than the whole cell.
- Verified: 13 green in `tests/integration/test_production_ui.py`. Driven in a real
  browser against a seeded demo database (`app.cli serve` on 127.0.0.1:8010, logged in
  through `POST /auth/login`): 30 plates → the log shows `30 plate(s) of Crêpe Classique`
  `3.06 EUR` with lines `1.500 kg / 0.600 L / 0.300 kg / 0.150 kg` and balances `8.500 kg`,
  `3.400 L`, `1.700 kg`, `0.850 kg`; 201 plates → "Cannot log production: stock
  insufficient for 4 ingredients" with the four shortfall rows and the 30-plate entry
  still the only card.

## Production API: `POST /api/production` and `GET /api/production?from&to` (T036)

- `src/app/api/production.py` mounts on `create_app` (T036, FR-008, FR-003). It is a
  thin adapter, not a second implementation: `POST` parses `{recipe_id, plates}` and
  hands them to `services/production.py::log_production` (T035), which validates V-1
  inside its own `BEGIN IMMEDIATE` transaction before the first row is written. The
  route repeats no stock check, so a refused run cannot leave a half-written entry
  (conformance #3); every refusal — `NOT_FOUND` for an unknown dish, `VALIDATION_ERROR`
  for a `plates` value that is not a whole number ≥ 1, `MISSING_PRICE` for an unpriced
  line, `INSUFFICIENT_STOCK` with one shortfall row per ingredient — reaches the client
  through the shared envelope handler in `app/main.py`. Unknown keys in the body are
  named back (`logging production accepts only recipe_id, plates; batch is not a field
  of this request`) instead of surfacing Pydantic's 422.
- `GET /api/production` answers newest-first (`created_at desc, id desc`), and both
  bounds are inclusive and read in UTC, the zone `created_at` is stored in. A bare date
  names a whole calendar day, so a run logged at 20:48 UTC on 2026-11-22 is inside
  `from=2026-11-22&to=2026-11-22` rather than cut off at midnight;
  `from=2026-11-22T14:00:00+02:00` is read as the same instant as `12:00:00Z`, and a
  `+` that a client left unencoded (arriving as a space) is accepted as an offset. An
  unparseable bound is refused with the two shapes a cook can copy.
- No arithmetic happens in the route. Entries are rendered by
  `services/production.py::production_row`, which prints the quantities, unit costs and
  line costs the entry was written with — never a recomputation — so the log a client
  reads and the production page (T037) a cook sees cannot disagree (INV-5), and the
  version shown is the one the entry pinned (INV-3). `list_production` carries the dish
  name in its query and eager-loads lines and user, so the log renders without a query
  per row.
- Fixture correction found while proving the file: `tests/contract/test_conformance.py`
  logged **200** plates to force a shortage. Twenty plates of the demo batch is exactly
  the seeded stock (10.000 kg flour, 4.000 L milk, 2.000 kg butter, 1.000 kg sugar), so
  once the route existed that run succeeded instead of being refused. Both conformance
  cases now ask for **201** plates, which needs 10.050 kg of flour against the 10.000 in
  stock.
- Verified: 57 green across `tests/unit/test_production.py`,
  `tests/contract/test_production_contract.py`, `tests/contract/test_conformance.py`
  and `tests/integration/test_production_flow.py`; whole suite 209 passed with only the
  two `/api/summaries/period` failures that T040 must close. Against a live demo
  database (`app.cli serve`, session cookie, same-origin `Origin`): `POST` 30 plates →
  201, `total_cost "3.06"`, lines `"1.500"` kg flour at `"0.90"`, `"0.300"` kg butter at
  `"1.50"`; a second `POST` of 1 plate → 201 `"0.10"`; the log lists `[2, 1]`;
  `?from=<today>&to=<today>` returns both, `?to=<yesterday>` returns `[]`,
  `?from=yesterday` → 400 `VALIDATION_ERROR`; a 409 leaves the balances untouched; an
  unauthenticated `GET` → 401.

## Production logging service (`app.services.production.log_production`) (T035)

- `src/app/services/production.py` writes a production run in one `BEGIN IMMEDIATE`
  transaction (`app.db.begin_immediate`, research R5), in the order the guarantees
  require (FR-008, INV-1, INV-5, INV-6):
  1. resolve the recipe and the version in force at log time — the entry pins
     `recipe_version_id` and is never repointed (INV-3);
  2. plan every line before any row is written: `ceil(quantity_per_batch × plates ÷
     plates_per_batch)` through `units.ceil_quantity`, the same rule
     `services/recipes.py::requirements` projects with (INV-6, conformance #4), plus
     the `price_in_force` snapshot at one instant `now` shared by the quantities, the
     line costs and the entry's `created_at` (INV-5);
  3. check **V-1** — `IngredientStock.quantity >= quantity_used` for every line —
     *before* the first write. Any shortfall raises `DomainError(INSUFFICIENT_STOCK)`
     with one `{ingredient_id, name, available, required}` detail per short
     ingredient, in recipe-line order ("Cannot log production: stock insufficient for
     4 ingredients."), so the cook sees every missing item at once, not one;
  4. insert the entry, flush it (its `id` is the `source_ref` on every movement), then
     its lines and one `PRODUCTION_USAGE` movement per line through
     `services/stock.py::apply_movement` (T019), the single stock mutation path.
     `begin_immediate` detects the transaction this function already opened and lets
     `apply_movement` join it rather than commit its own, so entry, lines and
     movements commit together or not at all.
- Refusals write nothing: unknown recipe → 404, `plates` not a whole number ≥ 1 → 400,
  unknown user → 400 (FR-003 attribution), a line with no price row → 400 `MISSING_PRICE`
  (FR-014 — `save_version` already blocks that, the logger refuses to invent a 0 cost
  for an ingredient nobody has bought), insufficient stock → 409. Unit cost is booked
  per line as `round_half_up(unit_cost_cents × quantity_used ÷ UNIT_SCALE)` and the
  entry's `total_cost_cents` sums those already-rounded values, never the raw products
  (research R3).
- Verified: the 25 tests in `tests/unit/test_production.py` are green (30 plates of the
  demo crepe deducts 1 500 000 mg flour / 600 mL milk / 300 000 mg butter / 150 000 mg
  sugar for 306 cents; 200 plates is refused with all four shortfalls and no row written;
  1 plate of a 3-plate batch deducts 33 334 mg). Against a demo-seeded database every
  balance still equals the sum of its movements after a run, and the movements carry
  `source_ref = "1"` (the entry id). `POST /api/production` still answers 404 — the HTTP
  route is T036, which is what the 26 production contract/integration tests are waiting
  for.

## Production entry and line tables (`production_entry`, `production_line`) (T034)

- `src/app/models/production.py` adds the two entities data-model.md §ProductionEntry
  and §ProductionLine describes, so the production log has a home before the logger
  that writes it (T035):
  - `ProductionEntry`: `id`, `recipe_version_id` fk → `recipe_version` — the version
    in force at log time, never repointed (INV-3, FR-007), `plates` (≥ 1; a run may
    span several batches, the batch fraction is computed per line, not rounded here),
    `user_id` fk → `user` (FR-003), `created_at`, and `total_cost_cents` = the sum of
    the already-rounded line values from the price snapshots taken at log time (INV-5).
  - `ProductionLine`: primary key is the `(production_entry_id, ingredient_id)` pair —
    an ingredient appears at most once per entry, since duplicate lines are rejected
    when the recipe version is saved (FR-014) — with `quantity_used` in the ingredient's
    minor units, `unit_cost_cents` and `line_cost_cents`, all snapshots at log time.
  - `CHECK` constraints as the second line of defence, like every other entity:
    `plates >= 1`, `total_cost_cents >= 0`, `quantity_used > 0` (a rounded-up share of a
    positive line quantity is never zero, INV-6), `unit_cost_cents >= 0`,
    `line_cost_cents >= 0`. Foreign keys are enforced by the `PRAGMA foreign_keys=ON`
    every connection carries (`app.db`).
- Verified against the schema: the two tables create with the composite primary key and
  the five checks; `plates = 0`, a negative total, `quantity_used = 0`, a repeated
  (entry, ingredient) pair and unknown entry/version/user ids are all rejected by SQLite;
  an entry logged against version 1 still points at version 1 after a save appends
  version 2 (INV-3), and its lines round up (`ceil(100 000 ÷ 3) = 33 334 mg`) with the
  total equal to the summed line costs.
- `ProductionEntry.lines` and `ProductionLine.entry` are declared with
  `back_populates`: the composite key made the two relationships look like they wrote
  the same column twice, which SQLAlchemy warned about; ordering the lines by
  `ingredient_id` is the stable order the unit tests key on (there is no surrogate `id`).
- RED by design: `POST /api/production` still answers 404 — `app.services.production`
  (T035) and `app.api.production` (T036) are the tasks that put rows into these tables.
  The 25 unit tests in `tests/unit/test_production.py` pass against these models when a
  throwaway stub of the pinned service interface is supplied.

## Production flow integration tests: the run, the refusal, the residue (T033)

- `tests/integration/test_production_flow.py` (10 tests) runs quickstart Scenarios B, C
  and H end to end through the HTTP boundary only — no service call, no SQL — in the order
  the quickstart runs them, so Scenario C sees exactly the state Scenario B left:
  - **Scenario B**: 30 plates of Crêpe Classique → 201 with `total_cost` `"3.06"`, the
    entry's own line costs summing to it, and balances flour 8.500 / milk 3.400 /
    butter 1.700 / sugar 0.850. Every booked line is the movement that actually left
    stock, at the price in force at log time, credited to the cook who logged it, and each
    balance still equals its opening receipts plus the sum of its movements (INV-1, INV-5,
    FR-003, FR-005, FR-008).
  - **The version pin (FR-007, INV-3)**: after a `PUT` appends version 2, the next run
    deducts version 2's quantities (3.000 kg of flour for 30 plates, not the 1.500 kg of
    version 1) and pins its own version; the earlier entry keeps its reference, and the
    save itself moves no stock and rewrites no ledger.
  - **Scenario C**: 200 plates → 409 `INSUFFICIENT_STOCK` naming all four short
    ingredients, the flour row exactly `required "10.000" / available "8.500"`, and the
    balances, movement list and entry list identical before and after — twice over —
    while the stock that is available is still loggable afterwards (V-1, conformance #3).
    A recipe where only butter is short names butter alone and leaves milk untouched.
  - **Scenario H (INV-6, conformance #4)**: 1 plate of a 3-plate batch books
    `ceil(100 000 ÷ 3) = 33 334 mg` of flour and `ceil(100 ÷ 3) = 34 mL` of milk. The
    litre line shows the residue exactly at 3 dp (`"-0.034"`, never `"-0.033"`); the kg
    line is pinned by opening a dedicated ingredient at exactly 0.100 kg: two 1-plate logs
    leave `0.033` and the third plate is refused. A truncated 33 333 mg deduction would
    have left 33 334 mg and that third plate would have logged.
  - The log needs a session, refuses `plates` 0, −5 and an unknown dish inside the
    contract envelope and creates no entry for any of them (FR-013); `GET /api/production`
    answers newest-first and a `from`/`to` window brackets the run (FR-008).
- Deliberate non-assertions, so the file does not pre-decide what T034–T036 own: the
  contract names neither the key carrying a line's cost nor the key carrying the quantity
  it booked, so costs are read from `line_cost`/`cost`/`line_cost_cents` and quantities
  from `quantity_used`/`quantity` when present; an entry's own id is required, since
  `StockMovement.source_ref` references it.
- Corrections found while proving the file: the residue test summed the rendered
  movement strings (`0.033 + 0.033 = 0.066`) and expected `0.067` — the 3 dp rendering
  cannot show a milligram, so it now asserts the refusal instead, where both `available`
  and `required` read `"0.033"` yet the run is still a 409; the movement count in the
  partial-shortfall test is compared against the logged entry's booked lines, not 1.
- RED by design: `ProductionEntry`/`ProductionLine` (T034), `services/production.py`
  (T035) and `api/production.py` (T036) do not exist, so all 10 tests currently answer
  404 inside the contract envelope. They were run against a throwaway stub of that
  interface — all 10 pass — so the failure is the missing endpoint, not a broken fixture.
  Closing the gap is T034/T035/T036.

## Production logging contract tests: the 409, the round-up, the pinned version (T032)

- `tests/contract/test_production_contract.py` (11 tests) pins `POST /api/production`
  and `GET /api/production` at the HTTP boundary against contracts/http-api.md
  §Production & reports — every assertion goes through the client, never a service
  call (Principle III):
  - Scenario B: 30 plates of Crêpe Classique → 201 with `total_cost` `"3.06"`
    (90 + 54 + 150 + 12 cents, the already-rounded lines summed) and balances
    flour 8.500 / milk 3.400 / butter 1.700 / sugar 0.850; each booked line is the
    movement that actually left stock (INV-1).
  - **Conformance #4 / INV-6**: 1 plate of a 3-plate batch deducts milk as
    `ceil(0.700 L × 1 ÷ 3) = 234 mL`, rendered `"-0.234"` — never the truncated
    `"-0.233"` — and the stored movement decodes to exactly −234 mL. The kg line's
    1 mg residue is invisible at 3 dp (33 334 mg and 33 333 mg both render
    `"0.033"`), so there the test asserts the rendered deduction equals
    `format_quantity(ceil_quantity(...))` and that the balance still reconciles
    with it. Cost follows the rounded-up quantity: 21 + 2 cents → `"0.23"`.
  - **The shortage**: 200 plates → 409 `INSUFFICIENT_STOCK`, one `details` row per
    short ingredient shaped exactly `{ingredient_id, name, available, required}`,
    all four lines short, including the quickstart's flour row
    `"needs 10.000, has 8.500"`. A recipe where only flour is short reports one
    row and leaves every other balance untouched; stock exactly equal to the
    requirement passes (`quantity >= quantity_used`, V-1), and the next plate is
    refused against the empty balance.
  - **Conformance #3**: across three refused requests (200, 400, 100 000 000
    plates) the balances, the movement list and the entry list are byte-for-byte
    identical before and after — the refusal happens before any row is written.
  - **The pinned version (INV-3)**: the entry exposes the version it was logged
    against; saving a new version afterwards does not repoint the older entry.
    Because no endpoint exposes a version row id, the reference is accepted as a
    version number (checked against `GET /api/recipes/{id}/versions`) or as an id
    (checked by identity: two entries against two versions differ, and entry 1
    keeps its reference after the recipe moves on). Which version's quantities
    were actually taken is proven from the movement rows themselves — version 2
    has no flour line, so repointing would have deducted flour.
  - **INV-5**: an entry keeps the price it was logged at after the ingredient is
    re-priced (via a receipt, the only route that moves a price); a new entry
    costs the new price.
  - Refusals that touch nothing: `plates` 0, −3, `"thirty"`, 1.5, `null` →
    `VALIDATION_ERROR`; an unknown dish → 404; an extra field → `VALIDATION_ERROR`;
    a missing or foreign `Origin` → 401; all of them leave the whole observable
    state identical. Entries come back newest-first.
- Fixture corrections found while proving the file: `/api/ingredients/{id}/movements`
  does not repeat the ingredient id in a row, so `_movement_rows` attaches it from
  the balance row it fetched; "stock exactly enough" now logs 1000 plates of a
  100-plate batch (10.000 kg, the whole shelf) instead of 100 plates (which is one
  batch, 1.000 kg); the re-price goes through `/receipts`, since no `/prices` route
  exists (FR-014).
- RED by design: `src/app/api/production.py` and the production models (T034–T036)
  do not exist yet, so all 11 tests currently answer 404 inside the contract
  envelope. They were checked against a throwaway stub of that interface — all 11
  pass — so the failure is the missing endpoint, not a broken fixture. Closing the
  gap is T034/T035/T036.

## Production logging unit tests: the round-up rule and the stock block (T031)

- `tests/unit/test_production.py` (25 tests) pins the arithmetic the production
  logger (T035) must perform before it is written (Principle II), against
  data-model.md's rules for `ProductionEntry`/`ProductionLine`:
  - one plate of a 3-plate batch that takes 100 g of flour deducts **33 334 mg**,
    asserted against 33 333 explicitly — "the third of a gram is never silently
    dropped" (INV-6, Scenario H). Plate counts 1–7 of a 3-plate batch are
    parametrized, whole batches leave no residue, and for a 7-plate batch every
    plate count is checked to be the smallest whole minor unit ≥ the exact share,
    so the deduction can never be short; `pieces` round to whole pieces (7 eggs
    for 3 plates → 3 for one plate).
  - line cost is the price in force at log time times the rounded-up quantity,
    halves up: 5 c/L × 100 mL = 0.5 cent → 1 cent; 60 c/kg × 99 999 mg = 5.99994 → 6,
    never truncated (research R3).
  - `total_cost_cents` sums the already-rounded line values: two half-cent lines
    book 2 cents, not the 1 cent the unrounded sum would give.
  - Scenario B (30 plates of the crepe) is fixed as 90 + 54 + 150 + 12 = 306 cents
    and each balance drops by exactly the quantity the entry books (INV-1, INV-4).
  - Every line writes one `PRODUCTION_USAGE` movement of that same quantity with
    the snapshot price, attributed to the logging user, `source_ref` = entry id
    (INV-5, FR-003).
  - **V-1**: any shortfall blocks the whole entry and names every short ingredient
    in the contract's shape `{ingredient_id, name, available, required}`
    (`"8.500"` / `"10.000"`), not just the first; the refused entry leaves no
    entry row, no movement row and no balance change (conformance #3). Stock
    exactly equal to the requirement passes (`>=`), and `plates` must be ≥ 1
    (`VALIDATION_ERROR`).
  - The requirement projection and the logged deduction are the same integers:
    `requirements(version, 7)` renders the exact quantity each line deducted
    (conformance #4).
- RED by design: `app.models.production` and `app.services.production` (T034/T035)
  do not exist yet, so collection fails with `ModuleNotFoundError`. Checked
  against a throwaway stub of that interface — all 25 pass once it exists — so the
  failure is the missing implementation, not a broken fixture.
- `errors.DomainError.details` (and `envelope`) now accept `list[object]`: the
  shortfall rows are objects, validation refusals stay plain strings, and both
  share one envelope shape (contracts/http-api.md §Error format).

## Recipe editor and version history (`GET /recipes`, `GET /recipes/{id}`) (T030)

- `/recipes` lists every dish with its current version's batch size, selling price,
  cost per batch, cost per plate and margin, and carries the "New dish" form: name,
  plates per batch, price per plate and ingredient lines. Filling it in and saving
  creates version 1 — a dish reaches production from an empty catalog with no
  developer contact and no restart (SC-004).
- `/recipes/{id}` is the editor for one dish. Every save posts JSON to
  `PUT /api/recipes/{id}` — the same endpoint an API client uses — so the screen has
  no second write path (INV-1), and it appends version N+1 instead of editing the
  version in force (FR-007, INV-3). The page then re-reads the dish from the
  database, so the `current` badge is the server's `Recipe.current_version_id`, not
  what the browser just sent, and the history below lists every version newest first
  with the in-force one marked and the older ones still showing their own quantities.
- Each history row is costed at the prices in force on the date that version was
  saved, while the catalog row is costed at today's: butter going from 5.00 to 10.00
  /kg moves the catalog's cost per batch but not version 1's (research R4). Both
  figures come from `services/recipes.py::version_summary`, the renderer the recipe
  API uses, so the page and the JSON cannot disagree about the same dish (SC-002).
- The ingredient picker in each line prints the unit cost in force and says `no
  price recorded (FR-014)` for an ingredient nobody has bought yet, so the cook sees
  the missing price before the save is refused rather than after; a refused save
  names the ingredient and changes nothing.

## Recipe API: versions, costs and plate projections (`/api/recipes`) (T029)

- `GET /api/recipes` now lists every dish with its current version's
  `cost_per_batch`, `cost_per_plate` and `margin` computed from the prices in force
  right now, so raising butter's unit cost changes the per-plate figure in the same
  session (Scenario E: 2.04 / 0.11 / 2.89 after 5.00 → 5.50).
- `POST /api/recipes` creates a dish at version 1 and `PUT /api/recipes/{id}`
  appends version N+1 — a save never edits a version, so an entry logged against
  version 1 keeps version 1's quantities (FR-007, INV-3). A save refused with
  `MISSING_PRICE` leaves nothing behind: no recipe row, no version, no movement.
- `GET /api/recipes/{id}/versions` costs each version at its own `created_at`, not
  at today's price, and `POST /api/recipes/{id}/requirements {plates}` projects
  per-plate quantities with the same `ceil_quantity` round-up the production logger
  uses, so a projection is exactly what logging the batch will deduct (INV-6).
- All quantity and money fields in the request bodies are validated in one place
  (`api/parsing.py`, shared with the ingredient routes): a quantity finer than 3 dp
  or a money amount finer than 2 dp is refused by name, never silently rounded.

## Stock entry forms and ledger on `GET /stock` (T024)

- Each ingredient on the stock page now has three forms — receipt (quantity, unit
  cost, optional supplier), waste (quantity, reason) and correction (signed
  adjustment, optional reason) — that post JSON straight to
  `/api/ingredients/{id}/receipts|waste|corrections`. There is no page-only write
  route: every entry goes through `services/stock.py::apply_movement` exactly as
  an API client's request does, so the page inherits the same validation and the
  same rejection messages (INV-1, FR-002, FR-003).
- Under each form the page prints the item's movement ledger, newest first: the
  stored signed quantity, the price in force at entry (or `no price recorded`),
  the staff member who entered it and the stored ISO-8601 timestamp. Rows are
  built by the one `movement_row` renderer the POST response and
  `GET /api/ingredients/{id}/movements` use, so the ledger on screen and the ledger
  in the JSON are the same rows — nothing is re-derived or rounded for display
  (FR-003, FR-005).
- The newest 20 movements are shown and the rest are linked, never dropped: the
  summary line states the total movement count, and the sum of the printed
  quantities equals the balance above it (SC-002).

## Stock overview page (`GET /stock`)

- One screen now shows every ingredient's balance, unit of measure, minimum level
  and a `Low stock` / `Enough` badge — the comparison with the minimum is made by
  the server, so nobody has to do the arithmetic (SC-001, FR-004).
- Items below their minimum are listed first and tinted, so the reordering list is
  readable at a glance; the header line counts them (`4 item(s) on file, 1 item(s)
  below minimum`).
- The page renders the same rows the API returns: `api/ingredients.py` and
  `ui/stock.py` both build them from `services/stock.py::list_stock`, so a balance
  cannot read differently on the two (SC-002).
- `/stock` requires a staff session; anonymous requests get the `UNAUTHORIZED`
  envelope. `crePOS` dashboard links to it.
