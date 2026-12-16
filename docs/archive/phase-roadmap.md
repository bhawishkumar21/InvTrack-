# InvTrack Industrial: Phase Roadmap

Each phase ends with a review. The next phase starts only after approval.

| Phase | Scope | Key deliverables | Status |
|---|---|---|---|
| **0** | Local foundation | FastAPI app (config, logging, request IDs, CORS, `/health`, `/api/v1`), SQLAlchemy + psycopg 3 + Alembic baseline (private `invtrack` schema), React/TS/Vite/Tailwind/shadcn shell with responsive sidebar and top bar, env-based API client, backend status display, docs, env templates | Complete |
| **1** | Identity & master data | Argon2id + JWT access/rotating refresh tokens, logout, RBAC (roles/permissions), user management, warehouse scoping, idempotency persistence, audit log. CRUD with search/filter for products, categories, grades, shelf-life rules, crate types, suppliers, customers, warehouses, location hierarchy | Complete (see [phase-1.md](phase-1.md)) |
| **2** | Procurement & receiving | PO lifecycle with approval, amendment and cancellation; GRNs against approved POs with crates, gross/tare/net kg, damage, variance, over-receipt authorization, verification, reversal/correction. No inventory effect | Complete (see [phase-2.md](phase-2.md)) |
| **3** | QC, batches, labels, putaway | Inspection + grade split (partial/final), batch creation, quarantine batches, PDF labels (Code 128 + QR), scanner lookup, putaway into bins/quarantine. **`InventoryService` and the ledger go live**, with reconciliation and concurrency tests | Complete (see [phase-3.md](phase-3.md)) |
| **4** | Inventory operations & stock control | Inventory dashboard and stock views (product/batch/location/grade), movement history, transfers (bin↔bin to warehouse↔warehouse with in-transit), adjustment approval, physical stock counts with reconciliation, wastage | Complete (see [phase-4.md](phase-4.md)) |
| **5** | Orders & dispatch | Sales orders (kg and/or crates), FEFO/FIFO allocation with reservations, scan-verified picking with exceptions, partial dispatch through InventoryService, forward traceability | Complete (see [phase-5.md](phase-5.md)) |
| **6** | Dashboard, alerts, analytics | Live KPIs, stock IN vs OUT, grade distribution, warehouse stock, supplier performance, wastage analytics, shelf-life overview, scheduled alerts, CSV export | Complete (see [phase-6.md](phase-6.md)) |
| **7** | Offline & sync | PWA install, app-shell cache, Dexie read cache + outbox, `/sync` batch endpoint, conflict review queue, sync status UI | Complete (see Phase 7 below) |
| **8** | Hardening & release | Security review, concurrency/load tests on the ledger, backups, deployment, user guide | **Complete, approved 5 Dec 2026** (see [INVTRACK_COMPLETE_PROJECT_GUIDE.md](INVTRACK_COMPLETE_PROJECT_GUIDE.md)) |

## Phase 0 acceptance checklist

| # | Criterion | Result |
|---|---|---|
| 1 | Workspace inspected | Done |
| 2 | Backend folder + Python 3.12 virtual environment | `backend/.venv`, CPython 3.12.16 via uv |
| 3 | FastAPI starts | Verified |
| 4 | `/health` works | `/health` and `/api/v1/health` return 200 |
| 5 | Frontend configured | Verified |
| 6 | React app starts | Vite dev server verified |
| 7 | Frontend ↔ backend communication | Verified through the dev proxy, plus a CORS preflight check |
| 8 | Responsive industrial shell | Implemented (collapsible sidebar, mobile sheet, top bar) |
| 9 | Supabase configuration prepared | Settings, engine, Alembic and baseline ready. **No live DB connection tested: credentials not yet provided** |
| 10 | Documentation | `docs/*.md` |
| 11 | Env examples + security | Root `.gitignore`, `backend/.env.example`, `frontend/.env.example` |
| 12 | Checks pass | ruff, mypy (strict), pytest; tsc, oxlint, vite build |

