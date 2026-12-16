# Phase 5: Sales Orders, Reservations, Picking & Dispatch

Version 0.6.0. This phase adds the outbound flow end to end:

Sales order → confirmation → FEFO/FIFO reservation → scan-verified picking → dispatch → customer traceability.

The only stock writes are the reservation counters and DISPATCH ledger rows, and both are written by `InventoryService`.

Out of scope, as agreed: analytics dashboards, forecasting, spoilage prediction, offline sync, external logistics and courier APIs.

Schema and decisions were signed off before migrating; see [database-design.md §7](../database-design.md).

## 1. Sales orders

**Lifecycle**

- Explicit steps: DRAFT → SUBMITTED → CONFIRMED.
  - SUBMITTED → DRAFT is a reopen and needs a reason.
  - An order can be cancelled up to its first dispatch.
  - PARTIALLY_DISPATCHED → DISPATCHED is a short-close and needs a reason.
- After confirmation the status is derived from the documents: CONFIRMED, PARTIALLY_RESERVED, RESERVED, PICKING, PARTIALLY_DISPATCHED, DISPATCHED.

**Lines**

- Each line has a product, an optional grade (no grade means any saleable grade), crates and/or kg, an optional unit price and notes.
- Crates and kg are independent and must be units the product tracks. Rejected grades cannot be ordered.
- Ordered quantities are never changed to fit stock. Shortages are reported per line.

**Rules**

- Creating, editing or confirming an order never touches stock.
- Only drafts are editable.
- Confirmation needs `sales_orders.confirm`, and the order's creator cannot confirm it (Super Admin is exempt).
- Confirmation re-checks that the customer, products and warehouse are still active.
- Duplicate confirmation returns 409.

## 2. Availability and FEFO/FIFO allocation

**Eligible stock for a line:**

- the same product;
- the requested grade (exact), or any grade if none was requested;
- the order's fulfilment warehouse;
- a non-quarantine batch in an active BIN, with the bin's zone and rack also active;
- free stock (on hand − reserved) greater than zero;
- an **actual** supplier best-before that has not passed.

**Never eligible:**

- quarantine or rejected stock;
- pending inspection or putaway (not in a balance);
- in-transit stock;
- stock reserved by other orders;
- expired stock.

**Ranking (stored on every reservation and shown in the UI)**

| Basis | Used when | Order |
|---|---|---|
| `BEST_BEFORE` | The supplier gave an actual best-before | Earliest first (FEFO) |
| `ESTIMATED_EXPIRY` | There is no actual date, but a shelf-life estimate exists | Earliest first, interleaved with best-before dates; labelled *estimated* |
| `RECEIVED_DATE` | Neither date exists | FIFO by received time, after all dated stock |

Ties are broken by received time, then batch code, then location code.

- A *passed estimate* does not block allocation; it is flagged instead. Only an actual best-before in the past blocks.
- No date is ever invented.

**Algorithm**

- The allocator walks the ranked list once. From each balance it takes min(still wanted, free) **for each ordered unit independently**.
- A unit the line didn't order is not reserved. Its actual quantity is measured at picking and drawn from unreserved stock at dispatch.
- Each piece is reserved through `InventoryService.reserve_up_to` under the batch and balance row locks. It takes only what is free at that moment, so two orders can never reserve the same stock.
- Whatever remains is reported as a shortage, and the line stays partially reserved. Allocating again later tops up only the shortfall.

**Preview**

`GET /sales-orders/{id}/allocation-preview` returns the same plan without reserving anything. It is available for submitted and confirmed orders.

**Availability view**

`GET /stock/availability` shows these separate buckets, which are never added together: physical (saleable bins), reserved, available, expired, quarantine, in transit, and pending putaway. It also lists every saleable balance in allocation order, with the reason any balance is excluded.

## 3. Reservations

