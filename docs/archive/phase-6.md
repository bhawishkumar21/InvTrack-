# Phase 6: Dashboard, Alerts & Analytics

Version 0.7.0. This phase adds an operational dashboard, inventory analytics, expiry monitoring, configurable alerts, and 11 operational reports with CSV and PDF export.

**Data integrity**
- Dashboards, analytics and reports are **read-only SQL aggregations**. A test checks that the ledger, balances, reservations and pending quantities are unchanged after calling every dashboard, analytics and report endpoint.
- Alert evaluation writes alert records only. It never touches stock or documents.

**Out of scope, as agreed:** offline/PWA sync, predictive AI or spoilage prediction, ERP integrations, SMS/WhatsApp notifications, and deployment hardening.

The schema and four decisions were signed off before migrating; see [database-design.md §8](../database-design.md).

## 1. Metric definitions

Every metric reuses the existing stock buckets. There is still one definition of each bucket in the whole app.

| Metric | Definition |
|---|---|
| Saleable (physical) | Accepted (non-quarantine) stock in bins whose **actual** supplier best-before has not passed. Includes reserved stock. |
| Reserved | The part of saleable stock set aside for sales orders. |
| Available | Saleable − reserved. |
| Expired | Accepted stock in bins whose actual best-before has passed. Never saleable. |
| Estimate passed | No actual date, but the calculated shelf-life estimate has passed. Shown separately and labelled. Still allocatable (ADR-047). |
| Quarantine | Rejected stock in quarantine locations. |
| Pending putaway / quarantine / inspection | Not stock yet: batch quantities not yet placed, and verified GRN quantity not yet graded. |
| In transit | Inter-warehouse transfers that have been dispatched but not yet received. |
| Active batches | Batches with stock on hand. |
| Expiring soon | Effective expiry (actual date, else estimate) within the global EXPIRING rule's window. |
| Active purchase orders | POs with status APPROVED or PARTIALLY_RECEIVED. |
| Pending GRNs | GRNs with status DRAFT or SUBMITTED. |
| Active sales orders | Orders from SUBMITTED up to PARTIALLY_DISPATCHED. |
| Open reservations | Reservations that are ACTIVE or PARTIALLY_CONSUMED, with the quantity still reserved. |
| Pending dispatches | Dispatches in DRAFT or READY, plus quantity that has been picked but not dispatched. |
| Wastage, put away, dispatched | Ledger rows (WASTAGE, PUTAWAY + QUARANTINE_PLACEMENT, DISPATCH) within the date range. The default range is the last 30 business days. |

**Change to an earlier phase.** `stock_summary` (Phases 3–4) now has an `expired` bucket, and that stock is no longer counted as saleable. It also reports `reserved`, and accepts optional grade and batch-status filters. As a result, the Phase 4 Inventory Dashboard and Stock Overview no longer count expired stock as saleable either.

**Filters**
- Every dashboard, analytics and report endpoint accepts warehouse, product, grade, batch status and a date range (`date_from`, `date_to`).
- **Stock figures are a snapshot of now.** The date range applies to flows only: movements, wastage, dispatch and report date columns.
- Pending-inspection quantities have no grade or batch yet, so they are excluded when a grade or batch-status filter is applied.

## 2. Analytics rules

- **Stock movements** are grouped per day, week or month in Asia/Karachi time.
  - "Received" is quantity verified on GRN lines. It becomes stock only after inspection and putaway.
  - "Put away" is stock coming in: PUTAWAY and QUARANTINE_PLACEMENT rows.
  - **Internal transfers** count only their TRANSFER_OUT quantity, as "transferred". They never appear as stock coming in or going out.
  - Adjustments and count reconciliations are split into "+" and "−".
  - Wastage and dispatch come from their own ledger rows.
- **Aging** counts business days since the batch's `received_date`, in buckets of 0–3, 4–7, 8–14, 15–30 and over 30 days. Saleable, expired and quarantine stock are shown separately. Age is independent of expiry.
- **Expiry classes** cover accepted batches with stock:
  - EXPIRED: actual best-before has passed;
  - ESTIMATE_PASSED;
  - WITHIN_1, WITHIN_3, WITHIN_7, WITHIN_15;
  - SAFE: more than 15 days;
  - NO_DATE.

  Each row shows which date was used (supplier best-before or estimate). Dates are never modified and nothing is written off automatically.
- **Valuation** is on-hand accepted stock × the batch's PO-line unit price (per kg or per crate, as priced).
  - Only priced batches are valued, and coverage (% of kg and % of crates that have a price) is always shown.
  - Unpriced batches are counted, and a warning is shown whenever any stock is unpriced.
  - No price is ever assumed, and no landed or GRN cost data exists.

## 3. Alerts

### Rules (table `alert_rules`, seeded by migration 0007, editable)