## Phase 1 completion checklist

| # | Criterion | Result |
|---|---|---|
| 1 | Users can log in securely | Done: Argon2id, lockout, rotating refresh cookie, generic errors |
| 2 | Authentication-protected endpoints work | Done: 401 without/with invalid token; immediate invalidation on logout |
| 3 | Role/permission checks enforced by the backend | Done: tested per role on every resource |
| 4 | Warehouse access restrictions work | Done: scoped lists, 404 for unassigned, cross-warehouse writes blocked |
| 5 | Audit logging records relevant actions | Done: CRUD, auth events, password changes; immutable in DB |
| 6 | Master-data CRUD | Done for all 8 modules + categories, users, roles |
| 7 | Database migrations run successfully | Done: 0001 + 0002 on local PostgreSQL 17 (dev and test); upgrade/downgrade/upgrade in every test run. **Not yet run on Supabase** (no credentials) |
| 8 | Frontend forms and tables use the real backend | Done: E2E smoke test 26/26 through the dev proxy |
| 9 | Automated tests executed and documented | Done: 104 passed (see phase-1.md §7) |
| 10 | Phase 0 functionality intact | Done: health/readiness tests pass; dashboard and shell unchanged |

## Phase 2 completion checklist

| # | Criterion | Result |
|---|---|---|
| 1 | Authorized users create and manage POs | Done (manage permission; draft-only editing, versioned) |
| 2 | Approval and cancellation permissions work | Done (approve permission, no self-approval, reason-required reject/cancel/reopen) |
| 3 | Receiving users create GRNs against approved POs | Done (staff role; approved/partially received only) |
| 4 | Partial deliveries supported | Done (multiple GRNs, remaining tracked, partial → full) |
| 5 | Crates and kg independently tracked | Done (separate columns/validation; per-product tracking) |
| 6 | Gross, tare, net validation | Done (API + DB CHECK; 10 validation tests) |
| 7 | Quantity and weight variances visible | Done (API fields; side-by-side UI) |
| 8 | Over-receipt requires authorization | Done (permission + reason, recorded) |
| 9 | Verified GRNs update PO totals correctly | Done (reconciliation test, E2E exact totals) |
| 10 | Duplicate/concurrent processing safe | Done (status checks, idempotency, row locks; real-thread tests + mutation check) |
| 11 | Audit logs | Done (PO and GRN lifecycle, over-receipt approval, PO status changes) |
| 12 | Frontend ↔ backend integration | Done (E2E 34/34 through the dev proxy) |
| 13 | Migrations and tests actually ran | Done: 0003 on dev and test DBs; 155 tests passed |
| 14 | Phase 1 intact | Done (all Phase 1 tests pass) |
| 15 | No inventory created | Done (write-capture test; no inventory tables) |

## Phase 3 completion checklist

| # | Criterion | Result |
|---|---|---|
| 1 | Verified GRNs can be inspected | Done (unverified rejected) |
| 2 | Quality grades assigned | Done (configurable catalog) |
| 3 | Accepted/rejected tracked independently in crates and kg | Done (independent validation; tests) |
| 4 | Batch creation with full traceability | Done (supplier, PO, PO line, GRN, GRN line, inspection) |
| 5 | Barcode/QR generation | Done (QR + Code 128, lookup) |
| 6 | Labels previewed and printed | Done (PDF preview, open & print, copies) |
| 7 | Accepted batches assigned to valid bins | Done (type/active/warehouse checks) |
| 8 | Partial putaway and batch splitting | Done |
| 9 | Rejected stock quarantined, non-saleable | Done (service + DB CHECK) |
| 10 | InventoryService only writer | Done (architecture test) |
| 11 | Ledger append-only | Done (trigger + test) |
| 12 | Balances consistent | Done (Σ movements test, concurrency tests) |
| 13 | No uninspected/unassigned stock saleable | Done (bucket tests + E2E) |
| 14 | Frontend ↔ backend | Done (E2E 47/47) |
| 15 | Migrations ran | Done: 0004 on dev + test; round trip verified |
| 16 | Tests executed | Done: 200 passed |
| 17 | Phases 0–2 intact | Done (all earlier tests pass; one boundary test re-scoped) |

