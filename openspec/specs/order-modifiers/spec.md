# order-modifiers Specification

## Purpose

Lets a clerk record per-dish customizations — no onion, extra cheese, substitution X
for Y — as first-class entities of a shared customization catalog that dishes
reference, so a customization is never faked as a separate product and sales
reports and stock deductions stay correct.

## Requirements

### Requirement: Modifiers are catalog entities, not products
The system SHALL model modifiers as a shared customization catalog of option groups. Each dish SHALL
reference the groups it offers, and the options of those groups SHALL be offered for that dish. A
modifier option SHALL NOT be a standalone sellable recipe or product, and SHALL NOT appear as a dish
in sales.

#### Scenario: Modifier is attached, not a product
- **WHEN** a modifier group is attached to a dish through the shared catalog
- **THEN** its options are offered for that dish and do not appear as separate sellable dishes

#### Scenario: Dish without referenced groups offers no customizations
- **WHEN** a dish references no modifier groups
- **THEN** the order-intake picker shows no customization options for that dish

### Requirement: Modifier options carry a price delta
Each modifier option SHALL carry a price delta in whole cents on the catalog. An option with a zero
delta, such as "No onions" or a default milk, SHALL leave the price unchanged.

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

### Requirement: The customization catalog is managed by managers
Managers SHALL be able to create, edit, and hide modifier groups and options in the shared catalog. A
catalog change SHALL NOT require editing individual dishes to take effect.

#### Scenario: Manager adds an option to a referenced group
- **WHEN** a manager adds an option to a catalog group that dishes reference
- **THEN** every referencing dish offers the new option without further edits

### Requirement: Catalog entries are edited live
Editing a catalog entry SHALL apply to every dish that references it for new orders. An existing order
line SHALL keep its order-time snapshot regardless of later catalog edits.

#### Scenario: Editing a price affects new orders only
- **WHEN** a manager changes a catalog option's price delta
- **THEN** new orders use the new delta and existing order lines keep the delta snapshotted at order time

### Requirement: Catalog entries are hidden by soft-hide
Hiding a catalog group or option SHALL remove it from new orders while preserving its history. A hidden
entry SHALL NOT be deleted, and order lines that selected it SHALL keep their snapshots.

#### Scenario: Hiding an option removes it from new orders
- **WHEN** a manager hides a catalog option that dishes reference
- **THEN** new orders no longer offer that option and existing order lines keep their snapshots

### Requirement: Optional substitutions present an explicit default
When a dish offers an optional substitution, the order-intake picker SHALL present the default as an
explicit option with a zero delta. Selecting a paid alternative SHALL add its delta to the order at
intake.

#### Scenario: Default milk is an explicit option
- **WHEN** a beverage dish references a milk substitution group whose default is dairy at zero delta
- **THEN** the picker shows dairy as an explicit option alongside the paid alternatives

#### Scenario: Substituted milk adds a charge at intake
- **WHEN** an order line selects the almond-milk alternative in the milk group
- **THEN** the line records the substitution and its price delta
