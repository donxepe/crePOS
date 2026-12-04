# Quickstart: Edit Order Before Recording Sale

**Feature**: `specs/008-edit-sale-order` | **Date**: 2026-12-03

Proves the edited pending order edits correctly, records exactly what it
shows, and survives a reload / session expiry. Client behavior is verified two
ways, per the repo's established convention: the automated checks below
(`TestClient` pins the shipped markup and assets, and posts the edited payload
through the real API), and a manual browser walkthrough of the counter flow.

## Prerequisites

```bash
mise install            # pinned Python 3.13.18 + uv
mise run venv && mise run install
export CREPOS_DB=$(mktemp -d)/kitchen.db CREPOS_SECRET_KEY=quickstart-secret CREPOS_CURRENCY=EUR
mise run crepos init
mise run crepos seed-demo
mise run crepos serve  # http://localhost:8000
```

Sign in at `/signin` as the seeded staff account.

## Automated verification

```bash
mise run test          # full suite
mise run lint
```

Focused checks for this feature:

```bash
python -m pytest -q tests/integration/test_sales_ui.py tests/integration/test_sales_flow.py tests/integration/test_ui_feedback.py
```

Expected: all green. The sales-UI tests assert the cart-row edit controls
(`tr.cart-line[data-recipe-id]` with `button.cart-dec` / `cart-inc` /
`cart-remove`, `button.cart-clear`, `aria-label`s) in the shipped page, and
the persistence/restore logic in the shipped `/static/app.js` (see
`specs/008-edit-sale-order/contracts/pages.md` for the exact hooks); the sales
flow tests post an edited payload (`plates` lowered, one line removed) through
`POST /api/sales` and assert the stored lines and total match it, plus the
unchanged refusals (empty order, unknown dish, dish without a saved version).

## Manual walkthrough (browser)

1. **Correct a miscount (US1).** On `/sales`, tap "Crêpe Classique" 3×. The
   cart shows one line, 3 plates. Press its `−` once → line shows 2 plates and
   the amount drops by one plate's price. Press `−` twice more → the line
   disappears (no zero-plate row). Tap the dish again → one line, 1 plate.
   Pick `CASH`, record: the recent-sales entry shows exactly 1 plate at the
   server's snapshot total.
2. **Remove a line (US2).** Tap two different dishes, press `Remove` on one →
   only the other line remains and the amount equals that line alone. Remove
   the last line → the cart shows the "Nothing tapped yet" empty state, and
   "Record sale" is refused on-screen ("Tap at least one dish…") with nothing
   sent.
3. **Keyboard only (US1 scenario 4).** Tab to a cart row's `−`/`+`/`Remove`
   and operate them with Enter/Space only — same effects as tapping. A screen
   reader announces e.g. "Decrease plates of Crêpe Classique, button".
4. **Reload recovery (US3).** Build an order, edit counts, remove a line,
   change the payment method. Reload the page (F5) → the cart shows the edited
   order exactly as left, with a status note that the pending order was
   recovered. Reload again without touching anything → still recovered.
   Record the sale → after the reload the cart is empty; reload once more →
   nothing is restored.
5. **Expired-session recovery (US3 scenario 2).** With an edited order
   pending, expire the session (e.g. delete the session cookie in devtools),
   press "Record sale" → the expired-session message with a sign-in link
   appears. Sign in again → `/sales` shows the edited order as left; record it
   and the stored sale matches the edited lines.
6. **Clear at once (FR-010).** With a pending order, press "Clear order" →
   cart empties immediately; reload → nothing is restored.
7. **Vanished dish (edge case).** The app has no delete-dish action (saved
   versions are never deleted, INV-3; every dish is created with version 1), so
   the state is written straight to the database — the row shape
   `add_versionless_recipe` in `tests/contract/test_sales_contract.py` writes,
   since no API path produces it. With a pending order, strip one of its dishes'
   saved version (`UPDATE recipe SET current_version_id = NULL WHERE id = …`),
   reload `/sales` → the line is still shown (its dish button becomes the
   disabled "no saved version yet" one) and "Record sale" is refused with the
   existing refusal naming the dish. Deleting the dish's rows outright
   (`recipe_line` → `recipe_version` → `recipe`, in that order; safe while the
   dish was never sold) leaves the line shown with no dish button at all, and
   recording is refused with the existing "recipe … does not exist" refusal.

## Done when

All automated checks pass and walkthrough steps 1–7 behave as described.
