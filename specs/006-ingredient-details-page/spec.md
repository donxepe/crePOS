# Feature Specification: Ingredient Details Page (Movement Ledger & Display Unit)

**Feature Branch**: `006-ingredient-details-page`

**Created**: 2026-11-30

**Status**: Draft

**Input**: User description: "Option B — additive ingredient details page modeled on the recipe pages: new GET route (shell, unknown-id page, forms posting to existing API endpoints), full movement ledger backed by the existing cursor-paged movements query (`before=` cursor + `limit`), display-unit form relocated there; reachable from each stock table row. `/stock` keeps shipped R6 history behavior and FR-012 confirmation untouched." Full handoff: `.specify/assessments/ingredient-details-page/decision.md`.

## User Scenarios & Testing *(mandatory)*

Today an ingredient's whole history lives on the stock overview page: each row
interleaves its entry form, its inline movement panel (open only when below
minimum — shipped R6 behavior), a per-row display-unit form, and a "…and N older
movements" link that opens a raw API response in a browser tab. One
ingredient's full ledger cannot be consulted on any HTML surface, and page
density grows with catalog size toward the ~200-item ceiling.

This feature adds an ingredient details page modeled on the existing recipe
pages: one ingredient's complete movement ledger (paged) plus the display-unit
control, reachable from a link on every stock row. The stock overview keeps its
shipped behavior — only the low-frequency display-unit form leaves its rows.

### User Story 1 — Consult an ingredient's full movement history on one page (Priority: P1)

The owner reconciles stock: from any stock-overview row they follow that
ingredient's link to its details page. The page shows the ingredient's name,
its current stored balance, and its complete movement ledger newest-first; a
"load older" affordance pages back through earlier movements until none remain,
then disappears. No API response or raw data view is opened at any point — the
ledger reads like every other page in the app.

**Why this priority**: This is the feature's core new value: full-ledger
consultation moves from raw JSON to an HTML surface, replacing what exists
today (a link into a browser tab of raw data).

**Independent Test**: seed one ingredient with enough movements to span more
than one page of history; open its details page from /stock and page through
all pages; every movement appears exactly once in strictly newest-first order,
each row's fields match what the stock overview prints for the same movement,
and the fully-paged ledger reconciles with the stored balance shown on /stock.

**Acceptance scenarios**:
1. Given any ingredient's row on /stock, When its link is followed, Then an HTML page
   shows that ingredient's name, its current stored balance, and its movements
   newest-first — no other ingredient's data.
2. Given an ingredient whose ledger spans multiple pages, When the "load older"
   affordance is used repeatedly, Then every movement appears exactly once across all
   pages in strictly descending time order (ties broken deterministically by record
   sequence), and when no rows remain the affordance disappears.
3. Given a fully-paged ledger for an ingredient, When the signed quantities of all
   shown rows are summed, Then the total equals that ingredient's stored balance as
   printed on /stock.
4. Given a details URL with an unknown or deleted ingredient identifier, When it is
   opened, Then the shared unknown-item page used by the recipe pages renders — no
   partial ledger, no raw error.

---

### User Story 2 — Set the display unit from one place (Priority: P2)

A staff member who wants to change how an ingredient displays on the stock
overview opens its details page and submits the new display unit there. The
stock table renders that ingredient's balances in the new preferred unit;
nothing else changes — no movement is recorded, no balance moves.

**Why this priority**: Removing the form from every row shrinks each /stock row's
footprint (the density goal) and gives a low-frequency setting one stable home
instead of N scattered copies.

**Independent Test**: with the post-change /stock state, verify no item row contains
a display-unit form; set a new display unit from the details page for one ingredient;
reload /stock — balances render in the new unit, the movement ledger is unchanged
(no rows added), and every other pinned stock hook still parses.

**Acceptance scenarios**:
1. Given any item row on /stock after this change, When it renders, Then it contains no
   display-unit form — the details page is the control's sole home.
2. Given the details page for an ingredient, When a new display unit is submitted and
   accepted, Then the stored value persists (the reloaded page shows it) and /stock
   renders that ingredient's balances and movement quantities in the new preferred unit.
3. When any display-unit change is made, Then no movement row is created or modified and
   the current balance is unchanged — display unit remains a rendering preference.
4. Given an invalid display unit submitted on the details page, When the endpoint refuses
   it, Then the shared refusal display shows the message and nothing changed.

---

