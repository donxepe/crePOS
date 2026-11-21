# Changelog

User-visible changes, newest first (constitution: Definition of Done).

## Recipe editor and version history (`GET /recipes`, `GET /recipes/{id}`) (T030)

- `/recipes` lists every dish with its current version's batch size, selling price,
  cost per batch, cost per plate and margin, and carries the "New dish" form: name,
  plates per batch, price per plate and ingredient lines. Filling it in and saving
  creates version 1 — a dish reaches production from an empty catalog with no
  developer contact and no restart (SC-004).
- `/recipes/{id}` is the editor for one dish. Every save posts JSON to
  `PUT /api/recipes/{id}` — the same endpoint an API client uses — so the screen has
  no second write path (INV-1), and it appends version N+1 instead of editing the
  version in force (FR-007, INV-3). The page then re-reads the dish from the
  database, so the `current` badge is the server's `Recipe.current_version_id`, not
  what the browser just sent, and the history below lists every version newest first
  with the in-force one marked and the older ones still showing their own quantities.
- Each history row is costed at the prices in force on the date that version was
  saved, while the catalog row is costed at today's: butter going from 5.00 to 10.00
  /kg moves the catalog's cost per batch but not version 1's (research R4). Both
  figures come from `services/recipes.py::version_summary`, the renderer the recipe
  API uses, so the page and the JSON cannot disagree about the same dish (SC-002).
- The ingredient picker in each line prints the unit cost in force and says `no
  price recorded (FR-014)` for an ingredient nobody has bought yet, so the cook sees
  the missing price before the save is refused rather than after; a refused save
  names the ingredient and changes nothing.

## Recipe API: versions, costs and plate projections (`/api/recipes`) (T029)

- `GET /api/recipes` now lists every dish with its current version's
  `cost_per_batch`, `cost_per_plate` and `margin` computed from the prices in force
  right now, so raising butter's unit cost changes the per-plate figure in the same
  session (Scenario E: 2.04 / 0.11 / 2.89 after 5.00 → 5.50).
- `POST /api/recipes` creates a dish at version 1 and `PUT /api/recipes/{id}`
  appends version N+1 — a save never edits a version, so an entry logged against
  version 1 keeps version 1's quantities (FR-007, INV-3). A save refused with
  `MISSING_PRICE` leaves nothing behind: no recipe row, no version, no movement.
- `GET /api/recipes/{id}/versions` costs each version at its own `created_at`, not
  at today's price, and `POST /api/recipes/{id}/requirements {plates}` projects
  per-plate quantities with the same `ceil_quantity` round-up the production logger
  uses, so a projection is exactly what logging the batch will deduct (INV-6).
- All quantity and money fields in the request bodies are validated in one place
  (`api/parsing.py`, shared with the ingredient routes): a quantity finer than 3 dp
  or a money amount finer than 2 dp is refused by name, never silently rounded.

## Stock entry forms and ledger on `GET /stock` (T024)

- Each ingredient on the stock page now has three forms — receipt (quantity, unit
  cost, optional supplier), waste (quantity, reason) and correction (signed
  adjustment, optional reason) — that post JSON straight to
  `/api/ingredients/{id}/receipts|waste|corrections`. There is no page-only write
  route: every entry goes through `services/stock.py::apply_movement` exactly as
  an API client's request does, so the page inherits the same validation and the
  same rejection messages (INV-1, FR-002, FR-003).
- Under each form the page prints the item's movement ledger, newest first: the
  stored signed quantity, the price in force at entry (or `no price recorded`),
  the staff member who entered it and the stored ISO-8601 timestamp. Rows are
  built by the one `movement_row` renderer the POST response and
  `GET /api/ingredients/{id}/movements` use, so the ledger on screen and the ledger
  in the JSON are the same rows — nothing is re-derived or rounded for display
  (FR-003, FR-005).
- The newest 20 movements are shown and the rest are linked, never dropped: the
  summary line states the total movement count, and the sum of the printed
  quantities equals the balance above it (SC-002).

## Stock overview page (`GET /stock`)

- One screen now shows every ingredient's balance, unit of measure, minimum level
  and a `Low stock` / `Enough` badge — the comparison with the minimum is made by
  the server, so nobody has to do the arithmetic (SC-001, FR-004).
- Items below their minimum are listed first and tinted, so the reordering list is
  readable at a glance; the header line counts them (`4 item(s) on file, 1 item(s)
  below minimum`).
- The page renders the same rows the API returns: `api/ingredients.py` and
  `ui/stock.py` both build them from `services/stock.py::list_stock`, so a balance
  cannot read differently on the two (SC-002).
- `/stock` requires a staff session; anonymous requests get the `UNAUTHORIZED`
  envelope. `crePOS` dashboard links to it.
