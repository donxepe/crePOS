# crePOS User Guide

**Audience**: the cook and the owner who use crePOS, not the person maintaining it.
Everything below was run against a live server (`crepos serve`) on a `seed-demo`
database; the outputs quoted are the ones the app actually produced.

Feature spec: [`specs/001-dark-kitchen-management/spec.md`](../specs/001-dark-kitchen-management/spec.md) ·
API contract: [`contracts/http-api.md`](../specs/001-dark-kitchen-management/contracts/http-api.md) ·
Data rules: [`data-model.md`](../specs/001-dark-kitchen-management/data-model.md) ·
Runbook for the database file: [`backup.md`](backup.md)

Contents: [Run it](#1-run-it) · [Log in](#2-log-in) · [Stock](#3-stock) ·
[Recipes](#4-recipes) · [Production](#5-production) · [Sales](#6-sales) ·
[Reports](#7-reports) · [Why the numbers are exact](#8-why-the-numbers-are-exact) ·
[Refusals](#9-refusals-you-will-see) ·
[Endpoint reference](#10-endpoint-reference)

---

## 1. Run it

One Python process, one SQLite file, no external service.

```bash
mise install
mise run venv
mise run install

# the URL staff use, the currency and the session-signing key live in a per-environment
# config file, not in mise.toml (which is committed)
cat > mise.development.local.toml <<'MKFILE'
[env]
CREPOS_BASE_URL = "http://127.0.0.1:8000"   # the URL staff use, and the Origin the guard accepts
CREPOS_CURRENCY = "EUR"
CREPOS_SECRET_KEY = "<long random string — keep it out of the repo>"
MKFILE
# generate the key: python3 -c 'import secrets; print(secrets.token_hex(32))'

mise run crepos init --db kitchen.db      # schema + admin account (prompts for the password)
mise run crepos seed-demo                 # the demo ingredients and Crêpe Classique
mise run crepos serve                     # http://127.0.0.1:8000
```

`.miserc.toml` selects the `development` environment, so a bare `mise run crepos …`
loads `mise.development.local.toml` with no further flags; a different deployment uses
`mise -E <env>` and its own `mise.<env>.local.toml`. Nothing in that file is committed —
`.gitignore` keeps `mise.*.local.toml` out of the repo, so the signing key never lands
in version control.

`init` needs the database path and the admin password (prompted if `--password`
is omitted); `seed-demo` needs only the database path. `--db` overrides `CREPOS_DB`,
and both are idempotent — re-running reports what already exists instead of
duplicating it, and `init` never resets an existing account's password.

`serve` reads four variables from the environment — mise injects the three from
`mise.development.local.toml`. Three of them are required to start — the base URL,
the currency and the secret key — and `serve` refuses to start naming the one that is
missing and how to fix it. `CREPOS_DB` is optional and defaults to `kitchen.db`:

| variable | meaning |
|---|---|
| `CREPOS_DB` | the single SQLite file, default `kitchen.db` |
| `CREPOS_BASE_URL` | the URL staff use; also the `Origin` the guard accepts |
| `CREPOS_CURRENCY` | one 3-letter ISO code, fixed at setup — the app has no per-item currency |
| `CREPOS_SECRET_KEY` | a long random string that signs the session cookie; lives in `mise.development.local.toml`, which is gitignored |

A bad path fails just as loudly: `database path /nope/dir/x.db is not usable:
/nope/dir is not a directory; create it or point --db at an existing one`.

The pages:

| page | what it is for |
|---|---|
| `/` | dashboard: links to the four screens (no session required; the Backup status section below the links is a placeholder — the backup feature is not wired up yet) |
| `/signin` | the sign-in form; every other page sends you here when you are not signed in |
| `/stock` | balances, the low-stock badge, the add ingredient form, the record-a-movement and set-a-minimum cards, and the collapsed movement log; each ingredient's name links to its details page |
| `/ingredients/{id}` | one ingredient's details page: its full movement ledger (50 per page, with a "Load older movements" link), the balance, and the display-unit change form |
| `/recipes` | the dish catalog, the new-dish form, one dish's editor and version history |
| `/production` | log a run, see what previous runs took out of stock |
| `/reports` | dish costs and margins, the period summary, the value of the shelf |

---

## 2. Log in

Staff sign in from the app itself. Open any screen without a session — say
`http://127.0.0.1:8000/stock` — and the browser lands on `/signin`; type the login
name and password, submit, and you are on the screen you asked for. The header of a
signed-in page carries **Sign out**, which clears the session and returns you to
`/signin`. This form is the only place a password is entered.

`/signin` accepts `?next=<path>` — the screen to return to after a successful
sign-in, which is how the redirect above remembers where you were going. The value
must be an absolute path inside the app: no scheme, no host, and not `/signin`
itself. Anything else is ignored and you land on the dashboard, so a hand-written
`/stock?next=https://elsewhere.example` can never pull you out of the app.

The same session is created by the auth endpoint directly, so scripts and `curl`
work too — this is the API path:

```bash
curl -c cookies.txt -X POST http://127.0.0.1:8000/auth/login \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"login_name": "chef", "password": "kitchen-demo-password"}'
# → {"user":{"id":2,"login_name":"chef","display_name":"Chef"}}
```

(`init` created `admin` as user 1; `seed-demo` adds `chef` as user 2. The id is just
the order the accounts were made.)

That response sets the `crepos_session` cookie (`HttpOnly`, `SameSite=Lax`, `Secure`
when `CREPOS_BASE_URL` is `https`), which lasts 12 hours of inactivity and is
re-issued on every request that succeeds. `GET /auth/me` answers who is logged in;
`POST /auth/logout` clears the cookie. A wrong password is refused with one message,
`Login name or password is not recognised.`, and the sign-in page keeps the login
name you typed with the focus back on the password field.

How an unauthenticated request is answered depends on what it asked for: a browser
navigation asks for HTML and gets `303 See Other → /signin?next=<the path you asked
for>`; a script or `curl` that does not ask for HTML gets the JSON envelope
`{"error":{"code":"UNAUTHORIZED", ...}}` instead.

Two rules worth knowing when you call the API by hand:

- **Every page except the dashboard, and every endpoint except `/auth/login`, needs
  the session cookie** — including reads. Attribution is not optional: every
  movement, run and recipe save is recorded against the logged-in staff member.
- **State-changing requests (POST/PUT/PATCH/DELETE) must carry an `Origin` equal to
  `CREPOS_BASE_URL`.** Browsers send it automatically; `curl` does not, so a hand
  written POST is rejected `UNAUTHORIZED` before it reaches any route:
  `A state-changing POST request must carry an Origin matching http://127.0.0.1:8000`.

Accounts come from `crepos init --admin <name> --password <pw>` (prompted if
`--password` is omitted) and, for the demo, `crepos seed-demo` (`chef` /
`kitchen-demo-password` — change it for a real kitchen). There is no self-signup.

---

## 3. Stock

`GET /stock` is the one screen a manager opens: every ingredient's **balance, unit,
minimum and status badge**, with items below their minimum listed first and tinted.
Each ingredient's name is a link to its details page (`/ingredients/{id}`), where
its full ledger lives. Below the table and the entry cards the page carries the
**Movement log** — the newest 200 movements across the whole kitchen, newest first —
collapsed by default, so the overview opens on the table. The comparison against the
minimum is made by the server, so nobody does arithmetic.
On the freshly seeded demo the line reads `4 item(s) on file, 0 item(s) below
minimum`; the badge appears the moment an item drops under its minimum. Note the
comparison is strict — an item sitting exactly at its minimum is not flagged:
on a freshly seeded demo a 0.500 kg waste leaves butter at 1.500 kg, still at its
minimum, so it is not flagged. After the 30-plate run (butter 2.000 → 1.700 kg) a
0.500 kg waste leaves 1.200 kg, below the 1.500 minimum, and the badge appears.

### Add an ingredient

The shelf carries an **Add an ingredient** form — staff are not developers, so the
screen offers a form rather than a curl command. It posts to the same endpoint a
script uses, and the balance starts at `0.000`:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/ingredients \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name": "Dark Chocolate", "unit_of_measure": "kg", "min_stock_quantity": "0.5"}'
# → {"id":5,"name":"Dark Chocolate","unit_of_measure":"kg","quantity":"0.000",
#    "min_stock_quantity":"0.500","is_low_stock":true}
```

Supported units are `kg`, `L` and `pieces`; anything else is refused with the list.

### Edit the minimum

Every item on `/stock` has an **Edit minimum** toggle. It sends
`PATCH /api/ingredients/{id}` with `{min_stock_quantity}` — the reorder level, not a
stock movement: no balance changes and no movement is written, and the low-stock
badge and the "N item(s) below minimum" line follow the new minimum on the next
read (the comparison is still made by the server).

```bash
curl -b cookies.txt -X PATCH http://127.0.0.1:8000/api/ingredients/5 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"min_stock_quantity": "2.000"}'
# → the ingredient row: {"id":5,"name":"Dark Chocolate","unit_of_measure":"kg",
#    "quantity":"0.800","min_stock_quantity":"2.000","is_low_stock":true,
#    "display_unit":"kg","display_quantity":"0.800","display_min_stock_quantity":"2.000"}
```

### Change the display unit

On the ingredient's details page (`/ingredients/{id}`) there is a **Change display unit** form. An ingredient is
registered in one fixed unit (kg, L or pieces) that never changes — it is what
stock is stored and priced in — but you can choose a smaller unit to *show* its
quantities in: grams for a kg item, millilitres for an L item. This is rendering
only: the balance, the minimum and the movement history all print in the chosen
unit, and nothing stored changes.

The choice is bounded by the registered unit — a kg item can be shown in grams,
never in litres — and setting it back to the registered unit clears the
preference. The smaller unit always divides the stored value exactly, so
`0.800 kg` shows as `800 g` and `0.750 L` as `750 mL`.

```bash
curl -b cookies.txt -X PATCH http://127.0.0.1:8000/api/ingredients/5 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"display_unit": "g"}'
# → the ingredient row now shows: "display_unit":"g", "display_quantity":"800",
#    "display_min_stock_quantity":"2000" (the registered "quantity":"0.800 kg" is unchanged)
```

`PATCH /api/ingredients/{id}` edits `name`, `min_stock_quantity` and `display_unit` —
the unit of measure (`unit_of_measure`) is fixed for the ingredient's lifetime, because
balances are stored in that unit's minor units, and the balance itself moves only
through a receipt, waste or correction. `display_unit` is rendering-only: it changes
how the balance, minimum and history print, never what is stored.

### Record a movement

One **Record a movement** card on `/stock`: pick the ingredient and the kind, and
the card shows that kind's fields:

| form | fields | effect |
|---|---|---|
| Receipt | quantity, total cost for the delivery, supplier (optional) | adds stock; the unit cost is derived from the total (`total ÷ quantity`, rounded to a whole cent) and **this is how a price is recorded** |
| Waste | quantity, reason | subtracts stock; the reason is required |
| Correction | signed adjustment (`delta`), reason (optional) | adds or subtracts, never below zero |

The same three calls work from the API, so a script and the screen write the same row:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/ingredients/5/receipts \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"quantity": "0.800", "unit_cost": "5.00", "supplier": "Casa Oaxaca"}'
# → 201, the movement row itself: {"id":5,"type":"RECEIPT","quantity_signed":"0.800",
#    "unit_cost":"5.00","user":{"id":2,"login_name":"chef","display_name":"Chef"},
#    "created_at":"<the moment you booked it>","source_ref":"Casa Oaxaca","price_unknown":false}
```

All three post to the same endpoints an API client uses, and the page reloads and
re-reads from the database rather than adding the numbers up in the browser — what
you see is what was stored.

A receipt takes either `total_cost` (what you paid for the whole delivery) or
`unit_cost` (price per unit), never both. The kitchen always stores a *unit* cost:
when you send `total_cost` it is derived as `total_cost ÷ quantity`, rounded half-up
to a whole cent, so the figure that drives recipe costing is exact and consistent.

Prices: a receipt's unit cost becomes the ingredient's first price row, and later
receipts append a price row only when the cost differs. `POST
/api/ingredients/{id}/prices {unit_cost, effective_from?}` records a price without
moving stock (use it when the price changed but nothing arrived). A waste or
correction never sets a price — it snapshots the price in force at the moment it is
booked. Price history is append-only: `GET /api/ingredients/{id}/prices` lists it
newest-first, and nothing in the app edits or deletes a price.

### The ledger behind a balance

The balance **is** the sum of the movements — the API guarantees it (`quantity ==
Σ quantity_signed`; every balance row starts at 0.000 when the ingredient is created,
and every movement adds to it). The page shows that ledger in two places. The
**Movement log** under the entry cards prints the newest 200 movements across every
ingredient, newest first, collapsed until you expand it; each entry names its
ingredient (a link to that ingredient's details page), the type, the signed quantity
in the display unit, the price in force at entry (or `no price recorded`), who
entered it, the timestamp, and the source reference when one exists. An ingredient's
full ledger — every movement, not just the newest 200 — is on its details page, 50
per page with a **Load older movements** link. Nothing is dropped: the same rows a
script can page through:

```bash
curl -b cookies.txt 'http://127.0.0.1:8000/api/ingredients/1/movements?limit=2'
# page with a cursor: ?before=<id of the last row you saw>
```

Two refusals worth knowing:

- Wasting more than is on the shelf is a `409 INSUFFICIENT_STOCK`; a correction that
  would make the balance negative is a `400 VALIDATION_ERROR`. Both report the
  shortfall in the stored minor units (milligrams for kg, millilitres for L).
- A quantity finer than the unit can record is refused rather than rounded: `quantity
  '0.0005' kg is finer than the kitchen can record: quantities are stored to 3
  decimal places`. Same for money finer than a cent.

---

## 4. Recipes

`/recipes` is the catalog: one row per dish with its current version's batch size,
selling price, cost per batch, cost per plate and margin. `/recipes/{id}` is the
editor for one dish, with the whole version history underneath and the version in
force marked `current`.

**Saving never edits a version.** Every save — from the screen or from
`PUT /api/recipes/{id}` — appends version N+1 and repoints the dish to it. Older
versions keep their quantities and their prices, which is why a run logged last week
still reads the recipe as it was when the run happened. A version with no lines is
refused: `a recipe version needs at least one ingredient line`, and the same
ingredient — or the same nested dish — on two lines is refused with
`Flour appears on more than one line of this recipe; put its quantities on one line`.

**A recipe can take another recipe.** A line names either a stock ingredient or a dish
this one is built on: make a **Crepa base** of flour, milk and eggs, then a
**Morra básica** whose lines are "8 plates of Crepa base" plus strawberries and
nutella. The picker lists dishes under `Recipes (a dish this recipe is built on)`, each
labelled with what one plate of it costs today.

A nested dish is counted in **plates**, not in a stock unit, because a dish has no
balance of its own — you make it, you do not buy it. Its quantity is `quantity_per_batch`
plates, sent as `recipe_id` instead of `ingredient_id`:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/recipes -H 'origin: http://127.0.0.1:8000' \
  -H 'content-type: application/json' -d '{"name":"Morra básica","plates_per_batch":4,"selling_price":"6.00",
    "lines":[{"recipe_id":1,"quantity_per_batch":8},
              {"ingredient_id":5,"quantity_per_batch":"0.500"}]}'
```

Everything downstream expands the nesting: the dish's cost is the flour, milk and eggs
it is finally made of; `requirements` lists ingredients, never dishes; and logging a run
deducts leaf ingredients, so the shelf still reconciles with the movement ledger. An
ingredient reached twice — flour directly and inside the base — is one deduction, not two.

**A nested dish is snapshotted.** Saving Morra básica records the version of Crepa base
in force then, so rewriting the base afterwards does not reprice a Morra version that
already exists — the same guarantee a price change gives. Saving Morra again picks the
new base up.

**The nesting cannot hide a missing price.** FR-014 is checked over the whole expansion,
so a dish whose nested base uses an ingredient nobody has bought is refused naming that
ingredient, not the base. A nested dish must already be saved, and a line cannot name
both an ingredient and a recipe.

**An ingredient nobody has bought cannot be in a recipe.** The line picker labels
such items `no price recorded (FR-014)`, and saving is refused with
`MISSING_PRICE` naming every such ingredient. A refused save leaves nothing behind —
no dish, no version, no movement.

Costs and margins on the catalog are the current version at **today's** prices;
`GET /api/recipes/{id}/versions` costs each version at the prices in force when it
was saved, so butter going from 5.00 to 5.50 moves the catalog row but not version 1.

Before you log a run you can ask what it will take:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/recipes/1/requirements \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' -d '{"plates": 7}'
# → {"plates":7,"batches":0.35,"required":[{"ingredient_id":1,"quantity":"0.350"}, ...],
#    "estimated_cost":"0.72"}
```

Those quantities use the same round-up rule production uses, so the projection is
exactly what logging the run will deduct.

---

## 5. Production

`/production` is the run log a cook uses: pick the dish, type the plates, submit. The
form posts to `POST /api/production {recipe_id, plates}` — the same endpoint a script
uses, so the run goes through the same single check: **the stock is checked before a
single row is written.**

If the stock covers the run, the entry is created and one movement per ingredient is
booked, in one transaction:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/production \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"recipe_id": 1, "plates": 30}'
# → 201, "total_cost":"3.06", lines 1.500 kg flour @ 0.60 = 0.90, 0.600 L milk @ 0.90 = 0.54,
#    0.300 kg butter @ 5.00 = 1.50, 0.150 kg sugar @ 0.80 = 0.12
```

If it does not, the run is refused and **nothing changes** — no entry, no movement,
no balance:

```
409 {"error":{"code":"INSUFFICIENT_STOCK",
  "message":"Cannot log production: stock insufficient for 4 ingredients.",
  "details":[{"ingredient_id":1,"name":"Flour","available":"8.500","required":"10.000"}, ...]}}
```

Every short ingredient is named at once, not just the first, and the production page
prints each one with its unit ("Flour: needs 10.000 kg, only 8.500 kg on hand").

**The quantity is rounded up, never down.** A run takes
`ceil(quantity_per_batch × plates ÷ plates_per_batch)` of each ingredient. For a
recipe whose batch is 3 plates and takes 100 g of flour, one plate books **33334 mg**,
not 33333 mg — the third of a gram is never silently dropped. The 3 dp display renders
`"0.033"` either way, so the residue is only provable at the stored integer:

```bash
sqlite3 kitchen.db "select quantity_signed from stock_movement where type='PRODUCTION_USAGE' and source_ref='2';"   # -33334
sqlite3 kitchen.db "select quantity from ingredient_stock where ingredient_id=1;"                                  # 8466666
```

**A run pins its recipe version.** Logging always uses the version in force at that
moment; the entry stores which one it used, and saving a new version afterwards does
not repoint the older entry. Costs are frozen the same way: each line stores the unit
cost in force when the run was logged, so raising butter's price later changes the
recipe's cost, never a run that already happened.

The page prints the newest 20 runs and links the rest. To read the log with a window:

```bash
curl -b cookies.txt 'http://127.0.0.1:8000/api/production?from=<from>&to=<to>'   # e.g. a whole day: from=2026-11-25&to=2026-11-25
```

Bounds are inclusive and read as **whole UTC days**; `from=2026-11-22T14:00:00+02:00`
is accepted as an instant. An unreadable bound is refused, not ignored:
`from='Nov 2026' is not a date or a datetime: use from=2026-11-22 or
from=2026-11-22T14:00:00+02:00`. Leaving a bound empty leaves that side open.

---

## 6. Sales

`/sales` is the counter screen. Tap a dish to add one plate of it to the order,
tap again for another plate, tap other dishes, pick how the customer paid
(`CASH`, `CARD` or `TRANSFER`), and press **Record sale**. The running total on
the screen is a preview of the same arithmetic the server applies; the amount
actually charged is the snapshot of each dish's selling price at the moment you
record, printed from the database after the reload.

The form posts to `POST /api/sales` — the same endpoint a script uses:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/sales \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"lines": [{"recipe_id": 1, "plates": 2}, {"recipe_id": 2, "plates": 1}], "payment_method": "CARD"}'
# → 201, "total":"6.00" for 2 plates of Crêpe Classique (3.00 each) plus 1 plate of a 0.00-priced dish,
#   lines each carrying the pinned version, the snapshot unit price and the line total
```

Repeated taps on the same dish merge into one line with the plate counts summed,
so a receipt never lists the same dish twice. A dish with no saved version is
shown but disabled — a dish nobody has costed has no price to charge, and selling
it is refused naming the dish.

### Edit the pending order

Nothing is sent to the server until **Record sale** is pressed, so the order on
screen can be corrected while it waits:

- **±1 steppers on every line.** Each row of the order list carries a `−` and
  a `+` beside its plate count: `−` takes one plate off, `+` adds one, and
  **Amount to charge** recomputes at once. A decrease at 1 plate removes the
  line — there is no zero-plate row, and no control can reach a zero, negative
  or fractional count. Re-tapping a dish whose count you edited still merges
  into that one line, and editing never reorders the other lines.
- **Remove a line.** The `×` on each row drops exactly that dish; the
  remaining lines and the amount update immediately. Removing the last line
  returns the order to its empty state — "Nothing tapped yet — tap a dish
  above to start the order." — and recording an emptied order is still
  refused on screen, "Tap at least one dish before recording the sale.",
  with nothing sent.
- **Clear order.** The **Clear order** button below the order discards the
  whole pending order at once. It is the discard path a reload recovery made
  necessary: since a refresh now *restores* the order, clearing is the only
  way to throw it away.

**The order survives a reload.** The pending order — every edited count, every
removal, and the chosen payment method — is kept on the device and rebuilt
when the page loads again: an accidental refresh restores the edited order
exactly as left, and the form states it — "Your pending order was recovered —
the cart holds the order you left before the reload." Recovery covers the
page's lifetime: a recorded or cleared order is never restored, and closing
the browser tab ends it for good. A dish deleted while the order waits keeps
its line, and recording it is refused naming the dish.

**The order survives an expired session.** If the session expires while you
record, the refusal points at **Sign in again**; after signing in you land
back on `/sales` and the same restore brings the edited order back, exactly
as left. Recording then stores the edited order: the posted payload is the
same `{lines: [{recipe_id, plates}], payment_method}` a tapped order posts,
and the amount charged remains the server's price snapshot at the moment of
recording — editing never lets the screen dictate the price.

Every edit control is a native button: operable with the keyboard alone, and
labelled so a screen reader announces the dish and the action ("Decrease
plates of Crêpe Classique", "Remove Crêpe Classique from the order", "Clear
the whole order").

**A sale never touches stock.** Plates leave the shelf when they are *made*
(Production, §5); a sale is a revenue record. Recording a sale changes no balance
and writes no movement — the kitchen works from the printed ticket, and logging
production against it is the only deduction path.

**What was charged cannot move.** Each sale line stores the dish's selling price
in force at sale time, so raising a price later changes the *next* sale, never a
sale that already happened — the same guarantee production costs have.

### Print the kitchen ticket

Every sale in the recent list has a **print kitchen ticket** link. The ticket
(`/sales/{id}/ticket`) is a work order, not a bill: ticket number, time, and each
dish with its plate count — no money anywhere — so the kitchen can hang it up and
work from it. The **Print ticket** button opens the browser's print dialog; the
printed sheet carries no navigation.

### Reading the sales list

The page shows the newest 20 sales; the API reads them all, newest first, in an
optional UTC window exactly like the production log:

```bash
curl -b cookies.txt 'http://127.0.0.1:8000/api/sales?from=2026-12-05&to=2026-12-05'
curl -b cookies.txt 'http://127.0.0.1:8000/api/sales/7'   # one sale, for a reprint or a script
```

---

## 7. Reports

`/reports` replaces the spreadsheet. Three blocks, all read from the ledger:

1. **Dish costs** — the catalog table (batch size, selling price, cost per batch,
   cost per plate, margin per plate) at the prices in force now. A negative margin is
   printed in red: that dish loses money per plate.
2. **Period summary** — a `from`/`to` date form plus one-click **Last 7 days**,
   **Last 30 days** and **Whole ledger**. It lists production by dish, waste by item
   with its quantity and value, and the four movement totals
   (`received / produced / wasted / corrected`).
3. **Current stock value** — every item on the shelf with its unit cost and value,
   priced at the price in force today, plus the total.

Read through the API, the same payload is `GET /api/summaries/period?from&to`:

```bash
curl -b cookies.txt 'http://127.0.0.1:8000/api/summaries/period?from=<from>&to=<to>'   # the capture below used from=2026-11-17&to=2026-11-23
# → {"production_cost_by_dish":[{"dish":"Crêpe Classique","plates":30,"cost":"3.06"}],
#    "waste":{"quantity_by_item":[],"total_value":"0.00"},
#    "movement_totals":{"received":"24.40","produced":"3.06","wasted":"0.00","corrected":"0.00"},
#    "ending_stock_value":"22.19"}
```

The window and the figures are the capture from this guide's verification pass —
substitute your own window (and your own kitchen's numbers) when you run it. In the
capture, the window covers the seed receipts and the Dark Chocolate receipt
(`received 24.40`), the 30-plate run (`produced 3.06`) and a butter price of 5.50
in force (`ending_stock_value 22.19`).

Three things this page deliberately does:

- **History stays frozen.** The dish costs, the waste value and the four totals come
  from the snapshot each row was written with. Appending a new price row moves only
  `ending_stock_value`; every other figure in the window reads exactly the same.
- **Movement totals are money, not quantity.** 5 kg cannot be added to 3 L, so each
  total is the sum of the cents those movements were booked at, and they are unsigned:
  a −0.200 kg correction counts as stock that moved, not as negative stock.
- **Unpriced is not free.** A movement booked when the item had no price carries no
  value, so it contributes 0 to the totals. The page lists those rows as `unpriced`
  with their quantity and time, and the shelf shows such items as `no price recorded`
  instead of pretending they are worth nothing.

---

## 8. Why the numbers are exact

- **Money is integer cents; quantities are integers in the ingredient's minor unit**
  (kg → milligrams, L → millilitres, pieces → one piece). No float is ever computed.
- **Quantities round up**, so a deduction always covers the true share of a batch.
- **Money rounds half up to whole cents**, and totals sum already-rounded line values,
  never the raw products — two half-cent lines book 2 cents.
- **Display precision is fixed**: quantities 3 dp, money 2 dp. The rendered string is a
  rendering of the stored integer; the integer is authoritative, which is why a
  milligram of residue is visible only through `sqlite3`.

That is also why nothing is ever deleted: recipe versions, price rows, movements and
production entries are append-only. A mistake is fixed by a correction, not by
erasing the row that was wrong.

---

## 9. Refusals you will see

Every failure has the same shape, so a cook can act on it without reading the code:

```json
{"error": {"code": "...", "message": "...", "details": ["..."]}}
```

| code | status | when, and what to do |
|---|---|---|
| `UNAUTHORIZED` | 401 | no session cookie, or a POST/PUT/PATCH/DELETE without the matching `Origin` |
| `VALIDATION_ERROR` | 400 | a field is wrong: a quantity finer than 3 dp, money finer than a cent, `plates: 0`, an unknown unit, an empty recipe, a correction that would go negative |
| `NOT_FOUND` | 404 | the ingredient, recipe or run id does not exist |
| `MISSING_PRICE` | 400 | a recipe line names an ingredient nobody has bought — record a receipt or a price first (FR-014) |
| `INSUFFICIENT_STOCK` | 409 | the run or waste needs more than the shelf holds; `details` lists every short item with `available` and `required` |

A refused write changes nothing observable, by contract: the balances, the ledger and
the entry list read exactly the same before and after.

---

## 10. Endpoint reference

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/login` | start a session (`{login_name, password}`) |
| GET | `/auth/me` | the logged-in staff member |
| POST | `/auth/logout` | clear the cookie |
| GET | `/api/ingredients?low_stock=all\|true\|false` | balances, minima and the low-stock badge |
| POST | `/api/ingredients` | add an ingredient (`{name, unit_of_measure, min_stock_quantity?}`) |
| PATCH | `/api/ingredients/{id}` | rename or change the minimum |
| POST | `/api/ingredients/{id}/receipts` | record a delivery and its unit cost |
| POST | `/api/ingredients/{id}/waste` | record spoiled or thrown-away stock |
| POST | `/api/ingredients/{id}/corrections` | signed adjustment to a balance |
| GET | `/api/ingredients/{id}/movements?before&limit` | that item's ledger, newest first |
| POST | `/api/ingredients/{id}/prices` | record a new price without moving stock |
| GET | `/api/ingredients/{id}/prices` | price history, newest first |
| GET | `/api/recipes` | every dish with current cost and margin |
| POST | `/api/recipes` | create a dish at version 1 |
| PUT | `/api/recipes/{id}` | save — appends version N+1 |
| GET | `/api/recipes/{id}/versions` | every version, costed at its own date |
| POST | `/api/recipes/{id}/requirements` | projected quantities and cost for N plates |
| POST | `/api/production` | log a run |
| GET | `/api/production?from&to` | the log, newest first, in a UTC window |
| POST | `/api/sales` | record an order (`{lines: [{recipe_id, plates}], payment_method}`) |
| GET | `/api/sales?from&to` | the sales list, newest first, in a UTC window |
| GET | `/api/sales/{id}` | one recorded sale |
| GET | `/api/summaries/period?from&to` | the period report |

The five pages (`/stock`, `/recipes`, `/production`, `/sales`, `/reports`) read the
same endpoints, so the screen and the JSON never report two different numbers for
the same ledger.
