# Phase 3: Quality Inspection, Batches, Labels & Putaway

**Status:** Complete, awaiting approval. Version 0.4.0. Migration `0004`.

```
Verified GRN → Quality inspection → Grade classification (accepted / rejected)
  → Batch creation (one per grade result) → QR / Code 128 label
  → Putaway into bins (accepted) or quarantine areas (rejected) → Inventory ledger + balances
```

**Stock activation rule.** A quantity becomes **saleable stock** only when all of the following are true:
1. its GRN is verified;
2. it has been classified by a **completed** inspection into an **accepted** grade;
3. its batch exists;
4. it has been **put away into a BIN** through InventoryService, which recorded a ledger movement and balance.

Everything else is reported in separate buckets and is never saleable: pending inspection, pending putaway, pending quarantine placement, and quarantine.

---

## 1. Quality inspection

```
DRAFT ──complete──▶ COMPLETED (creates batches, atomically)
DRAFT ──cancel (reason)──▶ CANCELLED
```

| Rule | Where |
|---|---|
| Only lines of **VERIFIED** GRNs can be inspected (409 otherwise) | service |
| Each inspection classifies part or all of **one GRN line** into grades from the configurable grade catalog. A grade flagged `is_rejection` means rejected; no grade codes are hard-coded | service, `inspection_results.is_rejection` snapshot |
| For each line, **accepted + rejected ≤ received**, checked separately for crates and for kg, across all completed inspections | service; re-checked under a row lock at completion |
| **Partial inspection:** several inspections per line are allowed. The unclassified remainder stays *pending inspection* and can never become stock | `quality/pending`, inventory summary |
| **Final inspection** (`is_final`) closes the line. Any difference between received and classified is stored as `unaccounted_crates/kg` and **requires a `variance_reason`** (for example sorting loss or scale variance). It is never silently discarded | service + DB CHECK |
| Only one final completed inspection per line | partial unique index |
| A rejected result requires a rejection reason | service + DB CHECK |
| Units follow the product's tracking settings. Kg is never derived from crates | service |
| Completing twice returns 409. A retry with the same `Idempotency-Key` replays the original response | status check + idempotency |
| A completed inspection is immutable | service |
| **Phase 2 change:** a verified GRN can no longer be reversed once any non-cancelled inspection exists on it | `receiving.reverse_grn` |

## 2. Batches

Each completed inspection result creates exactly one batch, and `batches.inspection_result_id` is UNIQUE, so a repeated submission can't create duplicates.

- **Traceability:** each batch stores its supplier, PO, PO line, GRN, GRN line, inspection, inspection result, product, grade and warehouse.
- **No merging:** batches from different grades, inspections, GRNs or suppliers are never merged.
- **Quarantine batches:** rejection grades produce **quarantine batches** (`is_quarantine`).
- **Batch code:** `{WAREHOUSE}-SRV-{YYMMDD}-{NNNN}`, for example `KHI1-SRV-261120-0007`.
  - It's unique (DB UNIQUE plus a CHECK on the format) and the counter is per warehouse and day. `SRV` marks server-created batches (ADR-002).
  - Offline device prefixes arrive in Phase 7.
- **Status:** `PENDING_PUTAWAY` → `PARTIALLY_PUT_AWAY` → `PUT_AWAY`.
- **Quantities:**
  - `initial_*` is the quantity accepted at inspection.
  - `unassigned_*` is accepted but not yet put away. It is **not stock**, and only InventoryService changes it after creation.
  - *Located* = Σ balances.
  - Invariant (tested): located + unassigned = initial.
- **Dates are kept apart:**

| Field | Meaning |
|---|---|
| `received_date` | Business date (Asia/Karachi) of the GRN |
| `harvest_date`, `supplier_best_before` | **Actual** dates supplied at inspection |
| `estimated_expiry_date` | **Calculated** = received time + shelf-life rule, as a Karachi date. Rule precedence: product+grade > product > category+grade > category. The rule and its duration are copied onto the batch. It's labelled "estimate" everywhere and is never presented as a spoilage prediction |

