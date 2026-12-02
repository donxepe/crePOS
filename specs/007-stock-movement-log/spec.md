# Feature Specification: Stock Movement Log

**Feature Branch**: `007-stock-movement-log`

**Created**: 2026-12-01

**Status**: Draft

**Input**: User description: "remove the Movement history section in the stock page and change it for a true log of stock movements (collapsed by default) right now it just duplicates the already present list of ingredients. Also, move the ingredient details links to the table of ingredients present on the same page above the record a movement seciton"

## User Scenarios & Testing *(mandatory)*

Today the stock overview ends with a per-ingredient "Movement history" section: every
ingredient gets its own heading (with a link to its details page and its balance) and its
own inline history panel showing the newest movements. That section duplicates the balance
table above it — the same ingredient list, repeated — and forces a cook to read one
ingredient's history at a time instead of seeing the kitchen's movement activity as a whole.
The ingredient details link that currently lives in each history heading has no home once the
section is removed.

This feature replaces the per-ingredient "Movement history" section with a single,
collapsed-by-default "Movement log" — a chronological feed of the most recent 200 stock
movements across the whole kitchen — and moves the ingredient details links into the balance
table, so each ingredient row links directly to its details page.

### User Story 1 — Read recent stock movements in one chronological log (Priority: P1)

The owner reconciles the kitchen's stock activity: on the stock overview they expand the
collapsed "Movement log" section and read the most recent 200 movements that have been recorded —
receipts, waste, and corrections — in newest-first order, each entry naming the ingredient it
belongs to. No per-ingredient history panels remain; the log is the single place to see what
moved and when, with older movements reachable via the per-ingredient details pages.

**Why this priority**: This is the feature's core value — it replaces a duplicated,
per-ingredient history with a true log of stock movements, which is what the section
was always meant to show.

**Independent Test**: seed several ingredients with a known set of movements of mixed types;
expand the movement log on /stock; verify the most recent 200 movements appear exactly once, in
strictly newest-first order, each entry showing the correct ingredient, type, signed quantity and
unit, unit cost (or "no price recorded"), user, timestamp, and source reference when present;
verify the previous per-ingredient history panels are gone.

**Acceptance scenarios**:

1. **Given** a kitchen with movements recorded across several ingredients, **When** the movement
   log is expanded on the stock overview, **Then** the most recent 200 movements appear exactly
   once in strictly newest-first order — no movement is missing or duplicated.
