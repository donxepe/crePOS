# ingredient-prices Specification

## Purpose

How ingredient prices are recorded and read from the app: a price entered from
the ingredient's page takes effect immediately and appends to the ingredient's
effective-dated price history, the price in force is visible on that page, and
guidance about unpriced ingredients points to a surface that can actually
record a price.

## Requirements

### Requirement: A price is recorded from the ingredient's page
Managers SHALL be able to record an ingredient's unit price from that
ingredient's page. The recorded price SHALL take effect immediately and SHALL
append to the ingredient's price history. The page SHALL write through the
existing price endpoint only — no page-only write route.

#### Scenario: Manager prices an ingredient that has never been bought
- **WHEN** a manager records a unit price for an ingredient with no price in force
- **THEN** the price takes effect immediately and the ingredient's page shows it as the current price

#### Scenario: Manager replaces a price
- **WHEN** a manager records a price for an ingredient that already has a price in force
- **THEN** the new price is in force from the moment it is recorded and the previous price remains in the history

#### Scenario: A refused price changes nothing
- **WHEN** a manager submits a price the endpoint refuses
- **THEN** the page shows the endpoint's refusal and no price row is appended

### Requirement: The price in force is visible on the ingredient's page
The ingredient's page SHALL show the price currently in force for that
ingredient, per its registered unit of measure, or SHALL state that no price
is recorded. The page SHALL print the price as the price service outputs it
and SHALL NOT compute it.

#### Scenario: Priced ingredient shows its price
- **GIVEN** an ingredient with a price in force
- **WHEN** its page is opened
- **THEN** the page shows that price per registered unit of measure

#### Scenario: Unpriced ingredient says so
- **GIVEN** an ingredient with no price in force
- **WHEN** its page is opened
- **THEN** the page states that no price is recorded, rather than showing a zero or blank price

### Requirement: Unpriced guidance points at a real price surface
The dashboard's note about ingredients with no price recorded SHALL direct the
manager to where a price is actually recorded, and SHALL NOT point at a price
form that does not exist.

#### Scenario: Unpriced items are listed with truthful guidance
- **GIVEN** at least one ingredient has no price in force
- **WHEN** the dashboard is opened
- **THEN** the unpriced note says prices are recorded on the ingredient's page and links to a surface that reaches those pages