## 3. Barcodes, QR and labels

- **Payload:** the QR and Code 128 codes encode **only the batch code**: no user, price or credential data. A scan identifies a batch; it does not verify the physical quantity.
- **Lookup** (`GET /batches/lookup?code=`): strips whitespace and control characters (keyboard-wedge scanners send Enter) and is case-insensitive. Unknown codes and batches outside the user's warehouses return 404.
- **Labels** (`GET /batches/labels.pdf?ids=…&copies=N`): PDF generated with reportlab, 100 × 60 mm, one label per page, up to 200 labels per request.
  - **Content:** "InvTrack Industrial", the batch code, product (SKU), grade, warehouse, received date, supplier best-before (marked as supplied), estimated expiry (marked "estimate"), quantity at batch creation, QR and Code 128, and a "QUARANTINE - NOT FOR SALE" banner for rejected batches.
  - **Printing:** the preview page shows the PDF inline, and "Open & print" opens the browser's PDF viewer. Thermal printers (ZPL) can be added later by rendering the same `LabelData`.

## 4. Putaway

`POST /putaways {batch_id, lines:[{location_id, crates, kg}], notes}` makes one confirmed placement, optionally split across several locations.
- **Over-assignment:** the totals per unit must be ≤ the batch's unassigned quantity; anything more returns 422.
- **Partial putaway:** leaves the rest unassigned, which stays pending and isn't saleable.
- **Target location:** it must be in the batch's warehouse, active, with every parent rack and zone active, and of the right type:
  - accepted batch → **BIN** only;
  - quarantine batch → **QUARANTINE** location only.
- **Quarantine areas:** a new top-level location type (Locations page → "New quarantine area"). They cannot contain children.
- **Access:** the user must have `putaway.manage` and access to the warehouse (otherwise 404). Who performed the putaway and when is recorded on `putaway_operations`.
- **Location guard:** a bin or quarantine area that still holds stock can't be deactivated.
- **Out of scope:** supplier returns, disposal and general transfers are not included (Phase 4).

## 5. Inventory ledger and balances

**InventoryService** (`app/services/inventory.py`) is the **only** code that creates or updates `inventory_movements` and `inventory_balances`, or changes a batch's `unassigned_*` after creation. The test `test_only_inventory_service_writes_stock` scans the code base for writes elsewhere. There are no write endpoints for the ledger or balances.

| Table | Role | Integrity |
|---|---|---|
| `inventory_movements` | **Append-only ledger.** Signed `crates_delta` / `kg_delta`, `balance_after_*`, `reference_type` / `reference_id` (the putaway), `putaway_line_id` (UNIQUE), actor, `occurred_at`, notes, `idempotency_key` | Trigger rejects UPDATE, DELETE and TRUNCATE. FK to its balance row. Non-zero delta. Balance-after ≥ 0 |
| `inventory_balances` | Current state per **(batch, location)**, crates and kg independently | UNIQUE(batch, location). CHECK crates ≥ 0 and kg ≥ 0. **CHECK quarantine ⇔ QUARANTINE location, accepted ⇔ BIN**. Composite FKs carry the batch's quarantine flag and the location's type, so the rule holds even for direct SQL |
| `putaway_operations`, `putaway_lines` | What was placed where, by whom and when | `idempotency_key` UNIQUE. One line per location |

**Movement types (Phase 3):**
- `PUTAWAY`: accepted batch quantity placed into a saleable BIN (first stock-in).
- `QUARANTINE_PLACEMENT`: rejected batch quantity placed into a quarantine area.

**Transaction flow of `putaway()`:** all steps run in **one** transaction, so if any step fails, nothing remains.
1. Lock the batch row.
2. Validate the lines and locations.
3. Insert the operation and its lines.
4. For each line, in location-id order: get-or-create the balance row (`INSERT … ON CONFLICT DO NOTHING`, then `SELECT … FOR UPDATE`), add the quantities, and insert a movement with the balance after.
5. Reduce the batch's unassigned quantity and update its status.
6. Write the audit entry.

