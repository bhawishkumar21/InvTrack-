# Phase 4: Inventory Operations & Stock Control

Version 0.5.0. This phase adds inventory views and four stock-control workflows: transfers, adjustments, physical stock counts and wastage. Every stock change still goes through `InventoryService`, the only writer of the ledger and balances.

Out of scope, as agreed: customer orders, reservations, FEFO/FIFO allocation, picking, dispatch, forward traceability, analytics, offline sync and expiry alerts.

## 1. Principles

| Rule | How it is enforced |
|---|---|
| Only `InventoryService` writes stock | All postings go through `services/inventory.py`. The architecture test scans `app/` and still passes. |
| The ledger is append-only | Phase 3 trigger. Corrections are new `ADJUSTMENT_*` / `RECONCILIATION_*` rows. |
| No document posts twice | Each ledger row has a UNIQUE `dedupe_key`. Document status changes happen under a row lock. Requests carry an `Idempotency-Key`. |
| No negative stock | Checked under lock before posting. Backed by `CHECK(crates >= 0, kg >= 0)` on balances. |
| Movement sign matches its type | New `CHECK delta_sign_matches_type`: increases have deltas ≥ 0, OUT/decrease/WASTAGE have deltas ≤ 0. |
| All or nothing | Each request is one transaction. A failure after the OUT row of a transfer rolls back everything (tested). |
| Segregation of duties | A requester (or reporter) cannot approve or reject their own document. A count's creator or submitter cannot review it. Super Admin is exempt. |
| Warehouse scoping | Lists and details are scoped to the user's warehouses. Transfers need access to both warehouses to request or approve, the source to dispatch, and the destination to receive. |

**Dedupe keys** are `putaway_line:<id>` (backfilled for Phase 3 rows), `transfer:<id>:out` and `:in`, `adjustment:<id>:dec` and `:inc`, and `wastage:<id>`.

## 2. InventoryService changes

`_post(...)` is the single internal posting routine. It:
- locks or creates the (batch, location) balance;
- optionally checks the balance still equals an expected value;
- refuses a negative result;
- updates the balance and appends the ledger row with the before/after quantities.

Callers lock the batch first, then balances in location-id order.

| Function | Movement(s) |
|---|---|
| `transfer_local` | `TRANSFER_OUT` and `TRANSFER_IN` in one transaction. Both balances are locked in id order, so opposite transfers do not deadlock (tested). |
| `transfer_out` | `TRANSFER_OUT` (inter-warehouse dispatch). |
| `transfer_in` | `TRANSFER_IN`, with `related_movement_id` pointing to the OUT row. |
| `apply_correction` | `ADJUSTMENT_*` or `RECONCILIATION_*`. Crates and kg are independent, so one correction can post a DECREASE row and an INCREASE row. |
| `apply_wastage` | `WASTAGE` |
| `putaway` (Phase 3) | Unchanged, except it now sets `dedupe_key` and takes the balance's warehouse from the location. |

Ledger rows now also carry `from_location_id`, `to_location_id` and `related_movement_id`.

## 3. Transfers

**Lifecycle:**
- Same warehouse: DRAFT → PENDING_APPROVAL → APPROVED → COMPLETED.
- Between warehouses: DRAFT → PENDING_APPROVAL → APPROVED → IN_TRANSIT → COMPLETED.
- PENDING_APPROVAL → REJECTED is final.
- DRAFT, PENDING_APPROVAL and APPROVED can be CANCELLED.

**Rules:**
- The batch (and therefore its grade and dates) never changes, and no new batch is created.
- Accepted stock moves only into BINs and quarantine stock only into QUARANTINE locations. The destination must be active, including its parents, and its warehouse active.
- Source stock is checked when the transfer is requested, approved and executed. Approval does **not** reserve stock: execution re-checks under lock and fails with 422 if the stock is gone.
- In-transit stock is in no location, so it is never saleable. It is reported against the destination warehouse (`in_transit_*` in the summary and dashboard).
- An IN_TRANSIT transfer cannot be cancelled; it must be received.
- Company-wide stock (on hand + in transit) is unchanged by any transfer (tested).
- A balance's warehouse is its location's warehouse. A batch keeps its receiving warehouse for traceability, and users of a warehouse that holds or is receiving its stock can see it.

## 4. Adjustments

