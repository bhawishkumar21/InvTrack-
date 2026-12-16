# Phase 2: Procurement & Receiving

**Status:** Complete, awaiting approval. Version 0.3.0. Migration `0003`.

**Workflow:** Supplier → Purchase Order → Approval → Goods Receiving (GRN) → Quantity & weight verification.

**Inventory boundary:** this phase creates **no** stock. A verified GRN records what physically arrived and updates the PO's received totals. Batches, stock balances, ledger movements, barcodes and putaway belong to Phase 3. A test records every SQL write during verification and fails if anything outside the procurement, audit and idempotency tables is touched.

---

## 1. Purchase order lifecycle

```
DRAFT ──submit──▶ PENDING_APPROVAL ──approve──▶ APPROVED ──GRN verified──▶ PARTIALLY_RECEIVED ──▶ FULLY_RECEIVED
  ▲                    │ reject (reason)           │ reopen (reason, only if no GRNs exist)
  └────────────────────┴───────────────────────────┘
DRAFT / PENDING / APPROVED / PARTIALLY_RECEIVED ──cancel (reason)──▶ CANCELLED
```

| Rule | Enforcement |
|---|---|
| Only DRAFT POs are editable (`PUT`, optimistic `version`) | service + 409 |
| Approval needs `purchase_orders.approve`. **An approver cannot approve a PO they created**, except a Super Admin | service, 403 |
| Approved POs cannot be edited. **Amendment** = *reopen* (approver, reason, only while no GRN exists) → DRAFT → edit → resubmit → re-approve | service, 409 |
| Cancel: DRAFT/PENDING by managers or approvers; APPROVED/PARTIALLY_RECEIVED by approvers only. Requires a reason. Blocked while DRAFT or SUBMITTED GRNs exist | service |
| Cancelling a PARTIALLY_RECEIVED PO cancels the **remaining** quantity; received goods stay on record, and the audit entry lists the cancelled remainder | service, audit |
| Ordered quantities are never modified by receiving | `received_*` are separate columns |
| PO status after verification or reversal is **derived**: all ordered units received → FULLY_RECEIVED; anything received → PARTIALLY_RECEIVED; else APPROVED | `_recompute_po_status` |
| A PO never changes inventory | no inventory code path exists |

PO numbers look like `PO-2026-00042` and GRN numbers like `GRN-2026-00007`. They come from a per-year counter (`document_sequences`, row-locked upsert, Karachi business year).

## 2. GRN lifecycle

```
DRAFT ──submit──▶ SUBMITTED ──verify──▶ VERIFIED ──reverse (reason)──▶ CANCELLED (reversed)
  ▲                  │ return (reason)
  └──────────────────┘
DRAFT / SUBMITTED ──cancel (reason)──▶ CANCELLED
```

| Rule | Enforcement |
|---|---|
| GRNs can only be created against APPROVED or PARTIALLY_RECEIVED POs. Receiving against a FULLY_RECEIVED PO needs `goods_receipts.approve_over_receipt`. CANCELLED POs cannot receive | service: 409 / 403 |
| DRAFT GRNs are editable by receiving users (`goods_receipts.manage`) | service |
| SUBMITTED GRNs are frozen. A verifier can *return* one to DRAFT with a reason | service, 409 |
| **Verification** (`goods_receipts.verify`) is the **only** operation that increases PO received totals | service |
| VERIFIED GRNs are never edited or cancelled. **Correction = reversal** (reason) → CANCELLED and quantities taken off the PO → a new GRN recorded with `corrects_grn_id` | service, DB CHECK |
| CANCELLED GRNs (cancelled or reversed) never count toward received quantities | totals are updated only on verify/reverse |
| Duplicate processing: verifying an already VERIFIED GRN returns 409; a retry with the same `Idempotency-Key` replays the original response | status check + `idempotency_records` |

### Concurrency
Verification and reversal take row locks in a fixed order: **GRN → PO → PO lines (by id)**. Two verifiers working on the same PO are therefore serialized, and each computes "remaining" from the totals **committed at that moment**, never from what the GRN saw when it was drafted. GRN creation and PO cancellation also lock the PO, so a PO cannot be cancelled while a GRN is being created against it.