| Rule | Condition | Default |
|---|---|---|
| EXPIRING | Batch with stock reaches its effective expiry within N days (the estimate is labelled as such) | 3 days, HIGH |
| EXPIRED | Batch with stock is past its actual best-before | CRITICAL |
| LOW_STOCK | Available stock (saleable, not reserved, not expired) below a kg and/or crate threshold, per product and warehouse | Disabled; configure per product |
| OVERSTOCK | Saleable on-hand stock above a threshold | Disabled; configure per product |
| HIGH_WASTAGE | Applied wastage kg ÷ kg put away over the last N days is above P %, per warehouse. Warehouses with no stock coming in during the window are not rated. | 5 %, 30 days, HIGH |
| PENDING_QC | Verified GRN line without a final inspection for more than N hours | 24 h |
| PENDING_PUTAWAY | Batch not fully put away for more than N hours | 12 h |
| DELAYED_PO | Approved or partially received PO more than N days past its expected date | 0 days |
| PENDING_GRN_VERIFICATION | GRN submitted but not verified for more than N hours | 24 h |
| SO_DELAYED | Confirmed order not fully dispatched N days after its requested delivery date | 0 days, HIGH |
| PICKING_EXCEPTION | Picking exception open for more than N hours | 0 h, HIGH |
| PENDING_DISPATCH | Picked stock not dispatched, or a READY dispatch not confirmed, for more than N hours | 24 h |

**Overrides.** A rule can be overridden for a product, a warehouse, or both. The most specific rule applies: warehouse + product, then product, then warehouse, then global. A disabled override switches the alert off for that scope. Global rules can be disabled but not deleted. Thresholds that a rule type doesn't use are rejected, and enabling a rule without its threshold is refused.

### Evaluation (idempotent)

**When it runs**
- Automatically when the dashboard or Alerts Center opens, if the last run is older than `ALERT_AUTO_EVALUATE_MINUTES` (5 by default).
- On "Re-evaluate now", which needs `alerts.manage`.
- Via `python -m app.cli evaluate-alerts [--if-stale]`, for Windows Task Scheduler or cron.

Runs are serialized with a PostgreSQL advisory lock.

**How each condition is handled**
- Each condition is identified by (type, entity, key). A **partial UNIQUE index** allows only one open alert per condition. Re-evaluating refreshes the existing alert (last seen, occurrence count, text, severity) and does not insert a new one.
- When a condition clears, the alert is **auto-resolved** with resolution AUTO.
- A dismissed alert keeps suppressing its condition until the condition clears; then it is marked CLEARED.
- If someone resolves an alert manually while its condition still holds, the next run raises a new alert, because the problem still exists.

**Lifecycle**
- ACTIVE → ACKNOWLEDGED → RESOLVED. ACTIVE or ACKNOWLEDGED → DISMISSED, with a reason; CRITICAL alerts cannot be dismissed.
- History is kept in `alert_events`: RAISED, ESCALATED, ACKNOWLEDGED, RESOLVED, AUTO_RESOLVED, DISMISSED, CLEARED.
- Every user action, and every rule create, update or delete, is written to the audit log.

## 4. Reports

| Report | Date filter applies to | Filters |
|---|---|---|
| Inventory summary | snapshot (no date) | warehouse, product, grade |
| Stock movements | movement time | warehouse, product, grade, date |
| Batch aging | received date | warehouse, product, grade, date |
| Expiry | expiry date | warehouse, product, grade, date |
| Wastage | applied date | warehouse, product, grade, date |
| Purchase orders | order date | warehouse, product, date |
| Goods receiving | received time | warehouse, product, date |
| Quality inspections | inspection time | warehouse, product, grade, date |
| Sales orders | order date | warehouse, product, grade, date |
| Dispatches | dispatch time | warehouse, product, grade, date |
| Warehouse stock | snapshot (no date) | warehouse, product, grade |

- **Every report** supports search, sorting on whitelisted columns, pagination, and totals across all pages.
- **Each report is a single SQL query.** CSV and PDF exports run the same query with the same filters and sort. Exports are capped at `REPORT_EXPORT_MAX_ROWS` (10,000 by default); the PDF says when it was truncated, and the response sets `X-Report-Truncated`.
- **Format:** CSV is UTF-8 with a BOM. The PDF (reportlab) is landscape A4 and shows the filters and generation time in Asia/Karachi.
- **Access:** exports need `reports.export`, and everything is warehouse-scoped.

## 5. Permissions (8 new, seeded by migration 0007)

| Permission | Super Admin / Admin | Warehouse Manager | Warehouse Staff | Quality Inspector | Sales Staff |
|---|---|---|---|---|---|
| dashboard.read | ✓ | ✓ | ✓ | ✓ | ✓ |
| analytics.read | ✓ | ✓ | | | |
| reports.read | ✓ | ✓ | ✓ | ✓ | ✓ |
| reports.export | ✓ | ✓ | | | ✓ |
| alerts.read | ✓ | ✓ | ✓ | ✓ | ✓ |
| alerts.manage (acknowledge, resolve, force evaluation) | ✓ | ✓ | | | |
| alerts.dismiss | ✓ | ✓ | | | |
| alerts.configure | ✓ | | | | |

