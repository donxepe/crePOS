# Feature Specification: Sales Recording & Kitchen Tickets

**Feature Branch**: `005-sales-recording`

**Created**: 2026-12-05

**Status**: Implemented

**Input**: User description: "I need a way to record sales and in the future print order for the kitchen to work on, I should be able to record what an order consists of in very few clicks/taps, it should also give the amount to charge the customer and a way to register their form of payment"

## User Scenarios & Testing *(mandatory)*

Today crePOS records what the kitchen *made* (production logging) but not what it
*sold*. The counter has no way to write down an order, no way to say how the
customer paid, and no way to hand the kitchen a printable list of what to make.
Sales exist only in the owner's head, so revenue cannot be reviewed and orders
are relayed by voice.

This feature adds a counter screen where an order is built by tapping dishes,
charges the customer from each dish's saved selling price, registers the form of
payment, and prints a kitchen ticket for the order.

### User Story 1 — Record an order in a few taps (Priority: P1)

A clerk at the counter taps a dish to add one plate of it, taps again for
another plate, taps other dishes, picks how the customer paid, and presses
"Record sale". The screen shows the amount to charge while tapping, and after
recording the sale is listed with the amount the server actually charged.

**Why this priority**: without a recorded sale there is nothing to print,
nothing to charge, and no revenue trail.

**Independent Test**: from the sales page with at least one costed dish, tap
dishes, pick a payment method, submit; the sale appears in the list with the
correct total and payment method, and `GET /api/sales` returns it.

**Acceptance scenarios**:
1. Tapping "Crêpe Classique" twice and "Taco" once, paying CARD, records a sale
   whose total is 2 × its price + 1 × the taco's price and whose payment method
   is CARD.
2. Recording a sale with no dishes tapped is refused on-screen; nothing is sent.
3. A dish with no saved version is shown but disabled, so it cannot be sold.
4. After recording, the page reloads and the sale appears newest-first with the
   server-computed total — the preview total was never the stored figure.

### User Story 2 — Print the kitchen ticket (Priority: P2)

After recording an order, the clerk presses "print kitchen ticket" on the sale.
The browser prints a plain work order: ticket number, time, and each dish with
its plate count — no prices — which the kitchen hangs up and works from.

**Why this priority**: the ticket is the handoff from counter to kitchen; voice
relay is what this replaces.

**Independent Test**: `GET /sales/{id}/ticket` for a recorded sale returns a
page listing exactly that sale's dishes and plate counts, dated, containing no
money figure; pressing the print button opens the print dialog and the printed
sheet carries no navigation.

**Acceptance scenarios**:
1. A ticket for a sale of 3 plates of one dish prints "3 plate(s) of <dish>".
2. The ticket shows no price, total, or currency anywhere.
3. Reprinting an older sale works from the recent-sales list.
4. An unknown sale id is refused with the `NOT_FOUND` envelope.

### User Story 3 — Review what was sold (Priority: P3)

The owner opens `/sales` (or `GET /api/sales`) and sees every recorded sale,
newest first, with dishes, amounts and payment methods; the API accepts
`from`/`to` window bounds like the production log.

**Why this priority**: revenue review is what makes the recording worth doing,
but it needs US1's data first.

**Independent Test**: record three sales; the page and the API list them newest
first with matching totals; a window that excludes a sale omits it.

**Acceptance scenarios**:
1. The sales list is newest-first on both page and API.
2. `GET /api/sales/{id}` returns exactly the row the list shows.
3. A price change after a sale does not change that sale's printed total.

### Edge cases

- **Sale of a dish whose price changes later**: the sale keeps the price
  snapshot taken at sale time (INV-3, INV-5); a new sale charges the new price.
- **Same dish tapped twice**: merged into one line with the plate count summed;
  a receipt listing the same dish twice would read as two dishes nobody ordered.
- **Empty order**: refused (`VALIDATION_ERROR`) before anything is written.
- **Unknown payment method**: refused naming the allowed set; methods are a
  closed enum, not free text.
- **Dish with no saved version**: refused (`NOT_FOUND`) naming the dish — a
  dish nobody has costed has no price to charge.
- **Plate count not a whole number ≥ 1**: refused; plates are the smallest
  division of a dish (research R3).
- **Refused sale**: writes nothing observable (conformance #3).
- **Sales never touch stock**: plates leave stock when they are *made*
  (`services/production.py`, FR-008); a sale is a revenue record, and the
  ticket is what tells the kitchen to make them.

## Requirements *(mandatory)*

- **FR-001** (US1): The system MUST record a sale as an ordered set of
  (dish, plate count) lines, attributed to the signed-in staff account (FR-003).
- **FR-002** (US1): The amount charged MUST be the sum of each line's
  snapshot price × plates, where the snapshot price is the dish version's
  `selling_price_cents` in force at sale time; a later recipe save MUST NOT
  rewrite a recorded sale (INV-3, INV-5).
- **FR-003** (US1): The sale MUST register a form of payment from a closed set
  (`CASH`, `CARD`, `TRANSFER`); anything else is refused naming the set.
- **FR-004** (US1): The counter screen MUST let an order be built by tapping
  dishes (one tap = one plate) and MUST show a live preview of the amount to
  charge built from server-printed prices; the recorded figure is re-read from
  the database after the reload (FR-012).
- **FR-005** (US2): The system MUST render a kitchen ticket per sale listing
  ticket number, time, and each dish with its plate count, and MUST print no
  money figure on it.
- **FR-006** (US2): The ticket MUST be reprintable from the sales list at any
  later time.
- **FR-007** (US3): Sales MUST be readable newest-first, with optional
  inclusive `from`/`to` window bounds, through both the page and the API.
- **FR-008**: Recording a sale MUST NOT change any stock balance or write any
  stock movement; production logging remains the only deduction path (INV-1).
- **FR-009**: Every refusal MUST leave no sale, no line, and no payment record
  behind (conformance #3), in the contract's error envelope.
- **FR-010**: The sales page MUST follow the shared shell: sign-in negotiation,
  message region, submit-in-flight disabling, empty states, and the shared
  stylesheet/script (contracts/pages.md conventions of features 001–003).

## Success Criteria *(mandatory)*

- **SC-001**: A typical 3-dish order is recorded in ≤ 6 taps (3 dish taps +
  payment select + submit, after page load).
- **SC-002**: The amount a client reads from `GET /api/sales/{id}` equals the
  amount printed on the sales page for the same sale, byte for byte (one
  renderer, `services/sales.py::sale_row`).
- **SC-003**: After a price change, every previously recorded sale still
  reports its original total; new sales report the new price.
- **SC-004**: Stock balances and the movement ledger are identical before and
  after any number of sales.
- **SC-005**: A printed ticket contains no money figure and no navigation.

## Out of scope

- Receipt printing for customers (tickets are kitchen work orders).
- Discounts, tips, VAT, multi-currency (crePOS keeps one currency, fixed at setup).
- Prepared-food stock: sales do not deduct anything; production logging does.
- Reporting sales into the period report (a later feature can read `sale` rows).