## Open items carried into Phase 4
- Apply migrations to Supabase once credentials are provided.
- ~~Wastage, transfers and adjustments~~ (done in Phase 4). Quarantine dispositions (supplier return) remain open.

## Phase 4 completion checklist

| # | Criterion | Result |
|---|---|---|
| 1 | Dashboard / overview with separate buckets, filters, no double counting | Done (bucket tests; E2E totals) |
| 2 | Product, batch and location stock views | Done (location roll-up tested) |
| 3 | Transfers bin/rack/zone/warehouse with full lifecycle | Done (same- and inter-warehouse, in transit) |
| 4 | Same batch and grade, company stock unchanged, linked OUT/IN | Done (tests + E2E) |
| 5 | Adjustments: reason, approval, no negative, before/after audit, once only | Done |
| 6 | Stock counts: snapshot, variance, review, reconciliation via adjustments, never twice | Done |
| 7 | Wastage: reasons, approval, WASTAGE movement, no negative, once only | Done |
| 8 | InventoryService only writer; ledger append-only | Done (architecture test, trigger, dedupe keys, sign CHECK) |
| 9 | RBAC, warehouse scoping, segregation of duties, audit | Done |
| 10 | Concurrency and rollback | Done (real-thread tests; injected-failure rollback test) |
| 11 | Frontend ↔ backend | Done (E2E 83/83) |
| 12 | Migrations ran | Done: 0005 on dev + test; round trip verified |
| 13 | Tests executed | Done: 259 passed; Phases 0–3 intact |

## Open items carried into Phase 5
- Apply migrations to Supabase once credentials are provided.
- Reservations (approved documents do not reserve stock yet), quarantine dispositions.

## Phase 5 completion checklist

| # | Criterion | Result |
|---|---|---|
| 1 | Sales orders created and confirmed | Done (SoD, validation, duplicate confirm 409) |
| 2 | Availability correct | Done (separate buckets; tests + E2E) |
| 3 | FEFO allocation | Done (best-before / estimate ordering, stored basis) |
| 4 | FIFO fallback | Done (received date, after dated stock) |
| 5 | Expired and non-saleable excluded | Done (actual best-before passed, quarantine, pending, in transit) |
| 6 | Transactional reservations, no over-reservation | Done (row locks + DB CHECK; real-thread test; mutation check) |
| 7 | Picking tasks from reservations | Done (bin order) |
| 8 | Scan validates batch | Done (mismatch recorded, pick blocked) |
| 9 | Picking exceptions | Done (4 types, 3 supervisor resolutions) |
| 10 | Partial dispatch | Done (several dispatches per order) |
| 11 | Dispatch through InventoryService | Done (DISPATCH movement, rollback test) |
| 12 | Crates and kg deducted independently | Done (incl. measured-only units) |
| 13 | Forward traceability | Done (stored links only) |
| 14 | RBAC and audit | Done (15 permissions, audit per action) |
| 15 | Migrations ran | Done: 0006 on dev + test; round trip verified |
| 16 | Tests executed | Done: see phase-5.md §12 |
| 17 | Phases 0–4 intact | Done (all earlier tests pass) |

## Open items carried into Phase 6
- Apply migrations to Supabase once credentials are provided.
- Quarantine dispositions (supplier return / disposal); customer returns.

## Phase 6 (dashboard, alerts & analytics)

Status: complete (see [phase-6.md](phase-6.md)). Delivered: operational dashboard with KPI cards and charts, inventory analytics (distribution, movement trends, aging, valuation with coverage), expiry monitoring, 12 configurable alert rules with idempotent evaluation and auto-resolve, Alerts Center with lifecycle and history, 11 reports with CSV/PDF export.

## Open items carried into Phase 7
- Apply migrations to Supabase once credentials are provided.
- Optional: a hosted scheduler for `evaluate-alerts`; out-of-app notifications (not in scope).