Role totals: Super Admin 67, Admin 66, Manager 52, Staff 25, Inspector 17, Sales 17.

## 6. Database (migration 0007)

- **New tables:** `alert_rules` (unique per type and scope, NULLs not distinct), `alerts` (partial unique open-condition index), `alert_events` and `alert_evaluations`. Row-level security is enabled on all of them.
- **Seeded:** 12 default rules and 8 permissions.
- **Verification:** upgrade, downgrade to 0006 and upgrade again all ran on the dev database, and `alembic check` reports no drift.
- **To apply:** run `python -m uv run alembic upgrade head`.

## 7. API (21 operations)

| Area | Endpoints |
|---|---|
| Dashboard | `GET /dashboard/summary`, `/dashboard/inventory`, `/dashboard/movements?granularity=day\|week\|month`, `/dashboard/aging`, `/dashboard/expiry` |
| Analytics | `GET /analytics/expiry`, `/analytics/valuation` |
| Alerts | `GET /alerts`, `GET /alerts/{id}`, `POST /alerts/evaluate`, `POST /alerts/{id}/acknowledge`, `…/resolve`, `…/dismiss` |
| Alert rules | `GET/POST /alert-rules`, `PUT/DELETE /alert-rules/{id}` |
| Reports | `GET /reports`, `GET /reports/{key}`, `GET /reports/{key}/export?format=csv\|pdf` |

## 8. Frontend pages

| Page | Route |
|---|---|
| Main Dashboard | `/` |
| Inventory Analytics | `/analytics` |
| Expiry Monitoring | `/expiry` |
| Alerts Center | `/alerts`, `/alerts/:id` |
| Alert Configuration | `/alerts/rules` |
| Reports Center | `/reports` |
| Report views | `/reports/:key` |

**The Main Dashboard includes:**
- KPI cards, always with kg and crates as separate figures;
- a movement trend chart and grade distribution;
- aging and the expiry overview;
- warehouse comparison;
- open alerts, and recent purchase and sales orders;
- system status.

**Behaviour**
- **Refresh:** queries refresh every 60 seconds, and the page shows when the data was last refreshed. Opening the page triggers an alert evaluation if the last one is stale.
- **Charts:** a kg/crates toggle switches units. Series never mix the two units.
- **Libraries:** Recharts 3.10.0 was added. It was already in the agreed stack, and 3.10.0 is pinned as a release that has been out for months; 3.11.0 was only days old.

## 9. Tests: actual results

Results recorded on 2026-11-27 against local Docker Postgres:

- **Backend checks:** ruff check passes, ruff format check passes, and mypy reports no issues in 118 files.
- **Full backend suite:** **316 passed, 0 failed**, run in three chunks (90 + 126 + 100).
  - The first full run had 1 failure and 2 errors.
  - The 2 errors and 1 failure were login 401s during fixture setup. They happened while the E2E script and dev servers were running against the same Postgres instance. They passed 3 out of 3 times on rerun and in the clean chunked run.
  - A separate flaky Phase 5 test, `test_scan_must_match_and_picking_is_capped`, read audit rows with no ORDER BY. It now orders by `AuditLog.id`.
- **E2E through the Vite proxy against the live API (v0.7.0):** **94/94 checks passed**. These cover the Phase 3–5 flow plus the Phase 6 checks: dashboard KPIs and scoping, distribution, movements, aging, expiry, valuation warning, rule configuration and RBAC, alert raise, idempotent re-evaluation, acknowledge, auto-resolve history, reports totals, CSV and PDF export, export RBAC, audit, and every new page loading.

- **`test_insight.py`** has 19 tests:
  - KPI accuracy and filters;
  - distribution without double counting;
  - read-only proof;
  - movement and transfer handling;
  - aging buckets, expiry classes and valuation coverage;
  - alert generation, de-duplication and auto-resolve;
  - throttling, acknowledge/resolve history and audit, and the dismiss rules;
  - warehouse scoping and threshold configuration;
  - workflow alerts (pending putaway, delayed PO);
  - report totals, filters, pagination and permissions;
  - CSV/PDF export matching the view;
  - every report running and exporting.
- **Frontend:** `npm run check` (type check, lint, build) passes. The only warnings are the old ones in the shadcn files and `use-mobile`.

## 10. Known limitations

- **No background scheduler** is built in. Alerts are evaluated when pages open, on demand, or by the CLI command, which can be scheduled with Windows Task Scheduler or cron.
- **Notifications are in-app only** (no email, SMS or WhatsApp).
- **Valuation uses only PO-line prices.** There is no landed, average or FIFO cost.
- **High-wastage alerts** can't rate a warehouse that had no stock coming in during the window.
- **Report exports** are capped at the configured row limit.
- **Dependency advisories:** `npm audit` reports 4 moderate advisories in the existing `shadcn` CLI dependency chain. Recharts adds none.
- **Supabase:** migrations have not been applied to Supabase yet.