This was checked with real concurrent transactions (separate connections and threads, started together via a barrier). As a mutation check, I temporarily removed the locks: both concurrent verifications then succeeded and the received total silently lost one delivery. That is exactly the lost update the locks prevent.

## 3. Quantities, weights and variance

### Units
- **Crates** (integer) and **kilograms** (`numeric(12,3)`) are independent measurements everywhere. Kg is never derived from crates.
- A PO line orders crates and/or kg. The product's tracking settings decide which are allowed: ordering crates for a kg-only product is rejected.
- A GRN line must record crates if the product tracks crates (0 allowed), and weight if it tracks weight.

### Weight capture per GRN line

| `weight_method` | Stored | DB rule (`ck_goods_receipt_items_weight_consistent`) |
|---|---|---|
| `GROSS_TARE` | measured `gross_kg`, measured `tare_kg`, `net_kg` | `tare ≥ 0`, `gross ≥ tare`, **`net = gross − tare`** |
| `NET` | `net_kg` only | `gross` and `tare` are **NULL**: never invented |
| *(null)* | nothing | product not tracked by weight |

- Net can never be negative.
- The crate type is optional and its tare is a **reference only**: the measured tare is what counts.
- Damaged crates and kg are recorded as a subset of what was received, for later QC; they cannot exceed the received amounts.
- The receiving time can't be in the future or before the order date.

### Variance (per line, per unit ordered)

```
previously_received = PO line received total (verified GRNs only)
remaining_before    = max(ordered − previously_received, 0)
variance            = received_now − remaining_before     (negative = short, positive = over)
over                = max(variance, 0)
```

- **Exact / short / partial receipts** need no approval. The PO keeps its remaining quantity open.
- **Over-receipt** (`over > 0` on any ordered unit) can only be verified by a user with `goods_receipts.approve_over_receipt`, **and requires a reason**. The reason, the approver and the time are stored on the GRN (`over_receipt_*`) and audited as `OVER_RECEIPT_APPROVED`.
- When a unit wasn't ordered on a line (e.g. crates delivered on a kg-only line), there is no variance for that unit.
- At verification the comparison values (ordered, previously received, over) are **frozen** onto the GRN line, so a verified note always shows what was true when it was verified.

## 4. Permissions

| Permission | Super Admin | Admin | Warehouse Mgr | Warehouse Staff | Quality Insp. | Sales |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| `purchase_orders.read` | ✓ | ✓ | ✓ | ✓ | ✓ | |
| `purchase_orders.manage` (create/edit drafts, submit, cancel drafts) | ✓ | ✓ | ✓ | | | |
| `purchase_orders.approve` (approve, reject, reopen, cancel approved) | ✓ | ✓ | | | | |
| `goods_receipts.read` | ✓ | ✓ | ✓ | ✓ | ✓ | |
| `goods_receipts.manage` (record, edit, submit, cancel drafts) | ✓ | ✓ | ✓ | ✓ | | |
| `goods_receipts.verify` (verify, return, reverse) | ✓ | ✓ | ✓ | | | |
| `goods_receipts.approve_over_receipt` | ✓ | ✓ | ✓ | | | |

All PO and GRN reads and writes are also **scoped to the user's warehouses**; anything outside that scope returns 404. Roles can be adjusted on *Roles & Permissions*.

## 5. Database (migration 0003)

| Table | Key points |
|---|---|
| `document_sequences` | `scope` PK (e.g. `PO-2026`), `last_value` |
| `purchase_orders` | `UNIQUE(po_number)`. Status CHECK. `expected_date ≥ order_date`. Approved statuses require `approved_at/by`; CANCELLED requires `cancelled_at` + `cancel_reason`. `UNIQUE(id, supplier_id, warehouse_id)` is referenced by GRNs |
| `purchase_order_items` | `ordered_crates > 0` and/or `ordered_kg > 0`. Price and unit together (`KG`/`CRATE`). `received_crates/kg ≥ 0`. `UNIQUE(po_id, line_no)`. Unique (po, product, grade) with NULLS NOT DISTINCT. `UNIQUE(id, po_id, product_id)` is referenced by GRN lines |
| `goods_receipts` | `UNIQUE(grn_number)`. **Composite FK `(po_id, supplier_id, warehouse_id)`**, so a GRN's supplier and warehouse always match its PO. Status/verification/cancellation/reversal CHECKs. Over-receipt approval requires a reason. `corrects_grn_id` self-FK |
| `goods_receipt_items` | **Composite FKs** `(grn_id, po_id)` → GRN and `(po_item_id, po_id, product_id)` → PO line, so a GRN line always belongs to the same PO and product. Weight-consistency CHECK. Damaged ≤ received. At least one of crates or kg > 0. Frozen `*_at_verify` and `over_*` columns |

