# Design

## Context

See `proposal.md` — Why. The constraints that shape the approach:

- `PATCH /api/ingredients/{id}` already accepts `min_stock_quantity`, parsed
  in the ingredient's **registered** unit of measure (INV-1: the page has no
  second write path).
- The details route already carries the row — `get_ingredient_row` prints
  `min_stock_quantity` — so the form needs no new context or endpoint.
- The details page already hosts one ingredient-property form (the
  display-unit form) with an established pattern: fixed server-rendered
  action, `data-method`, the shared submit core (`scalarPayload` collects the
  form's named inputs only), and a `role="status"` line for refusals.
- The frozen `specs/003` `pages.md` contract pins the old `edit-picker` hook;
  frozen history is never revised (governance), so the behavior change lands
  in the openspec capability spec instead (dish-categories precedent).

## Goals / Non-Goals

**Goals:**

- One write surface for the minimum: the ingredient's page, beside the
  display-unit form it parallels.
- Delete the picker machinery the card existed for (JS sync, `data-min`
  option attrs, the unchosen-picker guard branch, `edit-picker`/`edit-status`
  CSS) in the same change — no dead code (Principle I).
- Keep `/stock`'s read-only minimum surface exactly as it is.

**Non-Goals:**

- Any API, model, migration or dependency change.
- Display-unit conversion in the form; the receipts path; the dashboard's
  below-minimum note; the "Add an ingredient" form's optional minimum field.

## Decisions

1. **Move-pure: the card leaves `/stock`; it is not kept on both pages.**
   Tuning a minimum costs a row → page → edit → save → back round-trip;
   accepted because minima are set-once, rarely-touched properties, and the
   reorder action itself — movements — stays on `/stock`. Alternative
   rejected: a second home on `/stock` would maintain two write surfaces for
   one property, keeping the picker machinery alive.

2. **The form posts the existing endpoint, fixed.** `action` is
   `/api/ingredients/{{ row.id }}` with `data-method="PATCH"`; the shared
   submit core sends only the form's named input, so it carries exactly
   `min_stock_quantity` and can never collide with the display-unit form's
   `display_unit` on the same endpoint. Alternative rejected: a page-only
   write route (violates INV-1).

3. **Registered unit, server-filled.** The field is pre-filled from
   `row.min_stock_quantity` (`value=`) and labelled with
   `row.unit_of_measure` — the unit the endpoint parses. The page never
   computes or converts the figure; the client fill it replaces (`data-min`
   from the picker) dies with the card. Alternative rejected: pre-filling in
   the display unit would post a figure the endpoint reads as the registered
   unit — e.g. `2000` g written as `2000` kg.

4. **`data-kind="minimum"` as the refill key.** The session-expiry refill
   matches a form by kind + ingredient id, and `ingredientIdOf` derives the
   same id from both `/api/ingredients/{id}` paths — without its own kind the
   minimum form would collide with the price form (kind `"form"`) and the
   display form (kind `"display"`) in the refill lookup.

5. **Styling mirrors the price form.** `form.minimum` in the shared flex
   list and `.minimum-status.error/.ok` colour selectors; the card's
   `edit-picker`/`edit-status` selectors are deleted in the same change.

6. **`/stock` keeps its read-only surface unchanged**: the Minimum column,
   the low-stock badge, the server-computed below-minimum count, and the
   low-items-first ordering. The comparison stays the server's; the page
   prints stored figures only.

## Risks / Trade-offs

- The reorder round-trip above → accepted (Decision 1); the row's name link
  is the discoverable path to the form, and the user guide names it.
- Unit duality: `/stock` prints the minimum in the display unit while the
  form pre-fills the registered unit → inherent to the endpoint contract and
  already present for prices; the form's label makes the unit explicit.
- Managers accustomed to the shelf card lose a one-step path → the guide
  rewrite and the changelog entry name the new surface; the end-to-end
  browser exercise confirms it.