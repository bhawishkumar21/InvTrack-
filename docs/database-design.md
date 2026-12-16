# InvTrack Industrial: Database Design

**Database:** Supabase PostgreSQL, schema `invtrack` (ADR-013)

**Status:**
- **Phase 1 tables are implemented** (migration `0002`). §0 below describes them exactly as built.
- **Phase 2 procurement tables are implemented** (migration `0003`). See [phase-2.md §5](archive/phase-2.md#5-database-migration-0003); they supersede §4.3 below.
- **Phase 3 quality, batch and inventory tables are implemented** (migration `0004`). See [phase-3.md §5 and §8](archive/phase-3.md#5-inventory-ledger-and-balances); they supersede §4.4–§4.5 below. Note: the ledger starts at putaway (not at QC), and there is no RECEIVING staging location.
- §1–§6 are the forward design for later phases. Where §4.1/§4.2 differ from §0, §0 is authoritative.

---

## 0. Phase 1: implemented schema (migration 0002)

```mermaid
erDiagram
  roles ||--o{ role_permissions : grants
  permissions ||--o{ role_permissions : ""
  roles ||--o{ users : "has (1 role per user)"
  users ||--o{ user_warehouses : "assigned to"
  warehouses ||--o{ user_warehouses : ""
  users ||--o{ auth_sessions : "login sessions"
  users ||--o{ audit_logs : actor
  users ||--o{ idempotency_records : ""
  product_categories ||--o{ products : groups
  crate_types ||--o{ products : "default crate"
  products ||--o{ shelf_life_rules : "target (or)"
  product_categories ||--o{ shelf_life_rules : "target (or)"
  product_grades ||--o{ shelf_life_rules : "optional grade"
  warehouses ||--o{ warehouse_locations : contains
  warehouse_locations ||--o{ warehouse_locations : "parent of"
```

### Tables

| Table | Purpose | Key constraints |
|---|---|---|
| `permissions` | Permission catalog (21 codes, seeded) | `UNIQUE(code)`. Must match `app/core/permissions.py` (a test enforces this) |
| `roles` | Six seeded roles plus custom roles | `UNIQUE(code)`, code format CHECK. `is_system` roles cannot be deleted. Super Admin is immutable and implicitly holds every permission |
| `role_permissions` | Role ↔ permission | Composite PK. `ON DELETE CASCADE` from both sides |
| `users` | Accounts | `UNIQUE(email)` + `CHECK(email = lower(email))` gives case-insensitive uniqueness. `password_hash` is Argon2id. Lockout via `failed_login_count` / `locked_until`. `all_warehouses` flag. `version` for optimistic concurrency |
| `user_warehouses` | User ↔ warehouse assignments | Composite PK, cascades |
| `auth_sessions` | One row per refresh token | `UNIQUE(refresh_token_hash)` (SHA-256; the raw token is never stored). `family_id` groups the rotations of one login. `revoked_at` / `revoked_reason` (`rotated`, `logout`, `reuse_detected`, `password_changed`, `password_reset`, `deactivated`, `user_inactive`) |
| `audit_logs` | Append-only audit trail | `bigint` identity PK. Triggers reject UPDATE, DELETE and TRUNCATE. Indexed by entity, time and actor |
| `idempotency_records` | Stored result per `Idempotency-Key` | `UNIQUE(idempotency_key)`. Written in the same transaction as the change. Stores user, method, path, request hash, status and body. Will grow into `sync_requests` in Phase 7 |
| `product_categories` | e.g. Citrus | `UNIQUE(code)` |
| `products` | Product master | `UNIQUE(sku)`. `CHECK(track_crates OR track_weight)`. Optional FKs to category and default crate type. **No stock columns** |
| `product_grades` | **Company-wide** grade catalog: A, B, C, REJECTED seeded | `UNIQUE(code)`. `is_rejection` is a classification only. `sort_order` |
| `shelf_life_rules` | **Estimated** shelf life | `CHECK(num_nonnulls(product_id, category_id) = 1)`: exactly one target. Optional grade. `duration_value` 1–3650. `duration_unit` ∈ HOURS, DAYS, WEEKS. **Partial unique index** `(product_id, category_id, grade_id) NULLS NOT DISTINCT WHERE is_active`: one active rule per target and grade |
| `crate_types` | Crate types | `UNIQUE(code)`. `CHECK(0 < tare_weight_kg < 1000)`, `numeric(8,3)`. Tare is a reference value; actual tare is weighed at receiving |
| `suppliers`, `customers` | Partners | `UNIQUE(code)`. Indexed by name |
| `warehouses` | Warehouses | `UNIQUE(code)` |
| `warehouse_locations` | Zone → Rack → Bin | See below |

All master-data tables share `is_active`, `version`, `created_at`, `updated_at` (timestamptz, UTC), and `created_by` / `updated_by` (FK to users).
- **Codes** are upper-case, follow `^[A-Z0-9][A-Z0-9_-]{0,31}$`, and are **immutable after creation**.
- There is **no hard delete** for master data; records are deactivated instead.
- Enumerations are `varchar` plus `CHECK` rather than Postgres `ENUM` types, so later phases can add values with a plain migration.
- **Row-level security** is enabled on every table (no policies) as defence in depth. The API connects as the table owner.

### Location hierarchy: enforced by the database itself

```
warehouse_locations(id, warehouse_id, parent_id, parent_type, location_type, code, full_code, ...)
  UNIQUE (id, warehouse_id, location_type)                         -- referencable triple
  FK (parent_id, warehouse_id, parent_type)
     -> warehouse_locations (id, warehouse_id, location_type)      -- parent exists, SAME warehouse, declared type
  CHECK hierarchy_valid:
     ZONE: parent_id IS NULL AND parent_type IS NULL
     RACK: parent_type = 'ZONE'
     BIN : parent_type = 'RACK'
  CHECK code ~ '^[A-Z0-9]{1,12}$'                                   -- one segment; '-' is the separator
  UNIQUE (warehouse_id, full_code)    full_code = parent.full_code || '-' || code, e.g. Z01-R03-B02
```

Together these rules make the following impossible even with direct SQL (a test inserts bad rows to prove it):
- a bin directly in a zone;
- a parent in another warehouse;
- a parent whose declared type is wrong;
- cycles, since levels are strictly typed.

Because codes contain no `-`, a unique `full_code` per warehouse is equivalent to "codes are unique among siblings".

### Deviations from the original draft (and why)

| Draft | Built | Reason |
|---|---|---|
| Grades per product | Company-wide grade catalog | Your spec asks for configurable grades starting with A/B/C/Rejected. A single catalog avoids repeating grades per product; product-specific applicability can be added later with a join table, without breaking anything |
| `shelf_life_rules`: product × grade, `near_expiry_days`, `effective_from` | Product **or category** target, optional grade, unit (HOURS/DAYS/WEEKS), storage conditions | Spec: shelf life "for products or applicable product categories" with configurable units. Alert thresholds are deferred until alerts exist |
| Roles ADMIN/MANAGER/… | SUPER_ADMIN, ADMIN, WAREHOUSE_MANAGER, WAREHOUSE_STAFF, QUALITY_INSPECTOR, SALES_STAFF | Spec |
| `sync_requests` | `idempotency_records` | Same role for online writes now; it gains device and conflict fields in Phase 7 |
| Location types incl. RECEIVING / QUARANTINE | ZONE / RACK / BIN only | Stock locations arrive with putaway (Phase 3). The CHECK will be extended by a migration then |

---

## 1. Conventions

| Concern | Rule |
|---|---|
| Primary keys | `uuid`. Clients, including offline devices, may supply them; otherwise the server generates them. `audit_logs` uses `bigint identity` for volume |
| Human document numbers | `PO-2026-00042`, `GRN-…`, `QC-…`, `SO-…`, `DSP-…`, `ADJ-…`, `WST-…`, issued from `document_sequences` under a row lock |
| Timestamps | `timestamptz` in UTC. All tables have `created_at` and `updated_at`; transactional tables also have `created_by` |
| Business dates | `date` columns (`order_date`, `expected_date`, `est_best_before`) are Asia/Karachi calendar dates |
| Crates | `integer` |
| Weight | `numeric(12,3)` kg (up to 999,999,999.999 kg at gram precision) |
| Money (optional) | `numeric(14,2)`. Prices are recorded for reference; there is no accounting module |
| Enumerations | Postgres `enum` types for stable state machines; reference tables where users can extend values |
| Deletion | Master data uses `is_active`. Transactional rows are never deleted, only cancelled or reversed |
| Constraint names | Deterministic naming convention (see `app/db/base.py`) |

---

## 2. Core model: batch × location balance + append-only ledger

```
                 ┌──────────────────────── stock_movements (append-only) ───────┐
                 │ RECEIPT, TRANSFER_OUT/IN, DISPATCH, WASTAGE, ADJUSTMENT_*,   │
                 │ SUPPLIER_RETURN, DISPOSAL, REVERSAL                          │
                 │ signed delta_crates / delta_kg + balance_after_*             │
                 └──────────────┬───────────────────────────────────────────────┘
                                │ same DB transaction
batches ──< inventory_balances (batch_id, location_id) UNIQUE >── warehouse_locations
             qty_crates, qty_kg, reserved_crates, reserved_kg
```

- **Stock is a batch at a location.** One batch can be split across bins.
- **The ledger records physical quantity changes only.** Reservations aren't physical, so they live in `order_allocations` and are summed into `inventory_balances.reserved_*`.
- **Every write is one transaction in `InventoryService`:**
  1. Lock the affected balance rows with `SELECT … FOR UPDATE`, always in `(batch_id, location_id)` order to prevent deadlocks.
  2. Validate the change.
  3. Insert the movement row(s).
  4. Update the balance.
  5. Commit.
- **Invariants:**
  - `SUM(movements.delta) = balance.qty` for every (batch, location). This is checked by tests and by an admin reconciliation job.
  - `balance.reserved = SUM(active allocations)`.
- **Corrections** are `REVERSAL` movements that point back to the original row. Rows are never updated or deleted, and a trigger rejects any `UPDATE`/`DELETE` on `stock_movements`.
- **Available to sell** = `qty − reserved`, counted only where all of these hold:
  - location `is_saleable`
  - batch `status = ACTIVE`
  - grade `is_saleable`
  - `est_best_before >= today`

### When does inventory increase?

| Event | Inventory effect |
|---|---|
| PO created or approved | **None** |
| GRN recorded / verified | **None.** It records what physically arrived and the variance against the PO |
| QC completed | Batches are created. A `RECEIPT` movement posts each graded batch into the warehouse's **RECEIVING** staging location. Rejected grades go to a **QUARANTINE** location |
| Putaway | `TRANSFER_OUT` from staging + `TRANSFER_IN` to a rack/bin (net zero) |
| Dispatch confirmed | `DISPATCH` movement (negative) |
| Wastage, supplier return, disposal | Negative movements |
| Adjustment | Only once **approved**, and never below zero |

---

## 3. Entity-relationship diagram

```mermaid
erDiagram
  roles ||--o{ users : has
  roles ||--o{ role_permissions : grants
  permissions ||--o{ role_permissions : in
  users ||--o{ user_warehouses : scoped_to
  warehouses ||--o{ user_warehouses : ""
  users ||--o{ auth_sessions : has
  devices ||--o{ auth_sessions : on
  warehouses ||--o{ devices : registered_at

  products ||--o{ product_grades : defines
  products ||--o{ shelf_life_rules : has
  product_grades ||--o{ shelf_life_rules : for
  warehouses ||--o{ warehouse_locations : contains
  warehouse_locations ||--o{ warehouse_locations : parent_of

  suppliers ||--o{ purchase_orders : receives
  purchase_orders ||--|{ purchase_order_items : lines
  purchase_orders ||--o{ goods_receipts : fulfilled_by
  goods_receipts ||--|{ goods_receipt_items : lines
  purchase_order_items ||--o{ goods_receipt_items : against
  goods_receipt_items ||--o| quality_inspections : inspected_by
  quality_inspections ||--|{ inspection_results : splits_into
  product_grades ||--o{ inspection_results : grade
  inspection_results ||--|| batches : creates

  batches ||--o{ inventory_balances : stored_as
  warehouse_locations ||--o{ inventory_balances : holds
  batches ||--o{ stock_movements : ledger
  warehouse_locations ||--o{ stock_movements : at

  customers ||--o{ customer_orders : places
  customer_orders ||--|{ customer_order_items : lines
  customer_order_items ||--o{ order_allocations : reserved_by
  batches ||--o{ order_allocations : from
  customer_orders ||--o{ dispatches : shipped_by
  dispatches ||--|{ dispatch_items : lines
  order_allocations ||--o{ dispatch_items : fulfils

  batches ||--o{ wastage_records : loses
  batches ||--o{ quarantine_dispositions : resolves
  batches ||--o{ stock_adjustments : corrects

  sync_requests ||--o{ sync_conflicts : may_raise
  devices ||--o{ sync_requests : sends
```

---

## 4. Tables

### 4.1 Identity & access

| Table | Key columns | Constraints / notes |
|---|---|---|
| `roles` | code, name, is_system | `UNIQUE(code)`. Seeded: ADMIN, MANAGER, SUPERVISOR, RECEIVING, QC, DISPATCH, VIEWER |
| `permissions` | code (`grn.create`, `adjustment.approve` …) | `UNIQUE(code)`. Seeded from code |
| `role_permissions` | role_id, permission_id | Composite PK |
| `users` | email, full_name, password_hash (Argon2id), role_id, is_active, failed_login_count, locked_until, last_login_at | `UNIQUE(lower(email))`. Lockout after repeated failures |
| `user_warehouses` | user_id, warehouse_id | Composite PK. Non-admin users can only act on their assigned warehouses |
| `auth_sessions` | user_id, device_id?, refresh_token_hash, family_id, expires_at, revoked_at, replaced_by_id, ip, user_agent | Refresh tokens are **rotated** on each use. Reusing an old token revokes the whole family (theft detection). Logout sets `revoked_at` |
| `devices` | code (`D03`), name, warehouse_id, registered_by, is_active, last_seen_at, last_batch_seq | `UNIQUE(code)`. Required for offline batch-code prefixes (ADR-002) |

### 4.2 Master data

| Table | Key columns | Constraints / notes |
|---|---|---|
| `products` | sku, name, category, default_crate_type_id, is_perishable, is_active | `UNIQUE(sku)` |
| `product_grades` | product_id, code (A/B/C/REJECTED), name, is_saleable, is_rejected, sort_order | `UNIQUE(product_id, code)`. Grades are per product so future products can use different schemes |
| `shelf_life_rules` | product_id, grade_id?, shelf_life_days, near_expiry_days, effective_from, notes | `CHECK(shelf_life_days > 0)`, `CHECK(near_expiry_days >= 0)`. The rule in force at QC time is copied onto the batch. The UI labels the result "estimated best-before" |
| `crate_types` | code, name, nominal_tare_kg | Nominal tare is a form default only. **Actual** tare is recorded at GRN (ADR-006) |
| `suppliers` | code, name, contact_person, phone, email, address, city, ntn, is_active | `UNIQUE(code)` |
| `customers` | code, name, contact_person, phone, email, address, city, ntn, is_active | `UNIQUE(code)` |
| `warehouses` | code (`KHI1`), name, address, is_active | `UNIQUE(code)`. Code appears in batch codes |
| `warehouse_locations` | warehouse_id, parent_id?, code, full_code (`KHI1-Z01-R03-B02`), location_type, is_stockable, is_saleable, capacity_crates?, is_active | `UNIQUE(warehouse_id, full_code)`. Composite FK `(warehouse_id, parent_id) → (warehouse_id, id)` keeps the parent in the same warehouse. Types: ZONE, RACK, BIN, RECEIVING, QUARANTINE, DISPATCH_BAY. Each warehouse gets one RECEIVING and one QUARANTINE location on creation. QUARANTINE has `is_saleable = false` |
| `stock_thresholds` | warehouse_id, product_id, grade_id?, min_kg?, min_crates? | Drives low-stock alerts |

### 4.3 Procurement & receiving

| Table | Key columns | Constraints / notes |
|---|---|---|
| `purchase_orders` | po_number, supplier_id, warehouse_id, order_date, expected_date, status, approved_by/at, notes | Status: DRAFT → APPROVED → PARTIALLY_RECEIVED → RECEIVED → CLOSED, or CANCELLED. **No inventory effect** |
| `purchase_order_items` | po_id, line_no, product_id, ordered_crates?, ordered_kg?, unit_price?, price_unit | `UNIQUE(po_id, line_no)`. `CHECK(ordered_crates IS NOT NULL OR ordered_kg IS NOT NULL)`, both `> 0`. Received totals are **derived** from GRN items, not stored |
| `goods_receipts` | grn_number, po_id?, supplier_id, warehouse_id, received_at, vehicle_no, driver_name, supplier_delivery_note, status, verified_by/at, device_id? | Status: DRAFT → VERIFIED → INSPECTED, or CANCELLED. A null `po_id` allows unplanned deliveries. If a PO is set, the service enforces that the supplier and warehouse match it |
| `goods_receipt_items` | grn_id, line_no, po_item_id?, product_id, crate_type_id, received_crates, gross_kg, tare_kg, **net_kg** (generated: gross − tare), damaged_crates, damaged_kg | `CHECK(gross_kg >= tare_kg >= 0)`, `CHECK(damaged_crates <= received_crates)`, `CHECK(damaged_kg <= net_kg)`. Variance against the PO (shortage/excess) is computed in a view |
| `goods_receipt_weighings` *(see Q1)* | grn_item_id, seq, crates, gross_kg, tare_kg | Optional per-weighbridge or per-pallet readings, so line totals are traceable to actual scale readings |

### 4.4 Quality control & batches

| Table | Key columns | Constraints / notes |
|---|---|---|
| `quality_inspections` | inspection_number, grn_item_id, inspector_id, inspected_at, status, sample_size, parameters (jsonb: size, colour, brix, defect %), notes | `UNIQUE(grn_item_id)` = one inspection per received line. Status: DRAFT → COMPLETED. Completing it creates the batches and RECEIPT movements atomically |
| `inspection_results` | inspection_id, grade_id, crates, net_kg | `UNIQUE(inspection_id, grade_id)`, `CHECK(crates >= 0 AND net_kg > 0)`. Each grade line has its **own measured** crates and kg, since goods are re-crated and re-weighed after sorting (see Q2) |
| `batches` | batch_code, inspection_result_id, product_id, grade_id, supplier_id, grn_id, warehouse_id, received_at, inspected_at, shelf_life_days_applied, est_best_before, initial_crates, initial_kg, status, origin_device_id?, created_offline | `UNIQUE(batch_code)`, `UNIQUE(inspection_result_id)`. Status: ACTIVE, ON_HOLD, QUARANTINE, DEPLETED, RETURNED, DISPOSED. Product, grade, supplier and GRN are deliberately **copied** onto the batch. They are immutable after creation, and this makes traceability and FEFO queries index-only, avoiding a 4-table join on the busiest query |

**Batch code format (ADR-002):** `{WAREHOUSE}-{DEVICE}-{YYMMDD}-{SEQ4}`, for example `KHI1-D03-261118-0007`.
- Server-created batches use device code `SRV`.
- Offline devices keep a local counter. The server checks the prefix against the authenticated device and advances `devices.last_batch_seq`.
- A collision (which only happens if a device is misconfigured) hits the UNIQUE constraint and is raised as a sync conflict. It is never silently renumbered, because the printed label would no longer match.

### 4.5 Inventory

> **As built (Phase 3–4):** the ledger is `inventory_movements` (types PUTAWAY, QUARANTINE_PLACEMENT, TRANSFER_OUT/IN, ADJUSTMENT_INCREASE/DECREASE, RECONCILIATION_INCREASE/DECREASE, WASTAGE; UNIQUE `dedupe_key`; sign CHECK). Transfers are single-line `stock_transfers` (same or cross warehouse, with IN_TRANSIT); `stock_adjustments` have DRAFT → PENDING_APPROVAL → APPROVED → APPLIED; physical counts are `stock_counts` / `stock_count_lines`. Reservation columns arrive in Phase 5. See [phase-4.md](archive/phase-4.md).

| Table | Key columns | Constraints / notes |
|---|---|---|
| `inventory_balances` | batch_id, location_id, warehouse_id, qty_crates, qty_kg, reserved_crates, reserved_kg, updated_at | `UNIQUE(batch_id, location_id)`. `CHECK(qty_* >= 0)`, `CHECK(0 <= reserved_* <= qty_*)`. This is the database-level guarantee against negative stock. Composite FK `(warehouse_id, location_id)` keeps warehouse_id consistent |
| `stock_movements` | batch_id, location_id, warehouse_id, movement_type, delta_crates, delta_kg, balance_after_crates, balance_after_kg, source_type, source_id, reverses_movement_id?, reason, occurred_at, recorded_at, created_by, device_id?, sync_request_id? | `CHECK(delta_crates <> 0 OR delta_kg <> 0)`. The trigger blocks UPDATE/DELETE. `occurred_at` is when it physically happened (possibly offline). `recorded_at` is the server commit time. Indexed on `(batch_id, recorded_at)`, `(warehouse_id, recorded_at)` and `(source_type, source_id)` |
| `stock_transfers` / `stock_transfer_items` | transfer_number, warehouse_id, status; items: batch_id, from_location_id, to_location_id, crates, kg | Within one warehouse (putaway, re-slotting). `CHECK(from <> to)`. Each item posts an OUT/IN movement pair |
| `stock_adjustments` | adjustment_number, batch_id, location_id, delta_crates, delta_kg, reason_code, notes, status, requested_by, approved_by/at | Status: PENDING → APPROVED/REJECTED. `CHECK(approved_by <> requested_by)`. Posts only on approval and still cannot drive a balance below zero |

### 4.6 Sales & dispatch

| Table | Key columns | Constraints / notes |
|---|---|---|
| `customer_orders` | order_number, customer_id, warehouse_id, order_date, required_date, allocation_strategy (FEFO/FIFO), status, notes | Status: DRAFT → CONFIRMED → ALLOCATED → PICKING → DISPATCHED, or CANCELLED. Partial states are supported |
| `customer_order_items` | order_id, line_no, product_id, grade_id, ordered_crates?, ordered_kg?, unit_price?, price_unit | `CHECK(ordered_crates IS NOT NULL OR ordered_kg IS NOT NULL)`. Customers may order by kg, by crates or both (ADR-006) |
| `order_allocations` | order_item_id, batch_id, location_id, allocated_crates, allocated_kg, status (ACTIVE/PICKED/RELEASED/DISPATCHED), strategy_used, override_reason? | Created by `AllocationService`, which increments `reserved_*` under the same lock. `override_reason` is required when staff pick a batch other than the FEFO/FIFO recommendation. Quarantine batches are never candidates |
| `dispatches` | dispatch_number, order_id, warehouse_id, status, vehicle_no, driver_name, dispatched_at, confirmed_by, device_id?, sync_request_id? | Confirming posts DISPATCH movements and consumes the reservations |
| `dispatch_items` | dispatch_id, order_item_id, allocation_id?, batch_id, location_id, crates, kg, scanned_at, scanned_by | Records what was **actually scanned and weighed**. Scanning a batch that isn't allocated is blocked unless it's re-allocated with a reason |

### 4.7 Losses & quarantine

> **As built (Phase 4):** `wastage_records` reasons are SPOILAGE, PHYSICAL_DAMAGE, HANDLING_LOSS, QUALITY_DETERIORATION, OTHER, with approval and a separate apply step. Quarantine dispositions are not built yet.

| Table | Key columns | Constraints / notes |
|---|---|---|
| `wastage_records` | wastage_number, batch_id, location_id, crates, kg, reason_code (SPOILAGE, DAMAGE, EXPIRED, PEST, HANDLING, OTHER), stage, notes, recorded_by, approved_by? | Posts a WASTAGE movement |
| `quarantine_dispositions` | number, batch_id, location_id, action (RETURN_TO_SUPPLIER / DISPOSAL), crates, kg, supplier_id?, reference_doc, approved_by | For quarantine batches only (ADR-004). Posts SUPPLIER_RETURN or DISPOSAL |

### 4.8 Alerts, audit, sync, numbering

| Table | Key columns | Constraints / notes |
|---|---|---|
| `alerts` | alert_type (LOW_STOCK, NEAR_EXPIRY, EXPIRED, RECEIVING_VARIANCE, SYNC_CONFLICT), severity, warehouse_id, entity_type, entity_id, message, dedupe_key, status, acknowledged_by/at, resolved_at | Partial `UNIQUE(dedupe_key) WHERE status <> 'RESOLVED'`, so the scheduled job never duplicates an open alert |
| `audit_logs` | id (bigint), occurred_at, user_id, action, entity_type, entity_id, before (jsonb), after (jsonb), request_id, ip, user_agent | Append-only (trigger). Written by the service layer inside the same transaction as the change |
| `sync_requests` | idempotency_key, user_id, device_id?, operation, request_hash, status (PROCESSING/SUCCEEDED/FAILED/CONFLICT), response_status, response_body, client_created_at, received_at, completed_at | `UNIQUE(idempotency_key)`. A repeated key with the same body returns the stored response. The same key with a different body gets `422`. Used for **all** writes, online and offline (ADR-011) |
| `sync_conflicts` | sync_request_id, conflict_type (INSUFFICIENT_STOCK, BATCH_CODE_COLLISION, STALE_REFERENCE, INVALID_STATE), details (jsonb), status (OPEN/RESOLVED/DISMISSED), resolved_by, resolution_notes, resolved_at | Supervisor review queue (ADR-003) |
| `document_sequences` | scope (`PO:2026`), last_value | `UPDATE … RETURNING` under a row lock, giving gapless-enough numbering per year |

---

## 5. Where each rule is enforced

| Rule | Database | Service layer |
|---|---|---|
| No negative stock | `CHECK` on `inventory_balances` | Pre-validation with a clear error message |
| Ledger is append-only | Trigger + no UPDATE/DELETE grants | Only `InventoryService` inserts |
| Balance = Σ movements | none | Same transaction; reconciliation test/job |
| PO doesn't change stock | none (no FK path to movements) | No movement source type exists for PO |
| Quarantine never allocated | none | Allocation query filters on `location.is_saleable`, `grade.is_saleable`, `batch.status` |
| Duplicate offline submissions | `UNIQUE(idempotency_key)` | Stored-response replay |
| Batch code uniqueness | `UNIQUE(batch_code)` | Device prefix validation |
| Referential integrity | FKs everywhere, `ON DELETE RESTRICT` | none |
| State transitions | Enum types | Explicit transition tables per document |
| Adjustment needs a second person | `CHECK(approved_by <> requested_by)` | Permission `adjustment.approve` |

---

## 6. Questions for sign-off

1. **Weighing detail.** Should GRN lines store individual scale readings (`goods_receipt_weighings`), or only line totals? *Recommendation:* include the table, but make it optional per line. Line totals stay authoritative, and the service checks they match the readings when readings are present.
2. **Grading changes crate counts.** After sorting, goods are re-crated and re-weighed, so the graded totals can differ from what was received. *Recommendation:* each grade result records its own measured crates and kg. The difference `GRN net kg − Σ graded kg` is shown as **QC sorting loss** on the inspection and reported in wastage analytics (stage = QC). It is not posted as an inventory movement, because that stock never entered inventory.
3. **Damaged-at-receiving goods.** *Recommendation:* damaged quantities still go through inspection and are normally graded REJECTED, which puts them in quarantine. That keeps them traceable for supplier claims.
4. **Inter-warehouse transfers.** *Recommendation:* defer them to after Phase 5. Doing them properly needs an IN_TRANSIT location and a two-step ship/receive flow. Phases 1–5 support transfers within one warehouse only.
5. **Prices.** *Recommendation:* store optional unit prices on PO and order lines for reference and supplier analytics, with no invoicing or accounting.
6. **Wastage approval.** Should wastage above a threshold (for example > 50 kg) require supervisor approval? *Recommendation:* yes, with the threshold configurable per warehouse.

## 7. Phase 5: sales orders, reservations, picking, dispatch

> Signed off 2026-11-20 and built in migration 0006 (see [phase-5.md](archive/phase-5.md)). As built, picking lines also store `dispatched_*`, and `to_pick_*` is NULL for units a line did not order. Replaces the early sketch in §4.6 (`customer_orders`, `order_allocations`, `dispatch_items`).

### 7.1 Tables

| Table | Key columns | Constraints / notes |
|---|---|---|
| `sales_orders` | order_number (`SO-YYYY-NNNNN`), customer_id, warehouse_id (fulfillment), order_date (Karachi), requested_delivery_date, delivery_address (prefilled from customer, editable), status, notes, created_by, submitted/confirmed/cancelled by+at, cancel_reason, short_close_reason, version | Status CHECK: DRAFT, SUBMITTED, CONFIRMED, PARTIALLY_RESERVED, RESERVED, PICKING, PARTIALLY_DISPATCHED, DISPATCHED, CANCELLED. Editable only in DRAFT |
| `sales_order_lines` | order_id, line_no, product_id, grade_id (NULL = any saleable grade), ordered_crates?, ordered_kg?, unit_price?, price_unit, notes | `CHECK(ordered_crates > 0 OR ordered_kg > 0)`, both ≥ 0 when set; unit must be tracked by the product. Ordered quantities are never changed after submission |
| `inventory_balances` (changed) | **+ reserved_crates, reserved_kg** | `CHECK(0 <= reserved_* <= crates/kg)`: the database itself makes over-reservation impossible. Changed only by InventoryService, under the balance row lock |
| `stock_reservations` | order_line_id, order_id, batch_id, location_id, warehouse_id, reserved_crates/kg, consumed_crates/kg, released_crates/kg, status, allocation_basis (BEST_BEFORE / ESTIMATED_EXPIRY / RECEIVED_DATE), allocation_date, allocation_rank, created_at, released_at | One row per (order line × balance) per allocation run. `CHECK(consumed + released <= reserved)` per unit. Status: ACTIVE, PARTIALLY_CONSUMED, CONSUMED, RELEASED, CANCELLED. Σ active remainders per balance = `inventory_balances.reserved_*` (tested) |
| `picking_tasks` | picking_number (`PK-…`), order_id, warehouse_id, assigned_to?, status, started/completed at+by | PENDING, ASSIGNED, IN_PROGRESS, PARTIALLY_PICKED, PICKED, EXCEPTION, CANCELLED |
| `picking_task_lines` | task_id, reservation_id (UNIQUE per open task), batch_id, location_id, sequence (sorted by location code), to_pick_crates/kg, picked_crates/kg, scanned_batch_code, scanned_at/by, status | `CHECK(picked_* <= to_pick_*)`: over-picking impossible |
| `picking_exceptions` | task_line_id, exception_type (SHORTAGE, DAMAGED, LOCATION_DISCREPANCY, WRONG_BATCH), crates, kg, notes, status (OPEN, RESOLVED), resolution (RELEASE_SHORTFALL, REPICK, ACCEPT_AS_IS), reported_by/at, resolved_by/at, resolution_notes | Supervisor resolves. RELEASE_SHORTFALL releases the unpicked remainder of the reservation; no stock is changed by an exception |
| `dispatches` | dispatch_number (`DS-…`), order_id, customer_id, warehouse_id, status (DRAFT, READY, DISPATCHED, CANCELLED), vehicle_no, driver_name, driver_phone, dispatched_at, dispatched_by, notes | Several dispatches per order (partial dispatch) |
| `dispatch_lines` | dispatch_id, order_line_id, reservation_id, picking_line_id, batch_id, location_id, crates, kg, movement_id (UNIQUE) | Quantity ≤ picked − already dispatched for that picking line (checked under lock). Confirming posts one **DISPATCH** movement per line |
| `inventory_movements` (changed) | + type **DISPATCH** (deltas ≤ 0) | Dedupe key `dispatch_line:<id>`. Reservation and release are **not** ledger rows (they don't change physical stock); they are audited |

### 7.2 Stock rules

- **Available = on hand − reserved**, only for non-quarantine batches in active BINs in the fulfillment warehouse. Quarantine, pending putaway, pending inspection and in-transit are never available.
- Reservation increments `reserved_*`; release decrements it; dispatch decrements both `crates/kg` and `reserved_*` by the dispatched quantity, all in InventoryService under the batch → balance lock order.
- Picking moves no stock (no staging location). Stock leaves the bin only at dispatch confirmation.
- Phase 4 operations (transfer out, adjustment decrease, wastage, count reconciliation) may only consume **unreserved** stock.

### 7.3 Allocation (FEFO with FIFO fallback)
Candidates: product, grade (exact if specified), warehouse, saleable, available > 0, not expired. Sort key: allocation date ascending (best-before, or the configured estimate, see question 1), batches without any date after dated ones by `received_at`, then batch code. Allocate greedily across candidates until the line is covered; any remainder is reported as a shortage and the line stays partially reserved. The basis and date used are stored on each reservation and shown in the UI.

### 7.4 Decisions signed off (2026-11-20)
1. **FEFO date:** supplier best-before; else the configured shelf-life estimate (labelled *estimated*); else FIFO by received date. Only an ACTUAL best-before in the past blocks allocation; a past estimate is allocatable but flagged.
2. **Crates and kg:** one FEFO walk; each balance contributes min(remaining, available) per ordered unit independently. A line is fully reserved only when every ordered unit is covered. A unit the product tracks but the line didn't order is not reserved; its actual quantity is measured at picking and drawn from unreserved stock at dispatch.
3. **Confirmation:** Warehouse Manager and Admin (`sales_orders.confirm`); the creator cannot confirm their own order (Super Admin exempt).
4. **Reserved stock:** Phase 4 operations consume only unreserved stock. Reserved stock that is lost is handled by a picking exception (supervisor releases the shortfall), then wastage/adjustment.

## 8. Phase 6: dashboard, alerts, analytics, reports

> Signed off 2026-11-21 and built in migration 0007 (see [phase-6.md](archive/phase-6.md)). Dashboard, analytics and reports are **read-only** queries over existing tables (no new stock logic: they reuse `stock.stock_summary`, `inventory_views` and the ledger). Only alerts add tables.

### 8.1 New tables

| Table | Key columns | Constraints / notes |
|---|---|---|
| `alert_rules` | rule_type, warehouse_id? (NULL = all), product_id? (NULL = all), threshold_kg?, threshold_crates?, threshold_pct?, threshold_days?, threshold_hours?, severity, is_enabled, updated_by/at, version | One configurable threshold set per (rule_type, warehouse, product) — UNIQUE with NULLs not distinct. Seeded with defaults for every rule type (no thresholds hardcoded in code paths). Changes audited |
| `alerts` | alert_type, severity (CRITICAL/HIGH/MEDIUM/LOW), title, description, entity_type, entity_id, warehouse_id?, product_id?, condition_key, status (ACTIVE/ACKNOWLEDGED/RESOLVED/DISMISSED), first_seen_at, last_seen_at, occurrences, details (jsonb), acknowledged_by/at, resolved_by/at, resolution (MANUAL/AUTO), resolution_note, dismissed_by/at, dismiss_reason | **Partial UNIQUE (alert_type, entity_type, entity_id, condition_key) WHERE status IN ('ACTIVE','ACKNOWLEDGED')** → re-evaluation updates `last_seen_at` instead of inserting; duplicates impossible |
| `alert_events` | alert_id, event (RAISED/SEEN_AGAIN/ESCALATED/ACKNOWLEDGED/RESOLVED/AUTO_RESOLVED/DISMISSED), actor_id?, at, note | Append-only alert history |
| `alert_evaluations` | started_at, finished_at, triggered_by (user/CLI), raised, resolved | Shows "last evaluated" and throttles automatic evaluation |

### 8.2 Alert rules (defaults seeded, all editable by `alerts.configure`)

| Rule | Condition (business dates in Asia/Karachi) | Default |
|---|---|---|
| EXPIRING | batch with stock; effective expiry (actual best-before, else estimate — labelled) within N days | 3 days, HIGH (1 day → CRITICAL) |
| EXPIRED | actual best-before passed and stock on hand | CRITICAL |
| LOW_STOCK | available (on hand − reserved, saleable, not expired) per product/warehouse below threshold | none until configured per product |
| OVERSTOCK | on-hand saleable above threshold | none until configured |
| HIGH_WASTAGE | applied wastage kg ÷ kg put away, trailing N days, per warehouse | 5 %, 30 days |
| PENDING_QC | verified GRN line not finally inspected for > N hours | 24 h |
| PENDING_PUTAWAY | batch with unassigned qty for > N hours | 12 h |
| DELAYED_PO | approved / partially received PO past expected date | 0 days |
| PENDING_GRN_VERIFICATION | GRN submitted, not verified for > N hours | 24 h |
| SO_DELAYED | confirmed, not fully dispatched, past requested delivery date | 0 days |
| PICKING_EXCEPTION | open picking exception | MEDIUM |
| PENDING_DISPATCH | picked stock not dispatched / dispatch READY for > N hours | 24 h |

Alerts never change stock or documents.

### 8.3 Metric definitions (reused, not re-derived)
Saleable / quarantine / pending / in-transit buckets = Phase 3–4 definitions; reserved / available = Phase 5. **Expired** = actual best-before passed (estimate-passed counted separately, labelled). **Aging** = business days since `batches.received_date`. **Movement analytics** = ledger rows grouped by type; TRANSFER_IN/OUT shown as internal (never as in/out). **Valuation** = on-hand × PO-line unit price (per kg or per crate as priced), only for batches whose PO line has a price; coverage shown.

### 8.4 New permissions
`dashboard.read`, `analytics.read`, `reports.read`, `reports.export`, `alerts.read`, `alerts.manage` (acknowledge/resolve), `alerts.dismiss`, `alerts.configure`. All data warehouse-scoped.

### 8.5 Decisions signed off (2026-11-21)
1. **Evaluation trigger:** on demand (automatically when the dashboard / Alerts Center opens and the last run is older than the configured interval), a "Re-evaluate now" action, and `python -m app.cli evaluate-alerts` for scheduled runs. Runs are serialized with a PostgreSQL advisory lock.
2. **Auto-resolve:** when a condition no longer holds, the next evaluation resolves the alert with resolution AUTO (recorded in history).
3. **Expired:** actual best-before passed only; estimate-passed is a separate, labelled category. Expiring windows use actual, else estimate (labelled).
4. **Valuation:** partial, priced batches only, always with coverage and an unpriced-stock warning; no price is assumed.

## 9. Phase 7: offline functionality and synchronization

> Signed off 2026-11-27 and built in migration 0008. The server stays authoritative. Offline writes are queued on the device and replayed through the **existing** services (receiving, quality, InventoryService putaway, picking, dispatch) inside the existing `WriteContext`. Every queued operation's client UUID is its `Idempotency-Key`, so `idempotency_records` keeps preventing duplicates (ADR-011). There is no second inventory or stock calculation.

### 9.1 New tables

| Table | Key columns | Constraints / notes |
|---|---|---|
| `devices` | code (`D001`), name, registered_by, user_agent, is_active, last_seen_at, last_sync_at, last_batch_seq, deactivated_by/at, version | `UNIQUE(code)`, `CHECK(code ~ '^D[0-9]{3,5}$')`. Self-registered by a user with `offline.use` (the server issues the next code). Admins can rename or deactivate a device. A deactivated device's sync is refused |
| `sync_operations` | id (= client transaction UUID = Idempotency-Key), device_id, user_id, op_type, payload (jsonb, kept verbatim), depends_on (uuid[]), client_created_at, received_at, processed_at, attempts, status (ACCEPTED / REJECTED / CONFLICT / BLOCKED), http_status, error_code, error_message, conflict_type?, result (jsonb), entity_type?, entity_id?, review_status (OPEN / RESOLVED / DISMISSED)?, reviewed_by/at, review_notes, version | PK on the client UUID: one row per transaction. ACCEPTED, REJECTED and CONFLICT are final: re-sending returns the stored result and nothing is re-run. BLOCKED (a dependency was not yet accepted) is re-evaluated when sent again. CONFLICT rows open a supervisor review item. Accepted rows link to the record they created (`entity_type/entity_id`) |

### 9.2 Changed tables
| Table | Change |
|---|---|
| `batches` | + `origin_device_id` (FK devices, nullable) and `created_offline` (bool, default false). Batches from an offline inspection carry the device-issued code `{WAREHOUSE}-{DEVICE}-{YYMMDD}-{SEQ4}` (ADR-002). The server checks that the prefix matches the sending device, and `UNIQUE(batch_code)` makes a collision a `BATCH_CODE_COLLISION` conflict. It is never renumbered |

Audit entries written during sync carry `request_id = sync:{operation id}`, so each change traces back to its device transaction. No schema change is needed for that.

### 9.3 Operations supported offline (each re-checks the same permission as its online endpoint)
| op_type | Server action (existing service) | Permission | Never does |
|---|---|---|---|
| `grn.record` | create DRAFT GRN against an approved PO (optionally submit) | `goods_receipts.manage` | verify the GRN or create stock |
| `inspection.record` | create and complete the inspection on a **verified** GRN line, creating batches with device codes | `quality.inspect` | make stock saleable (batches wait for putaway) |
| `putaway.record` | InventoryService putaway (batch by id, or by offline batch code) | `putaway.manage` | place more than the unassigned quantity |
| `picking.scan` / `picking.pick` / `picking.exception` | existing picking service | `picking.complete` | pick beyond the reservation |
| `dispatch.record` | create, then confirm through DispatchService | `dispatch.create` + `dispatch.confirm` | dispatch against changed stock or reservations (it becomes a CONFLICT for review; no stock is deducted) |

Online only: users and roles, master data, PO approval, GRN verification, prices and costs, alert rules, adjustments, wastage, transfers, stock counts, allocation, and every administrative action.

### 9.4 Result classification
- **CONFLICT** (supervisor review): insufficient stock, reservation changed, batch expired or not available, location invalid or inactive, record changed state, batch code collision, a referenced record no longer exists. Every dispatch failure is a CONFLICT (ADR-003).
- **REJECTED** (final, shown to the user): permission denied at sync time, invalid payload, unknown operation, inactive device, device or user mismatch.
- **BLOCKED**: a `depends_on` transaction is not ACCEPTED. If the dependency was REJECTED or CONFLICT, the operation is marked blocked with the reason.
- Supervisor review records a decision (RESOLVED with notes, or DISMISSED with a reason). It **never replays** the operation. A non-dispatch operation can be re-entered by its user as a new transaction.

### 9.5 New permissions
`offline.use` (register a device, queue and sync, see own operations): Super Admin, Admin, Manager, Staff, Inspector and Sales. `sync.review` (see all operations in scope, review conflicts): Super Admin, Admin and Manager. `devices.manage` (rename or deactivate devices): Super Admin and Admin.

### 9.6 Decisions signed off (2026-11-27)
1. **Offline sign-in:** when the server is unreachable (not when it rejects the session), the last user who signed in online on this device and did not sign out resumes in offline mode for up to the refresh-token lifetime (14 days). No password, token or secret is stored locally. Signing out deletes that user's local cache.
2. **Offline dispatch:** sync re-checks permissions, then creates and confirms through DispatchService. Any failure is a CONFLICT for supervisor review, with no stock deducted.
3. **Batch codes:** ADR-002 format `{WAREHOUSE}-{DEVICE}-{YYMMDD}-{SEQ4}`.
4. **Devices:** self-registered by `offline.use` users. Admins rename and deactivate.