**Invariants (tested):**
- each balance = Σ its movements;
- located + unassigned = accepted;
- no negative values (DB CHECKs);
- a duplicate request leads to a replay, never a second movement.

**Stock buckets** (`GET /inventory/summary`, per warehouse and product; crates and kg are separate):

| Bucket | Definition | Saleable |
|---|---|:-:|
| `saleable` | Balances of accepted batches in BINs (also shown per grade) | ✓ |
| `quarantine` | Balances of quarantine batches in quarantine areas | ✗ |
| `pending_putaway` | Accepted, not yet put away | ✗ |
| `pending_quarantine` | Rejected, not yet placed in quarantine | ✗ |
| `pending_inspection` | Received on verified GRNs, not yet classified | ✗ |

There are no reservations yet (Phase 5), so saleable equals on-hand stock in bins.

## 6. Concurrency
- **Inspection completion** locks the inspection, then the GRN line, and re-validates against the committed classified totals.
- **Putaway** locks the batch, then the balance rows in a fixed order.
- **Real-thread tests** (separate connections, started together):
  - two simultaneous putaways of 60 out of 100 crates: exactly one succeeds and the other gets 422;
  - two simultaneous putaways into the **same bin**: both succeed and the balance is the exact sum.

## 7. Permissions

| Permission | Super Admin | Admin | Wh. Manager | Wh. Staff | Quality Insp. | Sales |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| `quality.read` | ✓ | ✓ | ✓ | | ✓ | |
| `quality.inspect` | ✓ | ✓ | | | ✓ | |
| `batches.read` (incl. labels, lookup) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `putaway.manage` | ✓ | ✓ | ✓ | ✓ | | |
| `inventory.read` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |

All reads and writes are scoped to the user's warehouses.

## 8. Database (migration 0004)

New tables: `quality_inspections`, `inspection_results`, `batches`, `inventory_balances`, `putaway_operations`, `putaway_lines`, `inventory_movements`. All have row-level security enabled.