- Each `stock_reservations` row covers one order line on one (batch, location). It records reserved, consumed and released quantities per unit, the status, and the allocation basis, date and rank.
- **Statuses:** ACTIVE, PARTIALLY_CONSUMED, CONSUMED, RELEASED, CANCELLED.
- The balance holds the totals in `reserved_crates` and `reserved_kg`. The database enforces `CHECK(0 <= reserved <= on hand)`, so it is impossible to over-reserve even outside the service.
- Reserving and releasing write **no ledger rows**, because physical stock does not change. They are audited (ALLOCATE and RELEASE) with the balance figures.
- **Releases happen on:**
  - order cancellation;
  - short-close;
  - a manual release (`reservations.release`, reason required; refused while the reservation is on an open picking task);
  - a supervisor's RELEASE_SHORTFALL resolution.
- **Phase 4 operations** (wastage, adjustment decreases, transfers out, count reconciliation) can only use unreserved stock. This is checked early with a friendly message, and again under lock in `InventoryService._post`.

## 4. Picking

**Generating tasks**

Generating a task (`picking.assign`) creates one task with a line per reservation that is not already on a task, ordered by bin code.

- `to_pick_*` is the remaining reservation for each ordered unit.
- `NULL` means the unit is measured only.

**Task lifecycle**

- PENDING → ASSIGNED → IN_PROGRESS → PICKED, or PARTIALLY_PICKED when a shortfall was released.
- The task shows EXCEPTION while an exception is open. It can be cancelled before anything is picked.
- Picking is done by the assignee, or by a supervisor with `picking.assign`.

**Scanning**

- The scanned code is normalised the same way as Phase 3 lookup, then compared with the line's batch.
- A match records the scan. A mismatch returns `matched: false` and is audited; nothing else changes.
- The quantity can only be recorded after a matching scan. A scan identifies the batch; it is not a measurement.

**Recording picks**

- The picker enters the actual crates and kg picked.
- Picking more than reserved is refused by both the service and a DB CHECK (`picked <= to_pick`).
- Partial picks are allowed, but a line must be fully picked, or have a resolved exception, before the task can be completed.

**Exceptions**

- Types: SHORTAGE, DAMAGED, LOCATION_DISCREPANCY, WRONG_BATCH. A supervisor with `picking.exceptions` resolves them:
  - **RELEASE_SHORTFALL:** the unpicked part of the reservation is released.
  - **REPICK:** the scan is cleared so the line can be picked again.
  - **ACCEPT_AS_IS:** the line is closed as picked, and any unpicked reservation stays until dispatch or short-close.
- Exceptions never change stock, and reservations change only through RELEASE_SHORTFALL.

**No stock movement**

Picking moves no stock; there is no staging location. Stock leaves its bin only when a dispatch is confirmed.

## 5. Dispatch

**Lifecycle:** DRAFT → READY → DISPATCHED. DRAFT and READY can be CANCELLED. A confirmed dispatch cannot be cancelled.

**What can be dispatched**

- Lines come from picked lines of *completed* tasks: picked − dispatched − quantities already held by other open dispatches.
- Several dispatches per order are supported (partial dispatch).

**Confirmation** (`dispatch.confirm`)

Within one transaction, for each line in (batch, location) order:

- lock the picking line and the reservation;
- check the reservation belongs to the order;
- re-check the quantity against picked − dispatched;
- post one **DISPATCH** row through `InventoryService.dispatch`:
  - the deltas are −crates and −kg, independently;
  - the order's own reservation is consumed by the reserved part;
  - any measured-only unit must come from unreserved stock;
  - the row carries `sales_order_id`, `reference_type="dispatch"` and dedupe key `dispatch_line:<id>`;
- update the picked-line dispatched quantities and the reservation's consumed quantities.

The order status is then derived again.

**Safety:** a failure on any line rolls back every line (tested). A second confirmation returns 409, and an identical retry with the same key replays.

## 6. InventoryService changes

