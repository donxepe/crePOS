# ingredient-minimum Specification

## Purpose

How the minimum reorder level is recorded and read from the app: it is edited
from the ingredient's page — the home of the ingredient's per-ingredient
properties — through the existing PATCH endpoint, takes effect immediately,
the stored figure is pre-filled and never recomputed, and the stock overview
keeps the read-only minimum, badge and reorder ordering it compares against.

## Requirements

### Requirement: A minimum is recorded from the ingredient's page
Managers SHALL be able to record an ingredient's minimum stock quantity from
that ingredient's page. The recorded minimum SHALL take effect immediately.
The page SHALL write through the existing PATCH endpoint only — no page-only
write route.

#### Scenario: Manager changes a minimum
- **WHEN** a manager records a new minimum for an ingredient
- **THEN** the new minimum is in force from the moment it is recorded, and the stock overview's badge and below-minimum count follow it on the next read

#### Scenario: A refused minimum changes nothing
- **WHEN** a manager submits a minimum the endpoint refuses
- **THEN** the page shows the endpoint's refusal and the stored minimum is unchanged

### Requirement: The form reflects the stored minimum
The ingredient's page SHALL pre-fill the minimum field with the stored minimum
in the ingredient's registered unit of measure, so the manager sees the value
they are changing. The page SHALL NOT compute or convert the figure.

#### Scenario: The stored minimum is shown on the form
- **GIVEN** an ingredient with a stored minimum
- **WHEN** its page is opened
- **THEN** the minimum field holds the stored minimum, labelled with the registered unit of measure

### Requirement: The stock overview keeps the read-only minimum surface
The stock overview SHALL keep showing every item's minimum, its low-stock
badge and the low-items-first ordering. It SHALL NOT carry a control that
changes a minimum; the ingredient's page is the minimum's edit surface.

#### Scenario: The overview still reports minima
- **WHEN** the stock overview is opened
- **THEN** each row shows its stored minimum and its server-computed status, with items below their minimum first

#### Scenario: The minimum is edited from the ingredient's page
- **GIVEN** a manager wants to change an item's minimum
- **WHEN** they open the stock overview
- **THEN** the overview offers no minimum-edit control; the item's name links to its page, where the minimum is recorded