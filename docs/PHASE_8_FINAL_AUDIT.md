# Phase 8 Final Audit: InvTrack, local application on Supabase

**Date:** 2026-12-15
**Scope:** Phase 8 ("Final Hardening & Production Readiness", see
[INVTRACK_COMPLETE_PROJECT_GUIDE.md](archive/INVTRACK_COMPLETE_PROJECT_GUIDE.md) section 4), re-verified for the
current setup:
- React/Vite and FastAPI on localhost;
- Supabase PostgreSQL project `rcwmhxmzbfcqgesstcjd`, schema `invtrack`, revision `0013`;
- private Supabase Storage bucket `product-media`.

**Verdict: Phase 8 cannot be marked complete yet.**
- There is 1 defect (D1).
- Backup and restore tooling for the Supabase database is missing.
- The real-browser manual checklist (M10) is still outstanding.

All other requirements pass, or pass at the API level only (see section 2).

## 1. How this audit was done

All results come from checks re-run on 2026-12-15, not from earlier reports.

| Check | Where | Writes? |
|---|---|---|
| Full backend test suite | local disposable test database `invtrack_test` | yes, test database only |
| Frontend: tsc, oxlint, Vitest, production build | local | no |
| 27 SQL / catalogue checks (schema, RLS, grants, triggers, roles, ledger integrity, FIFO replay, barcodes, audit log) | Supabase, in a `READ ONLY` transaction (verified) | no |
| Schema vs code models (`alembic` autogenerate compare) | Supabase, read-only | no |
| Unauthenticated sweep of every GET route, headers, error responses | running local API | no (rejected before any database access) |
| Photo read via application code, bucket settings, access without key | Supabase Storage, read-only | no |
| Secret scans (repository, git history, production build, run logs) | local | no |
| Start / stop / restart cycles | local | no |
| `npm audit` | registry query | no |

No Supabase data was changed by this audit. No migrations were run against Supabase, and no test users, stock movements or transactions were created there.

**Note on Supabase data.** It changed during the audit window: `auth_sessions` went from 128 to 130 rows. The app's own request log shows two successful `POST /auth/refresh` calls at 12:55 and 13:09 (UTC+5) from a browser on `http://localhost:5173`. That is normal use of the app (session refresh), not caused by the audit.

## 2. Results by requirement

Legend:
- **PASS:** verified.
- **PASS (API):** verified in the backend and its tests, but the feature has no screen in the current UI.
- **PARTIAL:** works, with a gap described in the notes.
- **FAIL:** a defect or a missing deliverable.
- **NOT VERIFIED:** could not be checked; the reason is given.

