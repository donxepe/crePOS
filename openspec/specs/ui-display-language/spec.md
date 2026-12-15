# ui-display-language Specification

## Purpose

The render-side language of crePOS staff screens: how stored timestamps and
enum values reach a cook's eyes in kitchen language, which machine hooks stay
raw for clients and browsers, and the boundary that keeps server-computed
figures verbatim.

## Requirements

### Requirement: Staff screens render timestamps in kitchen language

Staff screens SHALL render stored timestamps at minute precision with the zone
named, and SHALL carry the machine-readable instant in a `<time>` element's
`datetime` attribute with an explicit offset. The JSON API's timestamp format
SHALL remain ISO-8601 with offset, unchanged.

#### Scenario: Page without JavaScript

- **WHEN** a staff screen prints a stored timestamp and runs no JavaScript
- **THEN** the text reads as `YYYY-MM-DD HH:MM UTC`, minute precision with the zone named

#### Scenario: Reader's own zone

- **WHEN** a browser in a non-UTC zone loads a staff screen carrying `<time datetime>` elements
- **THEN** each element re-renders in the reader's zone at minute precision with the zone named

#### Scenario: Unparseable stored value

- **WHEN** a stored timestamp cannot be parsed
- **THEN** the page prints it unchanged and the page does not fail

#### Scenario: API format is untouched

- **WHEN** a client reads a JSON endpoint
- **THEN** timestamps remain ISO-8601 with offset, exactly as stored

### Requirement: Enums render as kitchen words

Staff screens SHALL print order channels, order statuses, stock movement kinds
and payment methods in kitchen words. Stored values, API echoes and machine
hooks (data attributes, form control values) SHALL remain the stored names. A
stored value with no kitchen word SHALL print in a readable form of the stored
text; a page SHALL NOT fail over a label.

#### Scenario: Order header names its state and channel

- **WHEN** an order in state `accepted` from channel `whatsapp` is displayed
- **THEN** the header reads "Order #<n> — Accepted" and the meta line reads "WhatsApp"

#### Scenario: Movement log names the kind in words

- **WHEN** the stock movement log lists a movement of stored type `WASTE`
- **THEN** the log names it "Waste" while the row's machine hook still carries `WASTE`

#### Scenario: Payment choices read as words

- **WHEN** the settle form offers its payment methods
- **THEN** each radio shows a kitchen word while its value attribute remains the stored name

#### Scenario: Unknown value degrades readably

- **WHEN** a stored enum value has no kitchen word
- **THEN** the page prints a readable form of the stored text and does not fail

### Requirement: Figures stay verbatim

The display language applies to times, enums and labels only. Money and
quantity figures on staff screens SHALL print verbatim as the server computes
them, and a figure whose price is unknown SHALL say so in words, never as zero.

#### Scenario: Signed quantity as stored

- **WHEN** a movement row prints its quantity
- **THEN** the page shows the stored signed quantity with its unit, unchanged

#### Scenario: Unpriced movement says so

- **WHEN** a movement has no price recorded
- **THEN** the page prints "no price recorded" and the figure never appears as `0.00`

### Requirement: Staff-screen copy names the place and states truth

Instructions and empty states on staff screens SHALL name the screen where the
action happens, never an API endpoint. Placeholder text SHALL state the shipped
truth of the feature it describes.

#### Scenario: Empty stock points at the form

- **WHEN** a kitchen has no ingredients on file
- **THEN** the empty state points at the Stock page form that records the first ingredient

#### Scenario: Backup section states the shipped truth

- **WHEN** the dashboard describes backups
- **THEN** it states whether automatic backups are configured now, not a promise of a future feature