## Phase 7 (offline functionality & synchronization)

Status: complete. Architecture is in [architecture.md section 8](../architecture.md), the schema in [database-design.md section 9](../database-design.md) (migration 0008), and decisions in ADR-061 to ADR-066.

### Delivered
- **PWA:** manifest, icons, installable, offline app shell, update prompt.
- **IndexedDB:** a per-user read cache and outbox, plus per-device identity.
- **Sync engine:** dependency ordering, exponential backoff, manual retry.
- **Backend `/sync` API:** idempotent replay through the existing services, conflict classification, and a supervisor review queue.
- **Pages:** Sync Center, Devices, Offline Data, and Offline Receiving, Inspection, Putaway, Picking and Dispatch.
- **Indicators:** a network/sync indicator and an offline banner.

### Supported offline

| Operation | On sync the server... | It never... |
|---|---|---|
| Receiving (`grn.record`) | creates a DRAFT, or optionally SUBMITTED, GRN against an approved PO | verifies the GRN or creates stock |
| Quality inspection (`inspection.record`) | creates and completes the inspection on a **verified** line, creating batches with the device-issued codes | makes stock saleable (batches await putaway) |
| Putaway (`putaway.record`) | posts through InventoryService (batch by id, or by an offline batch code) | places more than the unassigned quantity |
| Picking scan / pick / exception | uses the existing picking service (only on tasks already started online) | picks beyond the reservation or moves stock |
| Dispatch request (`dispatch.record`) | creates, readies and confirms in ONE transaction (needs `dispatch.confirm`) | deducts anything when stock or reservations changed (CONFLICT for review) |

**Online only:**
- user, role, device and master data administration;
- PO approval and GRN verification;
- prices and costs, and alert rules;
- adjustments, wastage, transfers and stock counts;
- allocation, task generation, assignment and start;
- dashboards and reports.

### Tests (2026-11-27)

| Suite | Result |
|---|---|
| Backend: ruff, format, mypy (125 files) | pass |
| Backend: full suite incl. `test_sync.py` (14) and `test_sync_concurrency.py` (2) | **332 passed, 0 failed** (chunks 90 + 126 + 116) |
| Frontend: `npm run check` (tsc, oxlint, Vitest, build) | pass. Vitest **40 passed** (storage, device and batch codes, session, connectivity, sync, dependencies, conflicts) |
| E2E through the Vite proxy and the production preview (v0.8.0) | **102/102** (Phase 3-5 flow plus 44 Phase 7 checks: devices, pull, offline receiving, inspection, dependent putaway, idempotent replays, stale and permission refusals, offline picking, offline dispatch, dispatch conflict and review, devices admin, PWA manifest and service worker, pages) |

**Not automated:** real-browser offline behaviour (service-worker install, reload without network, IndexedDB in a browser, the React pages themselves). It is covered by the manual tests below.

### Manual test guide