Changes to existing tables:
- `warehouse_locations`: the `QUARANTINE` type was added to the type and hierarchy CHECKs (altered explicitly, because autogenerate doesn't diff CHECKs).
- `goods_receipt_items`: `UNIQUE(id, grn_id, product_id)`, referenced by inspections, so an inspection always matches its GRN line and product.
- 5 permissions were added and granted to the built-in roles.

**Instructions:** `cd backend && python -m uv run alembic upgrade head`, then check that `alembic current` shows `0004 (head)`.
- **Verification:** upgrade → downgrade → upgrade was run manually on the dev DB and runs automatically in every test session.
- **Downgrade warning:** the downgrade **deletes quarantine locations and all Phase 3 data**.

## 9. API (`/api/v1`)

| Method & path | Permission |
|---|---|
| `GET /quality/summary` · `GET /quality/pending` · `GET /quality/lines/{grn_item_id}` | quality.read |
| `GET /quality/inspections` · `GET /quality/inspections/{id}` | quality.read |
| `POST /quality/inspections` · `PUT /quality/inspections/{id}` · `POST …/{id}/complete` · `POST …/{id}/cancel` | quality.inspect |
| `GET /batches` (filters: q, status, quarantine, pending_putaway, product, grade, supplier, warehouse, grn; sort) | batches.read |
| `GET /batches/lookup?code=` · `GET /batches/{id}` (full trace) · `GET /batches/{id}/barcode.svg?symbology=qr\|code128` · `GET /batches/labels.pdf?ids=&copies=` | batches.read |
| `POST /putaways` | putaway.manage |
| `GET /inventory/summary` · `GET /inventory/balances` · `GET /inventory/movements` | inventory.read |

## 10. Frontend pages

| Page | Route |
|---|---|
| Quality dashboard (KPIs and oldest pending) | `/quality` |
| Pending inspections | `/quality/pending` |
| Inspections list | `/quality/inspections` |
| Record / edit inspection: grade lines, live line balance, final/variance | `/quality/inspections/new?grn_item=`, `/:id/edit` |
| Inspection details: results with batch links, whole-line comparison | `/quality/inspections/:id` |
| Batch management (filters, sort, label selection) | `/batches` |
| Batch details: quantities, dates, locations, ledger, QR + Code 128 | `/batches/:id` |
| Batch traceability: batch → locations → inspection → GRN → PO → supplier | `/batches/:id/trace` |
| Label preview & print (copies, inline PDF, open & print) | `/batches/labels?ids=` |
| Putaway dashboard | `/putaway` |
| Putaway assignment: split across bins, "Rest" fill, live remaining, confirmation | `/putaway/:batchId` |
| Inventory overview: buckets per product, by grade, bin balances | `/inventory` |
| Quarantine stock (placed and awaiting placement) | `/inventory/quarantine` |
| Scan batch (USB scanner or typing) | `/scan` |

## 11. Tests: actual results

`python -m uv run pytest`, run against PostgreSQL 17 in Docker: **200 passed** (155 from Phases 0–2 + 45 new).

| File | Tests | Covers |
|---|---:|---|
| `test_quality.py` | 15 | Verified-GRN requirement; unverified rejected; permissions; **crates and kg over-classification checked independently**; rejection reason and duplicate grades; **multiple grades → separate batches (one quarantine)**; **partial inspection keeps the rest pending**; final variance requires a reason and is recorded; **duplicate completion → one batch set**; completed inspections immutable, drafts cancellable; deactivated grade blocks batch creation; kg-only product; **GRN reversal blocked after inspection**; audit |
| `test_batches_labels.py` | 8 | Traceability to supplier / PO / GRN / inspection; actual vs estimated dates (and no estimate when no rule exists); unique codes and per-grade batches; multiple batches from one GRN; **scanner lookup** (case, whitespace, Enter), invalid code, other warehouse; QR/Code128 SVG; **PDF content and page count**; request validation; permission |
| `test_putaway_inventory.py` | 20 | **Nothing saleable before putaway** (pending buckets); putaway → ledger + balance + saleable; **split and partial putaway**; **5 over-assignment / bad-line cases**; invalid / inactive / other-warehouse / inactive-parent locations; warehouse and permission enforcement; **rejected → quarantine only**; **DB forbids rejected stock in bins**; **append-only ledger**; **balance = Σ movements**; **rollback leaves nothing**; **duplicate request → one movement**; **DB blocks duplicate line posting and negative stock**; stocked location can't be deactivated; quarantine location API; **architecture: only InventoryService writes stock** |
| `test_inventory_concurrency.py` | 2 | **Real concurrent putaways:** no over-assignment; same-bin concurrency loses nothing |

Regression: all Phase 0–2 tests still pass. One Phase 2 test was adjusted. It used to assert that no inventory tables exist, which is no longer true by design. It now asserts that GRN verification writes **nothing** to the inventory, batch, putaway or inspection tables.

**Static checks:** ruff and mypy `--strict` (app + tests) are clean. On the frontend, `tsc`, oxlint (0 warnings in our code) and the Vite build are clean.

**End-to-end** (scripted HTTP calls through the Vite proxy against the running API v0.4.0 and the dev DB): **47/47 checks passed**. It covered every rule in §§1–6 plus all 13 new page routes.

## 12. Known limitations
- **Not checked visually:** the new pages were not inspected in a browser, and no physical USB scanner or label printer was tested.
- **No tolerance band:** inspection classification has no tolerance; scale differences go through the final-inspection variance.
- **Estimated expiry needs a rule:** it is computed only when an active shelf-life rule exists, and rules changed later don't recalculate existing batches (by design: the applied rule is copied onto the batch).
- **Quarantine stock just sits there:** it can't leave quarantine until supplier returns and disposal arrive in Phase 4. Moving stock between bins after putaway is also Phase 4 (transfers).
- **Labels use ASCII separators,** because the standard PDF fonts are Latin-1 only. Urdu text on labels would need an embedded font.
- **Supabase not migrated yet:** migrations have run on local PostgreSQL 17 only.
- **Restart the API after code changes:** auto-reload on this machine is unreliable.
