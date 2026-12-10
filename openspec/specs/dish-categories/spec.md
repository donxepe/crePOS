# dish-categories Specification

## Purpose

Lets managers group dishes into categories so the order intake screen presents
them in ordered sections instead of one flat, hard-to-scan list.

## Requirements

### Requirement: Categories are managed by managers
Managers SHALL be able to create, rename, and reorder categories. Each category
SHALL have a unique name and a manager-chosen display order.

#### Scenario: Manager creates a category
- **WHEN** a manager creates a category with a new name
- **THEN** the category exists and is available to assign to dishes

#### Scenario: Duplicate name is refused
- **WHEN** a manager creates a category whose name is already used
- **THEN** the category is not created

#### Scenario: Manager reorders categories
- **WHEN** a manager changes a category's display order
- **THEN** the new display order is recorded

### Requirement: A dish belongs to at most one category
Each dish SHALL have at most one category; a dish SHALL be assignable to a
category or left uncategorized.

#### Scenario: Dish assigned to a category
- **WHEN** a dish is assigned to a category
- **THEN** the dish's category is that category

#### Scenario: Dish left uncategorized
- **WHEN** a dish is not assigned to any category
- **THEN** the dish has no category

### Requirement: Dishes are presented grouped by category
The order intake screen SHALL present dishes grouped by their category, in the
manager's display order, and SHALL present dishes with no category grouped
together after all categorized dishes.

#### Scenario: Categorized dishes appear in category sections
- **WHEN** the intake screen lists dishes that have categories
- **THEN** the dishes appear under their category's section, sections in display order

#### Scenario: Uncategorized dishes appear together last
- **WHEN** the intake screen lists dishes that have no category
- **THEN** those dishes appear together in one section after all categorized sections

### Requirement: A category cannot be retired while dishes reference it
Managers SHALL be able to retire a category. A category whose dishes still
reference it SHALL NOT be retired until those dishes are moved to another
category or left uncategorized.

#### Scenario: Retiring a referenced category is refused
- **WHEN** a manager retires a category that dishes still belong to
- **THEN** the category is not retired

#### Scenario: Retiring an empty category succeeds
- **WHEN** a manager retires a category that no dish belongs to
- **THEN** the category is retired

### Requirement: A retired category cannot be assigned to a dish
A retired category SHALL NOT be selectable when assigning a dish to a category.

#### Scenario: Assigning to a retired category is refused
- **WHEN** a dish is assigned to a category that is retired
- **THEN** the assignment is refused

### Requirement: The recipe catalog reports each dish's category
The recipe catalog SHALL report each dish's category, so a consumer can present
dishes grouped by category.

#### Scenario: Catalog entry carries the dish's category
- **WHEN** the recipe catalog is read
- **THEN** each dish's entry reports its category, or none when uncategorized