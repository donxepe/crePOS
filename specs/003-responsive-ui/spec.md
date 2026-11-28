# Feature Specification: Responsive Kitchen Interface

**Feature Branch**: `003-responsive-ui`

**Created**: 2026-11-26

**Status**: Draft

**Input**: User description: "we need a better user interface, this should also be responsive in order to use it in a cellphone,"

## Clarifications

### Session 2026-11-27

- Q: When a cook types into the stock-page name filter, what counts as a match, and what does the page show when nothing matches? (FR-010) → A: case-insensitive substring match on the ingredient name; an empty filter shows every item; when nothing matches, every item entry is hidden and the page states that no item matches, while the on-file and below-minimum counts keep describing all items.
- Q: While a submission is still being sent, what does the screen do to stop the same entry going in twice? (FR-024) → A: that form's submit control is disabled and the page's message region states the entry is being recorded until the answer arrives; a refused answer re-enables the control with the typed values kept.
- Q: FR-020 asks the landing page to show "the backup state", but feature 002's backup code is docstring stubs — what should the page say until 002 lands? (FR-020) → A: one server-rendered paragraph stating that backups are not configured yet; FR-020's backup state means that placeholder until feature 002 ships real backup state, keeping the section's `id` for that replacement.
- Q: Is a screen narrower than 360 pixels in scope or excluded? (FR-023, SC-001) → A: 360 px stays the acceptance floor; below it the layout must still reflow with no horizontal scrolling or clipping, spot-checked at 320 px during the manual browser pass.
- Q: How should SC-011 be decided, since nothing records mis-read figures today? (SC-011) → A: replace it with a countable check — after a week of phone use none of the four core tasks needed a desktop, and a fixed read test of 10 balances and 10 dish margins on a phone yields zero mis-read figures.
- Q: FR-013 asks each ingredient's movement history to stay readable — open or collapsed
  on a phone, given an open history sits between the entry forms? (FR-013) → A: every
  item's history stays in the page; the disclosure is expanded only for items below their
  minimum and collapsed otherwise, so no entry form is reached by scrolling past another
  item's history; expanding any item shows its listed movements and the reconciliation
  statement exactly as today (research R6).

## User Scenarios & Testing *(mandatory)*

Today the kitchen's pages are laid out for a desk: the stock, recipe, production and
report screens assume a wide window, several tables are wider than any phone, the
sign-in step exists only as a request a technician sends by hand, and the landing page
carries no styling at all. A cook standing at the pass with a phone cannot sign in,
cannot reach the entry forms without scrolling past every other ingredient, and cannot
read the cost tables at all. This feature replaces that presentation with one layout
that works from a phone held in one hand up to a desktop monitor, and makes signing in
something the staff can do themselves.

The numbers themselves are already trustworthy and stay exactly as they are: every
figure this interface shows is the value the kitchen has stored, and this feature
changes how it is presented, never what it is.

### User Story 1 - Sign In From the Phone Without Help (Priority: P1)

A cook picks up their phone, opens the kitchen app on the network, and is asked to
sign in. They type their login name and password, and are taken to the page they were
trying to reach. Nobody has to run a command for them, and a wrong password is
answered with something they can act on rather than an error blob.

**Why this priority**: Signing in is the gate in front of everything else. Until the
staff can open the app on their own device, no other improvement is reachable on a
phone — the entire kitchen workflow stays inaccessible on the device the request names.

**Independent Test**: From a phone-sized screen with no session, open any kitchen page,
sign in with a real account, and confirm you land on that page with your name shown;
then sign in with a wrong password and confirm the refusal is readable.

**Acceptance Scenarios**:

1. **Given** a phone with no kitchen session, **When** the staff member opens the app,
   **Then** they see a sign-in screen with exactly two fields and one action, and no
   raw error text.
2. **Given** the sign-in screen, **When** the staff member enters valid credentials,
   **Then** the session opens, their display name is visible from then on, and the page
   they first asked for is shown.
3. **Given** the staff member asked for the reports page while signed out, **When**
   they sign in, **Then** the reports page is shown rather than the landing page.
4. **Given** the sign-in screen, **When** the credentials are refused, **Then** the
   screen says the login details were not accepted, keeps the login name typed, and
   lets them try again.
5. **Given** a signed-in staff member, **When** they choose to end the session,
   **Then** they are returned to the sign-in screen and the pages are no longer
   reachable without signing in again.

---

### User Story 2 - Read Stock and Record a Movement on a Phone (Priority: P2)

