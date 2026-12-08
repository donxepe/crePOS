# order-modifiers Specification

## Purpose

Lets a clerk record per-dish customizations — no onion, extra cheese, substitution X
for Y — as first-class modifier entities attached to a recipe version, so a
customization is never faked as a separate product and sales reports and stock
deductions stay correct.

## Requirements

### Requirement: Modifiers are catalog entities, not products
The system SHALL model a modifier as a group of options attached to a recipe version. A
modifier option SHALL NOT be a standalone sellable recipe or product, and SHALL NOT
appear as a dish in the catalog or in sales.

#### Scenario: Modifier is attached, not a product
- **WHEN** a modifier group "Onions" with option "No onions" is attached to a recipe
  version
- **THEN** the option belongs to that dish's version and does not appear as a separate
  sellable dish

### Requirement: Modifier options carry a price delta
Each modifier option SHALL carry a price delta in whole cents, snapshotted when its
recipe version is saved. An option with a zero delta, such as "No onions", SHALL leave
the price unchanged.

#### Scenario: Paid modifier adds to the price
- **WHEN** an order line selects an option with a +50 cent delta
- **THEN** the line's charged amount includes 50 cents for that option

#### Scenario: Free modifier does not change price
- **WHEN** an order line selects an option with a zero delta
- **THEN** the line's charged amount is unchanged by that option

### Requirement: Substitution modifiers
The system SHALL allow a modifier option to express a substitution — removing one
component and adding another — and record the substitution on the order line.

#### Scenario: Substitution recorded on the line
- **WHEN** an order line selects a substitution option "Almond milk for dairy"
- **THEN** the line records the substitution and its price delta

### Requirement: Order lines snapshot modifier selections
An order line SHALL record each selected modifier option together with its price delta
as snapshotted at order time. A later change to the modifier's definition SHALL NOT
rewrite an existing order line.

#### Scenario: Modifier changes after the order
- **WHEN** a modifier option's delta changes after an order line selected it
- **THEN** the recorded line keeps the delta snapshotted at order time

### Requirement: Ingredient-consuming modifiers deduct stock
A modifier option that consumes ingredients SHALL cause those ingredients to be
deducted when the dish is produced, through the production entry for that dish. An
option that consumes no ingredients SHALL have no stock effect.

#### Scenario: Extra cheese deducts cheese
- **WHEN** a dish with an "Extra cheese" option that consumes cheese is produced
- **THEN** the production entry for that dish deducts the additional cheese

#### Scenario: Non-consuming modifier has no stock effect
- **WHEN** a dish with a "No onions" option that consumes no ingredients is produced
- **THEN** the production entry deducts no additional ingredients

### Requirement: Kitchen tickets show modifiers
A kitchen ticket SHALL display, for each line, the dish and the modifier options
selected on that line.

#### Scenario: Ticket carries the modifiers
- **WHEN** an order with a modified line is fired to the kitchen
- **THEN** the ticket shows the dish name and its selected modifiers

### Requirement: Modifier definitions are immutable per version
Modifier groups and options attached to a recipe version SHALL NOT be repointed after
the version is saved; editing a modifier SHALL create a new recipe version, leaving
earlier versions and the order lines that reference them unchanged.

#### Scenario: Editing a modifier creates a new version
- **WHEN** a modifier option is edited after its recipe version was saved
- **THEN** a new recipe version is created and existing order lines keep the original
  snapshot