2. **Given** a movement log entry, **When** it is read, **Then** it shows the ingredient it
   belongs to, the movement type, the signed quantity with its unit, the unit cost (or "no price
   recorded" when none is stored), the user who recorded it, the timestamp, and the source
   reference when one exists.
3. **Given** the stock overview after this change, **When** it renders, **Then** no per-ingredient
   "Movement history" panels remain — the old section is removed entirely.
4. **Given** a kitchen with no movements recorded at all, **When** the movement log is expanded,
   **Then** a clear empty state is shown (naming the first action to record a movement) rather
   than a blank list.

---

### User Story 2 — Reach an ingredient's details page from the stock table (Priority: P1)

A cook working the stock overview wants to see one ingredient's full details and ledger. They
click that ingredient's name in the balance table and are taken straight to its details page.
The details link no longer lives in the (removed) history section; it is now part of the
ingredient table itself.

**Why this priority**: Moving the details link into the table keeps the affordance discoverable
right where the ingredient list lives, and it is the natural home now that the history section
(its only current home) is removed.

**Independent Test**: on /stock, verify each ingredient row in the balance table contains exactly
one link to that ingredient's details page; verify the removed history section no longer contains
such links; follow one link and confirm the details page renders for that ingredient.

**Acceptance scenarios**:

1. **Given** any ingredient row in the balance table on the stock overview, **When** it renders,
   **Then** the ingredient's name is a link to that ingredient's details page (and exactly one such
   link per row).
2. **Given** the stock overview after this change, **When** the movement log section is inspected,
   **Then** it contains no per-ingredient details links that were previously in the removed
   history section's headings.
3. **Given** an ingredient's name link in the balance table, **When** it is followed, **Then** the
   details page for that ingredient renders (name, balance, full ledger).

---

### User Story 3 — Keep the stock overview clean and no heavier (Priority: P3)

A cook at the pass opens the stock overview to see what is on the shelf and to record a movement.
The overview remains the compact balance table and the shared entry cards; the new movement log is
collapsed by default so it does not add visible length to the page. Nothing about the balance
table's columns (name, on hand, minimum, status) or the movement-entry and minimum cards changes.

**Why this priority**: The whole point of the change is to reduce duplication, not to make the
page longer; a collapsed-by-default log keeps the overview's initial view unchanged while adding
the log on demand.

**Independent Test**: with the log collapsed (its default), verify the stock overview's rendered
layout and height do not increase relative to the pre-change page; verify the balance table,
filter controls, and the movement-entry and minimum cards are unchanged; verify expanding the log
reveals the recent movement list.

**Acceptance scenarios**:

1. **Given** the stock overview in its default state, **When** it renders, **Then** the movement
   log is collapsed (not expanded) and the overview's visible layout is the balance table, filter
   controls, and the entry cards.
2. **Given** the balance table on the stock overview, **When** it renders, **Then** its columns
   (ingredient, on hand, minimum, status) and the low-stock badges are unchanged by this feature.
3. **Given** the movement log collapsed by default, **When** the user expands it, **Then** the
   recent chronological movement list appears; when collapsed again, it disappears from the
   visible overview.

### Edge Cases

- **Ingredient with zero movements**: appears in the balance table with its details link;
  contributes no rows to the movement log.
- **Kitchen with no movements at all**: the movement log shows a clear empty state naming the
  first action (record a receipt, waste, or correction) — consistent with the existing empty-state
  conventions.
- **Movement with no price recorded**: its log entry shows "no price recorded" instead of a cost
  figure (consistent with how the details page and the current history render unpriced movements).
- **Movement with a source reference** (e.g., a production run): its log entry shows the source
  reference; without one, the field is simply absent (no empty placeholder).
- **New movement recorded while the log is open**: the log is a server-rendered snapshot of
  movements at render time; a new movement appears on the next reload — the page never recomputes
  or silently rewrites figures.
- **Large movement volume**: the log shows the most recent 200 movements newest-first; because it
  is collapsed by default, the overview's initial view is unaffected by volume. Older movements
  remain reachable via the per-ingredient details pages.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (US1): The stock overview MUST show a single "Movement log" section that lists the
  most recent 200 stock movements recorded across all ingredients in strictly newest-first order,
  so the recent movement history is readable in one place. Older movements remain reachable on
  the per-ingredient details pages.
- **FR-002** (US1): The movement log MUST be collapsed by default: it is hidden until the user
  expands it, so the overview's initial view does not include the log's rows.
- **FR-003** (US1): Each movement log entry MUST show, from stored values only: the ingredient it
  belongs to, the movement type, the signed quantity with its unit, the unit cost (or "no price
  recorded" when no price is stored), the user who recorded it, the timestamp, and the source
  reference when one exists. The page MUST never display a figure it computed itself.
- **FR-004** (US1): The previous per-ingredient "Movement history" section MUST be removed entirely
  from the stock overview — including its per-ingredient headings, inline history panels, and the
  "…and N older movements" links — with no compatibility path left behind.
- **FR-005** (US2): Each ingredient row in the balance table MUST present the ingredient's name as
  a link to that ingredient's details page, with exactly one such link per row.
- **FR-006** (US2): The ingredient details links MUST be removed from the stock overview's
  movement history section (which is removed by FR-004) and have their sole home in the balance
  table.
- **FR-007** (US3): The balance table's columns (ingredient, on hand, minimum, status), the
  low-stock badges, the filter controls, and the movement-entry and minimum cards MUST be
  unchanged by this feature.
- **FR-008** (US3): A kitchen with no movements MUST render a clear empty state in the movement
  log that names the first action to record a movement, consistent with the existing empty-state
  conventions.
- **FR-009**: The movement log is read-only: this feature MUST not add any new write path or
  movement-recording behavior; movements are still recorded only through the existing "Record a
  movement" card and the endpoint it posts to.
- **FR-010**: The movement log MUST follow the established page conventions: rendered from the same
  stored movement data the details page and the API use, with its markup hooks documented in the
  live page contract as additive entries.

### Key Entities *(include if feature involves data)*

- **Ingredient** (existing): name, registered unit, stored balance, reorder minimum, preferred
  display unit, details page. Unchanged by this feature except that the stock table now links each
  ingredient to its details page.
- **Movement** (existing, append-only): type, signed quantity, unit cost, user, timestamp, source
  reference, and the ingredient it belongs to. Movements remain the single source of stock truth —
  this feature reads them to build the global log and introduces no new entity and no writes.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A staff member can read the recent movement history of the whole kitchen in one
  place on the stock page — expand the collapsed log and the most recent 200 movements appear
  exactly once in newest-first order — without opening any raw data view or API response.
- **SC-002**: Any ingredient's details page is reachable with a single click from the ingredient's
  name in the stock table, with no need to scroll to a history section.
- **SC-003**: With the movement log collapsed (its default), the stock overview's rendered height
  does not increase relative to the pre-change page (the overview stays at or below its current
  baseline); expanding the log reveals the recent movement list.
- **SC-004**: Every movement log entry matches the stored movement data (type, signed quantity,
  unit, cost or "no price recorded", user, timestamp, source reference) — no computed figures, and
  the log is never rewritten; it shows the most recent 200 movements, and older movements are not
  lost but reachable via the per-ingredient details pages.
- **SC-005**: The owner completes one review of the recent movement log in a single sitting
  (expand the log, read through) and confirms that every shown movement is clearly attributed to
  its ingredient; older movements are reviewed via the per-ingredient details pages — the sole
  customer bar.

## Out of Scope

- Changes to the ingredient details page itself (ledger paging, display unit, unknown-id page) —
  unchanged.
- Adding new movement types, new write paths, or new movement-recording behavior.
- Filtering, sorting, or searching the movement log beyond the default newest-first order.
- Pagination of the global movement log — the log is capped at the most recent 200 movements;
  older movements are on the per-ingredient details pages (already paged).
- Any change to the balance table's on-hand, minimum, or status columns or the low-stock badges.
- Any change to the "Record a movement" or "Set a minimum" cards.
- Multi-location support; new accounting/reporting features (costs, COGS, purchase orders).
- Performance engineering beyond inheriting the existing p95 ≤ 500 ms gate for ten staff sessions.

## Assumptions

- A "true log" means a chronological list of the most recent 200 movements across all ingredients
  (not a per-ingredient grouping), newest-first; collapsed by default so volume does not affect the
  overview's initial view. Older movements remain reachable via the per-ingredient details pages.
- The ingredient name in the balance table becomes the details-page link (matching the documented
  intent of feature 006, "each /stock row's name is now a link to its details page").
- Movement log entries link the ingredient name to its details page, consistent with the table and
  the details page.
- The log is a read-only, server-rendered snapshot of stored movements at render time; new
  movements appear on the next reload.
- The existing performance gate (p95 ≤ 500 ms for ten concurrent staff sessions) is inherited; no
  new performance engineering is in scope.
- Single-location, single-currency app; existing authentication, session, and currency-display
  behavior are unchanged by this feature.

## Constitution Compliance

- **Principle II (Test-First)**: every visible behavior above — the movement log render and
  ordering, the collapsed-by-default state, the details links in the table, the removal of the
  per-ingredient history, and the empty state — gets a failing integration check asserting
  externally observable markup/values before implementation; the existing /stock suite is updated
  to pin the new markup and drop the removed history assertions.
- **Principle III (Meaningful Integration Coverage)**: an end-to-end flow covers the new behavior
  (seed movements across ingredients → render /stock → expand log → verify each movement; follow a
  table link → details page) against the same API endpoints staff use in production; deterministic,
  isolated, full-suite-safe.
- **Principle IV (Clean Cutover)**: the removal of the per-ingredient history section and the
  relocation of the details links migrate every call site and test in one change; no shim or
  deprecated path survives, and the live page contract is updated alongside the code.
- **Principle I (Clarity/Simplicity)**: the change consolidates a duplicated section into a single
  log; the Out of Scope list enforces YAGNI — no new write paths, filters, or pagination are added.