| # | Requirement | Result | Evidence and notes |
|---|---|---|---|
| 1 | Authentication and session security | **PASS** | `test_auth` (12), `test_security` (7), `test_hardening` (9). Covered: Argon2id, lockout, JWT pinning, refresh rotation and reuse detection, logout revocation, rate limits. Supabase: all users have Argon2id hashes and no account is locked. Live: all 114 protected GET routes return 401 without a token or with a forged one. See D1 for how sessions behave when the database is unreachable |
| 2 | User roles and permissions | **PASS** | `test_users_roles` (17); permission checks in every feature test file. Supabase: 6 roles, 72 permissions, 262 role grants, 1 active SUPER_ADMIN. Per-role sign-in in a real browser: not done (part of M10) |
| 3 | RLS across Supabase tables | **PASS** | RLS is on for 53 of 54 tables. `alembic_version` is the documented exception. No policies, so the API roles get deny-all. `anon`, `authenticated` and `service_role` have no USAGE on schema `invtrack` and no table grants. The Data API does not expose `invtrack`. Bucket: private, no `storage.objects` policies, requests without the key are refused (400) |
| 4 | Database schema and Alembic revision | **PASS** | Revision `0013`, 54 tables. Code models vs Supabase: **0 differences**. Every table has a primary key, all timestamps are `timestamptz`, all constraints are validated and all indexes are valid. See audit note A1 |
| 5 | Product CRUD and image handling | **PASS** | `test_master_data` (15), `test_product_images_barcodes` (25), `test_media_storage` (12). Supabase: all 4 product photos (full and thumbnail) read through the app's storage code match the migration checksums; 8 objects; bucket private, 5 MiB, JPEG only. A real-bucket upload, replace and delete test passed on 2026-12-15 |
| 6 | Stock in/out, balances, ledger integrity | **PASS** | `test_simple_stock_phase2`–`phase6` (88) and the concurrency tests. Supabase checks: balances equal the ledger sum, no negative stock or over-reservation, each receipt has one STOCK_IN row, each issue equals its STOCK_OUT rows, running balances consistent, no duplicate idempotency or dedupe keys, append-only triggers enabled. Note: production holds only 1 ledger row |
| 7 | FIFO calculations | **PASS** | `test_simple_stock_phase5` (22) and `test_simple_stock_phase5_concurrency` (4). A full ledger-replay FIFO check was run on Supabase, but production has **0 Stock Out issues**, so it had nothing to check yet. It will become meaningful once real issues exist |
| 8 | Barcode functionality | **PASS** | `test_product_images_barcodes`, `test_simple_stock_phase2/3/4`, `test_batches_labels`. Supabase: 3 active barcodes, unique. Camera scanning in a real browser: **not verified** (part of M10) |
| 9 | Supplier and customer management | **PARTIAL** | Suppliers ("Dealers"): UI and tests pass. Customers: API and tests only (`test_master_data`, `test_partner_contact_fields`); no screen in the current UI |
| 10 | Purchase orders and goods receipts | **PASS** | POs: UI and `test_purchase_orders` (12). The current UI receives stock against PO lines through Stock In. The older goods-receipt (GRN) workflow passes at the API level (`test_goods_receipts` 22, `test_receiving_concurrency`) but has no screen |
| 11 | Sales, dispatch, picking | **PASS (API)** | `test_sales_allocation` (18), `test_picking_dispatch` (13), `test_sales_concurrency`. No screens in the current UI |
| 12 | Quality inspections | **PASS (API)** | `test_quality` (14), `test_putaway_inventory`, `test_batches_labels`. No screens in the current UI |
| 13 | Reports and PDF generation | **PASS** | CSV/PDF in `test_insight` (19) and `test_simple_stock_phase5/6` (PDFs parsed with `pypdf`). Not done: a PDF export from the live Supabase data, because it needs a signed-in session, which writes session rows |
| 14 | Audit logs | **PARTIAL** | `test_audit` and audit assertions in 12 test files. Supabase: 34 entries; the `no_update_delete` and `no_truncate` triggers are present and enabled. Gap: the audit-log screen (`features/admin/audit.tsx`) is not reachable in the UI, so audit entries can only be read through the API |
| 15 | API security and error handling | **FAIL (D1)** | Good: 233 operations; every protected one requires sign-in; consistent JSON errors (404, 405, 422); security headers on API responses (`nosniff`, `DENY`, `no-referrer`, deny-all CSP, `no-store`); HSTS correctly absent on plain-http localhost. Defect **D1**: database connection failures return **500** and sign the user out |
| 16 | Frontend navigation and unused screens | **PARTIAL** | All 9 menu entries are routed and type-check. **40 source files are unreachable** (the old full-system screens); cleanup is pending owner approval. tsc clean, oxlint 0 errors and 21 warnings (unchanged), Vitest 145/145, production build OK |
| 17 | Local start/stop and restart reliability | **PASS** | Two stop/start cycles: ready in 18–20 s, ports released on stop. A second start reports "already running". The stop script refused to stop a process it had not started |
| 18 | Backup and restore readiness | **FAIL** | There is no backup procedure for the Supabase database. `pg_dump`/`pg_restore` exist only inside Docker (no native install). A restore test of a *Supabase* backup has never been done; only the pre-migration Docker dump was restore-tested. Supabase's own plan backups were not checked. Addressed in Phase A |
| 19 | Configuration and secret exposure | **PASS** | The Supabase key, database password and JWT secret appear in no tracked or untracked repository file, git history, production build or run log. The dev server refuses `backend/.env` (403). Secrets live only in git-ignored `backend/.env` (plus its git-ignored backup copy). See risk R2 |
| 20 | Remaining Phase 8 items | **INCOMPLETE** | M10 (real-browser manual checklist) is still outstanding. L3 (load test with realistic volume) was not done. See sections 4 and 5 |

**Totals for 20 requirements:**

| Result | Count | Requirements |
|---|---|---|
| PASS | 12 | #1–8, 10, 13, 17, 19 |
| PASS (API only) | 2 | #11, 12 |
| PARTIAL | 3 | #9, 14, 16 |
| FAIL | 2 | #15 (defect D1), #18 (backup tooling) |
| INCOMPLETE | 1 | #20 (M10 manual checklist, L3) |

**Backend test suite (this audit):** see section 6.

## 3. Defects (must fix)

### D1: database outage becomes HTTP 500 and signs the user out (Medium)

**Evidence.** At 13:38 (UTC+5) the API log shows two failures:
- `POST /api/v1/auth/refresh -> 500`, with `psycopg.OperationalError: failed to resolve host 'aws-1-ap-southeast-1.pooler.supabase.com'`;
- the PC briefly could not resolve the Supabase host (a DNS or network interruption).

**Cause.**
- `app/core/handlers.py` maps only `DomainError`, `AuthNotConfiguredError` and `IntegrityError`.
- A connection failure (`sqlalchemy.exc.OperationalError` / `InterfaceError`) falls through to the generic 500 handler.
- The frontend (`lib/api/client.ts`, `doRefresh`) treats only 502/503/504 as "server unreachable, keep the session". Any other failure calls `setSession(null)`, which signs the user out.

