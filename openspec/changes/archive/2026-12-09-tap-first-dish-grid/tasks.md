# Tasks

## 1. Red tests for the tap-first intake screen

- [x] 1.1 Rewrite the start-form markup assertions in `tests/integration/test_order_intake_ui.py` (the dish/channel block at lines 361-373, plus any other `/orders` select pins) for radio markup: channel radios with nothing checked until chosen, one dish radio per dish whose card text carries name, price, and plate unit, the first dish checked by default, and a disabled radio with a visible "no saved version" reason for the version-less dish; the settle form's payment_method radios when two or more methods exist. Verify: the test FAILS against the current `<select>` markup (RED, constitution Principle II).
- [x] 1.2 Add an assertion that the add-line form renders the same dish radio group (name, price, plate text, disabled state for version-less dishes). Verify: the test FAILS against the current markup (RED).
- [x] 1.3 Update the dish lookup in `tests/integration/test_shared_catalog_e2e.py` (`DISH_OPTION_RE`, line 91) to read dish id and price from the radio-card markup instead of `<option>` text. Verify: the E2E fails at the lookup step against the current page (RED), while its flow assertions (milk substitution, price snapshot) stay unchanged.

## 2. Implementation: radio cards, radio-aware helpers, docs

- [x] 2.1 Replace the dish `<select>` on both intake forms with radio-card grids (`name="recipe_id"`, label wrapping radio + name + price + plate unit; disabled radio + reason for version-less dishes; first dish checked), and replace the channel and payment_method selects with radio groups (channel: nothing checked; payment: first method checked — design D6). Verify: group 1's tests pass (GREEN).
- [x] 2.2 Re-point `syncToppings` (app.js:995-1010) at the radio group — listen for `change` on the group (radio change events bubble), read `RadioNodeList.value` — keeping the `.order-toppings[data-recipe-id]` blocks and `.order-topping` checkboxes' markup untouched. Verify: the topping-block tests (block parsing, reveal/hide/uncheck behavior) pass without modification.
- [x] 2.3 Fix the shared helpers: `scalarPayload` (app.js:294-313) and `missingRequired` (app.js:316-325) skip unchecked radios (`element.type === "radio" && !element.checked`). Verify: the full integration suite passes — the radio branch is a no-op for the radio-less stock, recipes, and catalog forms.
- [x] 2.4 Add the card-grid CSS in `app.css`: `repeat(auto-fill, minmax(...))` sized so two cards fit a 360 px viewport, tap area ≥ 44 px, no horizontal scroll at 360 px; retire the dish-picker option-width workaround (app.css:450) superseded by card text wrapping. Verify: at 360 px in a browser, cards render two-per-row with ≥ 44 px targets and no horizontal scroll.
- [x] 2.5 Update `docs/user-guide.md` (order intake: tap a dish card, its toppings appear, confirm) and add a `docs/changelog.md` entry covering the dish cards and the channel/payment radios. Verify: both documents describe the tap-to-select flow as delivered (constitution Principle V, user-visible change).

## 3. User-vantage verification (constitution Principle III)

- [x] 3.1 Drive `/orders` in a browser at 360 px: tap a dish card → its toppings block reveals and the others hide; tap a second dish → the block swaps; check a topping and submit order-start → the reloaded page shows the order line with the tapped dish and selected toppings. Verify: observable end-to-end through the screen, no horizontal scroll.
- [x] 3.2 Prove the `scalarPayload` fix in a browser: on an open order, tap a NON-first dish card in the add-line form, submit, and verify the posted line is the tapped dish — not the last radio in DOM order (the leak a TestClient test cannot exercise). Verify: the line's dish matches the tap.
- [x] 3.3 Prove the `missingRequired` fix: submit order-start with no channel checked → submission is blocked with the visible message. Verify: no order is created and the clerk sees why.
- [x] 3.4 Verify the 401 refill path and the version-less card in a browser: expire the session with a pending order-start form, log in again, and confirm the stored dish radio is re-checked (RadioNodeList setter); confirm the version-less dish renders a disabled, untappable card with its reason. Verify: both behaviors observed on screen.

## Workflow follow-up

- Archive the change after the project's review requirements are satisfied (PR review, constitution Principle V).
- Verify the archived result.
- Start the next change — dish grouping (Change 2: `Recipe.category` + grid sections) — after archive; its handoff prompt is stored in long-term memory ("crePOS Change 2 handoff prompt").