# InvTrack Industrial: Business Workflow

Initial product: oranges. The model is product-agnostic for other perishables.

```
Supplier → Purchase Order → Goods Receiving (GRN) → Weight & crate verification
        → Quality inspection → Grading (A / B / C / Rejected) → Batch creation
        → Barcode/QR label → Putaway (warehouse / zone / rack / bin) → Inventory
        → Customer order → FEFO/FIFO allocation → Pick & scan → Dispatch → Reports
```

## 1. Stage by stage

| # | Stage | Who | What is recorded | Inventory effect |
|---|---|---|---|---|
| 1 | Purchase order | Purchasing / manager | Supplier, products, ordered crates and/or kg, expected date | **None** |
| 2 | Goods receiving (GRN; verified by a supervisor) | Receiving clerk | Actual crates, gross kg, actual tare kg, net kg (measured), damaged crates/kg, vehicle and driver | **None**. Variance against the PO (shortage, excess, damage) is calculated |
| 3 | Quality inspection | QC inspector | Sample parameters (size, colour, brix, defect %) and the grade split with its own measured crates and kg per grade | none |
| 4 | Batch creation | System (on QC completion) | One batch per accepted grade line. Batch code, estimated best-before from the shelf-life rule | **+ stock** into the warehouse RECEIVING location. The Rejected grade becomes a quarantine batch in the QUARANTINE location |
| 5 | Label | Receiving / QC | Printable PDF with Code 128 + QR of the batch code | none |
| 6 | Putaway | Warehouse staff (scan) | From RECEIVING to rack/bin | Transfer (net zero) |
| 7 | Customer order | Sales / manager | Customer, product, grade, crates and/or kg, required date | none |
| 8 | Allocation | System, confirmed by staff | FEFO (earliest est. best-before first), with FIFO as an alternative. Overrides require a reason | Reserves stock (not a ledger movement) |
| 9 | Pick & scan | Dispatch operator | Scanned batch and location, actual crates and kg picked. Wrong batch is blocked | none |
| 10 | Dispatch | Dispatch operator / supervisor | Vehicle, driver, confirmation | **− stock** |
| 11 | Wastage | Warehouse staff | Batch, location, crates, kg, reason | **− stock** (approval above a threshold, pending sign-off) |
| 12 | Quarantine disposition | Supervisor | Return to supplier or disposal | **− stock** from quarantine |
| 13 | Adjustment | Requester + different approver | Correction with reason | **±** only after approval, never below zero |

## 2. Non-negotiable rules

- Creating or approving a PO never changes inventory.
- Inventory increases only after verified receiving **and** QC.
- Dispatch, wastage, disposal, supplier return and approved adjustments are the only ways stock decreases.
- Stock can never go negative. The database enforces this with a CHECK constraint, and the service layer validates it first.
- Rejected/quarantine stock is never saleable and never a FEFO/FIFO candidate.
- Crates and kg are recorded independently. Crate weight is never assumed.
- Expiry is an **estimated best-before date** from configured shelf-life rules, not a prediction.
- Every stock change is an immutable ledger entry tied to its source document and user, so a batch can be traced from supplier to customer.

## 3. Offline operation (Phase 7)

Offline is a **limited** capability with central synchronization. The system is not fully independent of the internet.

| Available offline | Behaviour on sync |
|---|---|
| View last-synced inventory, batches, locations | Refreshed |
| Record goods receiving | Submitted with its idempotency key; duplicates are ignored |
| Record QC → creates batches | Batch codes are device-prefixed (`KHI1-D03-261118-0007`), so they are unique without the server. Collisions are flagged, never renumbered |
| Scan existing labels | Lookups run against the cache |
| Record dispatch | The server re-checks stock. If it's insufficient, the dispatch is **rejected and flagged for supervisor review**, never forced through |

Two offline users working on the same stock cannot see each other's changes until both have synced. The server resolves this order by validation, not by "last write wins."

## 4. Time

All events are stored in UTC. Business dates such as "received today", daily reports and PO/order dates use **Asia/Karachi (UTC+05:00)**. A business day therefore runs from 19:00 UTC the previous day to 19:00 UTC.
