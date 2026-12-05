# Feature Specification: Edit Order Before Recording Sale

**Feature Branch**: `008-edit-sale-order`

**Created**: 2026-12-03

**Status**: Draft

**Input**: User description: "the sales page should allow modifyng the items in an order before recording a sale"

## Clarifications

### Session 2026-12-03

- Q: Must an edited pending order survive a page reload or browser restart? → A: Survive reload — an accidental refresh restores the edited order; surviving browser restart is out of scope.
- Q: What accessibility behavior must the new edit controls meet? → A: Same bar as the rest of the app — large tap targets, keyboard-operable, screen-reader labels.

## User Scenarios & Testing *(mandatory)*

Today the sales page (feature 005) builds an order by tapping dishes: each tap
adds one plate, and the only way to undo a tap is to clear the whole cart and
re-tap everything. A clerk who tapped 3 plates instead of 2, or added a dish the
customer just decided against, cannot fix the order — they must throw the whole
order away and start over at the counter, in front of the customer.

This feature lets the clerk edit the pending order before recording it:
adjust the plate count of any line, remove a line entirely, and keep adding
dishes, with the amount to charge always reflecting the edited order.

### User Story 1 — Correct a plate count on a pending order (Priority: P1)

A clerk taps "Crêpe Classique" three times, realizes the customer wants two,
and lowers that line's plate count to 2 directly in the order list. The amount
to charge drops accordingly, and recording the sale stores exactly the edited
order.

**Why this priority**: miscounts are the most common mistake at the counter,
and today the only remedy is discarding the whole order.

**Independent Test**: on the sales page, tap a dish three times, decrease its
line to 2 plates, record the sale; the recorded sale contains that dish with
exactly 2 plates and the total equals 2 × its price.

**Acceptance scenarios**:
1. **Given** an order line with 3 plates, **When** the clerk decreases it to 2,
   **Then** the line shows 2 plates and the amount to charge decreases by one
   plate's price.
2. **Given** an order line with 1 plate, **When** the clerk decreases it,
   **Then** the line is removed from the order (there is no zero-plate line).
3. **Given** an edited order, **When** the clerk records the sale, **Then** the
   recorded sale lists exactly the edited lines and plate counts, and the
   stored total is the server's arithmetic over the edited order.
4. **Given** an order line, **When** the clerk operates its edit controls with
   the keyboard alone, **Then** the count changes and the line can be removed,
   exactly as by touch.

---

### User Story 2 — Remove a line from a pending order (Priority: P2)

A customer adds a taco, then changes their mind. The clerk removes the taco
line from the order with one action; the remaining lines and the amount to
charge update immediately, and the sale records without the removed dish.

**Why this priority**: changed minds are frequent, and removing one line must
not force re-tapping the rest of the order.

**Independent Test**: tap two different dishes, remove one line, record the
sale; the recorded sale contains only the remaining dish, at its tapped count.

**Acceptance scenarios**:
1. **Given** an order with two lines, **When** the clerk removes one line,
   **Then** only the other line remains and the amount to charge equals that
   line alone.
2. **Given** an order whose last line is removed, **When** the clerk looks at
   the order, **Then** the order is empty and shows the "nothing tapped yet"
   state.
3. **Given** an emptied order, **When** the clerk presses "Record sale",
   **Then** the recording is refused on-screen and nothing is sent, as today.

---

### User Story 3 — Keep an edited order through a reload or session expiry (Priority: P3)

A clerk builds and edits an order; the page is then refreshed (an accidental
reload, or their session expiring and signing in again). Either way, the
edited order is still in the cart exactly as it was left — including adjusted
counts and removals — and can be recorded as-is.

**Why this priority**: recovery paths, not the main flow — but losing edits to
a refresh or an expired session is exactly the waste this feature exists to
remove.

**Independent Test**: tap dishes, edit counts and remove a line, reload the
page; the cart shows the edited order. Then repeat with a session expiry and
sign-in; the cart again shows the edited order, and recording stores the
edited lines.

**Acceptance scenarios**:
1. **Given** an edited pending order, **When** the page is reloaded, **Then**
   the cart contains the edited lines with their edited counts, not the
   original taps and not empty.
2. **Given** an edited pending order, **When** the session expires and the
   clerk signs in again, **Then** the cart contains the edited lines with their
   edited counts, not the original taps.
3. **Given** a restored edited order, **When** the clerk records it, **Then**
   the recorded sale matches the edited order.
4. **Given** a recorded sale, **When** the page reloads, **Then** the cart is
   empty again — recovery covers only the pending order.

---

### Edge Cases

- Decreasing a line below one plate removes the line; plate counts are always
  whole numbers of at least 1, and there is no way to enter a negative or
  fractional count.