### User Story 3 — Stock overview keeps its shipped behavior while staying no heavier (Priority: P3)

A cook at the pass uses /stock exactly as shipped: low items first, one shared
entry card, inline history open only for below-minimum items, the "…and N older
movements" link intact, and after entering a movement on /stock the stored
balance plus that movement's row appear right there. What changes: each row links to
its details page, and rows are lighter (display-unit form gone). At the ~200-item
ceiling the rendered list must be no taller than before this change — baseline
measured before work starts.

**Why this priority**: protects every shipped acceptance behavior while proving the
density goal; without it the feature would trade a raw-JSON ledger for a longer
stock page.

**Independent Test**: run the existing /stock integration suite against the post-change
markup (R6 panel states, FR-012 confirmation, movement/minimum/create forms all parse),
and compare measured /stock vertical height with ~200 seeded ingredients before and after
the change.

**Acceptance scenarios**:
1. Given an at-minimum or above item on /stock after this change, When it renders, Then its
   inline history contains 0 rows between entry forms — shipped R6 behavior unchanged.
2. Given a below-minimum item, When it renders and a movement is entered on /stock, Then the
   inline panel opens as-shipped and the page confirms with the stored balance plus that
   movement's row (FR-012 lineage) — no navigation to the details page required or implied.
3. Given ~200 seeded ingredients, When /stock is measured before and after this change, Then
   post-change vertical height ≤ pre-change baseline (baseline captured before implementation).
4. Given any item row on /stock after this change, When it renders, Then exactly one link leads
   to that ingredient's details page, added to — not duplicating — the existing pinned hooks.

---

### Edge cases

- **Ingredient with zero movements**: the details page renders name, stored balance (0), a
  clear empty-ledger state per the shared empty-state conventions, and the display-unit form —
  nothing errors.
- **Unknown or deleted ingredient identifier**: answered by the shared unknown-item page; no
  partial data, no hint that other identifiers exist.
- **Ledger exhausted while paging**: once the cursor returns no rows, "load older" disappears —
  no dead affordance, and no fallback to a raw-API link on this page.
- **Display unit not set**: balances render in the registered unit exactly as /stock does today;
  the details page's form is prefilled from the stored value.
- **Entries made on /stock while paging the details page**: each page shows a consistent snapshot
  of rows as served, and the balance shown is the stored value at render time — no client-side
  computation (pages never display figures they computed themselves).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (US1): The system MUST provide an HTML ingredient details page, reachable from a
  link on every stock-overview row, showing that ingredient's name, its current stored balance,
  and its movement ledger newest-first.
- **FR-002** (US1): The ledger MUST be paged: the initial render shows the most recent movements;
  each "load older" action fetches strictly earlier pages through the existing cursor-paged
  movements query until none remain, at which point the affordance MUST disappear. Every movement
  appears exactly once across the page as a whole; ordering is strictly newest-first with
  deterministic tie-breaking by record sequence.
- **FR-003** (US1): Each ledger row MUST show type, signed quantity in the preferred display unit,
  unit cost, user, timestamp, and source reference — rendered from stored values exactly as the
  stock overview prints them; the page MUST never display a figure it computed itself.
- **FR-004** (US2): The display-unit form MUST be removed from all /stock rows in this same change,
  with every existing call site and test migrated to the new location — no compatibility path left
  behind. Its sole home is the ingredient details page, posting to the existing per-ingredient
  update endpoint with exactly the field name used today.
- **FR-005** (US2): Saving a display unit MUST change only rendering: no movement row created or
  modified, current balance unchanged; on next render /stock MUST print that ingredient's balances
  and movement quantities in the new preferred unit.
- **FR-006** (US3): The stock overview MUST retain every shipped behavior — balance rows low-items-first,
  one shared movement-entry card, per-item inline history open only when below minimum (newest 20 +
  rest-linked affordance), and post-entry confirmation showing the stored balance plus that movement's
  row. The ONLY /stock changes are the removed per-row display-unit form and the added details-page link
  on each row; every other pinned markup is unchanged.
- **FR-007** (US1): Unknown or deleted ingredient identifiers MUST be answered with the shared
  unknown-item page used by the recipe pages — same shell, navigation, and message region; no partial
  ledger and no raw error surface.
- **FR-008**: The details page MUST follow the established recipe-page conventions, which are a
  requirement not a preference: shared shell (sign-in negotiation, message region, pending-entry
  behavior on expired sessions), one stylesheet and one deferred script, forms posting directly to
  existing API endpoints; the page's markup hooks MUST be documented in `contracts/pages.md` as
  additive entries.
