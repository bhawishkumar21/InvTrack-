# InvTrack Industrial: Complete Project Guide

InvTrack Industrial is a perishable inventory and supply-chain system (fruit receiving, quality grading, batch tracking, FEFO dispatch, offline warehouse work).

**Version:** 0.9.0 (release candidate).

**Readiness:** ready for a supervised **pilot / staging** deployment. It is **not yet declared production-ready**; see section 8.13 for the conditions.

## Contents
1. [Overview and how to read the docs](#1-overview-and-how-to-read-the-docs)
2. [Phases 0-7 at a glance](#2-phases-0-7-at-a-glance)
3. [Running the application](#3-running-the-application)
4. [Phase 8: Final Hardening & Production Readiness](#4-phase-8-final-hardening--production-readiness)

---

## 1. Overview and how to read the docs

| Document | Contents |
|---|---|
| [architecture.md](../architecture.md) | System layers, backend/frontend layout, insight layer, offline and sync design |
| [database-design.md](../database-design.md) | Schema, constraints and where each rule is enforced (sections 1-9) |
| [decisions.md](../decisions.md) | Architecture decision records (ADR-001 to ADR-066) |
| [workflow.md](workflow.md) | Business workflow from supplier to customer |
| [phase-1.md](phase-1.md) to [phase-6.md](phase-6.md) | Per-phase design notes and test results |
| [phase-roadmap.md](phase-roadmap.md) | Phase status, Phase 7 (offline) details and its manual test guide |
| **This guide** | How to run and deploy, plus the Phase 8 audit, hardening, backup and acceptance results |

**Stack:**
- **Frontend:** React 19, TypeScript, Vite 8, Tailwind v4, shadcn/ui, TanStack Query, Recharts, Dexie (IndexedDB), vite-plugin-pwa.
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, psycopg 3, Argon2id, PyJWT, reportlab.
- **Database:** PostgreSQL. Supabase is the intended host; local development uses Docker PostgreSQL 17.

## 2. Phases 0-7 at a glance

| Phase | Delivered |
|---|---|
| 0 | Project foundation, health endpoints, API client, app shell |
| 1 | Sign-in (Argon2id, rotating refresh tokens), RBAC, warehouse scoping, idempotency, audit log, master data |
| 2 | Purchase orders with approval; GRNs with crates, gross/tare/net kg, variance, over-receipt, verification, reversal |
| 3 | QC inspection and grading, batches, labels (Code 128 / QR), putaway; InventoryService and the append-only ledger |
| 4 | Stock views, transfers (with in-transit), adjustments, stock counts with reconciliation, wastage |
| 5 | Sales orders, FEFO/FIFO reservations, scan-verified picking, partial dispatch, customer traceability |
| 6 | Dashboard, analytics, expiry monitoring, 12 configurable alert rules, 11 reports with CSV/PDF |
| 7 | Installable PWA, offline cache and queue, idempotent sync through the existing services, conflict review |
| 8 | Audit, security hardening, performance fixes, deployment artifacts, backup/restore, final regression (this guide) |

## 3. Running the application

### 3.1 Local development (Windows, as used by the project)
```powershell
# Database (local Docker PostgreSQL 17; container created in Phase 0)
docker start invtrack-postgres-dev

# Backend (backend/.env from backend/.env.example; APP_ENV=development)
cd backend
python -m uv sync
python -m uv run alembic upgrade head
python -m uv run python -m app.cli create-superadmin --email you@example.com --name "Your Name"   # first time only
python -m uv run uvicorn app.main:app --reload --port 8000

# Frontend (second terminal)
cd frontend
npm ci
npm run dev            # http://localhost:5173 (proxies /api to :8000)
```

**Testing offline / PWA behaviour.** Run `npm run build` and then `npm run preview` (http://localhost:4173). The service worker is not active in `npm run dev`.

### 3.2 Automated checks
```powershell
cd backend
python -m uv run ruff check .
python -m uv run ruff format --check .
python -m uv run mypy app tests
python -m uv run alembic check
python -m uv run pytest -q          # needs the Docker DB; builds the disposable database invtrack_test itself (~15 min)

cd ..\frontend
npm run check                        # tsc + oxlint + vitest + production build
```
Run Vitest from a terminal whose path uses `C:\` (uppercase). A lowercase `c:\` working directory makes Vitest report "failed to find the runner".

---

## 4. Phase 8: Final Hardening & Production Readiness

### 4.1 Audit method
The audit relied on evidence, not on reading the UI:
- **Route table:** every API operation was enumerated from the OpenAPI schema and tested without credentials (`tests/test_hardening.py`).
- **Database:** read-only integrity SQL was run against the development database.
- **Performance:** SQL statement counts and timings were measured per endpoint.
- **Frontend:** the production bundle was measured.
- **Deployment:** the Docker images were built, and a production-like stack (TLS PostgreSQL, API, nginx) was smoke-tested locally.
- **Regression:** the full backend, frontend and end-to-end suites were re-run.

### 4.2 Findings and fixes

| ID | Severity | Finding (evidence) | Status |
|---|---|---|---|
| H1 | High | Sign-in and session refresh had only a per-account lockout. One client could try many accounts (password spraying) or flood refresh | **Fixed:** per-client sliding-window limit (30/min login, 60/min refresh, configurable), HTTP 429 with `Retry-After`; nginx `limit_req` as a second layer |
| H2 | High | Nothing stopped a production start with a plaintext DB connection, a weak or missing JWT secret, `*`/localhost/http CORS origins, a non-Secure cookie or DEBUG logs | **Fixed:** the API refuses to start in staging/production and names the setting, never its value (tested) |
| H3 | High | No production deployment artifacts (ASGI process settings, proxy headers, SPA fallback, service-worker cache rules) | **Fixed:** `backend/Dockerfile`, `frontend/Dockerfile` + `nginx.conf`, `docker-compose.prod.yml`; built and smoke-tested |
| M1 | Medium | No security headers on API responses | **Fixed:** nosniff, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a deny-all CSP for API content, `Cache-Control: no-store` on /api, HSTS in staging/production |
| M2 | Medium | Authentication failures, permission denials, rate limiting and sync refusals were not in the operational log (sign-ins were in the audit log only) | **Fixed:** structured warning lines with request id, path, device and transaction id. No tokens, passwords or payloads (verified with grep in the smoke test) |
| M3 | Medium | Traceability search took 0.8-1.6 s even on a small database (about 25 eager joins in one statement) | **Fixed:** targeted loading, now 100-150 ms |
| M4 | Medium | N+1 queries: reservations 86 queries / 16 rows, dispatches 67/12, picking tasks 55/8, sync history 86/20, pending QC 33/7 (about 500 queries at 100 rows) | **Fixed:** per-request user cache plus page prefetch. Now 21, 27, 29, 25 and 18 queries |
| M5 | Medium | Entry JS bundle 1.0 MB (298 KB gzip), because the chart library loaded on every page | **Fixed:** dashboard code-split; entry 772 KB (236 KB gzip, -21 %) |
| M6 | Medium | Offline Work form inputs (Phase 7) had no accessible names | **Fixed:** labels wrap their controls; table and search inputs have `aria-label` |
| M7 | Medium | nginx `add_header` inheritance would have dropped the CSP on `index.html` and assets (found by the smoke test) | **Fixed:** a shared header snippet included in every location |
| M8 | Medium | The application rate limiter counts per process, so N workers or instances allow N times the limit | **Mitigated:** nginx `limit_req` in front. Use a shared limiter (e.g. Redis) or the edge proxy if scaling out |
| M9 | Medium | Offline data in IndexedDB is not encrypted at rest | **Open (by design):** see architecture.md section 8; separate browser profiles, device encryption and screen lock on shared tablets |
| M10 | Medium | No automated real-browser test (rendering, console errors, service worker in a browser) | **Open:** manual checklist in section 4.12 |
| L1 | Low | About 150 foreign-key columns without an index (mostly "created/approved by" user columns) | Left as is: no measured query uses them. Revisit with production query statistics |
| L2 | Low | `npm audit`: 7 moderate advisories, all in build-time tooling (shadcn CLI, workbox-build: glob/minimatch). Nothing ships to browsers | Accepted; re-check on upgrades |
| L3 | Low | Performance measured on a small database (tens of documents) | Load test with realistic volume before go-live (section 4.13) |
| L4 | Low | Account lockout can be triggered deliberately against a known email (lockout DoS) | Accepted trade-off; the rate limit reduces it; lockout lasts 15 min |
| L5 | Low | Behind nginx, API responses carry security headers from both layers (duplicates) | Harmless; the policies are compatible |
| L6 | Low | `GET /sync/devices/{id}` shows device name/code to any offline-capable user | Accepted (non-sensitive) |

No Critical issues were found.

**Verified with no change needed:**
- Argon2id hashing, with constant-time behaviour for unknown emails.
- JWT checks: algorithm pinning, issuer, audience, expiry and type.
- Opaque hashed refresh tokens with rotation and reuse detection.
- Server-side session check on every request; logout revokes the session family.
- Warehouse scoping in every detail getter.
- Append-only triggers on `audit_logs` and `inventory_movements`.
- All timestamps `timestamptz` (UTC), with Asia/Karachi business dates.
- No hardcoded secrets in source; `.env` files git-ignored.

### 4.3 Final architecture (deployment)

```
 Browser (PWA, IndexedDB) --HTTPS--> TLS terminator / load balancer
                                        |
                                        v
                           web: nginx (frontend image, :8080)
                           - static PWA, SPA fallback, CSP, cache rules
                           - /api/* reverse proxy (same origin), login limit_req
                                        |
                                        v
                           api: uvicorn workers (backend image, :8000, non-root, read-only FS)
                           - FastAPI, RBAC, InventoryService, sync
                                        | TLS (sslmode=require)
                                        v
                           PostgreSQL (Supabase / managed), schema "invtrack"
```

- **Same origin.** The PWA and `/api` share one origin, so no CORS is needed and the refresh cookie (`HttpOnly; Secure; SameSite=Strict; Path=/api/v1/auth`) works.
- **Migrations** are an explicit release step (`alembic upgrade head`). They never run automatically at container start.
- **Health:**
  - `GET /api/v1/health` is the liveness check (no database).
  - `GET /api/v1/health/ready` is the readiness check (database). It is used by the container `HEALTHCHECK`.

### 4.4 Security measures (current state)
- **Authentication:**
  - **Passwords:** Argon2id hashing, minimum 10 characters with letters and digits.
  - **Lockout:** 5 failed attempts lock the account for 15 minutes.
  - **Access token:** 15 minutes, held in memory only.
  - **Refresh token:** 14 days, rotated on every use, with reuse detection.
  - **Session checks:** the session is checked server-side on every request, and logout revokes the session.
- **Authorization:** permission checks in backend dependencies on every operation (the automated test covers all 150+ operations), warehouse scoping in services, offline sync re-checking permissions at sync time.
- **Input:** Pydantic validation with `extra="forbid"`, and SQLAlchemy bound parameters. SQL-injection strings in search are tested to be inert. React escaping is used, with no `dangerouslySetInnerHTML`, `eval` or token in browser storage. Barcode SVGs are rendered as `<img>`, under a deny-all CSP.
- **Transport and headers:** HSTS when deployed; CSP for the SPA and for API content; nosniff, frame denial, no-referrer, `Cache-Control: no-store` for API data; server version headers hidden.
- **Secrets:**
  - Values come only from environment variables; images contain no `.env`, and `.dockerignore` excludes it.
  - The startup check names a bad setting but never prints its value.
  - Logs contain no passwords, tokens or DB credentials (verified in the smoke test).
  - JWT secret rotation is a manual, announced operation, because it signs everyone out.
- **Files and exports:**
  - There are no file uploads.
  - Exports (CSV/PDF reports, label PDFs) are generated in memory per request, for authorized and warehouse-scoped users only, with no temporary files and no public URLs.
  - Export size is capped by `REPORT_EXPORT_MAX_ROWS`.
- **Audit:** append-only audit log enforced by a database trigger, with no update/delete API. Offline-synced changes carry `request_id = sync:{transaction}`.

### 4.5 Performance (measured, development DB, local Docker on Windows)

| Endpoint (100 rows/page) | Before | After |
|---|---|---|
| Traceability search | 968-1618 ms, 15 queries | 100-154 ms, 12 queries |
| Reservations | 593 ms, 86 queries | 200 ms, 21 queries |
| Dispatches | 668 ms, 67 queries | 342 ms, 27 queries |
| Picking tasks | 453 ms, 55 queries | 219 ms, 29 queries |
| Sync history | 436 ms, 86 queries | 143 ms, 25 queries |
| Pending QC lines | 338 ms, 33 queries | 157 ms, 18 queries |
| Frontend entry bundle | 298 KB gzip | 236 KB gzip |

- **Unchanged endpoints:** dashboard, analytics and reports were already single-aggregate queries (50-270 ms here).
- **No caching added:** the dashboard and inventory figures are always computed live, so no stale stock figures can appear. Alert evaluation keeps its existing 5-minute freshness rule.
- **User-name cache:** it lives for one database transaction only.

### 4.6 Reliability and error handling
- **Backend:**
  - Central handlers map domain errors to consistent JSON (`{"detail", "code", "field?"}`) with correct status codes (401/403/404/409/422/429/503).
  - Constraint violations are translated without SQL details.
  - Unhandled errors return `500 {"detail": "Internal server error", "request_id"}`, with the stack trace in the server log only.
  - The DB session rolls back on any error; each write is one transaction, with its idempotency record and audit entry.
  - DB connect timeout 5 s, pool pre-ping, proxy timeouts 60 s.
- **Frontend:**
  - Typed API errors distinguish network, timeout and HTTP errors.
  - Expired sessions refresh once, then go to sign-in.
  - Loading, empty and error states with Retry, plus offline banners.
  - The sync engine uses backoff and never discards work silently.

### 4.7 Database and migration status
- **Migrations:** 8 linear revisions, 0001 to 0008. `alembic check` reports no drift between models and migrations.
- **Fresh database:** the test suite builds `invtrack_test` from empty every run (upgrade, then downgrade to base, then upgrade). A separate empty TLS database in the smoke test was also migrated from scratch.
- **Existing database:** the development database was upgraded in place through every phase (now at 0008). Downgrade 0008 → 0007 → 0008 was verified in Phase 7.
- **Integrity (read-only SQL on the development DB, after the final E2E run): all 0.**
  - balances vs ledger totals;
  - ledger entries without a balance;
  - negative stock or over-reservation;
  - reservation totals;
  - quarantine placement;
  - non-UTC timestamp columns;
  - duplicate idempotency / ledger keys;
  - accepted sync operations without an idempotency record;
  - tables without a primary key.
- **Constraints:** FKs RESTRICT by default; CHECK constraints for quantities and statuses; UNIQUE for codes, idempotency keys and ledger dedupe keys.

### 4.8 Inventory integrity: evidence

| Rule | Evidence |
|---|---|
| PO / GRN verification create no stock; only QC → batch → putaway makes stock saleable; rejected stock goes to quarantine; pending putaway is not saleable | `test_goods_receipts`, `test_quality`, `test_putaway_inventory`, `test_insight` (bucket tests), E2E |
| Quarantine and reserved stock excluded from available; expired batches not allocated; FEFO by actual best-before, then estimate, then FIFO | `test_sales_allocation`, `test_insight` |
| Dispatch deducts through InventoryService; partial and final dispatch | `test_picking_dispatch`, E2E |
| Transfers keep company totals | `test_transfers`, `test_ledger_phase4` |
| Crates and kg independent; variable crate weights (gross - tare per line) | `test_goods_receipts`, E2E (437 - 37 = 400 kg) |
| No negative stock; ledger append-only; corrections by reversal/adjustment movements | DB CHECK constraints + trigger tests, `test_adjustments_wastage`, `test_stock_counts_views` |
| Concurrency: same stock reserved twice, overlapping dispatch, transfers from one bin, simultaneous adjustments/putaways, duplicate requests at the same time | `test_sales_concurrency`, `test_stock_ops_concurrency`, `test_inventory_concurrency`, `test_receiving_concurrency`, `test_sync_concurrency` (real threads, separate connections, row locks) |

### 4.9 Offline synchronization audit (Phase 7)

| Requirement | Result |
|---|---|
| App shell opens offline after the first load | Service worker precaches the shell; verified in the production build. **Real-browser offline reload: manual test OFF-01** |
| Cached data marked as possibly stale | "As of ..." on every cached view, flagged after 15 min |
| Unique ids, idempotency, retry without duplicates | Vitest (200 ids, retry keeps the id) + backend replay tests + E2E re-sends |
| Device-prefixed batch codes validated | `test_sync` (wrong device rejected, collision becomes a conflict, original code kept) |
| Dependency order, interrupted and partial sync | Vitest (order, hold-back, interrupted SYNCING recovered, per-item results) |
| Expired sessions | Vitest + E2E: work kept, never sent as another user |
| Rejections and conflicts kept for review; server authoritative; dispatch conflicts rejected and flagged; IndexedDB never writes stock | `test_sync`, E2E (conflicting offline dispatch deducts nothing; supervisor review never replays) |

### 4.10 Deployment instructions
External deployment was **not** performed. These are the steps for whoever deploys:

1. **Database.**
   - Create a Supabase project, or another managed PostgreSQL 15+ with TLS.
   - Use the Session pooler (5432) or a direct connection. Do not use the transaction pooler (6543).
   - Set `DATABASE_URL=postgresql+psycopg://...?...sslmode=require`.
   - Optionally set `MIGRATION_DATABASE_URL` (direct connection).
   - Enable the provider's automated backups / point-in-time recovery.
2. **Configuration.**
   - Create `backend/.env.production` from `.env.example` (it is git-ignored), with:
     - `APP_ENV=production`;
     - a new random `JWT_SECRET` (`python -c "import secrets; print(secrets.token_urlsafe(64))"`);
     - `CORS_ORIGINS=https://<your-domain>`;
     - `LOG_LEVEL=INFO`.
   - The API refuses to start if any of these is unsafe.
3. **Build:** `docker compose -f docker-compose.prod.yml build`.
4. **Migrate** (a release step, run before starting the new version): `docker compose -f docker-compose.prod.yml run --rm api alembic upgrade head`.
5. **First administrator:** `docker compose -f docker-compose.prod.yml run --rm -e INVTRACK_BOOTSTRAP_PASSWORD='<strong>' api python -m app.cli create-superadmin --email <email> --name "<name>"`.
6. **Start:** `docker compose -f docker-compose.prod.yml up -d`. Then check `https://<domain>/api/v1/health/ready` → `{"database":"ok"}`.
7. **TLS.** Terminate HTTPS in front of the `web` service (load balancer, Caddy, or nginx with certificates). Then uncomment HSTS in `frontend/invtrack_headers.conf` and rebuild. A service worker requires HTTPS outside localhost.
8. **Process sizing.**
   - Set `WEB_CONCURRENCY` (uvicorn workers) to about 2 × CPU cores, and keep DB pool × workers within the database's connection limit (default pool 5 + 5 overflow per worker).
   - `FORWARDED_ALLOW_IPS` must only trust the proxy.
9. **Scheduled alerts (optional):** run `python -m app.cli evaluate-alerts --if-stale` every 5-15 minutes (cron or a platform scheduler).
10. **Monitoring.** Container health uses `/api/v1/health/ready`. Collect stdout logs, which carry the request id on every line. Alert on 5xx rates and on `auth_failed`, `permission_denied`, `rate_limited` and `sync_conflict` spikes.

**Rollback:**
1. Redeploy the previous image tags.
2. Database changes are forward-only in production. Restore from backup (section 4.11) instead of running `alembic downgrade` on live data. Downgrades drop the new tables or columns and are only for empty or test databases.

### 4.11 Backup and recovery
These commands are for the local Docker PostgreSQL. In Git Bash, prefix commands with `MSYS_NO_PATHCONV=1`.

```bash
# Backup: consistent online snapshot, compressed custom format
docker exec invtrack-postgres-dev pg_dump -U invtrack -d invtrack_dev -Fc --no-owner -f /tmp/invtrack_YYYYMMDD.dump
docker cp invtrack-postgres-dev:/tmp/invtrack_YYYYMMDD.dump ./backups/

# Verify the archive is readable
docker exec invtrack-postgres-dev pg_restore -l /tmp/invtrack_YYYYMMDD.dump | grep -c "TABLE DATA"

# Restore test, ALWAYS into a separate, disposable database
docker exec invtrack-postgres-dev psql -U invtrack -d postgres -c "CREATE DATABASE invtrack_restore_check"
docker exec invtrack-postgres-dev pg_restore -U invtrack -d invtrack_restore_check --no-owner --exit-on-error /tmp/invtrack_YYYYMMDD.dump
#   compare row counts and SELECT version_num FROM invtrack.alembic_version in both databases
docker exec invtrack-postgres-dev psql -U invtrack -d postgres -c "DROP DATABASE invtrack_restore_check"
```

**Verified on 2026-11-27.**
- **Backup:** 459 KB, 49 table-data entries.
- **Restore:** into a disposable database, with identical row counts in all 49 tables and migration version 0008.
- **Triggers:** the append-only audit trigger was active after the restore (an UPDATE was rejected).
- **Dev database:** never modified by the test.

**Production:**
- Use the provider's daily backups plus point-in-time recovery, and keep an extra weekly `pg_dump` off-site (encrypted).
- Retention: daily 14 days, weekly 8 weeks, monthly 12 months. Audit logs and the stock ledger are business records, so check legal retention before pruning; they are append-only and cannot be pruned through the app.
- Run the restore test monthly.

**Recovery limitations:**
- Restoring a backup loses all changes made after the backup, including transactions synced after it.
- Devices that synced those changes still show them as "Synchronized" locally. Users must re-check affected documents.
- A restored database must be at the same Alembic version as the deployed code, or be upgraded with `alembic upgrade head` before start.

### 4.12 Test results (2026-11-27)

| Area | Suite | Result |
|---|---|---|
| Backend lint/format/types | ruff, ruff format, mypy (127 files), alembic check | PASS |
| Backend tests (all phases) | pytest, 3 chunks: 99 + 126 + 116 | **PASS: 341 passed, 0 failed** |
| Phase 8 hardening | `test_hardening.py` (route protection, tampered tokens, headers, rate limit, config refusal, HSTS, error leakage, SQL injection) | PASS (9) |
| Frontend | tsc, oxlint (no errors; pre-existing warnings in generated UI files only), Vitest 40, production build | PASS |
| End-to-end (live API, Vite proxy, production preview) | Phases 3-7 flows, 102 checks | **PASS: 102/102** |
| Production-like smoke test (built images, TLS PostgreSQL, nginx) | 21 checks: startup refusal, migrations from empty, admin bootstrap, readiness, docs disabled, headers, Secure cookie, rate limit, SPA fallback, SW caching, CSP, no secrets in logs | **PASS: 21/21** |
| Backup / restore | pg_dump, disposable restore, row-count comparison | PASS |
| Database integrity | 9 read-only SQL checks | PASS (all 0) |

**Status by area (brief section 13):**
- **Authentication and master data:** PASS.
- **Procurement and receiving:** PASS, including partial receiving, over-receipt and variable crate weights.
- **QC and inventory:** PASS, including barcode/QR generation and label PDFs.
- **Inventory operations:** PASS, including concurrency.
- **Sales and dispatch:** PASS.
- **Dashboard and reports:** PASS, including CSV/PDF exports and alert permissions.
- **Offline:** PASS at the engine and API level; the real-browser service worker and IndexedDB are covered by the manual tests.
- **NOT TESTED:**
  - real-browser rendering and console errors on every page;
  - responsive layouts on phones and tablets;
  - screen-reader use;
  - load at production volume;
  - Supabase itself (no credentials provided, BLOCKED);
  - HTTPS with a real certificate.

**Manual final test checklist** (record Actual and PASS/FAIL for each):
1. Sign in, sign out, then use Back: no data shows after sign-out.
2. Leave the app idle for more than 15 minutes, then act: the session refreshes silently.
3. Change your password in a second browser: the first browser asks you to sign in.
4. A Warehouse Staff user cannot see a second warehouse's documents (URL guessing returns "not found").
5. Run the full flow PO → GRN → verify → QC → putaway → sales order → allocate → pick → dispatch. Check that Stock Overview, the dashboard KPIs and the Dispatch report agree.
6. Run Phase 7 OFF-01 to OFF-10 (see [phase-roadmap.md](phase-roadmap.md)).
7. Open each menu page on a phone-width window: there are no broken layouts, and tables scroll horizontally.
8. With DevTools Console open, visit each page: there are no red errors.
9. Export a report to CSV and PDF as a Sales user (allowed) and as Warehouse Staff (refused).

### 4.13 Final acceptance checklist

| Criterion | Status |
|---|---|
| Core workflows work end to end | **Met** (E2E 102/102) |
| Critical security issues resolved | **Met** (none found; all High fixed) |
| Backend permissions enforced | **Met** (all operations tested) |
| Inventory calculations consistent; stock cannot go negative | **Met** (tests + integrity SQL) |
| Duplicate requests do not duplicate stock movements | **Met** (idempotency + concurrency tests) |
| Database migrations validated | **Met** (fresh, round-trip, in-place, no drift) |
| Offline sync cannot corrupt central inventory | **Met** at API/engine level; browser-level manual tests pending |
| Regression tests pass | **Met** (backend 341, frontend 40, E2E 102, smoke 21) |
| Production configuration prepared | **Met** (images, compose, nginx, startup validation) |
| Backup and recovery documented and tested | **Met** (local); production backups to be enabled at the provider |
| Known limitations recorded | **Met** (4.2, 4.14) |
| **Still required before declaring production-ready** | Run the manual checklist (4.12) in a real browser; migrate to and test on Supabase; HTTPS with real certificates; load test with realistic volume; enable provider backups/PITR; decide on log/alert monitoring |

### 4.14 Known issues and remaining limitations
- **Medium (open):**
  - the rate limiter is per process (mitigated by nginx);
  - offline data is not encrypted at rest;
  - no automated browser test.
- **Low:**
  - unindexed audit-style FK columns;
  - build-time npm advisories;
  - small-dataset performance evidence;
  - lockout DoS trade-off;
  - duplicate headers behind nginx.
- **Functional limits carried from earlier phases:**
  - no background scheduler built in (CLI provided);
  - in-app notifications only;
  - valuation from PO prices only;
  - offline labels print after sync;
  - picking tasks must be started online;
  - quarantine disposition and customer returns not implemented;
  - Supabase not yet connected.
