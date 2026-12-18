# crePOS User Guide

**Audience**: the cook and the owner who use crePOS, not the person maintaining it.
Everything below was run against a live server (`crepos serve`) on a `seed-demo`
database; the outputs quoted are the ones the app actually produced.

Feature spec: [`specs/001-dark-kitchen-management/spec.md`](../specs/001-dark-kitchen-management/spec.md) ·
API contract: [`contracts/http-api.md`](../specs/001-dark-kitchen-management/contracts/http-api.md) ·
Data rules: [`data-model.md`](../specs/001-dark-kitchen-management/data-model.md) ·
Runbook for the database file: [`backup.md`](backup.md) (the shipped restore runbook)

Contents: [Run it](#1-run-it) · [Log in](#2-log-in) · [Stock](#3-stock) ·
[Recipes](#4-recipes) · [The topping catalog](#5-the-topping-catalog) ·
[Dish categories](#6-dish-categories) · [Production](#7-production) ·
[Orders](#8-orders) · [Sales](#9-sales) · [Reports](#10-reports) ·
[Staff accounts](#11-staff-accounts) ·
[Why the numbers are exact](#12-why-the-numbers-are-exact) ·
[Refusals](#13-refusals-you-will-see) ·
[Endpoint reference](#14-endpoint-reference)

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

mise run crepos init --db kitchen.db      # schema + manager account (prompts for the password)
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
duplicating it, and `init` never changes an existing account's role or
password. The account `init` creates is a **manager** (§11).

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

Backups are optional and off by default. When `CREPOS_BACKUP_DIR` is set, the
app runs a scheduled snapshot cycle — verified before a copy counts, kept under
a 7-daily/4-weekly/12-monthly retention — at `CREPOS_BACKUP_CADENCE`
(`daily` default, `hourly`), and can mirror to one fixed rsync destination via
`CREPOS_OFFSITE`. The directory must exist and be writable at startup, and an
offsite destination requires `rsync` on the container's PATH; see
[`backup.md`](backup.md) for the full runbook.

The pages:

| page | what it is for |
|---|---|
| `/` | dashboard: links to the four screens (no session required; the Backup status section below the links shows the kitchen's real backup state — last good backup, next due, any failed/missed flag, and local-versus-offsite protection — or states that backups are not configured; see [`backup.md`](backup.md) for the restore runbook) |
| `/signin` | the sign-in form; every other page sends you here when you are not signed in |
| `/stock` | balances, the low-stock badge, the add ingredient form, the record-a-movement card, and the collapsed movement log; each ingredient's name links to its details page |
| `/ingredients/{id}` | one ingredient's details page: its full movement ledger (50 per page, with a "Load older movements" link), the balance, and the page's forms — record a price, change the display unit and edit the minimum |
| `/recipes` | the dish catalog, the new-dish form, one dish's editor, its topping-groups section, the category picker and version history |
| `/catalog` | the manager-only topping catalog: every group and its options, with create, rename, edit and soft-hide forms; hidden entries stay listed, badged |
| `/categories` | the manager-only categories screen: every category in display order — retired ones badged `retired` — with the dishes that reference each, and create, rename, reorder and retire forms |
| `/production` | log a run, see what previous runs took out of stock |
| `/orders` | the order intake screen: build and edit the open order in category sections, choose the channel, fire, cancel, comp and settle — the whole order lifecycle on one screen |
| `/sales` | the sales record: what the kitchen has charged, newest first, each sale with its total, its method and its kitchen ticket; the page records nothing |
| `/reports` | dish costs and margins, the period summary, the window's sales and revenue, the value of the shelf |
| `/staff` | the manager-only staff accounts screen: every account with its role, with role-change and password-reset forms; a clerk is refused in words, and the nav link is manager-only |

---

## 2. Log in

Staff sign in from the app itself. Open any screen without a session — say
`http://127.0.0.1:8000/stock` — and the browser lands on `/signin`; type the login
name and password, submit, and you are on the screen you asked for. The header of a
signed-in page carries **Sign out**, which clears the session and returns you to
`/signin`. This form is the only place you sign in with a password; the staff
page (§11) resets passwords for accounts that lost theirs, and no surface
ever echoes one back.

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
`--password` is omitted — the account it creates is a manager) and, for the
demo, `crepos seed-demo` (`chef` / `kitchen-demo-password` — a clerk; change
it for a real kitchen). There is no self-signup; accounts are managed in §11.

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

The minimum reorder level is a property of the ingredient, so it is recorded
from the ingredient's details page (`/ingredients/{id}`): its **Save minimum**
form takes the reorder level in the registered unit of measure and posts it
through `PATCH /api/ingredients/{id}` — the same call a script uses. The field
is pre-filled with the stored minimum as the row prints it; the page never
computes or converts the figure, and the label never follows the display-unit
preference.

A recorded minimum is in force immediately. It is not a stock movement: no
balance changes and no movement is written. Back on `/stock`, the low-stock
badge and the "N item(s) below minimum" count follow the new minimum on the
next read — the comparison is still made by the server — and the saved page
reloads with the new stored figure in the field. A minimum the endpoint refuses
— a negative quantity, say — shows the refusal in the form's status line and
changes nothing.

`/stock` keeps the read-only minimum surface: the Minimum column, the badge and
the low-items-first ordering stay, and the overview carries no control that
changes a minimum. The API PATCH remains for scripts:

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
receipts append a price row only when the cost differs. A price is also recorded
from the ingredient's details page: its **Record price** form takes the unit cost
per the registered unit and posts it through the same endpoint a script uses, and
the price is in force the moment it is recorded — the form carries no date,
because backdating and scheduling remain API-only. The page's price line shows
the result: `Price in force: 0.60 EUR per kg` for a priced ingredient, `Price in
force: no price recorded` for one nobody has priced — always per the registered
unit of measure, since the display preference changes quantities, never prices.
A price the endpoint refuses — money finer than a cent, say — shows the refusal
in the form's status line and appends no row. `POST /api/ingredients/{id}/prices
{unit_cost, effective_from?}` remains the API path for a backdated or scheduled
price, and records a price without moving stock (use it when the price changed
but nothing arrived); without `effective_from` the server stamps the moment of
recording, which is why the page's price takes effect immediately. A waste or
correction never sets a price — it snapshots the price in force at the moment it
is booked. Price history is append-only: `GET /api/ingredients/{id}/prices`
lists it newest-first, and nothing in the app edits or deletes a price.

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

**A recipe references customization groups.** The groups and their options live
in a shared catalog — defined once, globally, on the catalog screen (§5) and its
manager endpoints (§14) — and a dish references the groups it offers through the
recipe-level join. A save carries `modifier_groups`, the catalog group ids the dish
references, and upserts them into the join in place: an id the dish does not
reference yet is attached, one it already references is left alone, and a save
never strips a reference, so editing a recipe's price or lines can never carry
its toppings away. The save itself appends a version for its price and lines;
it writes no modifier definitions of its own — the inline `modifiers` payload
of earlier changes is refused by name.

```bash
curl -b cookies.txt -X PUT http://127.0.0.1:8000/api/recipes/1 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"plates_per_batch": 20, "selling_price": "3.00", "lines": [...],
       "modifier_groups": [1]}'
```

Attach and detach have their own endpoints too (§14). The option ids an order
line selects (§8) are the dish's referenced, visible options — the same set the
intake picker renders from — and are not listed by any endpoint yet; a script
reads them from the database:

```bash
sqlite3 kitchen.db "select id, name, price_delta_cents, is_substitution from modifier_option;"
# → 1|Banana|1200|0
#   2|Whipped cream|750|0
#   3|Dairy|0|0
#   4|Almond milk for dairy|25|1
```

**The recipe page attaches a group.** `/recipes/{id}` carries a **Topping
groups** section below the editor: every catalog group in name order — hidden
entries included, badged `hidden` — with its visible option count and whether
this dish references it, and one toggle per group. **Add Milk to this dish**
posts the reference endpoint (§14), the page reloads and re-reads the dish, and
the control becomes **Remove Milk from this dish**; the intake picker offers
the group's visible options for new orders from that moment (§8), and removing
the group takes them away. Any signed-in staff may toggle — the gate is the
recipe save's own — while the groups and their options stay manager territory
(§5). A hidden group stays listed, badged, and offers nothing to new orders.

---

## 5. The topping catalog

`/catalog` is where the manager curates the shared topping catalog: the groups
dishes reference and their options — toppings, customizations and milk
substitutions alike — defined once, globally (§4), so a dish offers them without
carrying a copy. The **Catalog** link in the nav is manager-only, and the screen
is manager territory end to end: a clerk is never offered the link, and opening
`/catalog` directly gets a page that states the refusal in words and links back,
printing no figures:

```
Managing the customization catalog requires a manager — your account is a clerk.
The topping and substitution groups dishes offer are curated by managers alone;
ask a manager to create, edit or hide a group or option.
```

The manager is the `admin` account `init` created — a manager from the start
(§11). A kitchen initialized before the staff-accounts change may hold a
clerk `admin`; `crepos staff set-role` recovers it from the host (§11).

The screen lists every group in name order, **hidden entries included, badged
`hidden`**: the dishes that reference the group ("Referenced by Crêpe Classique"
or "No dish references this group yet"), and each option with its name, its
signed price delta (`+0.00`, `+12.00`), its `substitution` marker and what it
consumes. Every edit is labelled as applying live to every referencing dish for
new orders — the catalog is the source of truth, not a copy per dish — and every
control is a form posting to the manager endpoints (§14), so the screen and a
script write the same rows.

**Create a group.** The **New group** form at the bottom of the screen, or
`POST /api/modifier-groups {name}`. Group names are unique among catalog groups;
a duplicate is refused:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Toppings"}'
# → 201, the group row: {"id":1,"name":"Toppings","hidden":false,"options":[]}
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Toppings"}'
# → {"error":{"code":"VALIDATION_ERROR",
#    "message":"a modifier group named 'Toppings' already exists","details":[]}}
```

**Add options.** Each group's option form takes the name, the price delta in
whole cents — the form labels it "Price delta (cents)" — and the Substitution
check. A delta finer than a cent is the request's mistake, not something to
round away. Toppings gets its two:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups/1/options \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Banana","price_delta_cents":1000}'
# → 201, the option row: {"id":1,"name":"Banana","price_delta":"10.00",
#    "is_substitution":false,"hidden":false,"ingredients":[]}
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups/1/options \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Whipped cream","price_delta_cents":750}'
# → 201, {"id":2,"name":"Whipped cream","price_delta":"7.50",
#    "is_substitution":false,"hidden":false,"ingredients":[]}
```

**Rename a group.** The Milk group was created as `Milk options` and renamed
once the name settled; every referencing dish sees the new name for new orders:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Milk options"}'
# → 201, {"id":2,"name":"Milk options","hidden":false,"options":[]}
curl -b manager-cookies.txt -X PATCH http://127.0.0.1:8000/api/modifier-groups/2 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Milk"}'
# → 200, the group row with the new name: {"id":2,"name":"Milk",
#    "hidden":false,"options":[]}
```

**Add the substitution options.** Milk is the substitution story: **Dairy** at
+0.00 is the explicit default the picker shows, and the paid alternatives carry
the substitution marker:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups/2/options \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Dairy","price_delta_cents":0}'
# → 201, the option row: {"id":3,"name":"Dairy","price_delta":"0.00",
#    "is_substitution":false,"hidden":false,"ingredients":[]}
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups/2/options \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Almond milk for dairy","price_delta_cents":25,"is_substitution":true}'
# → 201, {"id":4,"name":"Almond milk for dairy","price_delta":"0.25",
#    "is_substitution":true,"hidden":false,"ingredients":[]}
```

**A dish offers a group by referencing it** (§4). The screen then names the dish
under the group — "Referenced by Crêpe Classique" — and every edit below reaches
it for new orders without any dish edit:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/recipes/1/modifier-groups \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"modifier_group_id":1}'
# → 201, {"recipe_id":1,"modifier_groups":[{"id":1,"name":"Toppings","hidden":false}]}
```

**Edit an option in place.** Banana moves to +12.00, and Crêpe Classique offers
the new delta for new orders with no dish edit. On the screen, **Save option**
edits the name, delta and Substitution check in place; the check always rides
the save, so unticking it clears the marker. Over the API an absent field is
left untouched — send `is_substitution: false` to clear the marker, `true` to
mark again:

```bash
curl -b manager-cookies.txt -X PATCH http://127.0.0.1:8000/api/modifier-groups/1/options/1 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Banana","price_delta_cents":1200}'
# → 200, {"id":1,"name":"Banana","price_delta":"12.00","is_substitution":false,
#    "hidden":false,"ingredients":[]}
curl -b manager-cookies.txt -X PATCH http://127.0.0.1:8000/api/modifier-groups/2/options/4 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"is_substitution":false}'
# → 200, {"id":4,"name":"Almond milk for dairy","price_delta":"0.25",
#    "is_substitution":false,"hidden":false,"ingredients":[]}
```

**Hide is soft — nothing is deleted.** Hiding drops the entry from new orders on
every referencing dish; the row stays, recorded lines keep their snapshots, and
hiding twice is still hidden. Whipped cream goes:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups/1/options/2/hide \
  -H 'origin: http://127.0.0.1:8000'
# → 200, {"id":2,"name":"Whipped cream","price_delta":"7.50",
#    "is_substitution":false,"hidden":true,"ingredients":[]}
```

The picker drops it — an intake still carrying the hidden option is refused, so
the clerk re-loads and re-picks (§8):

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"channel":"counter","lines":[{"recipe_id":1,"plates":1,"modifiers":[2]}]}'
# → {"error":{"code":"NOT_FOUND",
#    "message":"line 1 selects modifier option 2 (Whipped cream), which recipe 1
#    does not offer — a line can only select the options of the groups its dish
#    references","details":[]}}
```

The row stays in the database, and the screen keeps it listed, badged `hidden`,
with the Hide control gone for it:

```bash
sqlite3 kitchen.db "select id, name, hidden from modifier_option;"
# → 1|Banana|0
#   2|Whipped cream|1
#   3|Dairy|0
#   4|Almond milk for dairy|0
```

A whole group hides the same way — the Milk group, badged hidden, keeps Dairy
and Almond listed under it:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups/2/hide \
  -H 'origin: http://127.0.0.1:8000'
# → 200, the group row "hidden":true — its options listed with it
```

**A clerk is refused.** Every endpoint above is manager-gated, and the screen's
own gate states the refusal a script gets:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/modifier-groups \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Secret menu"}'
# → {"error":{"code":"VALIDATION_ERROR",
#    "message":"managing the customization catalog requires a manager — user 2
#    is a clerk","details":[]}}
```

One thing the screen does not manage: what an option consumes. The `ingredients`
rows are API-only (§14) — the listing shows them when set, and the screen's
option forms edit the name, delta and substitution marker only.

---

## 6. Dish categories

`/categories` is where the manager curates the dish categories — the sections
the order intake screen groups dishes into (§8). A category is defined once,
globally, like a topping group (§5): the name and display order live here, and
a dish references one category or stays uncategorized. Categories surface on
the intake grid only — the production picker, the recipe list and the reports
are unchanged. The screen is manager territory end to end: the **Categories**
link in the nav is manager-only, and a clerk opening `/categories` directly
gets a page that states the refusal in words and links back, printing no
figures:

```
Managing the dish categories requires a manager — your account is a clerk.
The sections dishes group into are curated by managers alone; ask a manager
to create, rename, reorder or retire a category.
```

The manager is the same `admin` account `init` created — a manager from the
start (§11). The screen lists every category in the
manager's display order — **retired ones included, badged `retired`** — each
with the dishes that reference it ("Referenced by Café con Leche" or "No dish
references this category yet"), so the screen names what a retirement will
reach before the manager attempts it. Every control is a form posting to the
manager endpoints (§14), so the screen and a script write the same rows.

**Create a category.** The **New category** form at the bottom of the screen,
or `POST /api/categories {name}`. Names are unique; a duplicate is refused,
and a new category appends at the end of the display order — the curated order
starts as the creation order:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/categories \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Postres"}'
# → 201, the category row: {"id":1,"name":"Postres","sort_order":1,"hidden":false}
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/categories \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Postres"}'
# → {"error":{"code":"VALIDATION_ERROR",
#    "message":"a category named 'Postres' already exists","details":[]}}
```

**Rename and reorder.** One PATCH carries the new `name`, the new `sort_order`,
or both — the display order is the stored `sort_order`, so the page re-renders
in the new order after the write, and the intake grid follows (§8). Renaming
to the category's own name is not a collision; renaming onto another
category's name is refused. A PATCH with neither field is refused:
`editing a category needs a name, a sort_order, or both`.

```bash
curl -b manager-cookies.txt -X PATCH http://127.0.0.1:8000/api/categories/2 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Bebidas"}'
# → 200, the category row with the new name: {"id":2,"name":"Bebidas",
#    "sort_order":2,"hidden":false}
curl -b manager-cookies.txt -X PATCH http://127.0.0.1:8000/api/categories/2 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Postres"}'
# → {"error":{"code":"VALIDATION_ERROR",
#    "message":"another category is already named 'Postres'","details":[]}}
curl -b manager-cookies.txt -X PATCH http://127.0.0.1:8000/api/categories/1 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"sort_order":9}'
# → 200, {"id":1,"name":"Postres","sort_order":9,"hidden":false} — Postres now
#    displays after Bebidas; the intake grid re-orders with it
```

**A dish carries its category on the save.** Both recipe forms — the new-dish
form and the editor (§4) — carry a **category picker**: "Uncategorized" first,
then every non-retired category in display order, the dish's current category
selected. The save carries `category_id`; the empty choice posts as an
explicit `null`, which moves the dish out of its category — the path the
guarded retire needs below:

```bash
curl -b manager-cookies.txt -X PUT http://127.0.0.1:8000/api/recipes/1 \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"plates_per_batch": 20, "selling_price": "3.00", "lines": [...],
       "category_id": 1}'
# → 200, the version row: {"recipe_id":1,"version":2,...} — the save appends a
#    version like any other (§4); the category lives on the dish, not the version
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/recipes \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Café con Leche","plates_per_batch":10,"selling_price":"2.50",
       "lines":[{"ingredient_id":2,"quantity_per_batch":"0.500"}],
       "category_id":2}'
# → 201, the dish row with its category: {"id":2,"name":"Café con Leche",
#    "category":{"id":2,"name":"Bebidas","sort_order":2},"version":1,...}
```

**The catalog reports each dish's category.** Every `GET /api/recipes` row
carries the additive `category` key — the live category row
`{id, name, sort_order}`, or `null` when uncategorized — so a consumer presents
dishes grouped without a second read. The key reads the category's live row,
never a snapshot, so a rename reaches the catalog at once:

```bash
curl -b manager-cookies.txt http://127.0.0.1:8000/api/recipes \
  | jq '.[] | select(.name == "Crêpe Classique") | {name, category}'
# → {"name":"Crêpe Classique","category":{"id":1,"name":"Postres","sort_order":1}}
```

**Clerks see the sections on intake.** The order intake screen (§8) presents
the dish grid in per-category sections: one section per category that has
dishes, in the manager's display order, dishes inside a section keeping the
catalog's name order. The uncategorized dishes land together in one trailing
section titled **Uncategorized** — a section that exists exactly when
uncategorized dishes do — and a category with no dishes renders no section at
all. On the verification run the manager had reordered Postres behind Bebidas
(`sort_order` 9), so the intake opened with:

```
Bebidas
  Café con Leche — 2.50 EUR / plate
Postres
  Crêpe Classique — 3.00 EUR / plate
```

The card mechanics are unchanged (§8): one radio card per dish, the first dish
with a saved version checked on load, the version-less dish's disabled card
inside its category's section, and the **Add a line** form renders the same
sections as the start form. When the manager moved Crêpe Classique out of
Postres, the same screen moved the dish into the trailing section — Bebidas
first, then **Uncategorized** holding Crêpe Classique — with nothing else
changing.

**Retirement is guarded.** `POST /api/categories/{id}/hide` retires a
category: the row stays, badged `retired`, and the retired category is never
offered in a dish's picker. But a category a dish still references is refused
until those dishes are moved — through the recipe forms' picker, to another
category or to "Uncategorized":

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/categories/1/hide \
  -H 'origin: http://127.0.0.1:8000'
# → {"error":{"code":"VALIDATION_ERROR",
#    "message":"category 1 is still referenced by 1 dish(es); move them to
#    another category or leave them uncategorized before retiring it","details":[]}}
```

Move the dish out (`category_id: null`) and the same call retires it — hiding
twice is still hidden:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/categories/1/hide \
  -H 'origin: http://127.0.0.1:8000'
# → 200, {"id":1,"name":"Postres","sort_order":9,"hidden":true}
```

A retired category is not assignable — a save still carrying its id is refused:
`category 1 is retired and cannot be assigned to a dish`.

**A clerk is refused.** Every endpoint above is manager-gated, and the screen's
own gate states the refusal a script gets:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/categories \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"name":"Secret menu"}'
# → {"error":{"code":"VALIDATION_ERROR",
#    "message":"managing the dish categories requires a manager — user 2
#    is a clerk","details":[]}}
```

---

## 7. Production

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

## 8. Orders

`/orders` is where an order is born and where it dies. The intake screen shows
the clerk's order in progress — the newest one they hold that has not settled,
been cancelled or been closed — or the **Start an order** form when they hold
none: a channel to choose, a dish to tap, a plate count. One screen carries the whole
lifecycle: build, edit, fire, cancel, comp, settle, and the screen names the
order's next step ("Accept the order", "Fire to the kitchen", "Mark ready",
"Hand off to the customer") and offers cancel, comp and settle when the state
allows them. Every control is a form posting to the endpoint an API client
uses, and every figure it prints — the lines, the charged total, the status —
is re-read from the database after each write, so the screen and the JSON
never report two different orders.

### The three channels

An order names the channel it arrived on — `whatsapp`, `uber_eats` or
`counter` — and the channel is not just a label: it decides how the order is
paid at settlement. On the screen, the three channels are visible choices on
the start form — nothing checked until one is tapped, and the form refuses to
submit until then, naming what is missing: `Fill in channel.`. An unknown
channel is refused at intake, before anything is written:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"channel": "telegram", "lines": [{"recipe_id": 1, "plates": 1}]}'
# → {"error":{"code":"VALIDATION_ERROR",
#    "message":"channel 'telegram' is not an order channel crePOS records;
#    choose one of whatsapp, uber_eats, counter","details":[]}}
```

An order with no dish lines is not an order — `lines must be a non-empty list
of {recipe_id, plates} objects — an order with no dish lines is not an order`
— and neither is a line below one plate: `line 1 plates must be >= 1, got 0`.
A refused intake stores nothing.

A valid intake starts the order in `received` and pins the recipe version and
the unit price in force at that moment — the same guarantee a production run
gets:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"channel": "whatsapp", "lines": [{"recipe_id": 1, "plates": 2}]}'
# → 201, the order row: {"id":1,"channel":"whatsapp","status":"received",
#    "charged_total":"6.00","lines":[{"recipe_name":"Crêpe Classique",
#    "version":1,"plates":2,"unit_price":"3.00","line_total":"6.00",
#    "modifiers":[]}],"events":[]}
```

### Building the open order

While the order is open its lines grow and shrink, and every write answers the
whole order row with its recomputed charged total:

- **Add a line.** `POST /api/orders/{id}/lines {recipe_id, plates, modifiers?}`
  — the new line pins the recipe version in force now.
- **Adjust a count.** `PATCH /api/orders/{id}/lines/{line_id} {plates}` — the
  line keeps the price snapshot it was recorded with; the total recomputes.
- **Remove a line.** `DELETE /api/orders/{id}/lines/{line_id}` drops exactly
  that dish, and may take the order down to its last line and below — an open
  order is work in progress, and the empty-order rule is intake's.

A line can carry **modifier selections** — the option ids the dish's referenced
groups offer (§4) — and each selected option's delta joins the line's total:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders/1/lines \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"recipe_id": 1, "plates": 1, "modifiers": [1, 2]}'
# → 201, the order row with the new line: {"id":2,"plates":1,"unit_price":"3.00",
#    "line_total":"3.50","modifiers":[{"name":"No onions","group":"Customizations",
#    "price_delta":"0.00","is_substitution":false},
#    {"name":"Extra cheese","group":"Customizations","price_delta":"0.50",
#    "is_substitution":false}]} — 3.00 plus the Extra cheese delta
```

A selection is a choice, not a quantity: the same option twice on one line is
refused — `the added line selects modifier option 2 (Extra cheese) more than
once — a selection is a choice, not a quantity` — an unknown option is a
`404 NOT_FOUND` naming it (`modifier option 999 does not exist`), and an option
the dish does not offer is refused the same way:
`the added line selects modifier option 3 (No onions), which recipe 1 does not
offer — a line can only select the options of the groups its dish references`.

### The topping picker

The screen offers toppings where the order is built, and the dish is chosen by
tapping its card. The dishes stand as a grid of cards on both the **Start an
order** form and the **Add a line** form — one card per dish, each carrying the
dish's name, its price, and the plate unit: `Crêpe Classique — 3.00 EUR / plate`.
The first dish with a saved version is checked on load; a dish with no
saved version has no price to charge, so its card is disabled and states the
reason — `no saved version yet; save a version on the recipe page` — and the
dish cannot be tapped. Tap a card and the dish is selected: a dish that carries
a modifier group shows its toppings below the cards — one checkbox per option,
labelled with its name and its price delta, the group's name as the legend.
Every figure is server-rendered like the rest of the page, and a dish without
a toppings group shows no block at all. Set the plate count and confirm —
**Start the order**, or **Add line** on an open order — and the page reloads
to re-read the order from the database.

The checked options ride the line's `modifiers` — the selections the previous
section prices and validates — so a topping-bearing line prices per plate,
delta included:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"channel": "counter", "lines": [{"recipe_id": 2, "plates": 1, "modifiers": [1, 3]}]}'
# → 201, the order row: {"id":1,"charged_total":"21.50","lines":[{"id":1,
#    "recipe_name":"Crêpe Constructible","version":1,"plates":1,
#    "unit_price":"4.00","line_total":"21.50","modifiers":[
#    {"name":"Banana","group":"Toppings","price_delta":"10.00",
#    "is_substitution":false},
#    {"name":"Whipped cream","group":"Toppings","price_delta":"7.50",
#    "is_substitution":false}]}]} — 4.00 plus the two checked deltas
```

Tapping a different card swaps the topping blocks: the previous dish's toppings
hide and uncheck, so a check never rides a line for a dish that does not own
it — toppings belong to the dish, not to the order.

Two edges, both the API's own. A line already added keeps its toppings as
recorded, because line editing stays plates-only — correct a topping by
removing the line and re-adding it inside the edit window. And the catalog can
move between page load and submit: hiding an option or detaching its group
drops it from the dish's offerings, and a line still carrying it is refused —

```
the added line selects modifier option 1 (Banana), which recipe 2 does not
offer — a line can only select the options of the groups its dish references
```

— so the clerk re-loads and re-picks. There is no cap in the picker: the
menu's "at most five" stays a convention the toppings group holds. The kitchen
ticket prints the toppings like any other selection.

**Ordering with a milk substitution.** A dish that references the Milk group
shows it as a second block beside the toppings — the group's name as the
legend, **Dairy (+0.00)** the explicit default the picker presents, and the
paid alternative beside it, **Almond milk for dairy (+0.25)**. Checking the
alternative adds its delta to the line at intake, and the line records the
substitution — the same intake above, the checked ids riding `modifiers`
(here Banana and the almond milk, the option ids §4's dump lists):

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"channel": "counter", "lines": [{"recipe_id": 1, "plates": 1, "modifiers": [1, 4]}]}'
# → 201, the order row: {"channel":"counter","status":"received",
#    "charged_total":"15.25","lines":[{"recipe_name":"Crêpe Classique",
#    "version":1,"plates":1,"unit_price":"3.00","line_total":"15.25",
#    "modifiers":[{"modifier_option_id":1,"name":"Banana","group":"Toppings",
#    "price_delta":"12.00","is_substitution":false},
#    {"modifier_option_id":4,"name":"Almond milk for dairy","group":"Milk",
#    "price_delta":"0.25","is_substitution":true}]}],"events":[]}
#    — 3.00 plus the two checked deltas
```

The dairy default is a choice like any other: the same intake with
`"modifiers": [3]` charges the dish's price unchanged — `"charged_total":
"3.00"`, the line recording Dairy at +0.00 — so the alternative is always the
deliberate pick. The fired ticket prints the substitution like any other
selection — `1 plate(s) of Crêpe Classique (Banana, Almond milk for dairy)`,
no money on it — and the line keeps its order-time snapshot: a later catalog
edit reaches new orders only (§5), never this one (§9).

### The forward path

An order moves one state at a time along

```
received → accepted → fired → ready → handed_off → paid → closed
```

Every move appends an event naming who made it, and a skipped state is
refused:

```
order 1 is accepted; from there the only allowed move is to fired — an order
moves one state at a time along received → accepted → fired → ready →
handed_off → paid → closed, so handed_off is refused
```

Two destinations are not transitions at all: `paid` is reached by settling and
`cancelled` by cancelling, because both carry more than a move does — the
payment method and the sale on one side, the reason and the permission gate on
the other — and transitioning to either is refused with that explanation.

Firing is the moment the kitchen takes over, and it freezes the order: dish
lines can only be edited while the order is `received` or `accepted`, and a
line edited after firing is refused —

```
order 1 is fired; its dish lines can only be edited while the order is
received or accepted — once fired, only a manager can comp or cancel it
```

### The kitchen ticket

`/orders/{id}/ticket` is the work order the kitchen hangs up: ticket number,
time, and each dish with its plate count and its selected modifiers — no money
anywhere. It is a plain read of the order's recorded lines, so it cannot show
a dish or a customization the order did not record, and the intake screen
links it. The fired modified order of the verification run prints both dish
lines with their selections — the capture counts `2 Crêpe Classique`,
`1 Extra cheese` and `1 No onions` in the ticket's HTML.

### A linked production run

A run logged against the order's line — `POST /api/production {recipe_id,
plates, order_line_id}` — deducts the selected options' extra ingredients
along with the dish's own. The **Extra cheese** line above, logged as two
plates, books its cheese too:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/production \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"recipe_id": 1, "plates": 2, "order_line_id": 2}'
# → 201, the entry with "order_line_id":2 and its Cheese line:
#    {"name":"Cheese","quantity_used":"0.005","unit_cost":"8.00","line_cost":"0.04"}
```

A run not linked to an order line is a plain batch run, unchanged (§7).

### Cancel, with its role gate

Cancellation carries a required reason, and the reason is who may give it: a
clerk before the order is fired, a manager from firing up to ready, and never
at or after hand-off — the order is the customer's then. Each cancellation
appends an event naming the actor, the transition and the reason:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders/2/cancel \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"reason": "customer changed their mind"}'
# → the order row, "status":"cancelled", with its event: actor chef,
#    "from_status":"received","to_status":"cancelled",
#    "reason":"customer changed their mind"
```

A clerk trying to cancel a fired order is refused — `order 3 is fired; a clerk
can cancel only before the order is fired — cancelling at or after fired
requires a manager` — and the manager's own cancellation, from the manager's
session, records the same way: actor `admin`, `fired → cancelled`, reason
`kitchen is behind; manager cancelled`. A cancellation without a reason is
refused naming the field.

### Comp, the manager's recorded gesture

A comp is a manager's operation on an unpaid order, and it never mutates a
line: it appends an event carrying the comped scope — one line or the whole
order — and the amount, and the charged total drops by it. A clerk is refused
(`comping an order requires a manager — user 2 is a clerk`), a comp without a
reason is refused naming the field, and an order with nothing left to comp is
refused too: `order 4 has no charge left to comp — its charged total is
already zero`. The manager, signed in as themselves, comps the one line of a
fired order:

```bash
curl -b manager-cookies.txt -X POST http://127.0.0.1:8000/api/orders/4/comp \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"reason": "loyalty gesture", "order_line_id": 5}'
# → the order row with "charged_total":"0.00" and its event: actor admin,
#    "reason":"loyalty gesture","comp_order_line_id":5,"comp_amount":"6.00"
```

A comped line is frozen like a fired order's lines, and the screen hides the
comp control once its scope is already comped.

### Settlement follows the channel

Settling is the move to `paid`, made from `handed_off` — an order that has not
been handed off cannot be paid — and it writes the order's **Sale**, the
revenue record, with the charged total and the channel's method. whatsapp and
counter settle with a choice of `CASH`, `CARD` or `TRANSFER`; settle without
one and the refusal names them: `a whatsapp settlement requires a payment
method — choose one of CASH, CARD, TRANSFER`. On the screen the settle form lays
out the methods as visible choices — one radio per method, the first checked.

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders/1/settle \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"payment_method": "CASH"}'
# → 201, the Sale the settlement wrote: {"id":2,"payment_method":"CASH",
#    "total":"13.00","lines":[]} — the order's charged total, less anything comped
```

uber_eats settles through the platform: no method is offered, the platform
collects the money, and the clerk only records that it did — settling with an
empty body writes the Sale as `PLATFORM`. An order comped to zero settles as a
`0.00` sale. The settlement records no lines of its own: the order's lines and
event log are the record of the dishes (§9).

### The order survives a reload

The order belongs to the clerk's account, not the session: `GET
/api/orders/open` answers the order the signed-in account holds, so a page
reload and a session expiry followed by signing in again both restore the same
open order exactly as it was left. A clerk holding no open order — one whose
order has left the edit window, or none at all — gets a `404 NOT_FOUND`, not
an empty order.

---

## 9. Sales

`/sales` is the sales record: what the kitchen has charged, newest first. Each
sale shows the amount charged, the payment method, who recorded it and when,
and a **print kitchen ticket** link — and the count of the older ones links to
the API's full list. The page records nothing: an order is built, edited, fired
and settled on the order intake screen (§8), and the settlement is what writes
the sale.

The old write path is gone with the client-side cart. `POST /api/sales` no
longer exists, and a request that still tries to record a sale there is
refused:

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/sales \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"lines": [{"recipe_id": 1, "plates": 2}], "payment_method": "CASH"}'
# → {"error":{"code":"VALIDATION_ERROR","message":"Method Not Allowed",
#    "details":["POST /api/sales"]}}
```

Recording happens where the order is built: settle the order on `/orders` and
the settlement writes the sale — the order's own charged total, less anything
comped on it, with the channel's method (§8):

```bash
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/orders/1/settle \
  -H 'origin: http://127.0.0.1:8000' -H 'content-type: application/json' \
  -d '{"payment_method": "CASH"}'
# → 201, the Sale: {"id":2,"payment_method":"CASH","total":"13.00","lines":[]}
```

The settlement records no lines of its own: the order's lines and its event
log are the record of the dishes — the order, its lines and its event log
already say it, twice over.

**A sale never touches stock.** Plates leave the shelf when they are *made*
(Production, §7); a sale is a revenue record. Settling an order changes no
balance and writes no movement — the kitchen works from the printed ticket,
and logging production against it is the only deduction path.

**What was charged cannot move.** The sale's total is the order's charged
total at settlement, built from the unit prices and modifier deltas snapshotted
at intake — so raising a price later changes the *next* order, never a sale
that already happened.

### Print the kitchen ticket

Every sale in the list has a **print kitchen ticket** link (`/sales/{id}/ticket`).
The ticket is a work order, not a bill: ticket number, time, and each dish with
its plate count and its selected modifiers — no money anywhere. A sale that
settles an order prints the order's recorded selections, the same rows the
order's own ticket prints (§8); a sale that predates orders printed its own
snapshot lines, and prints those. The **Print ticket** button opens the
browser's print dialog; the printed sheet carries no navigation.

### Reading the sales record

The page shows the newest 20 sales; the API reads them all, newest first, in an
optional UTC window exactly like the production log:

```bash
curl -b cookies.txt 'http://127.0.0.1:8000/api/sales?from=2026-12-05&to=2026-12-05'
curl -b cookies.txt 'http://127.0.0.1:8000/api/sales/7'   # one sale, for a reprint or a script
```

---

## 10. Reports

`/reports` replaces the spreadsheet. Four blocks, all read from the ledger:

1. **Dish costs** — the catalog table (batch size, selling price, cost per batch,
   cost per plate, margin per plate) at the prices in force now. A negative margin is
   printed in red: that dish loses money per plate.
2. **Period summary** — a `from`/`to` date form plus one-click **Last 7 days**,
   **Last 30 days** and **Whole ledger**. It lists production by dish, waste by item
   with its quantity and value, and the four movement totals
   (`received / produced / wasted / corrected`).
3. **Sales & revenue** — what the window earned, at the prices each sale was
   settled with: the total revenue and the sale count, revenue by payment
   method and by channel (a sale that settled no order — the legacy counter
   path — is reported under `unattributed`), and revenue by dish with
   whole-order comps kept as their own deduction. The picker's window re-renders
   it with the rest of the page.
4. **Current stock value** — every item on the shelf with its unit cost and value,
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

The revenue section reads through the API the same way — `GET
/api/summaries/sales?from&to`, the same window grammar, answering the same
figures the page prints:

```bash
curl -b cookies.txt 'http://127.0.0.1:8000/api/summaries/sales?from=<from>&to=<to>'   # the capture below used from=2026-12-18&to=2026-12-18
# → {"total_revenue":"18.00","sale_count":5,
#    "by_payment_method":{"CASH":"9.00","CARD":"9.00","TRANSFER":"0.00","PLATFORM":"0.00"},
#    "by_channel":{"whatsapp":"9.00","uber_eats":"0.00","counter":"6.00","unattributed":"3.00"},
#    "by_dish":[{"dish":"Crêpe Classique","plates":11,"revenue":"24.00"}],
#    "order_level_comp":"6.00"}
```

The capture's window holds four settled orders and one legacy counter sale:
6.00 CASH on the counter; a whatsapp order whose single 9.00 line a manager
comped to zero, settled CARD at 0.00; an uber_eats order comped whole (6.00),
settled PLATFORM at 0.00; a further whatsapp order of 9.00 settled CARD; and
the legacy sale of 3.00 with no order behind it, which is why `unattributed`
carries 3.00. The dish row merges all eleven plates across both recording
paths: 33.00 gross less the 9.00 line comp is 24.00, and the whole-order comp
stays its own 6.00 deduction — 24.00 − 6.00 = 18.00, the total, to the cent.
An empty window answers zeros and an empty dish list: the section stays, never
an error.

Three things this page deliberately does:

- **History stays frozen.** The dish costs, the waste value, the four totals and
  the window's revenue come from the snapshot each row was written with — a sale
  carries the total settlement charged it, so appending a new price row moves
  only `ending_stock_value`, and a price change never rewrites a sale that
  already happened.
- **Movement totals are money, not quantity.** 5 kg cannot be added to 3 L, so each
  total is the sum of the cents those movements were booked at, and they are unsigned:
  a −0.200 kg correction counts as stock that moved, not as negative stock.
- **Unpriced is not free.** A movement booked when the item had no price carries no
  value, so it contributes 0 to the totals. The page lists those rows as `unpriced`
  with their quantity and time, and the shelf shows such items as `no price recorded`
  instead of pretending they are worth nothing.

---

## 11. Staff accounts

Every account that can sign in holds exactly one role — `clerk` or
`manager` — and the role decides what the account may do: the topping
catalog (§5), the dish categories (§6), cancelling an order at or after
`fired` and comping (§8), and the staff page below are manager territory;
everything else is a clerk's. There is no self-signup and no third role: a
role input outside `clerk` and `manager` is refused naming the accepted
values, on every surface, and the stored role is unchanged.

`crepos init` creates the kitchen's first account — `admin` — as a
**manager**, so the manager gates are reachable from a fresh install, and
its output says so:

```
schema created in kitchen.db
admin account 'admin' created (display name 'Administrator', role manager)
log in with that account; every write is attributed to it (FR-003)
```

Re-running `init` changes nothing: `admin account 'admin' already exists; its
role and password were not changed`. `seed-demo`'s `chef` stays a clerk (§2).

### The staff commands

The `crepos staff` family manages accounts from the host, against the
resolved database path (`--db`, then `CREPOS_DB`, then the default) with no
server running:

```bash
mise run crepos staff list
# admin        Administrator        manager
# chef         Chef                 clerk
```

`add` creates an account that authenticates with its password at once; the
password comes from `--password` or is prompted on a terminal (off a
terminal without `--password` the command stops, so a password never lands
in shell history):

```bash
mise run crepos staff add --db kitchen.db --login lina --display-name Lina --role clerk --password '…'
# staff account 'lina' created (display name 'Lina', role clerk)
```

A duplicate login name is refused naming the existing account, and nothing
is created:

```
error: login name 'lina' is already taken by account 3
```

`set-role` changes a role — and the last manager cannot be demoted:

```bash
mise run crepos staff set-role --db kitchen.db lina manager
# staff account 'lina' is now manager
```

A change that would leave zero managers is refused naming the situation — on
a fresh kitchen, where `admin` is the only manager, self-demoting is
refused and the role is unchanged:

```
error: the kitchen needs at least one manager account; this change would leave it with none
```

An unaccepted role is refused naming the accepted values —
`error: role 'chef' is not accepted; accepted values are: clerk, manager` —
and an unknown login name — `error: no staff account named 'nobody'`.

`reset-password` replaces an account's password; the new one works at
sign-in immediately and the old one is rejected:

```bash
mise run crepos staff reset-password --db kitchen.db lina --password '…'
# password reset for staff account 'lina'; the new password works at sign-in
```

A password is stored only as the project's PBKDF2 hash — never printed by
any command, endpoint, or page.

### The staff page

`/staff` is the manager-only accounts screen — the **Staff** nav link is
manager-only, and the screen lists every account with its login name,
display name and role, each with a role picker and a **Reset password**
form. Every control is a form posting to the manager-gated endpoint that
owns the operation (§14), and the page reloads after every write to re-read
the accounts — it prints nothing it computes, and never a password.

A signed-in clerk opening `/staff` gets a refusal page in words and links
back, with no account data rendered:

```
Managing the staff accounts requires a manager — your account is a clerk.
Who can sign in to this kitchen, what role they hold, and their passwords
are managed by managers alone; ask a manager to change a role or reset a
password.
```

An anonymous visitor gets the `/signin` redirect with the page as `next`, as
on every auth-gated page (§2). The endpoints behind the page answer a
script the same way: anonymous is the standard unauthorized envelope, and a
clerk is the validation envelope naming the gate — `managing the staff
accounts requires a manager — user 2 is a clerk`.

### Recovering a clerk-only kitchen

A kitchen initialized before the staff-accounts capability existed has a
clerk `admin` — `init`'s old default — and cannot reach the manager gates
through the UI, because the page is manager-only. The way in is host-side,
one command:

```bash
mise run crepos staff set-role --db kitchen.db admin manager
```

or add a second manager account (`crepos staff add … --role manager` —
adding a manager is never blocked, which is why the last-manager rule can
stay strict). Either path ends with a manager that can reach the
manager-only surfaces; the clerk cannot self-promote through the page,
which is the point of the gate.

---

## 12. Why the numbers are exact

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

## 13. Refusals you will see

Every failure has the same shape, so a cook can act on it without reading the code:

```json
{"error": {"code": "...", "message": "...", "details": ["..."]}}
```

| code | status | when, and what to do |
|---|---|---|
| `UNAUTHORIZED` | 401 | no session cookie, or a POST/PUT/PATCH/DELETE without the matching `Origin` |
| `VALIDATION_ERROR` | 400 | a field is wrong: a quantity finer than 3 dp, money finer than a cent, `plates: 0`, an unknown unit, an empty recipe, a correction that would go negative; or a manager-only catalog, categories, or staff endpoint called by a clerk |
| `NOT_FOUND` | 404 | the ingredient, recipe, run, modifier group, option, or category id does not exist |
| `MISSING_PRICE` | 400 | a recipe line names an ingredient nobody has bought — record a receipt or a price first (FR-014) |
| `INSUFFICIENT_STOCK` | 409 | the run or waste needs more than the shelf holds; `details` lists every short item with `available` and `required` |

A refused write changes nothing observable, by contract: the balances, the ledger and
the entry list read exactly the same before and after.

---

## 14. Endpoint reference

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
| GET | `/api/recipes` | every dish with current cost, margin and its category |
| POST | `/api/recipes` | create a dish at version 1 |
| PUT | `/api/recipes/{id}` | save — appends version N+1 |
| GET | `/api/recipes/{id}/versions` | every version, costed at its own date |
| POST | `/api/recipes/{id}/requirements` | projected quantities and cost for N plates |
| POST | `/api/recipes/{id}/modifier-groups` | attach a catalog group to a dish (`{modifier_group_id}`) — the dish offers it |
| DELETE | `/api/recipes/{id}/modifier-groups/{group_id}` | detach a catalog group from a dish — idempotent |
| POST | `/api/modifier-groups` | create a topping group (`{name}`); manager only |
| PATCH | `/api/modifier-groups/{id}` | rename a group (`{name}`); manager only |
| POST | `/api/modifier-groups/{id}/hide` | hide a group from the picker — soft, the row stays; manager only |
| POST | `/api/modifier-groups/{id}/options` | add an option (`{name, price_delta_cents, ingredients?, is_substitution?}`); manager only |
| PATCH | `/api/modifier-groups/{id}/options/{option_id}` | edit an option's name, price delta, substitution, or ingredients; manager only |
| POST | `/api/modifier-groups/{id}/options/{option_id}/hide` | hide an option from the picker — soft, the row stays; manager only |
| POST | `/api/categories` | create a category (`{name}`) — appends at the end of the display order; manager only |
| PATCH | `/api/categories/{id}` | rename and/or reorder a category (`{name}`, `{sort_order}`); manager only |
| POST | `/api/categories/{id}/hide` | retire a category — refused while dishes reference it; manager only |
| GET | `/api/staff` | every account with its login name, display name, and role; manager only |
| POST | `/api/staff` | add an account (`{login_name, display_name, password, role}`); manager only — a duplicate login name is refused |
| PUT | `/api/staff/{id}/role` | change an account's role (`{role}`); manager only; the last manager cannot be demoted |
| PUT | `/api/staff/{id}/password` | reset an account's password (`{password}`); manager only; never echoed |
| POST | `/api/production` | log a run (`{recipe_id, plates, order_line_id?}`) |
| GET | `/api/production?from&to` | the log, newest first, in a UTC window |
| POST | `/api/orders` | record an intake (`{channel, lines: [{recipe_id, plates}]}`) |
| GET | `/api/orders?channel&status` | the order list, newest first, optionally filtered |
| GET | `/api/orders/open` | the signed-in clerk's open order — the intake screen's restore read |
| GET | `/api/orders/{order_id}` | one order |
| POST | `/api/orders/{order_id}/lines` | add a dish line (`{recipe_id, plates, modifiers?}`) |
| PATCH | `/api/orders/{order_id}/lines/{line_id}` | change a line's plate count |
| DELETE | `/api/orders/{order_id}/lines/{line_id}` | remove a line |
| POST | `/api/orders/{order_id}/transition` | one step along the forward path (`{to_status}`) |
| POST | `/api/orders/{order_id}/cancel` | cancel with the required `{reason}` |
| POST | `/api/orders/{order_id}/comp` | comp a line or the whole order (`{reason, order_line_id?}`) |
| POST | `/api/orders/{order_id}/settle` | settle on `paid`; writes the order's Sale |
| GET | `/api/sales?from&to` | the sales list, newest first, in a UTC window |
| GET | `/api/sales/{id}` | one recorded sale |
| GET | `/api/summaries/period?from&to` | the period report |
| GET | `/api/summaries/sales?from&to` | the sales report — totals, payment-method and channel breakdowns, per-dish revenue |
| GET | `/api/backup/status` | the derived backup status — state, last good backup, next due, flag, protection; signed-in |
| GET | `/api/backup/runs?limit=20` | recent backup run records, newest first; signed-in |
| PUT | `/api/backup/config` | the deliberate cadence change (`{cadence: daily\|hourly}`); Origin guard, recomputes `next_due` |

The six pages (`/stock`, `/recipes`, `/production`, `/orders`, `/sales`, `/reports`) read the
same endpoints, and every control on the catalog, categories, and staff screens posts to the same
manager endpoints, so the screen and the JSON never report two different numbers for
the same ledger.
