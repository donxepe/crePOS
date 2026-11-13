# Feature Specification: Dark Kitchen Management

**Feature Branch**: `001-dark-kitchen-management`

**Created**: 2026-11-10

**Status**: Draft

**Input**: User description: "build a dark kitchen management software (crepes for a start), stock levels, managing costs, recipes"

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Track Stock Levels (Priority: P1)

The kitchen manager receives deliveries, records what arrived, sees current
quantities of every ingredient at a glance, and gets a clear signal when an
ingredient is running low. Wasted or spoiled stock is recorded with a reason so
losses stay visible instead of silently disappearing.

**Why this priority**: Without trustworthy stock numbers nothing else works —
production planning, purchasing, and cost figures are all derived from them.

**Independent Test**: Record a 10 kg delivery of flour, log a production entry
that consumes 2 kg, and verify the displayed balance reads 8 kg with both
movements visible in the item's history.

**Acceptance Scenarios**:

1. **Given** an ingredient on file, **When** the manager records a receipt with
   quantity, supplier, and cost, **Then** the current stock increases by exactly
   that quantity and the movement is listed in the item's history with user and
   timestamp.
2. **Given** an ingredient whose quantity falls below its minimum level after a
   deduction, **When** the manager opens the stock overview, **Then** the item
   is flagged as low-stock without any manual calculation or filtering.
3. **Given** spoiled ingredients, **When** staff record waste with a reason
   (e.g., expired), **Then** stock decreases and the loss appears separately
   from production usage in summaries.

---

### User Story 2 - Manage Recipes (Priority: P2)

The chef or manager defines each dish as a recipe: which ingredients, in what
quantity, per batch — and how many plates one batch yields. Crepes are the first
menu family; adding any future dish is pure data entry, not software change.

**Why this priority**: Recipes are the link between stock and both production
and cost; without them there is no way to know what a batch uses or costs.

**Independent Test**: Create a crepe recipe with 5 ingredients and a batch size
of 20 plates, then request quantities for 3 batches and verify each ingredient
amount equals the per-batch quantity times 3.

**Acceptance Scenarios**:

1. **Given** a draft recipe, **When** the manager saves it with complete
   ingredient lines (ingredient, quantity per batch) and plate yield, **Then**
   the recipe is available for production entries and cost calculation.
2. **Given** an existing recipe used in past production, **When** its quantities
   change and are saved, **Then** a new version exists while past production
   entries still reference the version that was in force when they were made.

---

### User Story 3 - Log Production That Automatically Deducts Stock (Priority: P3)

Staff log completed batches as plates produced. The system deducts the exact
ingredient quantities from stock and records what the batch cost, so stock
numbers stay true without manual reconciliation.

**Why this priority**: This is what turns recipes and stock into real numbers;
without it, stock must be counted by hand after every service.

**Independent Test**: With a known crepe recipe and current ingredient prices,
log 30 plates (1.5 batches) and verify each ingredient's balance decreases by
its computed share and the entry shows a total cost matching a hand calculation.

**Acceptance Scenarios**:

1. **Given** sufficient stock for a batch, **When** staff log N plates of a dish, **Then** every recipe ingredient is deducted in the exact fractional quantity implied by N against the batch size, and a production entry with its computed total cost is created.
2. **Given** an ingredient below the required quantity, **When** staff try to
   save a production entry that needs it, **Then** the entry is blocked and the
   missing ingredients are listed by name and shortfall quantity.

---

### User Story 4 - Manage Costs and See Margins (Priority: P4)

The manager maintains the current unit cost of every ingredient (with effective
dates when prices change), sees each recipe's cost per plate, compares it with
the selling price to get margin, and can pull a daily/period summary of
production costs and stock value.

**Why this priority**: Answers "am I making money on each dish" — the business
question that justifies all the other data capture.

**Independent Test**: Raise the unit cost of butter by 10% and verify the crepe
recipe's per-plate cost and its margin against the selling price both update to
the recomputed values in the same session.

**Acceptance Scenarios**:

1. **Given** an ingredient with a current unit cost, **When** the manager enters
   a new price with an effective date, **Then** that ingredient's recipe costs
   and margins reflect the new price from its effective date while earlier
   summaries keep using the old price.
2. **Given** a period of logged production and stock movements, **When** the
   manager requests a summary for that period, **Then** it lists production cost
   per dish, total waste, and ending stock value at current prices.

---

### Edge Cases

- Insufficient stock: a production entry that would drive any ingredient below
  zero is blocked, with each missing item named and its shortfall shown; stock
  can never display negative quantities.
- Unit consistency: each ingredient has one fixed unit of measure (e.g., kg or
  pieces); recipe quantities and stock always use that unit, so a mismatch is
  impossible by construction.
- Precision: ingredient consumption and cost figures are stated at the smallest
  recorded unit (one milligram/millilitre for quantities, one cent for money).
  A consumption amount is rounded so that nothing vanishes silently, and the
  amount actually taken is shown on the entry — staff see what left stock, not a
  figure that quietly differs from it.
