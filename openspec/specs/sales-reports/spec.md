# sales-reports Specification

## Purpose

The money side of the ledger, reported: what the kitchen charged in a window,
by payment method and channel, down to the dish — reconciling to the sales
record to the cent, frozen at the amounts settlement wrote.

## Requirements

### Requirement: The period report answers what the kitchen charged
The system SHALL report, for a window of sale times, the total revenue and the
number of sales recorded in that window. Every figure SHALL be read from the
amounts the sales record was written with — a later recipe save or price
change SHALL NOT rewrite a past window's revenue.

#### Scenario: Revenue for a window
- **WHEN** an owner asks for the sales report over a window containing settled
  orders and legacy counter sales
- **THEN** the total revenue equals the sum of those sales' recorded charged
  amounts, and the sale count equals the number of sales recorded in the window

#### Scenario: A price change cannot rewrite the past
- **WHEN** a dish's selling price changes after sales were recorded, and the
  window is read again
- **THEN** the window's revenue figures are unchanged from before the change

#### Scenario: An empty window reports zero, not absence
- **WHEN** the window contains no sales
- **THEN** the report answers with a zero revenue, a zero count, and empty
  breakdowns — not an error and not a missing section

### Requirement: Revenue is attributed by payment method and channel
The sales report SHALL break the window's revenue down by payment method,
listing every method the record knows with zero for those unused in the
window, and by the channel of the order each sale settled — with sales that
settled no order reported as unattributed rather than dropped or guessed.

#### Scenario: Methods and channels sum to the total
- **WHEN** the sales report is read for a window with sales across methods and
  channels
- **THEN** the per-method figures and the per-channel figures each sum to the
  total revenue, and a legacy sale with no order appears under unattributed

#### Scenario: An unused method still appears
- **WHEN** a window contains no platform-channel sale
- **THEN** the platform payment method is listed with a zero figure rather
  than omitted

### Requirement: Per-dish revenue reconciles to the sales record
The sales report SHALL list revenue per dish for the window, merging the
settled orders' lines with the legacy counter sales' recorded lines. A comp
scoped to a line SHALL reduce that dish's figure; a comp scoped to a whole
order SHALL be reported as its own deduction figure, never silently absorbed
into a dish. The per-dish figures and the whole-order deduction SHALL
reconcile to the total revenue exactly.

#### Scenario: A dish earns across both recording paths
- **WHEN** a dish was sold by a settled order and by a legacy counter sale in
  the window
- **THEN** its row carries the merged plates and the merged net revenue

#### Scenario: A line comp nets against its dish
- **WHEN** a manager comps one line of a settled order inside the window
- **THEN** that dish's revenue figure is the line's charge minus the comp,
  and no other dish's figure changes

#### Scenario: The figures reconcile to the cent
- **WHEN** the sales report is read for any window, comped or not
- **THEN** the sum of the per-dish revenue figures minus the whole-order
  comp deduction equals the reported total revenue exactly

### Requirement: The sales report reads as one number everywhere
The sales figures SHALL be served by an API endpoint and shown on the reports
page, both reading the same computation over the same window, so the page and
the endpoint cannot report different revenue for the same ledger.

#### Scenario: The page and the endpoint agree
- **WHEN** the reports page and the sales endpoint are read for the same
  window
- **THEN** the revenue figures they show are identical

#### Scenario: The window picker reaches the sales figures
- **WHEN** an owner picks a quick window on the reports page
- **THEN** the sales section re-renders for that window, like every other
  section on the page

### Requirement: The sales report follows the reports' window and access rules
The sales window SHALL use the reports' existing grammar: inclusive bounds at
both ends, an omitted bound leaving that side open, and an unreadable bound
refused with the standard error envelope naming the field. Access SHALL match
the reports as they are today: any signed-in user.

#### Scenario: A bad bound is refused, not swallowed
- **WHEN** a caller submits an unreadable window bound
- **THEN** the request is refused with the standard error envelope naming the
  field, and no partial report is returned

#### Scenario: No new gate appears
- **WHEN** a signed-in clerk opens the reports page
- **THEN** the sales section is shown to them exactly as every other section
  is today, with no manager gate added