**Lifecycle:** DRAFT → PENDING_APPROVAL → APPROVED → APPLIED. PENDING_APPROVAL → REJECTED. DRAFT, PENDING_APPROVAL and APPROVED can be CANCELLED.

**Rules:**
- Deltas are signed, and a reason is required (at least 3 characters).
- The location type must suit the batch.
- No negative result: checked at request time and again under lock at apply time.
- Applying stores `balance_before_*` and `balance_after_*` on the document, and records them in the APPLY audit entry.

## 5. Physical stock counts

**Lifecycle:** OPEN → SUBMITTED → APPROVED. SUBMITTED → OPEN (returned with a reason). OPEN and SUBMITTED can be CANCELLED.

**Rules:**
- **Scope:** a warehouse, or a zone, rack, bin or quarantine area including everything below it. Creating a count snapshots every non-zero balance in scope as one line.
- Counters enter physical crates and kg; variance = physical − system. Submitting requires every tracked unit on every line.
- **Counting never changes stock.**
- On approval, each line with a variance generates one APPROVED adjustment of type PHYSICAL_COUNT.
  - The adjustment stores the counted system quantity (`expected_*`).
  - `stock_count_line_id` is UNIQUE, so one adjustment per line at most.
  - With `apply: true`, the default, which needs `adjustments.apply`, the adjustments are applied in the same transaction as RECONCILIATION movements.
- If any balance changed since it was counted, approval fails with 409 and nothing is applied. Fix it by returning the count, choosing **refresh** (re-snapshot, keeping entries), recounting and resubmitting.
- A count is approved once, and an adjustment applies once, so a reconciliation cannot be applied twice (tested).

## 6. Wastage

- **Reasons:** SPOILAGE, PHYSICAL_DAMAGE, HANDLING_LOSS, QUALITY_DETERIORATION, OTHER.
- **Lifecycle:** the same as adjustments.
- **Rules:**
  - A description is required.
  - `occurred_at` cannot be in the future (5-minute clock tolerance).
  - Wastage can be recorded against saleable or quarantine stock.
  - Applying posts one WASTAGE row and stores the before/after balance.

## 7. Permissions

Eleven new permissions are seeded by migration 0005. `test_catalog` checks the database matches the code.

| Permission | Super Admin / Admin | Warehouse Manager | Warehouse Staff | Quality Inspector | Sales |
|---|---|---|---|---|---|
| transfers.request | ✓ | ✓ | ✓ | | |
| transfers.approve | ✓ | ✓ | | | |
| transfers.complete (complete, dispatch, receive) | ✓ | ✓ | ✓ | | |
| adjustments.request | ✓ | ✓ | ✓ | | |
| adjustments.approve / apply | ✓ | ✓ | | | |
| stock_counts.create | ✓ | ✓ | ✓ | | |
| stock_counts.review | ✓ | ✓ | | | |
| wastage.record | ✓ | ✓ | ✓ | ✓ | |
| wastage.approve / apply | ✓ | ✓ | | | |

- Viewing all Phase 4 data needs `inventory.read`, which every role has.
- Cancelling is allowed for the requester (with the request permission) or an approver.

Role totals: Super Admin 44, Admin 43, Manager 30, Staff 16, Inspector 13, Sales 6.

## 8. Database (migration 0005)

**New tables:** `stock_transfers`, `stock_adjustments`, `stock_counts`, `stock_count_lines`, `wastage_records`.
- They have status, approval and state CHECKs; quantity CHECKs (positive, or non-zero for adjustments); and UNIQUE document numbers and `movement_id`s.
- Row-level security is enabled on all of them, like every other table.

**`inventory_movements`:**
- Movement-type CHECK extended to 9 types; new sign CHECK.
- `dedupe_key` added: UNIQUE and NOT NULL, backfilled for existing rows with the append-only trigger suspended for that single UPDATE.
- New columns `from_location_id`, `to_location_id` and `related_movement_id`; `putaway_line_id` is now nullable.

**`inventory_balances`:**
- The batch FK is now (batch_id, is_quarantine), so balances in other warehouses are allowed.
- The warehouse is still pinned to the location by the existing location FK.
- `batches.uq_batches_ref` is replaced by `uq_batches_quarantine_ref(id, is_quarantine)`.

