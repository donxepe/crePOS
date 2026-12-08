# order-lifecycle Specification

## Purpose

Records remotely received and counter orders as channel-attributed orders that move
through a delivery lifecycle — received, fired to the kitchen, handed off, paid — with
cancellation and comp as explicit, auditable transitions, replacing the terminal
"recorded sale" as the unit of order work.

## Requirements

### Requirement: Order intake by channel
The system SHALL record an order when a staff member submits an intake carrying one or
more dish lines and a channel of `whatsapp`, `uber_eats`, or `counter`. The order SHALL
start in the `received` state and SHALL store the submitting staff account.

#### Scenario: Clerk records a WhatsApp order
- **WHEN** a clerk submits an intake with at least one dish line and channel `whatsapp`
- **THEN** the system stores an order with channel `whatsapp` in state `received`,
  attributed to that clerk

#### Scenario: Unknown channel is refused
- **WHEN** an intake names a channel outside the allowed set
- **THEN** the system refuses with a validation error naming the allowed channels and
  stores nothing

#### Scenario: Empty order is refused
- **WHEN** an intake carries no dish lines
- **THEN** the system refuses and stores no order

### Requirement: Order lines snapshot price at intake
Each order line SHALL name the recipe version in force at intake, a plate count of at
least one, and the unit price snapshot taken at intake. A later change to the dish's
price SHALL NOT rewrite an existing order line.

#### Scenario: Price changes after intake
- **WHEN** a dish's selling price changes after an order line was recorded
- **THEN** the recorded line keeps the price snapshot taken at intake

#### Scenario: Plate count below one is refused
- **WHEN** an intake line carries a plate count below one
- **THEN** the system refuses and stores nothing

### Requirement: Order state machine
The system SHALL move an order through the states `received`, `accepted`, `fired`,
`ready`, `handed_off`, `paid`, and `closed` only along the allowed forward path, and
SHALL refuse any transition not allowed from the order's current state.

#### Scenario: Forward transition is accepted
- **WHEN** an order in state `accepted` is moved to `fired`
- **THEN** the system records the transition and the order is in state `fired`

#### Scenario: Skipping a state is refused
- **WHEN** an order in state `received` is moved directly to `paid`
- **THEN** the system refuses and the order stays in `received`

### Requirement: Open orders editable until fired
The system SHALL allow a clerk to add, remove, and adjust dish lines while an order is
in state `received` or `accepted`. Once the order reaches `fired`, clerks SHALL no
longer change its dish lines; post-firing adjustment is limited to the manager-gated
comp and cancellation transitions.

#### Scenario: Clerk adjusts a line before firing
- **WHEN** a clerk changes the plate count of a line on an order in state `accepted`
- **THEN** the line is updated and the order's charged total reflects the change

#### Scenario: Dish lines are immutable after firing
- **WHEN** a clerk attempts to change a dish line on an order in state `fired`
- **THEN** the system refuses and the line is unchanged

### Requirement: Cancellation with reason and permission
The system SHALL allow an order that has not reached `handed_off` to be cancelled,
recording the reason and the cancelling actor. A clerk SHALL be able to cancel only
before the order is `fired`; cancelling at or after `fired` SHALL require a manager.

#### Scenario: Clerk cancels before firing
- **WHEN** a clerk cancels an order in state `accepted` with a reason
- **THEN** the order moves to `cancelled` and the event records the reason and actor

#### Scenario: Clerk cannot cancel after firing
- **WHEN** a clerk cancels an order in state `fired`
- **THEN** the system refuses and the order stays in `fired`

#### Scenario: Manager cancels after firing
- **WHEN** a manager cancels an order in state `fired` with a reason
- **THEN** the order moves to `cancelled` and the event records the manager as actor

#### Scenario: Cancellation without a reason is refused
- **WHEN** a cancellation is submitted without a reason
- **THEN** the system refuses and the order's state is unchanged

### Requirement: Comp with reason and permission
The system SHALL allow a manager to comp an order line or a whole order while the order
is unpaid, zeroing the charged amount for the comped scope and recording the reason and
actor. Comping SHALL NOT be allowed once the order is `paid`.

#### Scenario: Manager comps a line
- **WHEN** a manager comps one order line with a reason while the order is unpaid
- **THEN** that line's charged amount becomes zero, the order total decreases, and the
  event records the reason and actor

#### Scenario: Comp after payment is refused
- **WHEN** a comp is submitted for an order already in state `paid`
- **THEN** the system refuses and the charged amount is unchanged

### Requirement: Settlement on payment
The system SHALL record a settlement when an order moves to `paid`, storing the charged
amount and how it was paid: a payment method of `CASH`, `CARD`, or `TRANSFER` for a
`whatsapp` or `counter` order, or a platform settlement for an `uber_eats` order. The
settlement SHALL reference the order.

#### Scenario: WhatsApp order paid in cash
- **WHEN** a `whatsapp` order moves to `paid` with payment method `CASH`
- **THEN** the system stores a settlement referencing the order with its amount and
  method `CASH`

#### Scenario: Uber Eats order settles via platform
- **WHEN** an `uber_eats` order moves to `paid`
- **THEN** the system stores a settlement referencing the order marked as platform
  settlement

#### Scenario: Payment without a valid method is refused
- **WHEN** a `whatsapp` order moves to `paid` without a valid payment method
- **THEN** the system refuses and the order stays in its prior state

### Requirement: Open orders survive reload and session expiry
The system SHALL persist open orders server-side so that an order in progress is
restored after a page reload and after a session expires and the clerk signs in again.

#### Scenario: Order restored after reload
- **WHEN** a clerk reloads the page while an order is open
- **THEN** the open order is shown as it was left, not empty

#### Scenario: Order restored after session expiry
- **WHEN** a clerk's session expires and they sign in again while an order is open
- **THEN** the open order is shown as it was left

### Requirement: Orders listed by channel and state
The system SHALL list orders filterable by channel and by state, so that intake and the
kitchen can see what is pending and revenue can be attributed by channel.

#### Scenario: Filter by channel
- **WHEN** orders are listed filtered to channel `uber_eats`
- **THEN** only `uber_eats` orders are returned