Row-level security is enabled on all 5 tables, the same as earlier phases. Downgrade drops the tables and removes the 7 permissions.

**Migration instructions:** `cd backend && python -m uv run alembic upgrade head`. On an existing database this applies 0003 only. To verify, check that `alembic current` shows `0003 (head)`. The test suite runs upgrade → downgrade → upgrade on every run.

## 6. API (`/api/v1`)

| Method & path | Permission | Purpose |
|---|---|---|
| `GET /purchase-orders` | po.read | Filters: `q`, `status` (repeatable), `supplier_id`, `warehouse_id`, `date_from/date_to`. `sort` ∈ po_number, order_date, expected_date, status, created_at, supplier (`-` = desc) |
| `GET /purchase-orders/receivable?q=` | grn.read | APPROVED / PARTIALLY_RECEIVED POs, for the GRN form |
| `GET /purchase-orders/{id}` | po.read | Lines with received, remaining and over values, receipts, and the `actions` the caller may take |
| `POST /purchase-orders` | po.manage | Create a DRAFT |
| `PUT /purchase-orders/{id}` | po.manage | Replace a DRAFT (`version` required) |
| `POST /purchase-orders/{id}/submit` | po.manage | |
| `POST /purchase-orders/{id}/approve` | po.approve | |
| `POST /purchase-orders/{id}/reject` `{reason}` | po.approve | |
| `POST /purchase-orders/{id}/reopen` `{reason}` | po.approve | |
| `POST /purchase-orders/{id}/cancel` `{reason}` | manage or approve (by status) | |
| `GET /goods-receipts` | grn.read | Filters: `q` (GRN/PO/supplier/delivery ref), `status`, `po_id`, `supplier_id`, `warehouse_id`, `date_from/date_to` (business dates). `sort` |
| `GET /goods-receipts/{id}` | grn.read | Lines with ordered, previously received, remaining, variance and over values |
| `POST /goods-receipts` | grn.manage | Create a DRAFT against a PO (`corrects_grn_id` optional) |
| `PUT /goods-receipts/{id}` | grn.manage | Replace a DRAFT (`version`) |
| `POST /goods-receipts/{id}/submit` | grn.manage | |
| `POST /goods-receipts/{id}/return` `{reason}` | grn.verify | |
| `POST /goods-receipts/{id}/verify` `{over_receipt_reason?}` | grn.verify (+ approve_over_receipt if over) | |
| `POST /goods-receipts/{id}/cancel` `{reason}` | grn.manage or verify | DRAFT/SUBMITTED only |
| `POST /goods-receipts/{id}/reverse` `{reason}` | grn.verify | VERIFIED only |

Every write requires an `Idempotency-Key` header and is audited.
- **PO audit actions:** CREATE, UPDATE, SUBMIT, APPROVE, REJECT, REOPEN, CANCEL, plus UPDATE when receiving changes the PO status.
- **GRN audit actions:** CREATE, UPDATE, SUBMIT, RETURN, VERIFY, OVER_RECEIPT_APPROVED, CANCEL, REVERSE.

## 7. Frontend pages

