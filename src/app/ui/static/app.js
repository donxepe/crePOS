/*
 * crePOS shared page script (feature 003-responsive-ui, T002).
 *
 * Loaded with `defer` from `base.html` — one script for all pages, replacing the
 * three near-identical inline blocks the old templates carried (research R4).
 *
 * What it does, and the contract each behaviour is pinned to:
 *
 * 1. Form submission (contracts/pages.md §4, §6). Every `<form>` whose action is an
 *    endpoint (`/api/...`, `/auth/...`) posts JSON to the URL in its own `action`.
 *    `fetch` supplies the `Origin` header itself, so the Origin guard in
 *    `specs/001-dark-kitchen-management/contracts/http-api.md §Auth` sees the same
 *    header an API client sends. Field names are the endpoint's payload keys, so the
 *    page has no second write path (INV-1); every number it later prints is re-read
 *    from the database after the reload (FR-012).
 * 2. Refusal display (contracts/pages.md §6). Any non-2xx answer is shown in the page's
 *    `role="status"` region: the endpoint's `error.message` verbatim plus every
 *    `details` entry — the multi-ingredient `INSUFFICIENT_STOCK` rows, a `MISSING_PRICE`
 *    ingredient name, `VALIDATION_ERROR` locations — followed by a line saying nothing
 *    was recorded. Nothing is hidden behind a status code.
 * 3. Expired session (contracts/pages.md §7, FR-004). A `401` from a submission stores
 *    `{kind, ingredient_id, fields}` in `sessionStorage` under the page path, shows the
 *    expired-session message with a `/signin?next=<path>` link, and refills the matching
 *    form when the page loads after a successful sign-in, then clears the entry. A
 *    successful submission clears the entry too.
 * 4. No duplicate submit (FR-024). While a request is in flight the form's submit
 *    controls are disabled, the `role="status"` region states the entry is being
 *    recorded, and a second submit is refused.
 * 4b. Clear-after-submit. A form whose write succeeded is emptied before the reload
 *    that re-reads the figures (FR-012), so a cook never sees the values they just
 *    recorded still sitting in the fields. The reload already resets the markup, but
 *    the explicit reset also covers any browser that restores form state
 *    across a reload.
 * 5. Stock filter (research R11). `#stock-filter` toggles the `hidden` attribute on the
 *    balance rows whose ingredient name does not match. It reports match
 *    counts only and never touches the server-computed "N item(s) on file, M item(s)
 *    below minimum" line.
 * 6. Print (feature 005). `button[data-print]` opens the browser print dialog; the
 *    ticket's print layout is `@media print` in `app.css`.
 * 7. Order intake screen (change 6.1). The screen holds no order state of its own:
 *    every `form.order` posts JSON to the endpoint that owns the operation —
 *    `order-start` builds `{channel, lines}`, `order-line-edit` submits the line's
 *    hidden plate count, `order-transition` names the next step, `order-comp-line`
 *    names the line it compes — and the rest (`order-cancel`, `order-comp`,
 *    `order-settle`, `order-line-remove`) post their scalar fields. `order-add`
 *    posts its scalar fields plus the checked topping ids as the line's
 *    `modifiers` (intake-topping-picker, D3), as does `order-start`'s first
 *    line. The dish radios swap the topping blocks: the chosen dish's block
 *    shows, every other block hides and unchecks, so a check never rides a
 *    line for a dish that does not own it (intake-topping-picker, D2).
 *    The line steppers (`button.order-dec` / `button.order-inc`) set the form's
 *    hidden plate count and submit it through this same core, so the endpoint
 *    stays the only write path (INV-1) and every figure is re-read from the
 *    database after the reload (FR-012).
 *
 * 8. Catalog screen (shared-topping-catalog 5.1). Every `form.catalog` posts JSON
 *    to the manager-gated `/api/modifier-groups…` endpoint that owns the operation
 *    — group create, rename and hide, option create, edit and hide — so the page
 *    has no second write path (INV-1). The payload is the endpoint's keys: scalar
 *    fields by name, the whole-cent delta as a whole number (`NUMERIC_FIELDS`),
 *    and the substitution check as the boolean the endpoint expects, present even
 *    unticked so saving an option can clear the marker. After a write the page
 *    reloads and re-reads the catalog from the database (FR-012).
 *
 * 9. Recipe page's topping groups (shared-topping-catalog 6.1). The editor's
 *    "topping groups" section toggles which catalog groups a dish references:
 *    every `form.recipe-groups` posts JSON to the reference endpoint that owns
 *    the operation — attach posts `{modifier_group_id}` built from the form's
 *    `data-group-id` (`groupReferencePayload`), detach carries the group id in
 *    its URL and posts no fields. After a write the page reloads and re-reads
 *    the dish from the database (FR-012), so the toggle and the picker cannot
 *    disagree.
 * 10. Categories screen (dish-categories 4.2). Every `form.category` posts JSON
 *    to the manager-gated `/api/categories…` endpoint that owns the operation —
 *    category create, rename, reorder and the guarded retire — so the page has
 *    no second write path (INV-1). The payload is the endpoint's keys: scalar
 *    fields by name, with the display order as a whole number (`NUMERIC_FIELDS`)
 *    — the endpoint refuses a string there. After a write the page reloads and
 *    re-reads the categories from the database (FR-012).
 *
 * 11. Local times (theme critique F5). The server prints every timestamp as UTC
 *    at minute precision so the ledger's zone is always named and the no-JS page
 *    stays truthful; a browser that can do better re-prints each `<time
 *    datetime>` in the reader's own zone at the same precision, because the
 *    tablet on the kitchen wall reads the kitchen's clock. Anything unparseable
 *    keeps the server text.
 *
 * Markup hooks this script looks for (all of them existing contract hooks, §4;
 * `#stock-filter` and `#page-status` are the names `base.html` and `stock.html` use):
 *   - `form.movement-picker` (stock): one card, an `.ingredient-picker` with no
 *     `name` whose chosen option's `data-unit` drives the endpoint `action` and
 *     the field labels; its `.movement-fields[data-type]` groups are enabled one
 *     at a time so the payload carries exactly that kind's keys
 *   - `form.recipe[action][data-method]` — with the category picker
 *     (`select[name=category_id]`, dish-categories 4.3): a chosen category
 *     rides the save as its id, the empty "Uncategorized" choice as an
 *     explicit `null` — the unblock path the guarded retire needs (D4)
 *   - `form.production[action][data-method][data-ingredient-id?]`,
 *   - `form.order[action][data-method][data-to-status?|data-line-id?][data-kind]`
 *     (change 6.1): the order screen's forms — `order-start` / `order-line-edit` /
 *     `order-transition` / `order-comp-line` / `order-add` / `order-cancel` /
 *     `order-comp` / `order-settle` / `order-line-remove`, each posting to the
 *     endpoint that owns its operation
 *   - `input.order-topping` inside `form.order` (intake-topping-picker): the
 *     topping picker's checks; their ids ride the line's `modifiers` (D3)
 *   - `div.order-toppings[data-recipe-id]` inside `form.order-start` /
 *     `form.order-add` (intake-topping-picker): one hidden block per
 *     topping-bearing dish; the dish radios swap which block shows (D2)
 *   - `form.catalog[action][data-method]` (change 5.1): the catalog screen's
 *     forms — group create/rename/hide, option create/edit/hide — each posting
 *     to the endpoint that owns its operation; the substitution check rides as
 *     a boolean (`catalogPayload`)
 *   - `form.category[action][data-method]` (dish-categories 4.2): the
 *     categories screen's forms — create, rename, reorder, retire — each
 *     posting to the manager-gated endpoint that owns its operation
 *   - `form.recipe-groups[action][data-method][data-group-id?]` (change 6.1):
 *     the recipe page's topping-group toggles — attach posts the group id its
 *     `data-group-id` carries; detach carries it in its URL
 *   - `div.line` rows with `select[name=ingredient][data-unit on options]` and
 *     `input[name=quantity]`, plus `.add-line`, `.remove-line`, `.unit`, `#line-row`;
 *     a line may name a nested dish, whose `<optgroup data-kind="recipe">` this script
 *     reads to send `recipe_id` instead of `ingredient_id` (feature 004)
 *   - a `[role="status"]` element inside the form, else the page's `#page-status`
 *   - `ul.shortfall` inside the production form
 *   - `tr.balance-row[data-ingredient-id] .quantity` for the unit a shortfall row
 *     is quoted in (text only — never a recomputed figure)
 *   - `#stock-filter` (or `input[data-stock-filter]`) on the stock page
 *
 * The `HttpOnly` session cookie is never read here (§8); the only credential this
 * script touches is the password field of the sign-in form it posts (§3).
 */