| Change | Detail |
|---|---|
| `reserve_up_to` / `release` | Change only `reserved_*` under the batch → balance locks, and never create or remove physical stock |
| `dispatch` | DISPATCH posting through the shared `_post` (`consume_reserved` and `sales_order_id`) |
| `_post` | Every non-dispatch decrease now refuses to touch reserved stock |
| `reserved_of` | Read helper used by the Phase 4 friendly checks |

The ledger is still append-only, the architecture test still passes, and no other module writes balances or movements.

## 7. Forward traceability

**Chain**

`GET /traceability` returns one row per confirmed dispatch line:

supplier → PO → GRN → inspection → batch → warehouse/bin → sales order → dispatch → customer.

- Every link comes from stored foreign keys.
- It can be searched by customer, order, dispatch, batch, product or GRN, and filtered by id.
- Drafts and cancelled dispatches never appear.

**Batch view**

`GET /traceability/batches/{id}` adds the batch's source, current on-hand balances, full movement history and every delivery.

## 8. Permissions (15 new, seeded by migration 0006)

| Permission | Admin / Super Admin | Warehouse Manager | Warehouse Staff | Sales Staff | Quality Inspector |
|---|---|---|---|---|---|
| sales_orders.read | ✓ | ✓ | ✓ | ✓ | |
| sales_orders.create / edit / submit | ✓ | ✓ | | ✓ | |
| sales_orders.confirm (also cancel, short-close) | ✓ | ✓ | | | |
| stock.availability | ✓ | ✓ | ✓ | ✓ | |
| stock.allocate, reservations.release | ✓ | ✓ | | | |
| picking.read | ✓ | ✓ | ✓ | ✓ | |
| picking.assign, picking.exceptions | ✓ | ✓ | | | |
| picking.complete | ✓ | ✓ | ✓ | | |
| dispatch.create | ✓ | ✓ | ✓ | | |
| dispatch.confirm | ✓ | ✓ | | | |
| traceability.read | ✓ | ✓ | ✓ | ✓ | ✓ |

Totals: Super Admin 59, Admin 58, Manager 45, Staff 22, Sales 13, Inspector 14.

Everything is warehouse-scoped. **Audit actions:** CREATE, SUBMIT, REOPEN, APPROVE (confirm), ALLOCATE, RELEASE, ASSIGN, SCAN, PICK, EXCEPTION, RESOLVE, COMPLETE, DISPATCH, CANCEL, SHORT_CLOSE.

## 9. Database (migration 0006)

**New tables**

`sales_orders`, `sales_order_lines`, `stock_reservations`, `picking_tasks`, `picking_task_lines`, `picking_exceptions`, `dispatches`, `dispatch_lines`.

- They carry status, quantity, usage, no-over-pick and dispatch-within-picked CHECKs.
- Order, task and dispatch numbers are unique, as is `dispatch_lines.movement_id`.
- Row-level security is enabled on all of them.

**Changed tables**

- `inventory_balances`: added `reserved_crates` / `reserved_kg` with CHECK `0 <= reserved <= on hand`.
- `inventory_movements`: added type `DISPATCH` (sign CHECK ≤ 0) and `sales_order_id`.

**Verification**

- Upgrade, downgrade to 0005 and upgrade again ran on the dev DB, and `alembic check` reports no drift.
- Downgrade refuses to run once dispatches or active reservations exist.
- **To apply:** run `python -m uv run alembic upgrade head`; for Supabase, use the same command with the Supabase `DATABASE_URL`.

## 10. API