- An order edited down to nothing cannot be recorded — the existing
  empty-order refusal applies.
- A dish whose price changes (a new saved version) while the order is pending:
  the on-screen line price is the price shown when the dish was tapped, but the
  amount actually charged is the server's snapshot at the moment of recording —
  unchanged behavior, restated so the edit feature does not alter it.
- A dish that loses its saved version while it sits in the pending order: the
  line stays editable/removable, and recording is refused with the existing
  refusal naming the dish that cannot be sold.
- Editing a line does not reorder the other lines; the order list keeps the
  sequence in which dishes were first tapped.
- The same dish tapped again after its count was edited increases that single
  existing line rather than creating a duplicate line.
- A reload while an order is pending restores it; a reload with no pending
  order restores nothing, and a pending order is never recovered after the
  browser itself is closed (out of scope).
- A dish in a recovered pending order no longer exists (deleted while the
  order waited): recovery still shows the order, and recording is refused with
  the existing refusal naming the dish that cannot be sold.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Users MUST be able to increase and decrease the plate count of
  any line of a pending order directly from the order list.
- **FR-002**: Users MUST be able to remove any line from a pending order.
- **FR-003**: System MUST keep one line per dish in a pending order: re-tapping
  a dish already in the order increases that line's count instead of adding a
  second line.
- **FR-004**: System MUST show the amount to charge recomputed immediately
  after every edit, as the sum of each remaining line's price times its plate
  count.
- **FR-005**: System MUST record the sale from the edited order: the stored
  lines, plate counts, and total are exactly what the order list showed at the
  moment of recording.
- **FR-006**: System MUST refuse to record an order that has been edited down
  to nothing, with the existing on-screen refusal and no submission.
- **FR-007**: System MUST keep plate counts whole and at least 1; a decrease
  from 1 removes the line, and no control allows a zero, negative, or
  fractional count.
- **FR-008**: System MUST preserve an edited pending order across an expired
  session: after signing in again, the cart shows the edited lines and counts,
  not the original taps.
- **FR-009**: System MUST keep the amount charged as the server's price
  snapshot at recording time; editing must not let the client dictate the
  charged amount.
- **FR-010**: Users MUST still be able to clear the entire order at once, as
  today.
- **FR-011**: System MUST restore an edited pending order after a page reload:
  the cart shows the edited lines and counts as left, not the original taps and
  not empty. Recovery ends when the browser is closed, and a recorded (or
  cleared) order is never restored.
- **FR-012**: System MUST make every edit control meet the app's existing
  accessibility bar: large tap targets, operable with the keyboard alone, and
  labeled so a screen reader announces the dish and the action.

### Key Entities

- **Pending order**: the clerk's in-progress order on the sales page — a set of
  order lines, each one dish with a plate count, plus the chosen payment
  method. Edited before it becomes a sale.
- **Order line**: one dish in the pending order with its plate count (whole,
  ≥ 1) and the price shown when it was tapped.
- **Sale** (existing): the recorded result — lines snapshotted at recording
  time with server-computed line totals and grand total.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A clerk can correct a miscounted plate (up or down) or drop a
  dish from a pending order in under 5 seconds, without discarding and
  rebuilding the rest of the order.
- **SC-002**: In every recorded sale produced from an edited order, the stored
  lines, plate counts, and total match the order list exactly as it appeared
  before recording — 0 mismatches observed.
- **SC-003**: The amount to charge shown on screen equals the true total of the
  edited order after 100% of edits (increase, decrease-to-N, decrease-to-
  removal, line removal).
- **SC-004**: Clerks never need to restart an order because of a tap mistake:
  0 recorded sales in a test run of a mistake-and-fix workflow contain a plate
  count the clerk did not intend.

## Assumptions

- The sales page remains the single place orders are built; editing recorded
  sales after the fact stays out of scope (a recorded sale is final).
- Editing happens on the pending order only — nothing is sent to the server
  until "Record sale" is pressed, matching the existing tap-to-order model.
- Plate-count editing uses simple stepper controls (increase/decrease) in the
  order list; a free-text quantity field is not needed at the counter.
- The existing expired-session cart refill mechanism is reused to carry edits;
  reload recovery (FR-011) keeps the pending order on the clerk's own device
  only — no server-side pending-order storage is introduced, and recovery
  covers reloads but not browser restarts.
- Edit controls follow the app's established accessibility conventions
  (responsive UI work already set the touch-target bar); no new accessibility
  framework is introduced.
- Payment method selection and kitchen-ticket printing are unchanged by this
  feature.
- One line per dish is the existing merge behavior for repeated taps and is
  extended to cover edited lines.
