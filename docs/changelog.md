# Changelog

User-visible changes, newest first (constitution: Definition of Done).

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
