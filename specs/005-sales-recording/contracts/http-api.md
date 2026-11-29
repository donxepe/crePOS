# HTTP API Contract: Sales Recording

**Feature**: `specs/005-sales-recording` | **Date**: 2026-12-05

JSON over HTTP, same rules as `specs/001-dark-kitchen-management/contracts/http-api.md`:
money is a 2 dp decimal string, times are ISO-8601 with offset, every non-2xx is
the shared envelope, every protected endpoint needs a session, and every
state-changing request needs the matching `Origin`.

## Sales

| Method | Path | Request | Success |
|---|---|---|---|
| POST | `/api/sales` | `{lines: [{recipe_id, plates}], payment_method}` | 201 sale (below) |
| GET | `/api/sales?from&to` | — | 200 array of sale objects, newest first; both bounds inclusive, bare date = whole UTC day |
| GET | `/api/sales/{sale_id}` | — | 200 sale object |

`lines` is a non-empty list; `plates` is a whole number ≥ 1; repeated
`recipe_id`s merge into one line with the plate counts summed.
`payment_method` is exactly one of `CASH`, `CARD`, `TRANSFER` (exact names).

Sale object:

```json
{
  "id": 7,
  "user": {"id": 1, "login_name": "chef", "display_name": "Chef"},
  "created_at": "2026-12-05T18:32:04+00:00",
  "payment_method": "CASH",
  "total": "7.50",
  "lines": [
    {"recipe_id": 1, "recipe_name": "Crêpe Classique", "recipe_version_id": 3,
     "version": 1, "plates": 2, "unit_price": "3.00", "line_total": "6.00"}
  ]
}
```

`unit_price` is the pinned version's selling price at sale time; `total` sums
the stored `line_total`s. A later recipe save never changes a recorded sale
(INV-3, INV-5).

## Refusals (all in the shared envelope, all write nothing)

| Situation | Status | Code |
|---|---|---|
| `lines` empty / malformed, `plates` not a whole number ≥ 1, unknown field | 400 | `VALIDATION_ERROR` |
| `payment_method` outside the set (message names the set) | 400 | `VALIDATION_ERROR` |
| unknown `recipe_id`, or a dish with no saved version (message names it) | 404 | `NOT_FOUND` |
| unknown `sale_id` on GET | 404 | `NOT_FOUND` |
| no session / wrong Origin | 401 | `UNAUTHORIZED` |

## Conformance

1. `POST /api/sales` on valid input writes exactly one `sale` row and one
   `sale_line` row per distinct dish; `total` equals the sum of `line_total`s.
2. A refused `POST /api/sales` leaves zero observable state change: the sales
   list before and after is identical.
3. Recording a sale changes no stock balance and writes no stock movement.
4. `GET /api/sales/{id}` returns byte-identical figures to the same sale in
   `GET /api/sales`.
5. A recipe save that changes the selling price after a sale does not change
   that sale's `total`; the next sale charges the new price.