The stock page is the screen used most often during service. On a phone the staff
member sees each item's name, quantity on hand, minimum and whether it is low, finds
the item they need by typing part of its name, opens that item's entry forms, and
records a delivery, a waste or a counted correction with the numeric keypad. The
balance on screen afterwards is the stored balance, and the movement appears in that
item's history with who entered it.

**Why this priority**: This is the daily driver — the reason the kitchen tracks stock at
all, and the flow that "ran out mid-service" incidents depend on. It is the widest
existing layout (three forms plus an open history per item) and therefore the worst
off on a phone today.

**Independent Test**: On a 360-pixel-wide screen, filter to one ingredient, record a
receipt, and confirm the new balance and its history row are shown, all without
horizontal scrolling or zooming.

**Acceptance Scenarios**:

1. **Given** stock on file, **When** the staff member opens the stock page on a phone,
   **Then** every item's name, quantity with unit, minimum and low/enough state are
   visible without horizontal scrolling.
2. **Given** the stock page with more items than fit the screen, **When** the staff
   member types part of an ingredient name, **Then** only matching items remain and the
   totals still describe all items on file.
3. **Given** a filtered or scrolled stock page, **When** the staff member opens one
   item's entry forms, **Then** that happens in at most two actions and without
   scrolling past unrelated items' forms.
4. **Given** one item's receipt form, **When** the staff member enters quantity and
   unit cost and submits, **Then** the page shows the resulting stored balance, the
   number of items below minimum, and the new history row with its price, who entered
   it and when.
5. **Given** a required field left empty, **When** the staff member submits, **Then**
   the screen names the missing field and nothing is recorded.
6. **Given** a waste entry that would take an item below zero, **When** submitted,
   **Then** the refusal is shown in full and readable on the phone, and the balance is
   unchanged.
7. **Given** a form submitted on a slow connection with the answer not yet arrived,
   **When** the staff member looks at that form, **Then** its submit control is disabled
   and the page says the entry is being recorded; **When** the entry is refused,
   **Then** the control is usable again with the typed values still there.

---

### User Story 3 - Log a Production Run One-Handed (Priority: P3)

At the end of a batch the cook opens production on their phone, picks the dish, types
the number of plates, and sees what will leave the shelf before committing. The run is
recorded against the recipe version in force, the balances drop by the exact quantities
shown, and a dish that cannot be made is refused with every short ingredient named.

**Why this priority**: It is the second-most-frequent live action and the one where a
bad layout causes real errors — a mis-typed plate count or an unreadable shortfall
list costs stock accuracy.

**Independent Test**: On a phone-sized screen, log a run for the demo dish and confirm
the deduction quantities shown before submitting equal the quantities that appear in
the stock history afterwards.

**Acceptance Scenarios**:

1. **Given** at least one dish, **When** the staff member opens production on a phone,
   **Then** the dish chooser, the plate-count field and the submit action are all
   usable at once without horizontal scrolling.
2. **Given** a chosen dish, **When** the staff member enters plates, **Then** the
   quantities that will be deducted are shown before the run is recorded, naming each
   ingredient and its quantity.
3. **Given** stock too low for the run, **When** the staff member submits, **Then**
   every short ingredient is listed with its required and available quantity, the list
   is fully readable at phone width, and nothing is deducted.
4. **Given** a recorded run, **When** the page refreshes, **Then** the balances shown
   are the stored balances and each deduction is visible in the item's history.
5. **Given** a dish with no saved version, **When** it is selected, **Then** the screen
   says so and does not offer a run that would silently deduct nothing.

---

### User Story 4 - Edit a Recipe and Read Reports on a Phone (Priority: P4)

An owner adjusts a recipe from their sofa: adds or removes an ingredient line, changes
a quantity, saves a new version, and sees the resulting cost and margin. The reports
screen shows dish costs and the period summary in the same figures a desktop shows,
reflowed so no column is cut off and a negative margin is still identifiable.

**Why this priority**: Both are real work but happen away from service, usually on a
desktop; on a phone they are read more than edited. They matter because six-column cost
tables are unreadable today on any phone.

**Independent Test**: On a 360-pixel-wide screen, add an ingredient line to a recipe,
save it, and confirm the new version's cost per plate and margin appear in the reports
dish table with every column readable.

**Acceptance Scenarios**:

1. **Given** a recipe, **When** the staff member adds a line on a phone, **Then** the
   ingredient chooser and its quantity field are both usable without horizontal
   scrolling, and the chosen ingredient's unit and current price are visible.
2. **Given** a recipe with lines, **When** a line is removed and the recipe saved,
   **Then** a new version is recorded, the older version is unchanged, and the
   recomputed cost per plate and margin are shown.