- Price changes are effective-dated: summaries covering dates before a price
  change use the old price; no historical cost figures silently shift.
- Recipe versioning: production entries made under an old recipe version keep
  reporting that version's quantities and cost, even after the recipe is
  edited.
- Corrections: any stock correction (count error, spill) is recorded as a
  dated, attributed adjustment entry — history is never silently rewritten.
- Waste vs usage: spoilage and waste deductions are categorized separately from
  production usage so food loss is visible in summaries.
- Ingredient without a price: a recipe line naming an ingredient whose unit cost
  has never been recorded is rejected when the recipe is saved, by ingredient
  name. A dish is never priced from an unknown cost.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST maintain a current quantity and a single unit of
  measure for every ingredient, and expose the quantity on demand.
- **FR-002**: Users MUST be able to record stock receipts (purchases arriving in
  the kitchen) with quantity, supplier, and unit cost; receipts increase stock.
- **FR-003**: Stock deductions MUST be possible for production usage (computed
  from recipes), waste/spoilage (with a reason), and manual corrections; every
  movement records user, timestamp, and quantity.
- **FR-004**: The system MUST flag an ingredient as low-stock whenever its
  quantity falls below a per-ingredient minimum level that managers can set.
- **FR-005**: For any ingredient, the system MUST provide a complete history of
  movements whose sum reconciles exactly with the current quantity.
- **FR-006**: Users MUST be able to create and edit recipes as a list of
  ingredients with quantities per batch, plus the number of plates one batch
  yields; v1 MUST support at least one crepe recipe end-to-end.
- **FR-007**: Saving changed quantities on an existing recipe MUST create a new
  recipe version; production entries always reference the version in force when
  logged.
- **FR-008**: The system MUST compute total ingredient requirements for any
  number of plates from a recipe's batch definition.
- **FR-009**: The system MUST maintain a current unit cost per ingredient, with
  effective-dated price changes that do not alter past figures.
- **FR-010**: For each recipe version the system MUST compute cost per batch and
  cost per plate from the ingredient prices applicable at the time of
  computation.
- **FR-011**: The system MUST display, per dish, the margin obtained by
  comparing computed per-plate cost with its selling price.
- **FR-012**: The system MUST produce period summaries covering production cost
  per dish, waste quantities and value, stock movements, and ending stock value
  at current prices.
- **FR-013**: Adding a new dish, ingredient, or menu item MUST be achievable by
  data entry alone — no software modification (crepes first; other menus later).
- **FR-014**: The system MUST refuse a recipe line whose ingredient has no
  recorded unit cost, naming that ingredient; consequently every recipe's cost
  and margin figures are computable from recorded prices alone.

### Key Entities *(include if feature involves data)*

- **Ingredient**: what it is and how much; attributes include name, fixed unit
  of measure, current quantity, minimum stock level, current unit cost, and
  history of price changes.
- **Recipe**: how a dish is made; attributes include name, plate yield per
  batch, ingredient lines (ingredient + quantity per batch), selling price,
  and version history. A recipe references ingredients.
- **Stock Movement**: one change to an item's quantity; attributes include the
  item, type (receipt, production usage, waste, correction), signed quantity,
  user, timestamp, and its source reference (purchase or production entry).
- **Production Entry**: what was made; attributes include dish/recipe version,
  plates produced, user, timestamp, computed ingredient usage, and total cost.
  References a recipe version and generates stock movements.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A manager can check the current quantity of any ingredient on one
  screen in under 10 seconds, without manual arithmetic.
- **SC-002**: After a production entry is saved, displayed balances reflect the
  deduction immediately, and every balance equals its movement history sum to
  the precision entered (100% reconciliation on sampled items).
- **SC-003**: Changing an ingredient's price updates that ingredient's recipe
  per-plate costs and margins within the same session; recomputed values match
  a hand calculation from listed prices in 100% of test cases.
- **SC-004**: A new crepe dish goes from empty catalog to production-ready
  (recipe, quantities, price) in under 10 minutes by a non-technical staff
  member, with no developer contact.
- **SC-005**: A summary covering the last 30 days of production costs, waste,
  and stock value is produced without any manual spreadsheet work.
- **SC-006**: Within one month of use, kitchen staff report they can identify
  which items need reordering from the stock overview alone — no "ran out
  mid-service" incidents caused by untracked low stock in that period.

## Assumptions

- Single dark-kitchen location in v1; multi-location support is out of scope.
- Sales and production are logged manually by staff; integration with delivery
  platforms or a POS is out of scope for v1.
- Formal purchasing workflow (purchase orders, supplier portals) is out of
  scope; purchases are recorded as stock receipts at the moment goods arrive.
- Cost management in v1 covers ingredient cost and per-dish margin only; labor,
  packaging, and utilities are not included in cost figures.
- Any staff member with an account can perform all operations in v1 (no role
  split); every action is attributed to a named user for the audit trail.
- One currency, fixed at setup; prices and summaries are expressed in it.
- Recipes define quantities per batch and state how many plates a batch yields;
  fractional batches (any plate count) are always valid.
- No external system dependencies: the feature is self-contained from day one.
