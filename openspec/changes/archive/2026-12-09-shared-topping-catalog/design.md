# Design

## Context

See proposal.md - Why. The current modifiers live on recipe versions:
`modifier_group.recipe_version_id` + `modifier_option.modifier_group_id`, `recipe_toppings` reads the
version in force, and `save_version` snapshots an inline `modifiers` payload onto each new version
(order-modifiers design D6 / INV-3). Production has zero modifier rows and zero order-line modifiers,
and the project has no migration tooling (SQLite schema is managed manually). The order-intake picker
already renders whatever `recipe_toppings` returns, so its behavior does not change here.

## Goals / Non-Goals

**Goals:**
- Define topping/substitution groups once, globally; dishes reference the groups they offer.
- Keep order history correct without per-version immutability (order-line snapshots do the work).
- Give managers a screen to curate the catalog and a recipe screen to attach groups.
- Model beverage milk as an optional substitution with an explicit default, avoiding dish x milk sprawl.

**Non-Goals:**
- Per-dish subsets of a single group (a dish references whole groups; split groups for subsets).
- Changing order-intake picker behavior (it keeps rendering `recipe_toppings`).
- Versioning the catalog or reconstructing historical offerings from versions.
- Beverage dishes themselves (the Milk group is defined here; drinks are added later).

## Decisions

1. **Catalog is global.** `modifier_group` drops `recipe_version_id`; `modifier_option` keeps its
   `modifier_group_id`. Both gain a `hidden` flag. Alternative considered: keep groups on versions and
   copy them per dish — rejected, it reintroduces per-dish duplication (the drink x milk problem).

2. **Dish references groups at the recipe level.** A new join `recipe_modifier_group(recipe_id,
   modifier_group_id)` records which groups a dish offers. It is recipe-level and mutable, not part of
   the immutable version. Rationale: this is what kills the carry-forward trap — a version save (price/
   lines) cannot clobber the references, so editing a recipe can never silently strip toppings. User
   confirmed recipe-level persistence. Alternative: version-level references — rejected, it forces every
   save to re-declare groups.

3. **`recipe_toppings` follows references, visible-only.** It reads the recipe's referenced groups
   (not the version's) and returns their non-hidden options with deltas. The intake picker is unchanged.

4. **Live editing + soft-hide replaces per-version immutability.** Editing a catalog entry applies to
   every referencing dish for new orders; hiding removes it from new orders without deleting. Order lines
   keep their order-time snapshot (order-modifiers "Order lines snapshot modifier selections"), so history
   stays correct. This is the deliberate departure from INV-3/D6, named in the proposal. Alternative:
   version the catalog — rejected, it defeats "define once, reference many."

5. **Catalog CRUD is manager-gated.** Endpoints create/edit/hide groups and options; the recipe screen
   toggles which groups a dish references. References are upserted into the join independently of version
   appends, so one recipe save can update price/lines (new version) and references (in place) without the
   two interfering.

6. **Milk is an optional substitution with an explicit default.** A catalog group "Milk" with Dairy at a
   zero delta (the explicit default shown in the picker) and paid alternatives marked
   `is_substitution`. Beverage dishes reference "Milk"; N drinks x M milks becomes N+M choices. The
   explicit default is user-confirmed.

## Risks / Trade-offs

- [Offering fidelity is no longer versioned] -> order-line snapshots preserve what each customer paid;
  acceptable for a creperie, and stated in the proposal.
- [A catalog edit hits every referencing dish live] -> intended by a shared catalog; the UI labels the
  change as applying to all dishes using the group so managers are not surprised.
- [An in-flight order sees current references] -> references are recipe-level, not versioned; orders are
  taken and completed within minutes, so the window is negligible. Accepted.
- [Soft-hide lets the catalog grow] -> hidden entries are retained by design ("keep the data, do not
  over-engineer"); no hard deletes.
- [No migration tooling] -> schema changes are applied manually; production is empty, so the change is
  safe and rollback is trivial.

## Migration Plan

Production has zero modifier rows, so there is no data migration. Schema steps (manual, no tooling):
make `modifier_group.recipe_version_id` unused/nullable, add `recipe_modifier_group`, add `hidden` flags
to both catalog tables. Deploy the new code against the updated schema; rollback is reverting code and
schema with no data loss.

## Open Questions

- Milk single vs multi select (one milk per drink as radios vs checkboxes). The spec does not require
  either; deferrable until beverages land.
- Hide granularity: group, option, or both. Proposed default is both; deferrable.
- Picker sort order for catalog options. Deferrable.