3. **Given** an ingredient line with no recorded price, **When** saved, **Then** the
   refusal names that ingredient.
4. **Given** the reports page on a phone, **When** it is opened, **Then** every dish
   row's selling price, cost per batch, cost per plate and margin are readable without
   horizontal scrolling or truncation.
5. **Given** a period window, **When** the staff member changes the dates or picks a
   preset on a phone, **Then** the new window and its figures are shown, and the
   window's bounds are stated.
6. **Given** a dish whose margin is negative, **When** its row is read on a phone,
   **Then** it is identifiable as negative without relying on colour alone.

---

### User Story 5 - Land on a Page That Says What Needs Attention (Priority: P5)

Opening the app shows one consistent entry point: the four areas of the kitchen, the
signed-in name, the currency everything is priced in, the number of items below their
minimum, and the backup state — styled like the rest of the app rather than an
unstyled list of links.

**Why this priority**: It sets the shared look for every page and answers "do I need to
reorder" in one glance, but it depends on the pages behind it being usable first.

**Independent Test**: Open the landing page signed in on a phone and confirm the four
destinations, the signed-in name, the currency, the count of low-stock items and the
backup state are all visible without scrolling sideways, matching the styling of the
other pages.

**Acceptance Scenarios**:

1. **Given** a signed-in staff member, **When** they open the landing page, **Then**
   each of the four areas is one clear action away and their name and the currency are
   shown.
2. **Given** items below their minimum, **When** the landing page is read, **Then** the
   count of low-stock items is shown and leads to the stock list filtered to those
   items.
3. **Given** backups are not configured yet (feature 002 is unimplemented), **When** the
   landing page is read, **Then** the backup section states that plainly in one paragraph
   and invents no backup date or figure.
4. **Given** no ingredients on file, **When** the landing page is read, **Then** it
   points at adding the first item instead of showing zero counts as if all is well.

### Edge Cases

- Session expires (12 hours of inactivity) while an entry form is half filled: the
  staff member is told to sign in again, what they had typed is kept, and the entry can
  be submitted after signing in without retyping.
- A kitchen page is opened by someone with no session: they get the sign-in screen, not
  a machine-readable error, and after signing in they get the page they asked for.
- Screen narrower than 360 pixels, or a phone turned sideways: 360 pixels is the
  acceptance floor, but below it the layout still reflows with no horizontal scrolling
  and nothing clipped (spot-checked at 320 pixels in the browser pass); nothing is hidden
  behind a sideways-only layout.
- Browser text enlarged by the staff member (accessibility or eyesight): text reflows,
  controls grow with it, and nothing overlaps or is clipped.
- Light glare on a phone outdoors and a dim kitchen at night: the interface is legible
  in a light and a dark device theme, and low-stock and negative-margin states stay
  distinguishable in both without relying on colour alone.
- Very long ingredient or dish names: they wrap and stay fully readable, never cut off
  or overlapping their quantity.
- No data yet: every page says what is missing and what to do first (add an ingredient,
  add a dish, record a receipt) rather than showing an empty table.
- Hundreds of ingredients and long histories: the stock list and each item's history
  stay usable on a phone, and the older movements a page does not list remain reachable
  exactly as they are today.
- The same page opened on a desktop: nothing is desktop-only, and the same figures and
  actions are available on any screen size.
- Two staff members enter movements on the same item from two phones: each entry is
  recorded against whoever entered it, and the balances each phone then shows are the
  stored values, not a guess made in the browser.
- A refusal whose message names several ingredients (a shortfall, a missing price): the
  whole message is shown, not truncated to fit the screen.
- A device on a slow kitchen connection: while a submission is in flight the screen
  shows that the entry is being recorded and does not accept a duplicate submit.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The app MUST present a sign-in screen with the staff login name and
  password; signing in opens a session for that staff member and shows their display
  name on every page until they sign out.
- **FR-002**: Any kitchen page reached without a session MUST present the sign-in
  screen instead of a machine-readable error, and after a successful sign-in MUST show
  the page originally requested.
- **FR-003**: A refused sign-in MUST state that the login details were not accepted,
  keep the login name already typed, and allow an immediate retry.
- **FR-004**: A session that has expired during data entry MUST be reported as needing
  to sign in again, preserving the values already entered so the entry can be completed
  after signing in.
- **FR-005**: A signed-in staff member MUST be able to end their session from any page.
- **FR-006**: Every page MUST carry the same navigation with its four destinations and
  the current page marked, all reachable at phone width in one action each.