- **FR-009** (US2): An ingredient with no movements MUST render a clear empty-ledger state alongside
  name, balance, and the display-unit form.
- **FR-010**: The details page MUST inherit the existing performance gate — p95 ≤ 500 ms at ten
  concurrent staff sessions, verified as part of the inherited suite; no new performance engineering
  is in scope.

### Key Entities *(include if feature involves data)*

- **Ingredient** (existing): name, registered unit, stored balance, reorder minimum, preferred
  display unit. Unchanged by this feature except that its preferred display unit is now edited only
  from the details page.
- **Movement** (existing, append-only): type, signed quantity, unit cost, user, timestamp, source
  reference. Movements remain the single source of stock truth — this feature adds no writes to them
  and introduces no new entity.

## Success Criteria *(mandatory)*

- **SC-001**: Any ingredient's balance remains readable in under 10 seconds on one screen of the
  stock overview at ~200 items (feature 003 SC-001, still met).
- **SC-002**: The vertical height of /stock with ~200 seeded ingredients, measured after this change,
  is ≤ the pre-change baseline; the baseline is captured before implementation begins and both figures
  are recorded.
- **SC-003**: The complete movement history of any ingredient can be reviewed on one HTML page — no
  API endpoint opened, no raw response read — with every movement appearing exactly once in
  newest-first order.
- **SC-004**: /stock shows 0 history rows between entry forms for at-minimum items, and a movement
  entered on /stock confirms there with the stored balance plus its row (shipped R6/FR-012 acceptance
  unchanged).
- **SC-005**: The owner completes one live full-ledger consultation and one display-unit change without
  being shown any raw data view, and accepts the page as "efficient but pleasant" — the sole customer bar.

## Out of Scope

- Moving inline movement history off /stock: R6's shipped behavior (panel open only for below-minimum
  items, newest 20 + rest linked) is preserved as-is; whether that affordance later points at the
  details page is a separate decision.
- Any change to FR-012 / US2 acceptance: after an entry on /stock, the stored balance and the
  movement's history row still appear there.
- Anything on the details page beyond movements + display unit: no minimum edit, no price history,
  no low-stock status.
- Bookkeeping-semantics changes: display unit remains a rendering preference that writes no movement;
  movements remain the single source of stock truth.
- Multi-location support; new accounting/reporting features (costs, COGS, purchase orders).
- Performance engineering beyond inheriting the existing p95 ≤ 500 ms gate for ten staff sessions.

## Assumptions

- Owner reconciliation genuinely wants an HTML full-ledger surface rather than the raw-JSON link — to
  be confirmed with the owner before implementation starts; it underwrites the feature's main new
  value (carried from assessment, decision of 2026-11-30).
- Removing the display-unit form from every /stock row is unnoticeable to staff: it is a low-frequency
  operation with one replacement home on the details page.
- Consistency with recipe-page conventions (shell, unknown-id page, forms posting to existing API
  endpoints) is a requirement for the new route per concept.md assumption 1 — it keeps the feature
  additive and small.
- The existing cursor-paged movements query backs an HTML page without new read APIs; if planning finds
  it cannot, exactly one modest addition is permitted — not a redesign (validate at plan time).
- A baseline measurement of /stock vertical height at ~200 seeded ingredients exists before
  implementation, so SC-002 can be proven after the fact.
- Single-location, single-currency app; existing authentication, session, and currency-display
  behavior are unchanged by this feature.

## Constitution Compliance

- **Principle II (Test-First)**: every visible behavior above — details-page render and paging,
  unknown-id page, display-unit relocation and refusal, /stock row changes — gets a failing
  integration check asserting externally observable markup/values before implementation; the existing
  /stock suite pins what must not change.
- **Principle III (Meaningful Integration Coverage)**: additive end-to-end flows cover the new route
  (seed → render → page → save display unit → re-render) against the same API endpoints staff use in
  production; deterministic, isolated, full-suite-safe.
- **Principle IV (Clean Cutover)**: FR-004's display-unit relocation migrates every call site and test
  in one change; no shim or deprecated path survives, and `contracts/pages.md` is updated alongside the
  code.
- **Principle I (Clarity/Simplicity)**: additive page on a proven in-house pattern; the Out of Scope
  list enforces YAGNI — complexity beyond it MUST be justified in review per Principle V.
