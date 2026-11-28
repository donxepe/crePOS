# Phase 1 Data Model: Responsive Kitchen Interface

**No table, column, index or migration is added by this feature.** The database schema is
whatever `specs/001-dark-kitchen-management/data-model.md` defines and
`src/app/models/` implements; this document records what the interface reads from it and
the small piece of state the interface itself owns.

## Storage records the pages read (unchanged)

| Record | Table | Fields the pages display | Notes |
|---|---|---|---|
| Ingredient | `ingredient` | `name`, `unit_of_measure`, `min_stock_quantity` | `min_stock_quantity` in minor units; the low/enough badge compares it to the balance, strictly below flags low (spec 001 FR-004) |
| Balance | `ingredient_stock` | `quantity` (minor units) | Printed exactly as `list_stock` formats it — never recomputed in the browser (FR-012) |
| Price | `ingredient_price` | `unit_cost_cents`, `effective_from` | Shown as "no price recorded" when absent; recipe lines refuse it (spec 001 FR-014) |
| Stock movement | `stock_movement` | `type`, `quantity_signed`, `unit_cost_cents`, `price_unknown`, `user_id`, `created_at`, `source_ref` | One `<li class="movement">` per row; the newest 20 (`RECENT_MOVEMENTS`) are listed, the remainder linked (FR-013) |
| User | `user` | `login_name`, `display_name`, `password_hash` | The sign-in screen reads `login_name` and verifies against `password_hash` through the existing verifier; nothing is written |
| Recipe / version / line | `recipe`, `recipe_version`, `recipe_line` | `name`, `version`, `plates_per_batch`, `selling_price_cents`, per-line quantity and unit | Cost, cost per plate and margin are computed by the services and printed verbatim |
| Production entry / line | `production_entry`, `production_line` | `plates`, `recipe_version_id`, `total_cost_cents`, `quantity_used`, `line_cost_cents` | The newest 20 runs are listed (`RECENT_ENTRIES`), the full log linked |

## Interface-owned state (not stored in the database)

### Staff session

- **What it is**: the `crepos_session` cookie, value `<user_id>:<expires_at_epoch_s>:<hmac_sha256_hex>`
  signed with `CREPOS_SECRET_KEY` (`src/app/auth.py:104-113`). `HttpOnly`,
  `SameSite=Lax`, `Secure` only when the base URL is https, `Max-Age=43200`, `Path=/`.
- **Unchanged by this feature**: token format, signing, lifetime, the sliding re-issue on
  every authenticated request (`auth.py:222`), and the fact that a copied token is not
  revoked before expiry.
- **Transitions the sign-in screen adds**:

```text
signed out ──POST /auth/login (valid)──▶ signed in ──POST /auth/logout──▶ signed out
    ▲                                        │
    └──── token expired (>12 h inactive) ────┘   next request → 401 → /signin?next=…
```

  A failed sign-in leaves the state `signed out`, sets no cookie, and shows one message
  that does not say which half was wrong (FR-001/FR-003).

### `next` — where a sign-in lands

| Property | Rule |
|---|---|
| Source | query parameter on `GET /signin`, and the sign-in page's own pending value |
| Accepted | an absolute path beginning with a single `/`, not `//…`, no scheme, no host, not `/signin` itself |
| Rejected | anything else, including absolute URLs and protocol-relative URLs |
| Default on rejection | `/` (the landing page); the sign-in page still renders `200` |
| Purpose | FR-002 — return the staff member to the page they asked for |

Validation is the redirect's only guard: the app never sends a browser to another origin
(research R3).

### Pending entry — values that survive a session expiry

| Property | Rule |
|---|---|
| Contents | the movement kind, the ingredient id, and the field values the staff member had typed |
| Lifetime | one browser tab, until the page reloads after a sign-in or the entry succeeds |
| Cleared | after the pending values are refilled, and after any successful submission |
| Never holds | credentials, the session token, or anything the kitchen stores |

FR-004's mechanism; it is browser storage, so the database is not touched and a second
staff member's tab is unaffected.

### Stock filter — ephemeral view state

Text typed into the stock page's filter hides non-matching item panels and rows. It is
never sent to the server, never persisted, and never changes the server-computed
"N item(s) on file, M item(s) below minimum" line (FR-009, FR-010; research R11).

## Validation rules the interface must keep surfacing

These are existing service/API rules; the rewrite must display them unchanged and in full
at phone width (FR-015), not replace them with browser-side checks.

| Situation | Existing refusal | Page behaviour |
|---|---|---|
| Anonymous page request | `UNAUTHORIZED` 401 | `303 → /signin?next=<path>` for an HTML request, envelope otherwise (research R2) |
| Anonymous API request | `UNAUTHORIZED` 401 envelope | Message shown in the page's message region, with the sign-in link when the session expired (FR-004) |
| Missing required form field | client names the missing field before posting (`test_stock_overview.py:206-220` field set) | Names each missing field, records nothing |
| Malformed quantity/price | `VALIDATION_ERROR` 400 with per-field details | Shows every detail line, readable at 360 px |
| Ingredient with no price on a recipe line | `MISSING_PRICE` | Names the ingredient |
| Run the shelf cannot cover | `INSUFFICIENT_STOCK` 409, one line per short ingredient | Lists every short item with required and available quantity, states nothing was deducted |
| Unknown recipe id | `NOT_FOUND` 404 | For an HTML request the page still must not show a raw envelope: states the dish is unknown and links back to the catalogue |

## Relationships the layout must preserve

- A balance and its movements belong to one ingredient: each item panel on the stock page
  carries `data-ingredient-id` on both the row and its entry forms, and the history
  panel states that the listed quantities sum to the balance above.
- A movement names the staff member who entered it (`user_id` → `display_name`), so every
  history row prints a name, never "someone".
- A production entry names the recipe version it was logged against and produces movements
  whose quantities are the ones the page showed before submitting (FR-014, SC-005).
- A recipe's cost and margin are the version in force priced at today's prices; the same
  figures appear on the recipe page and in the reports dish table because both read the
  same service output — the pages never compute (spec 001 assumption, FR-022).