- **FR-007**: At a screen 360 pixels wide, no page, table or message MAY require
  horizontal scrolling or pinch-zooming to read a label, figure or control.
- **FR-008**: Every interactive control MUST be large enough to hit reliably with a
  thumb (at least 44 pixels on a side at phone width), and quantity and price fields
  MUST present the device's numeric keypad.
- **FR-009**: The stock page MUST show, for every ingredient, its name, quantity on
  hand with unit, minimum, and low/enough state, plus the count of items below minimum.
- **FR-010**: Users MUST be able to narrow the stock list by ingredient name — a
  case-insensitive substring match, with an empty filter showing every item — and
  reaching one ingredient's entry forms MUST take at most two actions from the list.
  When no item matches, every item entry MUST be hidden and the page MUST state that no
  item matches; the on-file and below-minimum counts MUST keep describing all items.
- **FR-011**: Users MUST be able to record a receipt (quantity, unit cost, optional
  supplier), waste (quantity, reason) and a signed correction (delta, optional reason)
  from a phone, with the same fields and the same refusals as today.
- **FR-012**: After a successful entry, the page MUST show the stored balance and the
  movement's history row — quantity, price, who entered it, when — and MUST NOT present
  a figure computed in the browser.
- **FR-013**: Each ingredient's movement history MUST remain readable at phone width,
  including the reconciliation statement that the history sums to the balance, and MUST
  keep a reachable path to movements the page does not list.
- **FR-014**: Users MUST be able to log a production run (dish, plates) and see the
  ingredient quantities that will be deducted before it is recorded.
- **FR-015**: A refused entry MUST display its full message — including multi-ingredient
  shortfall and missing-price lists — readably at phone width, and MUST state that
  nothing was recorded.
- **FR-016**: Users MUST be able to create and edit a recipe from a phone: change the
  dish name, plates per batch and selling price, and add or remove ingredient lines,
  each showing its ingredient's unit and current price.
- **FR-017**: Saving a changed recipe MUST show the newly recorded version with its cost
  per batch, cost per plate and margin, and MUST keep earlier versions unchanged and
  visible.
- **FR-018**: The reports page MUST present dish costs, the period summary and stock
  value with every column readable at phone width, and MUST keep the date window and
  its presets usable there.
- **FR-019**: Low-stock, negative-margin and refusal states MUST be identifiable without
  relying on colour alone, and MUST remain legible in both a light and a dark device
  theme.
- **FR-020**: The landing page MUST present the four areas consistently with the rest of
  the app, the signed-in name, the currency, the backup state — stated today as one
  paragraph saying backups are not configured yet, until feature 002 provides real backup
  state — and the count of items below minimum leading to those items.
- **FR-021**: Every page MUST state what is missing when there is no data and what to do
  first, rather than showing an empty table.
- **FR-022**: The figures, refusals, attribution and exactness guarantees the app shows
  today MUST be unchanged by this feature; the same action from the same account MUST
  produce the same stored result as before the interface was replaced.
- **FR-023**: All five pages MUST use one presentation that adapts from 360 pixels wide
  to a desktop monitor, with no desktop-only capability and no separate phone-only
  version of any page.
- **FR-024**: While a submission is in flight the page MUST state in its message region
  that the entry is being recorded, MUST disable that form's submit control until the
  answer arrives, and MUST prevent a duplicate submission of the same entry. A refused
  answer MUST re-enable the control with the typed values kept.

### Key Entities *(include if feature involves data)*

No new data is introduced; the existing kitchen records are re-presented.

- **Staff session**: who is signed in, shown on every page and used to attribute every
  entry; unchanged in meaning and lifetime.
- **Kitchen page**: one of the five areas — landing, stock, recipes, production,
  reports — each with the same navigation and identity header.
- **Ingredient balance**: name, quantity on hand with unit, minimum, low/enough state,
  and its movement history; presented as one readable unit per item on any screen.
- **Movement entry**: the receipt, waste or correction form for one ingredient, with its
  fields and refusals.
- **Recipe version**: dish name, plates per batch, selling price, ingredient lines, and
  the cost and margin figures derived from them.
- **Production run**: dish, plates made, the quantities to be deducted, and the shortfall
  list when the run cannot be made.
- **Period report**: the chosen window and its figures — dish costs, production, waste,
  movements, stock value.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: All five pages are fully readable and operable at a screen 360 pixels wide
  with zero horizontal scrolling and zero truncated figures or labels.
- **SC-002**: A staff member signs in from their own phone in under 10 seconds using two
  fields, with no command run by anyone else.