**Impact.**
- With the database on the internet, every short connectivity loss signs out users whose session refresh happens at that moment.
- Every other request in that window shows "Internal server error" instead of "temporarily unavailable, retry".

**Fix (small, needs approval):**
- Add an exception handler that maps database connection errors to `503 {"detail": "The database cannot be reached right now. Try again in a moment.", "code": "database_unavailable"}`, without SQL details.
- Add a test that simulates an unreachable database for a normal request and for `/auth/refresh`.
- Optionally: have `doRefresh` treat a 500 as "unreachable", not "rejected".

## 4. Risks and observations (not defects)

| ID | Severity | Finding | Recommendation |
|---|---|---|---|
| R1 | Medium (dev machine) | `npm audit`: **1 critical** (`cross-spawn` 7.0.6, command injection on Windows when spawning batch files) and **7 moderate** (glob, minimatch, ts-morph). The earlier Phase 8 run recorded 7 moderate and 0 critical. All are build-time dependencies (shadcn CLI, workbox-build); none ship to the browser, but they run on this Windows PC during builds | Update with an override (`cross-spawn >= 7.1.1`) or `npm audit fix`, then rebuild and re-test |
| R2 | Low | The old Docker database (`invtrack-db-1`, the frozen copy of the business data) uses the old development default password, which was committed in `backend/tests/conftest.py` and present in git history. It listens on `127.0.0.1:54330` only | Change that password, or retire the container once rollback is no longer needed |
| R3 | Low | There is no Python dependency vulnerability scan (`pip-audit` not installed) | Run `pip-audit` (dev tool) once |
| R4 | Low | API responses carry `server: uvicorn` (Docker used `--no-server-header`) | Add `--no-server-header` to the start script |
| R5 | Low | 422 validation errors echo the submitted `input` back, for example the login body. Only to the same client; no leak to others | Accept, or strip `input` in a validation handler |
| R6 | Info | Production data volume is very small (4 products, 1 ledger row, 0 stock issues), so the live integrity and FIFO checks had little data to examine | Re-run `p8` checks after real use; schedule a load test (L3) |
| R7 | Info | Several older features (customers, GRN, quality, sales/picking/dispatch, audit-log viewer, transfers, adjustments, counts, sync centre) exist only in the API | Owner decision: restore screens, or keep them as API-only |
| R8 | Info | The app needs internet access to Supabase. If the project is on the free plan, it can be paused after inactivity | Check the plan; D1 handles short outages gracefully once fixed |
| R9 | Info | Carried over from the original Phase 8: M8 (rate limiter per process; fine for one local process), M9 (offline IndexedDB data unencrypted), L1 (about 150 FK columns without an index) | No change needed for localhost use |

**Audit note A1.** The first schema comparison reported 59 differences. They came from the audit method, not the database: the connection had `invtrack` on its `search_path`, which makes reflection treat `invtrack` tables as unqualified. This is the exact pitfall that `alembic/env.py` documents. Re-run the way Alembic connects (`search_path=public`, read-only), it found **0 differences**.

## 5. Remaining Phase 8 work

1. **Fix D1** (database unavailable → 503; frontend keeps the session). Approval needed.
2. **Backup and restore tooling** for Supabase (database dump and photos, with checksums), plus a restore rehearsal into a disposable local database. This is Phase A.
3. **M10, the real-browser manual checklist**, done by the owner. It covers:
   - signing in with each role;
   - every menu page;
   - Stock In, then Stock Out (FIFO), on real data;
   - photo upload and view;
   - camera barcode scan;
   - report CSV/PDF export;
   - offline banner;
   - phone and tablet widths.
4. **R1:** update the vulnerable build-time packages.
5. **Decide the scope of the old screens** (R7) and the 40 unreachable files.
6. **Optional:** L3 load test, R2–R5.

## 6. Test results (re-run 2026-12-15)

| Suite | Result |
|---|---|
| Backend (`pytest`, local `invtrack_test` on the Docker test container) | **PASS: 619 passed, 0 failed, 0 skipped** (27 min 14 s), including the owner's uncommitted `test_partner_contact_fields` |
| Frontend type check (`tsc -b`) | PASS |
| Frontend lint (`oxlint`) | PASS: 0 errors, 21 warnings (unchanged baseline) |
| Frontend unit tests (Vitest) | PASS: 145 / 145 |
| Frontend production build | PASS (62 precached entries) |
| Supabase read-only checks | 27 run: 26 PASS, 1 FAIL that was an audit-method artifact (A1), re-run with 0 differences |
| Unauthenticated GET sweep | 114 / 114 return 401 |
| Start/stop cycles | 2 / 2 OK |
| Secret scans | 0 findings for the Supabase key, database password and JWT secret |