| Area | Endpoints |
|---|---|
| Orders | `GET/POST /sales-orders`, `GET /sales-orders/summary`, `GET/PUT /sales-orders/{id}`, `POST …/submit, reopen, confirm, cancel, short-close` |
| Allocation | `GET /stock/availability`, `GET /sales-orders/{id}/allocation-preview`, `POST /sales-orders/{id}/allocate` |
| Reservations | `GET /reservations`, `POST /reservations/{id}/release` |
| Picking | `POST /sales-orders/{id}/picking-tasks`, `GET /picking-tasks`, `GET /picking-tasks/{id}`, `GET …/pickers`, `POST …/assign, start, complete, cancel`, `POST …/lines/{line}/scan, pick, exceptions`, `GET /picking-exceptions`, `POST /picking-exceptions/{id}/resolve` |
| Dispatch | `GET /sales-orders/{id}/dispatchable`, `GET/POST /dispatches`, `GET /dispatches/{id}`, `POST …/ready, confirm, cancel` |
| Traceability | `GET /traceability`, `GET /traceability/batches/{id}` |

There are 38 operations in total. Every write needs an `Idempotency-Key`.

## 11. Frontend pages

| Page | Route |
|---|---|
| Sales Dashboard | `/sales` |
| Sales Orders List | `/sales-orders` |
| Create Sales Order | `/sales-orders/new` (`/sales-orders/:id/edit` for drafts) |
| Sales Order Details | `/sales-orders/:id` |
| Order Confirmation | `/sales-orders/:id/confirm` (shows the allocation preview) |
| Stock Availability | `/availability` |
| Batch Allocation Details | `/sales-orders/:id/allocation` (FEFO/FIFO reasoning per piece) |
| Reservation Management | `/reservations` |
| Picking Dashboard | `/picking` |
| Picking Task Details | `/picking/:id` |
| Barcode Scanning | `/picking/:id/scan` (keyboard-wedge scanner, bin-first instructions) |
| Picking Exceptions | `/picking/exceptions` |
| Dispatch Dashboard | `/dispatches` |
| Create Dispatch | `/dispatches/new` |
| Dispatch Details | `/dispatches/:id` |
| Customer Traceability | `/traceability`, `/traceability/batches/:id` |

## 12. Tests: actual results

**Backend**

- `pytest`: 297 passed in the final full run (259 from Phases 0–4 plus 38 new).
- `ruff check`, `ruff format` and `mypy app tests` are clean. One test-helper type annotation was fixed after the full run; the 38 Phase 5 tests were re-run afterwards and passed.

**New test files**

- `test_sales_allocation.py` (23): order entry and validation, confirmation rules, cancellation, availability buckets, FEFO order, the estimate and FIFO fallbacks, expired exclusion, partial and top-up allocation, grade and warehouse restrictions, independent units, double-booking, the DB CHECK, release, idempotency and preview.
- `test_picking_dispatch.py` (13): task generation, scan validation (wrong batch, normalisation), over-pick, assignee rules, SHORTAGE / DAMAGED / ACCEPT_AS_IS resolutions, partial and full dispatch, measured-only units, duplicate confirm, rollback, cancel after picking, audit and traceability.
- `test_sales_concurrency.py` (2, real threads): two orders reserving the same stock, and one order allocated twice at the same moment.

**Mutation check:** with the batch and balance `FOR UPDATE` locks removed, the double-booking concurrency test fails, as it should. The same-order race is still serialised by the order row lock.

**Frontend:** `npm run check` (type check, lint, build) passes. The only warnings are the old ones in the shadcn files and `use-mobile`.

**End-to-end:** 76/76 checks through the Vite proxy against v0.6.0 on the dev database.

**Phase 4 fix found while building:** the Stock Overview and Stock by Location pages loaded grades from a non-existent `/grades` URL, so their grade filters were empty. They now use `/product-grades`.

## 13. Known limitations

- There is no staging location, so picked stock stays in its bin (reserved) until dispatch.
- An order is fulfilled from one warehouse only.
- Allocation is greedy per line, in line order. A later line of the same product cannot take stock an earlier line already reserved.
- An order line that orders only crates (for a product weighed as well) does not reserve kg. The measured kg must be unreserved at dispatch time.
- A short pick in weight alone still needs an exception resolution before the task can be completed.
- A confirmed dispatch cannot be reversed in the app. Customer returns are not modelled.
- Migrations have not been applied to Supabase yet (no credentials).