Use **two terminals plus a browser**. Use the production preview, because the service worker is not active in `npm run dev`:
1. `cd backend && python -m uv run uvicorn app.main:app --port 8000`
2. `cd frontend && npm run build && npm run preview` (http://localhost:4173; the API is proxied)

In Chrome DevTools, the **Network > Offline** toggle simulates loss of connectivity; **Application > IndexedDB / Service workers** shows local data.

| ID | Type | Preconditions | Steps | Expected | Actual | PASS / FAIL |
|---|---|---|---|---|---|---|
| OFF-01 Basic offline mode | Manual | Signed in once at :4173 and saw "Ready to work offline" | 1. DevTools > Offline. 2. Reload. 3. Look at the header. 4. Go back online. | The app shell opens. The offline banner and a wifi-off indicator show, and you resume as the same user. After reconnecting, the banner disappears and the session is restored. | | |
| OFF-02 Offline transaction | Manual | Device registered (Sync Center); "Sync now" done while online; a batch awaiting putaway | 1. Go offline. 2. Offline Putaway: choose a batch and bin, then save. 3. Check the Sync Center. 4. Go online, then press **Sync now**. | After step 3 the item shows "Saved on device - waiting" (and in IndexedDB `outbox`). After sync it shows "Synchronized"; Stock Overview shows the new balance and Movements shows one PUTAWAY row. | | |
| OFF-03 Duplicate submission | Automated, plus manual check | OFF-02 done | Re-send the same transaction: `test_dependent_putaway_by_offline_batch_code_and_dependency_handling` and E2E "re-sent putaway", or POST the same operation id to `/api/v1/sync/push` in the Swagger UI. | The answer has `replayed: true`. There is no second movement and the balance is unchanged. | | |
| OFF-04 Dispatch conflict | Manual (needs two users) | Manager: an order picked and ready; "Sync now" done | 1. Manager goes offline and uses Offline Dispatch to save a request. 2. In another browser profile, while online, a second manager dispatches the same order on the Dispatch page. 3. The first manager goes online and syncs. | The request shows "Needs supervisor review", with no extra DISPATCH movement and no negative stock. Sync Center > Conflict review lists it; Review > Resolved records the decision; syncing again does not replay it. | | |
| OFF-05 Session expiration | Manual (safe test env) | Signed in, an item queued offline | 1. Go offline and queue an item. 2. Expire the session: sign in as the same user elsewhere and **change the password** (this revokes the other sessions), or wait 14 days. 3. Reconnect. | Sync reports "Your session has expired". The item stays "waiting" and is not sent. You are taken to sign-in, and after signing in as the same user it synchronizes. Another user signing in never sees or sends it. | | |
| OFF-06 Batch code collision | Automated | n/a | `test_batch_code_from_another_device_is_rejected_and_a_collision_is_a_conflict` | A code from another device is REJECTED. A reused code is a BATCH_CODE_COLLISION conflict, and the original code is preserved. | | |
| OFF-07 Permission change | Automated | n/a | `test_permission_removed_before_sync_is_rejected` | REJECTED `permission_denied`; nothing changes. | | |
| OFF-08 Device deactivated | Manual | Admin and a registered device | Devices > Deactivate; on the device press **Sync now** | Sync stops with "device has been deactivated"; queued work is kept. | | |
| OFF-09 Sign-out with pending work | Manual | One item waiting | Account menu > Sign out | A warning shows the number of pending items. After signing out, the cache is removed and the item is kept for the same user only. | | |
| OFF-10 App update | Manual | Preview running | Rebuild with a small change, then reload the open app | The "A new version is available" prompt appears and Reload updates it. Queued work is kept. | | |

### Known limitations
- **Background Sync** only works in Chromium browsers, and only wakes an open tab (the token lives in the page). The reliable triggers are reconnect, resume, the 30 s timer and "Sync now".
- **Picking tasks** must be generated, assigned and **started** online. Allocation, transfers, adjustments, wastage and stock counts are online-only.
- **Offline batch labels** cannot be printed before sync: the codes are shown for marking crates, and labels print after sync.
- **Browser storage is not encrypted** (see architecture section 8). Shared devices need separate profiles.
- **Offline resume** is limited to 14 days after the last online sign-in. A sign-out made offline is revoked on the server at the next start.
- **The cached snapshot is capped:** 3,000 batches, 6,000 balances, 200 POs, 300 QC lines, 100 tasks and 100 dispatchable orders. Truncation is shown.
- **Offline batch numbers** go up to 9999 per device; after that, register a new device.
- **`npm audit`:** the Workbox build chain adds 3 moderate advisories (glob/minimatch, build-time only), on top of the existing shadcn CLI ones.
- **Windows:** run Vitest from a terminal whose path uses `C:\` (uppercase). A lowercase `c:\` working directory can make Vitest report "failed to find the runner".

## Open items carried into Phase 8
- Apply migrations 0001-0008 to Supabase once credentials are provided.
- Hosting with HTTPS (a service worker needs a secure origin outside localhost), backups and deployment.
