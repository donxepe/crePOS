# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Three roles share the system in a real dark-kitchen business:

- **Kitchen clerk** — transcribes remote orders (WhatsApp, Uber Eats, counter) into the system, manages the order lifecycle from received through settlement, and records modifiers with price deltas.
- **Cook** — logs production runs that deduct stock, records stock movements (receipts, waste, corrections), and checks on-hand balances before committing to a batch.
- **Owner/manager** — reviews cost reports, manages the customization catalog (modifier groups and options), curates dish categories, and oversees the whole operation from a single ledger.

## Product Purpose

crePOS exists to hold remote orders faithfully: an order arrives on WhatsApp or Uber Eats, is transcribed once, moves through an explicit lifecycle, carries real modifiers with price deltas and ingredient consumption, and settles into a sale that keeps stock and sales reports exact.

Success means: every figure on screen is the server's truth, never a client-side computation; every write is auditable; and the kitchen never loses money to a missing price or a stale recipe version.

## Positioning

Remote order fidelity is the core mechanism. A generic POS records terminal sales; crePOS records the *conversation* — "sin cebolla, extra queso, change fries for salad" — as first-class data: modifiers carry their own price deltas and ingredient consumption, and a production run deducts exactly what the recipe and the modifiers imply, down to the cent.

## Operating Context

- **Environment:** homelab LXC container, SQLite (WAL), one Python process. The kitchen tablet is the primary browser surface.
- **Workflow:** spec-first and test-first. Every feature ships as a spec (proposal → design → delta specs → tasks) under `openspec/` or `specs/`, and a constitution sets the non-negotiables.
- **Tools:** mise (pinned Python 3.13), uv, pytest, ruff, FastAPI + uvicorn, Jinja2 server-rendered UI, vanilla JavaScript.
- **Rituals:** red → green → refactor is constitutional; CI gates every merge; the test code outweighs the application code.

## Capabilities and Constraints

**Capabilities:**
- Order intake by channel (WhatsApp / Uber Eats / counter) with a seven-state lifecycle: `received → accepted → fired → ready → handed off → paid → closed`, plus explicit cancel and comp transitions carrying a reason, an actor, and a role gate.
- Open orders persist server-side: they survive a page reload and a session expiry.
- Modifiers are first-class groups and options attached to recipe versions as immutable snapshots; per-line price deltas snapshot at intake; ingredient-consuming modifiers deduct stock through linked production runs.
- Ingredient stock with a movement log, nested recipes, immutable recipe versions, and exact costing down to the cent.
- Production runs deduct ingredients (including modifier extras) and print kitchen tickets carrying each line's selections.
- Settlement writes the sale with the channel's payment method; settled-sale records, summaries, and cost reports.
- Session auth with roles (clerk / manager), scheduled verified database backups with retention, an optional fixed offsite mirror, backup status on the dashboard/API/CLI, a built-in restore check, and a smoke test that probes a live deployment.

**Constraints:**
- **Test-first, spec-driven:** behavior lands behind a failing test first; every bug fix carries a regression test; 500+ tests across unit, integration, and contract suites.
- **No second write path (INV-1):** the UI never computes a figure; every number is server-rendered from the database. Every form posts JSON to the API endpoint that owns the operation.
- **The numbers never move after the fact:** money is integer cents, prices snapshot at write time, recipe versions are immutable, and stock is deducted only through production.
- **One process, no separate frontend:** the staff UI is server-rendered Jinja templates plus a thin JavaScript layer; there is no second client codebase.

## Brand Commitments

- **Name:** crePOS — the product's own wordmark.
- **Mark:** one golden disc (the crêpe) beside the wordmark, drawn from the brand hue.
- **Brand color:** the crêpe caramel (`#9a490f` light, `#e8a95c` dark) — the product's one warm voice. Cool neutrals carry the room; warm owns the mark, the primary action, the chosen card, and the chip that says the kitchen is on the order.
- **Voice:** the kitchen's own language — staff screens speak in kitchen terms, never developer jargon.

## Evidence on Hand

- **Live database:** `kitchen.db` with seeded demo data (flour, milk, butter, sugar; one crêpe recipe).
- **User guide:** `docs/user-guide.md` walks every screen with real output captured from a live server.
- **Changelog:** `docs/changelog.md` records shipped behavior.
- **Constitution:** `docs/constitution.md` sets the non-negotiables.
- **Tests:** `tests/` — unit, integration, and contract suites that pin every behavior.

## Product Principles

1. **The ledger is the truth.** Every figure on screen is the server's, re-read from the database after every write. The page computes nothing.
2. **The order is the conversation.** Remote orders with their modifiers are not an afterthought; they are the product's reason to exist.
3. **Nothing is lost.** Recipe versions, stock movements, order lifecycles, and settlement records are immutable audit trails. A comp carries a reason; a retire keeps the row.
4. **The kitchen's language.** Staff screens speak in kitchen terms — "Log the run," "Record a movement," "Comp the whole order" — never in API or developer vocabulary.
5. **One write path.** Every form posts to the API endpoint that owns the operation. There is no page-only route, no client-side computation, and no second source of truth.

## Accessibility & Inclusion

- Every interactive control is ≥ 44 px on a side at phone width (research R13, SC-006).
- Text/background pairs meet ≥ 4.5:1 contrast in every state; the lifecycle chip's word always rides with the hue (FR-019's non-colour rule).
- The motion flash is gated behind `prefers-reduced-motion: reduce` (WCAG 2.3.3).
- Decimal fields use `inputmode="decimal"` so the numeric keypad works without `type="number"` rejecting stored decimal strings.