- **SC-003**: From a signed-out state, a staff member reaches the page they asked for
  after signing in in 100% of attempts across the five pages.
- **SC-004**: A cook records a stock receipt on a phone in under 30 seconds from opening
  the app to seeing the new balance, for an ingredient among 20 on file.
- **SC-005**: A cook logs a production run on a phone in under 20 seconds, and the
  quantities shown before submitting match the quantities recorded afterwards in 100%
  of cases.
- **SC-006**: Every interactive control measures at least 44 pixels on a side at phone
  width, verified across all five pages.
- **SC-007**: Body text and control labels meet a contrast ratio of at least 4.5:1
  against their background in both light and dark device themes, and low-stock,
  negative-margin and refusal states are distinguishable without colour in a test of
  five people.
- **SC-008**: Three kitchen staff members, each on their own phone and unaided, complete
  all four core tasks — sign in, record a receipt, log a run, read a dish's margin — on
  first attempt, 100% success.
- **SC-009**: A refusal naming several short ingredients is shown in full and read
  correctly by the staff member in 100% of cases at phone width.
- **SC-010**: No figure changes: re-running the existing reconciliation checks (each
  balance equals its movement history sum; each dish cost matches a hand calculation
  from the listed prices) yields the same values as before the interface was replaced,
  in 100% of sampled items.
- **SC-011**: After a week of phone use, none of the four core tasks — sign in, record a
  receipt, log a run, read a dish's margin — required a desktop, and a fixed read test of
  10 balances and 10 dish margins read on a phone yields zero mis-read figures.

## Assumptions

- Smallest accepted screen is 360 pixels wide (a small modern phone); the same pages
  scale up to a desktop monitor. Below 360 pixels the layout stays fluid rather than
  broken — no horizontal scrolling and nothing clipped — and is spot-checked at 320
  pixels. One presentation serves all sizes rather than a separate phone version.
- Phones reach the app over the kitchen's own network at the configured address; no
  offline mode, no installed app, no notifications are in scope.
- Signing in is the existing session, presented as a screen: same credentials, same
  lifetime, same attribution of every entry. No self-signup, no password change, and no
  role split are added — any signed-in staff member can do everything, as today.
- Signing out and signing in from the app are in scope because a phone cannot obtain a
  session any other way today; the underlying session rules are unchanged.
- The information each page carries stays the same, except the landing page's low-stock
  count, which is derived from data already held and adds no new record.
- Exactness rules stay: displayed quantities and prices are the stored values, prices
  in the single configured currency, deduction quantities rounded up as today.
- Existing accounts (the one created at setup, and the demo one if demo data was
  loaded) are the only sign-in credentials; existing sessions in staff browsers remain
  valid.
- Verification is done at 360, 768 and 1280 pixel widths plus one 320-pixel spot-check and
  one real phone before the change is accepted, and both a light and a dark device theme
  are checked.
- The app's behaviour for anyone reading its data programmatically is unaffected; this
  feature changes only what staff see in a browser.

## Constitution Compliance

- **Principle II (Test-First)**: each visible behaviour above — sign-in, filtering,
  refusal display, deduction preview — gets a failing check before it is implemented;
  checks assert what the staff member can see and do, not internal structure.
  Recorded relaxation (Development Workflow relaxation rule): behaviours that live only
  in the browser — the stock name filter hiding items (FR-010), the pending entry
  preserved across re-login (FR-004), the in-flight submit control (FR-024), and keeping
  the typed login name on a refused sign-in (FR-003) — cannot be exercised by
  `TestClient`, which runs no JavaScript, and a JS test runner would breach the
  no-new-dependency rule (research R9). Their failing checks are the numbered browser
  steps in `quickstart.md` §3 (steps 4–5, the session-expiry check, and the in-flight
  check), run at 360 px before merge; the markup those behaviours depend on (filter
  control, `role="status"` region, submit control) is covered by the HTML assertions in
  `tests/integration/`.
- **Principle III (Integration coverage)**: at least one end-to-end flow is exercised on
  a phone-sized screen before merge (sign in, record a receipt, log a run, read the
  resulting balance and margin) — SC-005 and SC-010 are the observable assertions.
- **Principle IV (Maintainability, clean cutover)**: one presentation replaces the five
  existing page layouts in the same change; no parallel phone/desktop variants and no
  leftover old layout paths remain.
- **Principle V (Quality gates, Definition of Done)**: the user guide's login and page
  sections are rewritten to describe signing in from the app, and the changelog records
  the change, in the same change.
- No principle is relaxed: this is a presentation change with no data-model, contract or
  dependency change.