| Page | Route | Highlights |
|---|---|---|
| Purchase Orders list | `/purchase-orders` | Search; filters for status, supplier, warehouse and order date; sortable columns; received progress bar |
| Create / edit PO | `/purchase-orders/new`, `/:id/edit` | Editable line items. Crate and kg inputs enabled per product tracking. Optional price per kg or per crate, with **exact** line values (no floating point) |
| PO details | `/purchase-orders/:id` | Ordered / received / remaining per unit with bars, over-received shown in red, receiving history, history timeline, rejection and cancellation banners. Only the actions the server allows are shown |
| PO approvals | `/purchase-orders/approvals` | Pending queue with Approve (confirm) and Reject (reason). Approve is disabled, with an explanation, for your own POs |
| Goods Receiving list | `/receiving` | Search (incl. delivery ref), status, warehouse, dates, sort, over-receipt and reversed flags |
| Create / edit GRN | `/receiving/new?po=`, `/:id/edit` | PO picker. Per-line **ordered / previously received / remaining / this delivery / variance**, updated live. Gross & tare (net computed) or direct net. Crate type, damaged quantities. Save draft, or save & submit |
| GRN details & verification | `/receiving/:id` | Frozen or live comparison, weighing breakdown, banners for over-receipt / return / reversal / "not yet stock". Submit, return, verify (asks for a reason when over-receipt), cancel, reverse, record correction |
| Receiving verification | `/receiving/verification` | Queue of submitted GRNs, oldest first |

The frontend uses exact decimal arithmetic for kg (`src/lib/qty.ts`, integer grams). Business dates and times are shown in Asia/Karachi, and the arrival time is entered as Karachi wall-clock time.

## 8. Tests: actual results

`python -m uv run pytest`, run against PostgreSQL 17 in Docker: **155 passed** (104 from Phases 0–1 + 51 new).

| File | Tests | Covers |
|---|---:|---|
| `test_purchase_orders.py` | 17 | Draft creation with independent crates/kg and line values; 6 schema validations; business validation (product tracking, duplicate lines, inactive supplier); create/read permissions; draft-only editing with version check; approval permissions and no self-approval (Super Admin exempt); reject with reason; reopen-for-amendment rules; cancellation rules incl. receiving blocked after cancel; cancel blocked by open GRNs; list search/filter/sort and warehouse scoping; PO audit trail |
| `test_goods_receipts.py` | 31 | Approved-PO requirement and permissions; number format; live comparison; **partial → full across 3 GRNs**; kg-only completion; **received totals = Σ verified GRN lines** (cancelled excluded); gross − tare and measured values kept; direct net without invented gross/tare; **10 weight/tare validations**; unit rules per product; **variable crate weights**; receiving-time validation; short receipt without approval; **over-receipt needs permission and reason**; fully received PO needs an exception; submitted GRN frozen until returned; **duplicate verification prevented** (replay + 409, counted once); cancelled GRN doesn't count; **reversal and correction**; verification refused after PO cancel; GRN scoping and listing; GRN audit trail; **no inventory writes during verification** |
| `test_receiving_concurrency.py` | 3 | **Real concurrent transactions:** two verifiers can't both consume the same remaining quantity; the same GRN verified twice at once counts once; concurrent verifications within the remaining quantity both succeed |

Phase 1 tests still pass. One Phase 1 assertion was made robust: it now counts built-in roles and uses the permission catalog size instead of the literals 6 and 21, because concurrency tests commit real custom roles.

**Static checks:** ruff and mypy `--strict` (app + tests) are clean. On the frontend, `tsc`, oxlint and the Vite build are clean.

**End-to-end** (scripted HTTP calls through the Vite proxy against the running API and the dev database): **34/34 checks passed**. The run covered creating users per role, PO create → 403s → approval, GRN with gross/tare, partial verification, an over-receipt flagged then blocked for staff, rejected without a reason and approved with one, reversal and correction, idempotent replay, PO totals ending at exactly 100 crates / 2000.000 kg, audit entries, no inventory tables, and all new page routes.

## 9. Known limitations
- **Not checked visually:** the new pages were not inspected in a browser.
- **Over-receipt has no tolerance:** any over-receipt, however small, needs authorization. There's no configurable tolerance yet (for example ±1 % for weighing differences).
- **GRN reversal will need a guard in Phase 3:** reversal is allowed for any verified GRN for now. Once goods have passed QC and become stock, reversal will need a guard.
- **Prices are informational:** currency is assumed to be PKR, and there are no taxes, invoices or supplier payments.
- **Receivable-PO picker limit:** it returns the 20 most recent matches; search narrows it down.
- **Bundle size:** the main JS bundle is 581 kB (177 kB gzipped). Feature pages are code-split.
- **Supabase not migrated yet:** migrations have run on local PostgreSQL 17 only.
- **The API server's auto-reload missed the new code** during this phase. A manual restart was needed before the end-to-end run, so restart the server after pulling changes.