(() => {
  "use strict";

  const PENDING_PREFIX = "crepos-pending:";
  const NOTHING_RECORDED = "Nothing was recorded.";
  // Fields posted as JSON numbers: the production payload's ids and plate counts,
  // the catalog option's whole-cent price delta (change 5.1) and the categories
  // screen's display order (dish-categories 4.2) — the endpoints refuse a string
  // there.
  const NUMERIC_FIELDS = new Set(["recipe_id", "plates", "price_delta_cents", "sort_order"]);
  const AUTH_FORMS = { login: "/auth/login", logout: "/auth/logout" };

  /* -------------------------------------------------------------- status region */

  function statusRegion(form) {
    if (form) {
      const inside = form.querySelector('[role="status"]');
      if (inside) return inside;
    }
    return document.querySelector("#page-status") || document.querySelector('[role="status"]');
  }

  /** Replace the region's content with `lines`, then an optional link. */
  function show(region, lines, link, kind) {
    if (!region) return;
    region.replaceChildren();
    const text = document.createElement("span");
    text.className = "status-lines";
    // The refusal can be several lines (message + one per detail); a `<p>` would
    // collapse them into one paragraph without this.
    text.style.whiteSpace = "pre-line";
    text.textContent = lines.filter((line) => line !== "").join("\n");
    region.append(text);
    if (link) {
      region.append(document.createTextNode(" "));
      region.append(link);
    }
    region.classList.remove("ok", "error");
    region.classList.add(kind === "ok" ? "ok" : "error");
    region.hidden = false;
  }

  /* ----------------------------------------------------------- pending entries */

  function storage() {
    try {
      return window.sessionStorage;
    } catch {
      return null; // private mode / storage disabled: the retry flow is simply off
    }
  }

  function pendingKey() {
    return PENDING_PREFIX + window.location.pathname;
  }

  function kindOf(form) {
    if (form.dataset.kind) return form.dataset.kind;
    if (form.classList.contains("production")) return "production";
    if (form.classList.contains("recipe")) return "recipe";
    return "form";
  }

  function ingredientIdOf(form) {
    if (form.dataset.ingredientId) return form.dataset.ingredientId;
    const path = new URL(form.action, window.location.origin).pathname;
    const match = /^\/api\/ingredients\/(\d+)/.exec(path);
    return match ? match[1] : null;
  }

  function savePending(form, fields) {
    const store = storage();
    if (!store) return;
    try {
      store.setItem(
        pendingKey(),
        JSON.stringify({ kind: kindOf(form), ingredient_id: ingredientIdOf(form), fields: fields }),
      );
    } catch {
      /* nothing to do: the values are still on the screen */
    }
  }

  function clearPending() {
    const store = storage();
    if (!store) return;
    try {
      store.removeItem(pendingKey());
    } catch {
      /* ignored */
    }
  }

  function readPending() {
    const store = storage();
    if (!store) return null;
    try {
      const raw = store.getItem(pendingKey());
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }

  /* ------------------------------------------------------------- refusal lines */

  /** The unit an ingredient is counted in, read from the text the page printed. */
  function unitOf(ingredientId) {
    // The production page's balance table. The balance-row class matters:
    // recent-run lines carry the same data-ingredient-id and quote a consumed
    // quantity, not the on-hand figure.
    const row = document.querySelector(
      `tr.balance-row[data-ingredient-id="${ingredientId}"] td.quantity`,
    );
    if (!row) return "";
    const match = /\d\s+(\S.*)$/.exec(row.textContent.trim());
    return match ? match[1].trim() : "";
  }

  /**
   * One readable line per `details` entry: plain strings (VALIDATION_ERROR,
   * MISSING_PRICE) verbatim, shortfall rows as "needs X, only Y on hand" with the
   * unit the page already printed — the values themselves are never reformatted.
   */
  function detailLine(detail) {
    if (detail === null || detail === undefined) return "";
    if (typeof detail === "string" || typeof detail === "number" || typeof detail === "boolean") {
      return String(detail);
    }
    const unit = detail.ingredient_id === undefined ? "" : unitOf(detail.ingredient_id);
    const withUnit = (value) => (unit ? `${value} ${unit}` : String(value));
    if ("required" in detail && "available" in detail) {
      return `${detail.name ?? "Ingredient"}: needs ${withUnit(detail.required)}, ` +
        `only ${withUnit(detail.available)} on hand`;
    }
    const parts = Object.entries(detail)
      .filter(([, value]) => value !== null && typeof value !== "object")
      .map(([key, value]) => (key === "name" ? String(value) : `${key} ${value}`));
    return parts.join(", ") || JSON.stringify(detail);
  }

  function refusalLines(error, status) {
    const message = error && error.message ? error.message : `The kitchen refused the request (${status}).`;
    const details = error && Array.isArray(error.details) ? error.details.map(detailLine) : [];
    return [message, ...details, NOTHING_RECORDED];
  }

  /** Fill the production shortfall list with the same rows (§4 keeps that hook). */
  function fillShortfall(form, lines) {
    const list = form.querySelector("ul.shortfall");
    if (!list) return;
    list.replaceChildren();
    for (const line of lines) {
      const item = document.createElement("li");
      item.textContent = line;
      list.append(item);
    }
    list.hidden = list.children.length === 0;
  }

  /** Drop the shortfall list before a new attempt, so stale rows cannot linger. */
  function clearShortfall(form) {
    const list = form.querySelector("ul.shortfall");
    if (!list) return;
    list.replaceChildren();
    list.hidden = true;
  }

  /**
   * Empty a form's fields after its write succeeded, before the reload that
   * re-reads the figures (FR-012). `form.reset()` clears the inputs back to the
   * server-rendered defaults. The reload then re-reads every figure from the
   * database, so clearing here shows nothing stale and computes nothing.
   */
  function clearForm(form) {
    form.reset();
    clearShortfall(form);
  }

  /* ------------------------------------------------------------ payload building */

  /** Scalars by field name — the field names are the endpoint's payload keys (§4). */
  function scalarPayload(form) {
    const payload = {};
    for (const element of form.elements) {
      // Hidden inputs and buttons carry page state, not payload (§4: the payload keys
      // are the visible field names the contract lists).
      if (!element.name || element.disabled || element.type === "hidden") continue;
      if (element.tagName === "BUTTON" || element.tagName === "FIELDSET") {
        continue;
      }
      // An unchecked radio carries its own value but says nothing
      // (tap-first-dish-grid, D3): the group's value is the checked radio's.
      // Without this skip every radio contributes, so `payload[name]` ends up
      // as the last radio in DOM order and `order-add` posts the wrong dish.
      // A no-op on the radio-less stock, recipes, and catalog forms.
      if (element.type === "radio" && !element.checked) continue;
      // The recipe editor's line rows are a plain `<div>`, so their select and
      // quantity input ARE in `form.elements`; they belong to `lines`, never to the
      // top-level payload. The endpoints refuse unknown keys by name, so leaking
      // `ingredient`/`quantity` here would refuse every save.
      if (element.closest(".line")) continue;
      const value = element.value.trim();
      if (!value) {
        // An empty `category_id` select is the recipe picker's "Uncategorized"
        // choice (dish-categories D4): post it as an explicit null so the save
        // moves the dish out of its category — an omitted key would leave the
        // category alone (3.2), and the retirement guard would refuse forever.
        // Every other empty field says nothing and is skipped.
        if (element.name === "category_id") payload[element.name] = null;
        continue;
      }
      payload[element.name] = NUMERIC_FIELDS.has(element.name) ? Number(value) : value;
    }
    return payload;
  }

  /** Names of the required fields left empty, so an empty form never posts. */
  function missingRequired(form) {
    const missing = [];
    for (const element of form.elements) {
      if (!element.name || element.disabled || !element.required) continue;
      if (element.tagName === "BUTTON" || element.tagName === "FIELDSET") continue;
      if (element.closest(".line")) continue;
      if (element.type === "radio") {
        // A radio group is required as a group (tap-first-dish-grid, D3): it is
        // missing when nothing in it is checked. An unchecked radio's own value
        // is never empty, so the value check below would let the whole group
        // slip past. The RadioNodeList reports the checked radio's value — ""
        // when none is — and every radio of the group would name it, so the
        // group's first radio speaks for it, once. A no-op on forms without
        // radios.
        const group = form.elements[element.name];
        if (!group.value && group[0] === element) missing.push(element.name);
        continue;
      }
      if (!element.value.trim()) missing.push(element.name);
    }
    return missing;
  }

  function lineValues(row) {
    const select = row.querySelector("select[name=ingredient]");
    const quantity = row.querySelector('input[name="quantity"]');
    const option = select ? select.selectedOptions[0] : null;
    return {
      kind: kindOfOption(option),
      id: select ? select.value : "",
      quantity: quantity ? quantity.value.trim() : "",
    };
  }

  /**
   * Whether a picker option names a stock ingredient or a nested dish.
   *
   * The kind lives on the `<optgroup>` (feature 004), not on the option, so the
   * option markup the recipe page has always printed — `option[value][data-unit]` —
   * is unchanged. An ingredient id and a recipe id can be the same number, so the
   * kind is what decides which payload key the line's quantity belongs to.
   */
  function kindOfOption(option) {
    if (!option) return "ingredient";
    return option.dataset.kind || option.closest("optgroup")?.dataset.kind || "ingredient";
  }

  /**
   * Select the option of the given kind carrying `id`.
   *
   * `select.value = id` alone would pick whichever option comes first, which is the
   * wrong dish when an ingredient and a recipe share an id.
   */
  function selectSource(select, kind, id) {
    if (!select) return;
    const wanted = String(id ?? "");
    for (const option of select.options) {
      if (option.value === wanted && kindOfOption(option) === kind) {
        select.value = wanted;
        return;
      }
    }
    select.value = "";
  }

  /** The endpoint's body: `{name, plates_per_batch, selling_price, lines}` (§4). */
  function recipePayload(form) {
    const payload = scalarPayload(form);
    payload.lines = [...form.querySelectorAll(".line")].map((row) => {
      const line = lineValues(row);
      // A line names one source: a stock quantity in the ingredient's unit, or a
      // whole number of plates of the dish it nests (app.units.PLATES).
      const source = line.kind === "recipe" ? { recipe_id: Number(line.id) } : { ingredient_id: Number(line.id) };
      return { ...source, quantity_per_batch: line.quantity };
    });
    return payload;
  }

  /** Local checks that mirror the endpoint's rules, so an empty form never posts. */
  function localProblem(form) {
    // The movement picker names no ingredient until one is chosen; without one
    // there is no endpoint to post to, so refuse before submit.
    if (form.classList.contains("movement-picker")) {
      const picker = form.querySelector(".ingredient-picker");
      if (!picker || !picker.value) return "Choose an ingredient first.";
    }
    if (form.classList.contains("recipe")) {
      const blank = [...form.querySelectorAll(".line")].some((row) => {
        const line = lineValues(row);
        return !line.id || !line.quantity;
      });
      if (blank) return "Each line needs an ingredient and a quantity per batch.";
    }
    const missing = missingRequired(form);
    if (missing.length) return `Fill in ${missing.join(" and ")}.`;
    return null;
  }

  /**
   * The checked topping option ids as whole numbers, in DOM order
   * (intake-topping-picker, D3). The checkboxes carry no `name`, so they never
   * reach `scalarPayload`'s flat capture; the order branches collect them
   * explicitly and the line's `modifiers` field is how they ride the POST.
   */
  function toppingIds(form) {
    return [...form.querySelectorAll("input.order-topping:checked")].map((input) => Number(input.value));
  }

  /**
   * The order screen's bodies (change 6.1): each order form class names its
   * endpoint's keys. The screen holds no order state of its own — every form
   * posts straight to the endpoint that owns the operation, and the page
   * reloads to re-read the order from the database (FR-012) — so the payload
   * is just what that endpoint's contract lists.
   */
  function orderPayload(form) {
    if (form.classList.contains("order-start")) {
      return {
        channel: form.elements.channel.value,
        lines: [
          {
            recipe_id: Number(form.elements.recipe_id.value),
            plates: Number(form.elements.plates.value),
            modifiers: toppingIds(form),
          },
        ],
      };
    }
    if (form.classList.contains("order-transition")) {
      return { to_status: form.dataset.toStatus };
    }
    if (form.classList.contains("order-comp-line")) {
      return { reason: form.elements.reason.value, order_line_id: Number(form.dataset.lineId) };
    }
    if (form.classList.contains("order-line-edit")) {
      // The line's plate count: the hidden input the steppers set is in
      // `form.elements` (hidden inputs are elements, just not visible fields).
      return { plates: Number(form.elements.plates.value) };
    }
    if (form.classList.contains("order-add")) {
      // The dish, the plate count, and the checked topping ids (D3): the
      // endpoint's `modifiers` key is in LINE_FIELDS, so it is never refused.
      return { ...scalarPayload(form), modifiers: toppingIds(form) };
    }
    // order-cancel, order-comp, order-settle, order-line-remove:
    // the endpoint's keys are the visible field names, so the scalar body.
    return scalarPayload(form);
  }

  /**
   * The catalog screen's bodies (shared-topping-catalog 5.1): the endpoint's keys
   * are the form's field names, except `is_substitution`, which the endpoint wants
   * as a boolean — the check rides it whether ticked or not, so saving an option
   * can also clear the marker (an absent key would leave it untouched). The
   * whole-cent delta is a JSON number via `NUMERIC_FIELDS`.
   */
  function catalogPayload(form) {
    const payload = scalarPayload(form);
    const substitution = form.elements.is_substitution;
    if (substitution) payload.is_substitution = substitution.checked;
    return payload;
  }

  /**
   * The recipe page's topping-group toggle (shared-topping-catalog 6.1): the
   * attach endpoint takes the group id in the body, so the form posts it as a
   * whole number from its `data-group-id`; the detach endpoint takes it in the
   * URL and names no fields, so its body stays empty.
   */
  function groupReferencePayload(form) {
    if (form.classList.contains("recipe-group-attach")) {
      return { modifier_group_id: Number(form.dataset.groupId) };
    }
    return {};
  }

  /* --------------------------------------------------------- in-flight (FR-024) */

  function submitControls(form) {
    return [...form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]')];
  }

  function setBusy(form, busy) {
    for (const control of submitControls(form)) control.disabled = busy;
    form.setAttribute("aria-busy", busy ? "true" : "false");
  }

  /* ------------------------------------------------------------- sign-in guard */

  /** Absolute path only, no protocol-relative URL, never `/signin` itself (research R3). */
  function safeNext(value) {
    if (!value || !value.startsWith("/") || value.startsWith("//") || value === "/signin") return "/";
    return value;
  }

  function endpointOf(form) {
    return new URL(form.action, window.location.origin).pathname;
  }

  function isAuthForm(form) {
    const path = endpointOf(form);
    return path === AUTH_FORMS.login || path === AUTH_FORMS.logout;
  }

  /**
   * Whether this form's submit is posted as JSON by this script rather than left to
   * the browser's native submit.
   *
   * `data-method`/`data-kind` mark the entry forms whose endpoint is only known once
   * a cook has chosen something — the stock movement picker carries no `action`
   * until an ingredient is picked (the endpoint is built from that choice).
   * They are ours from the first click, so `localProblem` refuses an unchosen picker
   * with a message instead of the browser leaking the typed values into the URL.
   * The reports date window is a plain GET filter with neither marker and stays
   * native.
   */
  function isEndpointForm(form) {
    const path = endpointOf(form);
    if (path.startsWith("/api/") || path.startsWith("/auth/")) return true;
    return form.dataset.method !== undefined || form.dataset.kind !== undefined;
  }

  /* --------------------------------------------------------------- submitting */

  async function submit(form) {
    const region = statusRegion(form);
    const problem = localProblem(form);
    if (problem) {
      show(region, [problem], null, "error");
      return;
    }

    const path = endpointOf(form);
    clearShortfall(form);
    // The contract's hook is `data-method`; a page that sets no method posts JSON, so
    // the HTML form default (`get`) never reaches fetch — a GET cannot carry a body.
    const method = (form.dataset.method || (form.getAttribute("method") ?? "post")).toUpperCase();
    const payload =
      form.classList.contains("recipe")
        ? recipePayload(form)
        : form.classList.contains("order")
          ? orderPayload(form)
          : form.classList.contains("catalog")
            ? catalogPayload(form)
            : form.classList.contains("recipe-groups")
              ? groupReferencePayload(form)
              : scalarPayload(form);
    const auth = isAuthForm(form);

    setBusy(form, true);
    // FR-024: the region says the entry is going in while the request is outstanding,
    // so a cook who taps twice sees the first tap is already working.
    show(region, ["Recording the entry…"], null, "ok");
    let response;
    try {
      response = await fetch(form.action, {
        method: method,
        // `Origin` and the session cookie come from the browser, exactly as an API
        // client sends them (contracts/http-api.md §Auth).
        headers: { "content-type": "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (error) {
      setBusy(form, false);
      show(region, [`Could not reach the kitchen: ${error.message}`], null, "error");
      return;
    }

    if (!response.ok) {
      setBusy(form, false);
      const body = await response.json().catch(() => null);
      const error = body && body.error ? body.error : null;

      if (response.status === 401 && !auth) {
        // §7: keep what was typed, point at sign-in, refill after it succeeds.
        // The order screen (6.1) holds no order state of its own — every
        // write is server-side — so only the start form's entry is worth
        // keeping, in its scalar fields (the payload's nested `lines`
        // would not refill anyway).
        if (form.classList.contains("order-start")) savePending(form, scalarPayload(form));
        else if (!form.classList.contains("order")) savePending(form, payload);
        const link = document.createElement("a");
        link.href = `/signin?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
        link.textContent = "Sign in again";
        show(
          region,
          ["Your session has expired, so nothing was sent.",
            error && error.message ? error.message : "The kitchen refused the request (401).",
            "What you entered is kept — it goes back into this form once you are signed in."],
          link,
          "error",
        );
        return;
      }

      const lines = refusalLines(error, response.status);
      if (path === AUTH_FORMS.login) {
        // §3: state the refusal, keep the typed login name, focus the password.
        show(region, [error && error.message ? error.message : lines[0]], null, "error");
        const password = form.elements.password;
        if (password) password.focus();
        return;
      }

      show(region, lines, null, "error");
      fillShortfall(form, lines.slice(1, lines.length - 1));
      return;
    }

    // A recorded entry supersedes anything pending for this page (§7).
    clearPending();
    if (response.status === 204 || path === AUTH_FORMS.logout) {
      window.location.href = "/signin";
      return;
    }
    if (path === AUTH_FORMS.login) {
      const next = safeNext(form.elements.next ? form.elements.next.value : "");
      window.location.href = next;
      return;
    }

    const saved = await response.json().catch(() => null);
    if (form.classList.contains("recipe") && method === "POST") {
      // Creating a dish opens the editor the new version belongs to.
      if (saved && saved.id !== undefined) {
        window.location.href = `/recipes/${saved.id}`;
        return;
      }
    }
    const highlight = highlightSelector(form, saved);
    if (highlight) saveHighlight(highlight);
    // The write succeeded: empty the fields so the cook does not re-submit the
    // values they just recorded, then reload to re-read every figure (FR-012).
    clearForm(form);
    window.location.reload();
  }

  /* ------------------------------------------------------------- line editing */

  function addLine(form) {
    const template = document.getElementById("line-row");
    const container = form.querySelector(".lines");
    if (!template || !container) return;
    container.append(template.content.firstElementChild.cloneNode(true));
  }

  function refillLines(form, lines) {
    const container = form.querySelector(".lines");
    const template = document.getElementById("line-row");
    if (!container || !template || !Array.isArray(lines)) return;
    container.replaceChildren();
    for (const line of lines) {
      const row = template.content.firstElementChild.cloneNode(true);
      const select = row.querySelector("select[name=ingredient]");
      const quantity = row.querySelector('input[name="quantity"]');
      // The pending payload carries whichever key the line used; the kind is what
      // picks the right option when an ingredient and a recipe share an id.
      const kind = line.recipe_id !== undefined ? "recipe" : "ingredient";
      selectSource(select, kind, kind === "recipe" ? line.recipe_id : line.ingredient_id);
      if (quantity) quantity.value = line.quantity_per_batch ?? "";
      nameUnit(row);
      container.append(row);
    }
  }

  /** Name the unit the line's quantity is entered in, from the chosen option. */
  function nameUnit(row) {
    const select = row.querySelector("select[name=ingredient]");
    const unit = row.querySelector(".unit");
    if (!select || !unit) return;
    const option = select.selectedOptions[0];
    if (option && option.dataset.unit) unit.textContent = option.dataset.unit;
  }

  /* --------------------------------------------------------- refill after 401 */

  function refill(entry) {
    // The entry is keyed by page path, and that page holds at most one form of a
    // given kind/ingredient (the editor lives on /recipes/{id}, the create form on
    // /recipes), so kind + ingredient_id identifies the form exactly (§7).
    const form = [...document.querySelectorAll("form")].find(
      (candidate) =>
        kindOf(candidate) === entry.kind && String(ingredientIdOf(candidate) ?? "") === String(entry.ingredient_id ?? ""),
    );
    if (!form) return false;
    const fields = entry.fields || {};
    for (const [name, value] of Object.entries(fields)) {
      if (name === "lines" || Array.isArray(value)) continue;
      const element = form.elements[name];
      if (element) element.value = String(value);
    }
    if (fields.lines) refillLines(form, fields.lines);
    show(statusRegion(form), [
      "The values you entered before your session expired are back in this form. Submit it again.",
    ], null, "ok");
    return true;
  }

  /* --------------------------------------------------------- micro-feedback */

  const HIGHLIGHT_PREFIX = "crepos-highlight:";

  /** The CSS selector of the row a successful write just changed, or null. */
  function highlightSelector(form, saved) {
    const path = endpointOf(form);
    if (path === "/api/ingredients" && saved && saved.id !== undefined) {
      return `tr.stock-row[data-ingredient-id="${saved.id}"]`;
    }
    if (path === "/api/production" && saved && saved.id !== undefined) {
      return `article.run[data-entry-id="${saved.id}"]`;
    }
    const orderMatch = path.match(/^\/api\/orders\/(\d+)/);
    if (orderMatch && form.classList.contains("order")) {
      // Any order write (line edits, transition, cancel, comp, settle, intake):
      // the order section the page reloads to re-read is marked.
      return `section.order[data-order-id="${orderMatch[1]}"]`;
    }
    const catalogMatch = path.match(/^\/api\/modifier-groups\/(\d+)/);
    if (catalogMatch) {
      // Any catalog write (group create, rename, hide, option create, edit, hide):
      // the group article the page reloads to re-read is marked. A brand-new group
      // has no article yet; the flash simply finds nothing.
      return `article.catalog-group[data-group-id="${catalogMatch[1]}"]`;
    }
    const categoryMatch = path.match(/^\/api\/categories\/(\d+)/);
    if (categoryMatch) {
      // Any category write (rename, reorder, retire): the category article the
      // page reloads to re-read is marked. A brand-new category (POST
      // /api/categories) carries no id in its path yet; the flash simply finds
      // nothing.
      return `article.category[data-category-id="${categoryMatch[1]}"]`;
    }
    const groupRefMatch = path.match(/^\/api\/recipes\/(\d+)\/modifier-groups(?:\/(\d+))?$/);
    if (groupRefMatch && form.classList.contains("recipe-groups")) {
      // A topping toggle (attach or detach, 6.1): the group row the page reloads
      // to re-read is marked. The detach form carries the group id in its URL;
      // the attach form carries it in `data-group-id`.
      const groupId = groupRefMatch[2] ?? form.dataset.groupId;
      return groupId ? `article.topping-group[data-group-id="${groupId}"]` : null;
    }
    return null;
  }

  function saveHighlight(selector) {
    const store = storage();
    if (!store) return;
    try {
      store.setItem(HIGHLIGHT_PREFIX + window.location.pathname, selector);
    } catch {
      /* ignored */
    }
  }

  /**
   * Briefly flash the row/item a successful write just changed (micro-feedback).
   * The page has already reloaded and re-read every figure from the database, so
   * this only marks the row the write touched — it computes nothing. The flash
   * animation is gated behind `@media (prefers-reduced-motion: reduce)` in app.css,
   * so users who ask for less motion see no animation.
   */
  function applyHighlight() {
    const store = storage();
    if (!store) return;
    const key = HIGHLIGHT_PREFIX + window.location.pathname;
    let selector = null;
    try {
      selector = store.getItem(key);
    } catch {
      return;
    }
    if (!selector) return;
    try {
      store.removeItem(key);
    } catch {
      /* ignored */
    }
    const element = document.querySelector(selector);
    if (!element) return;
    element.classList.add("flash");
    element.addEventListener("animationend", () => element.classList.remove("flash"));
    // Fallback for when the animation is suppressed (reduced motion): drop the class anyway.
    setTimeout(() => element.classList.remove("flash"), 2500);
  }

  /* ----------------------------------------------------------- stock filter */

  function nameOf(element) {
    const cell = element.querySelector("td.name");
    if (cell) return cell.textContent.trim();
    const heading = element.querySelector("h3");
    if (!heading) return element.textContent.trim();
    const clone = heading.cloneNode(true);
    const balance = clone.querySelector(".balance");
    if (balance) balance.remove();
    return clone.textContent.trim();
  }

  // Regions carrying the filter's own note, so clearing the filter hides only that.
  const filterNotes = new WeakSet();

  /**
   * Apply the name filter and the "show only low stock" tick together (research R11).
   * Both are presentation only: they toggle `hidden` on the balance rows and
   * never touch a write path or the server-computed "N item(s) on file,
   * M item(s) below minimum" line. A row is visible when its name matches AND it
   * is low stock (if the tick is on). Low status is read from the server-printed
   * `is-low` class on the balance row, never recomputed here.
   */
  function applyStockVisibility(filter, lowOnly) {
    const query = filter ? filter.value.trim().toLowerCase() : "";
    const onlyLow = lowOnly ? lowOnly.checked : false;
    const lowIds = new Set(
      [...document.querySelectorAll("tr.stock-row.is-low[data-ingredient-id]")].map((row) => row.dataset.ingredientId),
    );
    const items = document.querySelectorAll("tr.stock-row[data-ingredient-id]");
    const shown = new Set();
    for (const item of items) {
      const matchesName = query === "" || nameOf(item).toLowerCase().includes(query);
      const matchesLow = !onlyLow || lowIds.has(item.dataset.ingredientId);
      const hidden = !(matchesName && matchesLow);
      item.hidden = hidden; // research R11: only the `hidden` attribute changes
      if (!hidden) shown.add(item.dataset.ingredientId);
    }
    const region = statusRegion(null);
    if (!region) return;
    if (query === "" && !onlyLow) {
      if (filterNotes.has(region)) {
        filterNotes.delete(region);
        region.hidden = true;
        region.replaceChildren();
      }
      return;
    }
    // The "N item(s) on file, M item(s) below minimum" line is server-computed and is
    // left alone; this only says what the filters did to the visible list (research R11).
    filterNotes.add(region);
    const total = new Set([...items].map((item) => item.dataset.ingredientId)).size;
    const reason = onlyLow ? " (low stock only)" : "";
    show(
      region,
      shown.size
        ? [`${shown.size} of ${total} item(s) shown${reason}.`]
        : ["Nothing matches the current filters — untick \"Show only low stock\" or clear the filter to see all items."],
      null,
      "ok",
    );
  }

  /* -------------------------------------------------------------------- wiring */

  for (const form of document.querySelectorAll("form")) {
    // The endpoint is read at submit time, not at load: the stock pickers set their
    // `action` only after an ingredient is chosen, so a load-time check left them
    // unwired and their submit fell back to a native GET that recorded nothing.
    form.addEventListener("submit", (event) => {
      if (!isEndpointForm(form)) return; // native submit: the reports date-window filter
      // FR-024: one request at a time per form.
      if (form.getAttribute("aria-busy") === "true") {
        event.preventDefault();
        return;
      }
      event.preventDefault();
      void submit(form);
    });

    const add = form.querySelector(".add-line");
    if (add) add.addEventListener("click", () => addLine(form));

    form.addEventListener("click", (event) => {
      if (event.target.closest(".remove-line")) {
        const row = event.target.closest(".line");
        if (row) row.remove();
      }
    });

    form.addEventListener("change", (event) => {
      if (event.target.name !== "ingredient") return;
      const row = event.target.closest(".line");
      if (row) nameUnit(row);
    });
  }

  const filter = document.querySelector("#stock-filter, input[data-stock-filter]");
  const lowOnly = document.querySelector("#low-stock-only");
  if (filter) {
    filter.addEventListener("input", () => applyStockVisibility(filter, lowOnly));
    filter.addEventListener("search", () => applyStockVisibility(filter, lowOnly));
  }
  if (lowOnly) {
    lowOnly.addEventListener("change", () => applyStockVisibility(filter, lowOnly));
  }

  // §7: the page a staff member returns to after signing in gets their values back.
  const entry = readPending();
  if (entry) {
    if (refill(entry)) clearPending();
    else clearPending(); // the page no longer offers that form: nothing left to restore
  }

  // Single-card movement picker: one card lets a cook pick the ingredient and the
  // movement kind instead of a form per ingredient. The endpoint posted to is built
  // from that choice (`/api/ingredients/{id}/{kind}`) — still the T021 endpoints, so
  // the page keeps no second write path (INV-1). Only the chosen kind's inputs are
  // enabled, so `scalarPayload` sends exactly that endpoint's keys; the picker
  // carries no `name` and never leaks into the payload. No figure is computed here —
  // the unit label is the server-printed unit.
  function selectedOption(select) {
    return select ? select.selectedOptions[0] || null : null;
  }

  function updateUnitLabel(form) {
    const option = selectedOption(form.querySelector(".ingredient-picker"));
    const unit = option && option.dataset.unit ? option.dataset.unit : "";
    for (const span of form.querySelectorAll(".unit")) span.textContent = unit ? `(${unit})` : "";
  }

  const movementForm = document.querySelector("form.movement-picker");
  if (movementForm) {
    const ingredient = movementForm.querySelector("#movement-ingredient");
    const kind = movementForm.querySelector("#movement-type");
    const sync = () => {
      const id = ingredient.value;
      const type = kind.value;
      movementForm.action = id ? `/api/ingredients/${id}/${type}` : "";
      for (const group of movementForm.querySelectorAll(".movement-fields")) {
        const active = group.dataset.type === type;
        group.hidden = !active;
        for (const input of group.querySelectorAll("input")) input.disabled = !active;
      }
      updateUnitLabel(movementForm);
    };
    ingredient.addEventListener("change", sync);
    kind.addEventListener("change", sync);
    sync();
  }

  // Deduction preview: show only the selected dish's lines (FR-014, FR-012).
  // Presentation only — every figure is server-rendered; this only toggles `hidden`
  // on the `article.preview[data-recipe-id]` blocks when the dish picker changes.
  const dishPicker = document.querySelector('form.production select[name="recipe_id"]');
  if (dishPicker) {
    const previews = [...document.querySelectorAll("article.preview[data-recipe-id]")];
    const syncPreview = () => {
      const chosen = dishPicker.value;
      for (const preview of previews) {
        preview.hidden = preview.dataset.recipeId !== chosen;
      }
    };
    dishPicker.addEventListener("change", syncPreview);
    syncPreview();
  }

  // Order intake screen (change 6.1): the line steppers are the order's edit
  // controls. A press sets the line form's hidden plate count and submits it
  // through the shared core above, so the endpoint stays the only write path
  // (INV-1) and the page reloads to re-read the order from the database
  // (FR-012). The − is disabled at one plate, so a press never asks for a
  // count below the service's minimum.
  for (const form of document.querySelectorAll("form.order-line-edit")) {
    for (const button of form.querySelectorAll("button.order-dec, button.order-inc")) {
      button.addEventListener("click", () => {
        const plates = form.elements.plates;
        const step = button.classList.contains("order-inc") ? 1 : -1;
        const next = Number(plates.value) + step;
        if (next < 1) return;
        plates.value = String(next);
        form.requestSubmit();
      });
    }
  }

  // Topping picker (intake-topping-picker, D2; tap-first-dish-grid D4): swap the
  // hidden topping block when the dish radio changes. The dish is a radio group
  // named `recipe_id`, so the form listens for the group's bubbled `change` and
  // reads `form.elements.recipe_id` — a RadioNodeList whose value is the checked
  // card's dish id. The chosen dish's block shows; every other block hides and
  // its checks clear, so a check can never ride a line for a dish that does not
  // own it — `toppingIds` collects checks from the whole form, visible or not.
  // The sync also runs on load, after the 401 refill above has restored the
  // dish, so the dish the radios start on already shows its block — the same
  // pattern as the production screen's preview.
  for (const form of document.querySelectorAll("form.order-start, form.order-add")) {
    const dish = form.elements.recipe_id;
    const blocks = [...form.querySelectorAll(".order-toppings[data-recipe-id]")];
    const syncToppings = () => {
      const chosen = dish ? dish.value : "";
      for (const block of blocks) {
        const active = block.dataset.recipeId === chosen;
        block.hidden = !active;
        if (!active) {
          for (const input of block.querySelectorAll("input.order-topping")) input.checked = false;
        }
      }
    };
    // The radio change event bubbles; only the dish group's radios re-point the
    // blocks — the topping checkboxes carry no name, the other groups differ.
    form.addEventListener("change", (event) => {
      if (event.target.name !== "recipe_id") return;
      syncToppings();
    });
    syncToppings();
  }

  // Print hook (feature 005): the kitchen ticket's "Print ticket" button opens the
  // browser print dialog; the ticket's print layout is `@media print` in app.css.
  for (const button of document.querySelectorAll("button[data-print]")) {
    button.addEventListener("click", () => window.print());
  }

  // Local times (critique F5): upgrade each server-printed UTC timestamp to the
  // reader's own zone at minute precision. The server text stays the no-JS
  // truth; this only changes what the eyes get, and skips what it cannot parse.
  function localTimes() {
    const format = new Intl.DateTimeFormat(undefined, {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
      timeZoneName: "short",
    });
    for (const node of document.querySelectorAll("time[datetime]")) {
      const stamp = new Date(node.getAttribute("datetime"));
      if (Number.isNaN(stamp.getTime())) continue;
      node.textContent = format.format(stamp);
    }
  }
  localTimes();

  // Micro-feedback: flash the row/item a successful write just changed, after the
  // reload that re-read the figures from the database.
  applyHighlight();
})();