**Verification:**
- Upgrade, downgrade to 0004 and upgrade again all ran on the dev DB with Phase 3 data present.
- `alembic check` reports no drift.
- Downgrade refuses to run once Phase 4 movements exist, rather than destroying ledger history.

## 9. API (`/api/v1`)

| Area | Endpoints |
|---|---|
| Views | `GET /inventory/dashboard`, `/inventory/balances` (+ grade, location subtree, expiry_before, sort), `/inventory/movements` (+ q, product, location subtree, types, reference, date range), `/inventory/locations`, `/inventory/summary` (+ in-transit) |
| Transfers | `GET/POST /transfers`, `GET/PUT /transfers/{id}`, `POST …/submit, approve, reject, cancel, complete, dispatch, receive` |
| Adjustments | `GET/POST /adjustments`, `GET/PUT /adjustments/{id}`, `POST …/submit, approve, reject, cancel, apply` |
| Stock counts | `GET/POST /stock-counts`, `GET /stock-counts/{id}`, `PUT …/lines`, `POST …/refresh, submit, return, approve, cancel` |
| Wastage | `GET/POST /wastage`, `GET/PUT /wastage/{id}`, `POST …/submit, approve, reject, cancel, apply` |

There are 43 inventory and stock-control operations in total. Every write needs an `Idempotency-Key`.

## 10. Frontend pages

| Page | Route |
|---|---|
| Inventory Dashboard | `/inventory` |
| Inventory Overview | `/inventory/overview` (warehouse, product, grade, zone/rack/bin, status, expiry, search) |
| Product Stock Details | `/inventory/products/:id` |
| Batch Stock Details | `/inventory/batches/:id` (transfer / adjust / wastage shortcuts per location) |
| Location Stock View | `/inventory/locations` |
| Stock Movement History | `/movements` |
| Transfer Management | `/transfers` |
| Create Transfer | `/transfers/new` (`/transfers/:id/edit` for drafts) |
| Transfer Details / Approval | `/transfers/:id` |
| Adjustment Management | `/adjustments` |
| Create Adjustment | `/adjustments/new` |
| Adjustment Approval | `/adjustments/:id` |
| Physical Stock Count | `/stock-counts`, `/stock-counts/:id` |
| Stock Count Review | `/stock-counts/:id/review` |
| Wastage Management | `/wastage` |
| Create Wastage | `/wastage/new` |
| Wastage Approval | `/wastage/:id` |

- Kg arithmetic in the UI is exact (integer grams).
- The sidebar has a new **Stock Control** group, and `CURRENT_PHASE = 4`.

## 11. Tests: actual results

- **Backend:** `pytest`, 259 passed in the final full run (200 from Phases 0–3 plus 59 new). Before that run, a test-only ordering flake in `test_transfers.py` was fixed (row order is not meaningful inside one test transaction) and a deprecated `Result.tuples()` call was replaced.
- **Static checks:** `ruff check`, `ruff format` and `mypy app tests` are clean.
- **New test files:**
  - `test_transfers.py` (17)
  - `test_adjustments_wastage.py` (15)
  - `test_stock_counts_views.py` (14)
  - `test_ledger_phase4.py` (9)
  - `test_stock_ops_concurrency.py` (4, real threads)
- **Concurrency mutation check:** with the `FOR UPDATE` locks removed, only the opposite-direction transfer test fails. In the same-source races PostgreSQL still serialized the loser through the balance upsert. Those tests prove correct outcomes, but they are not a full proof of the locks.
- **Frontend:** `npm run check` (type check, lint, build) passes. The only warnings are pre-existing ones in shadcn files and `use-mobile`.
- **End-to-end:** 83/83 checks through the Vite proxy against the running v0.5.0 API on the dev database. The script is in the session scratchpad.

## 12. Known limitations

- Approved transfers, adjustments and wastage do not reserve stock. They can fail at execution if the stock is gone. Reservations arrive with Phase 5.
- In-transit stock is shown against the destination warehouse only.
- A stock count covers balances that exist when it opens (or refreshes). Stock found in a location that never held the batch has to be moved with a transfer.
- Ledger rows written in one transaction share `occurred_at`. Their order is resolved by type on document pages but not in the general ledger list.
- Approving a count without `adjustments.apply` leaves APPROVED adjustments for someone else to apply.
- Migrations have still not been applied to Supabase (no credentials yet).
