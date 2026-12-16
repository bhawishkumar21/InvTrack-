# InvTrack Industrial: Architecture

This document describes the application as it is implemented now: a React web app and a FastAPI backend running on one computer, with Supabase Cloud as the database and photo store. The design decisions behind it are in [decisions.md](decisions.md); the tables are in [database-design.md](database-design.md).

## 1. System overview

```
┌──────────────────────────── Browser ──────────────────────────────────┐
│ React 19 + TypeScript + Vite (http://localhost:5173)                  │
│ React Router · TanStack Query · React Hook Form + Zod · Tailwind/shadcn│
│  lib/api      typed fetch client: /api/v1, Bearer token,              │
│               Idempotency-Key on every write, timeout, error kinds    │
│  lib/auth     session state; access token in memory only              │
│  lib/scanner  camera (zxing-wasm) and USB keyboard-wedge scanning     │
└──────────────────────────────┬────────────────────────────────────────┘
                               │ same origin: Vite dev server forwards /api
┌──────────────────────────────▼────────────────────────────────────────┐
│ FastAPI on uvicorn (Python 3.12), http://127.0.0.1:8000               │
│  api/v1/routers → HTTP only: validation (Pydantic), auth, permissions │
│  services       → business rules, transactions, audit                 │
│     InventoryService: the ONLY writer of inventory_movements and      │
│                       inventory_balances (row locks, no negatives)    │
│  models         → SQLAlchemy 2 ORM, schema "invtrack"                 │
│  core           → settings, security, permissions, errors, logging    │
└───────────────┬──────────────────────────────────┬────────────────────┘
                │ psycopg 3 · SQLAlchemy pool       │ httpx · server-only key
┌───────────────▼──────────────────────┐ ┌─────────▼────────────────────┐
│ Supabase PostgreSQL 17               │ │ Supabase Storage             │
│ session pooler, TLS, schema invtrack │ │ private bucket product-media │
└──────────────────────────────────────┘ └──────────────────────────────┘
```

Both local processes are started and stopped by `start-invtrack.ps1` / `stop-invtrack.ps1` (section 10). No Docker is involved.

## 2. Principles

1. **One entry point for data.** The browser talks only to FastAPI and never to Supabase. The database credentials and the Storage key exist only in `backend/.env` (git-ignored).
2. **The ledger is the truth.** `inventory_movements` is append-only, and `inventory_balances` is the current state, updated in the same transaction. Both are written only by `services/inventory.py`.
3. **Thin routers, rich services.** Routers parse, authorize and delegate. Services own the rules; a write commits the business change, its audit entries and its idempotency record together.
4. **Idempotent writes.** Every POST/PUT/PATCH/DELETE that changes data carries an `Idempotency-Key` UUID. A retry with the same key returns the original result.
5. **UTC storage, Karachi business time.** `timestamptz` values are stored in UTC. "Today", reports and business dates use `Asia/Karachi` (`app/core/time.py`).
6. **The server enforces access.** The UI hides what a user cannot do; the API checks permissions and warehouse scope on every request.

## 3. Backend

```
backend/
├─ app/
│  ├─ main.py          create_app(): logging, configuration safety check, FastAPI instance,
│  │                   middleware, exception handlers, CORS, /health /healthz /readyz, /api/v1
│  ├─ cli.py           create-superadmin, openapi, evaluate-alerts, storage-setup, storage-copy
│  ├─ core/            config.py (settings from backend/.env), security.py (Argon2id, JWT),
│  │                   permissions.py (72 permissions, 6 default roles), middleware.py,
│  │                   handlers.py (JSON errors), ratelimit.py, logging.py, time.py, gs1.py
│  ├─ api/
│  │  ├─ deps.py       get_actor (authentication), require(...) (permissions),
│  │  │                writer(...) (WriteContext + Idempotency-Key)
│  │  └─ v1/routers/   health, auth, users, roles, audit, master, product_media, warehouses,
│  │                   procurement, quality, stock_ops, sales, insight, sync, stock
│  ├─ schemas/         Pydantic request/response models
│  ├─ services/        business logic (auth, users, master, procurement, stock_moves,
│  │                   stock_simple, inventory, low_stock, price_review, reports, media_storage,
│  │                   product_images, ...)
│  ├─ models/          SQLAlchemy models (schema invtrack)
│  └─ db/              base.py (schema, naming convention), session.py (engine, sessions)
├─ alembic/            migrations 0001–0013 (schema-aware env.py)
├─ scripts/            compare_databases.py, supabase_preflight.py (read-only helpers)
└─ tests/              pytest suite (native PostgreSQL test database)
```

### Request handling

1. **Middleware** (`core/middleware.py`):
   - accepts the client's `X-Request-ID` if it is safe, or generates one, and echoes it in the response and every log line;
   - adds the security headers `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, a deny-all `Content-Security-Policy` and `Cache-Control: no-store` on `/api`, plus HSTS when `APP_ENV` is staging or production.
2. **CORS** allows only the origins in `CORS_ORIGINS`. Locally that is the Vite address; the browser's calls are same-origin through the proxy anyway.
3. **Authentication** (`api/deps.py::get_actor`): verifies the JWT, then checks that the login session is still alive and the user is active. It builds an `Actor` with the user's permissions and warehouse scope.
4. **Authorization:** `require(permission)` on the route. Services re-check warehouse scope and object-level rules, such as no self-approval of purchase orders.
5. **Writes:** `WriteContext` requires the `Idempotency-Key`, runs the service and commits everything in one transaction, or rolls everything back.

### Errors and database availability

- **Domain errors** (`services/errors.py`) become JSON `{"detail", "code", "field"}` with stable codes: `bad_request`, `unauthorized`, `forbidden`, `not_found`, `conflict`, `invalid`, `rate_limited`, `unavailable`.
- **Constraint violations** become 409/422 without exposing SQL. Unhandled errors return a generic 500 without a stack trace.
- **Database unreachable** (connection failure or pool timeout, `core/handlers.py`): **503** with code `database_unavailable` and `Retry-After: 5`, instead of a 500. The web app therefore keeps the user signed in during a short outage. Other database errors still return the generic 500.
- **Readiness:**
  - `/readyz` and `/api/v1/health/ready` report `database` as `ok`, `unavailable`, `not_configured` or `misconfigured`. They never throw, and `/readyz` returns 503 when not ready.
  - `/healthz` and `/api/v1/health` do not touch the database.

### Database access and connections (`db/session.py`)

- **Driver:** psycopg 3 (`postgresql+psycopg://`). SQLAlchemy pool sized by `DB_POOL_SIZE` and `DB_MAX_OVERFLOW` (3 and 2 in the current setup), with `pool_pre_ping` and a connect timeout of `DB_CONNECT_TIMEOUT_SECONDS`.
- **Per connection:** `search_path=invtrack,public` and `timezone=UTC`.
- **Pooler:** server-side prepared statements are disabled (`prepare_threshold=None`), which the Supabase session pooler requires.
- **Migrations:** Alembic keeps its version table in `invtrack` and manages only that schema. It connects with `MIGRATION_DATABASE_URL`, or `DATABASE_URL` when that is empty. Migrations are run by hand only (section 5).

## 4. Frontend

```
frontend/src/
├─ main.tsx             providers: Theme → TanStack Query → Auth → Offline → Tooltip → Router
├─ app/
│  ├─ router.tsx        /login public; everything else behind RequireAuth + AppLayout
│  ├─ navigation.ts     the nine sidebar sections, each with its permission
│  └─ layout/           AppLayout (header) and AppSidebar
├─ features/
│  ├─ simple/           current screens: dashboard, scan, products, stock, dealers, alerts,
│  │                    reports, settings (+ camera scanner, product photos, price warning)
│  ├─ procurement/      po-list, po-form, po-detail (routed); grn-* (not routed)
│  ├─ admin/users.tsx   Settings → Users (routed)
│  ├─ master/pages.tsx  Settings → Warehouses (routed)
│  └─ other folders     earlier warehouse screens, kept but not routed
├─ components/          shared components; ui/ holds generated shadcn/ui components
├─ lib/
│  ├─ api/              config.ts, client.ts, hooks.ts, types.ts (hand-maintained API types)
│  ├─ auth/             AuthProvider, token.ts (access token in memory)
│  ├─ scanner/          zxing-wasm detector, scan loop, keyboard-wedge input
│  └─ offline/          earlier offline layer; switched off (OFFLINE_FEATURES = false)
└─ styles/globals.css   Tailwind and theme tokens (light and dark)
```

**Routing and access.**
- `navigation.ts` lists Dashboard, Scan Product, Products & Stock, Stock In/Out, Dealers, Purchase Orders, Alerts, Reports and Settings.
- `visibleItems(can)` hides sections the user's role cannot use. This is a convenience only.
- Pages are loaded lazily, and unknown paths show a "not found" page.

**API communication** (`lib/api`).
- `VITE_API_BASE_URL` defaults to `/api/v1`. The Vite dev server forwards `/api` to `DEV_API_PROXY_TARGET` (default `http://127.0.0.1:8000`).
- The client:
  - adds `Authorization: Bearer <token>` and a new `Idempotency-Key` on writes;
  - applies a timeout (`VITE_API_TIMEOUT_MS`, 15 s by default) and sends the refresh cookie;
  - on a 401, refreshes the session once and retries with the same key.
- `ApiError.kind` is `network`, `timeout` or `http`. Proxy 502/503/504 and `database_unavailable` count as "server unreachable", not as signing out.
- Server data is cached by TanStack Query: fresh for 30 s, retried once, never on 4xx.

**Barcode scanning** (`lib/scanner`).
- **Camera:** frames are decoded in the browser by zxing-wasm (self-hosted WebAssembly), or by the browser's native BarcodeDetector where it supports all formats. Formats: EAN-13, EAN-8, UPC-A, UPC-E, Code 128.
- **USB scanners** act as a keyboard.
- **Lookup:** the decoded code is looked up with `GET /api/v1/stock/lookup`.

## 5. Supabase integration

**Database.**
- **Instance:** Supabase PostgreSQL 17, reached through the **session pooler** with TLS (`sslmode=require`). Configured by `DATABASE_URL` in `backend/.env`.
- **Schema:** all application tables are in the `invtrack` schema, which Supabase's auto-generated REST API does not expose.
- **Lockdown:**
  - Row-level security is enabled on every application table, with no policies. Migration `0013` added it for the tables created after the first Supabase migration.
  - Supabase's public roles (`anon`, `authenticated`) have no access to the schema.
  - The API connects as the table owner, which RLS does not restrict.
- **Integrity in the database:** CHECK constraints, UNIQUE keys and foreign keys back the business rules. `inventory_movements` and `audit_logs` are protected by triggers against UPDATE, DELETE and TRUNCATE.
- **Migrations:** manual only. The current revision on Supabase is `0013`. The procedure is in [local-with-supabase.md](local-with-supabase.md#database-migrations-manual-only).

**Storage.**
- **Configuration:** `MEDIA_STORAGE=supabase` selects `SupabaseStorage` in `services/media_storage.py`. With `local`, files go to `MEDIA_DIR` instead; the automated tests do this with a temporary folder.
- **Bucket:** the private bucket `product-media`, created by `python -m app.cli storage-setup`. Objects are `products/<key>.jpg` and `products/<key>-thumb.jpg`.
- **Upload** (`services/product_images.py`): an uploaded photo is validated and re-encoded on the server. It is stored with the server-only key (`SUPABASE_SERVICE_ROLE_KEY`) over HTTPS using httpx. The database keeps only the random key and the image metadata on `products`.
- **Download:** the browser receives photos only through `GET /api/v1/products/{id}/image` (and the thumbnail variant), after sign-in and the normal permission check. There are no public links.
- **Errors:** if Storage cannot be reached, the API returns 503 with code `storage_unavailable`.

## 6. Authentication and authorization

- **Sign-in** (`POST /api/v1/auth/login`): the password is verified against an Argon2id hash. Repeated failures lock the account for a while (`LOGIN_MAX_FAILED_ATTEMPTS`, `LOGIN_LOCKOUT_MINUTES`). Sign-in and refresh are rate-limited per client address.
- **Tokens:**
  - **Access token:** a short-lived JWT (HS256, `ACCESS_TOKEN_MINUTES`, default 15). The frontend keeps it in memory only.
  - **Refresh token:** in the HttpOnly `SameSite=Strict` cookie `invtrack_refresh`, scoped to `/api/v1/auth`. It is rotated on every refresh, and reuse of an old token revokes the whole session family. Sessions are stored hashed in `auth_sessions`.
  - **Sign-out** revokes the session; access tokens are checked against a live session, so this takes effect immediately.
- **Accounts:** there is no self-registration and no default account. The first Super Admin is created with `python -m app.cli create-superadmin`; other users are created in Settings → Users.
- **Permissions:**
  - 72 permissions are declared in `core/permissions.py`; migrations copy them into the `permissions` table.
  - A role is a set of permissions (`roles`, `role_permissions`).
  - Each user has one role and a warehouse scope: all warehouses, or a list in `user_warehouses`. Resources in other warehouses answer 404.
- **Default roles:**
  - **Super Admin:** always has every permission and all warehouses. The role cannot be modified, and the last active Super Admin cannot be deactivated or demoted.
  - **Admin:** everything except `roles.manage`.
  - **Warehouse Manager, Warehouse Staff, Quality Inspector, Sales Staff:** narrower sets; see the README.

## 7. Main modules and data flow

| Module (current screens) | Backend | Main tables |
|---|---|---|
| Products & Stock, Scan | `routers/master.py`, `routers/product_media.py`, `routers/stock.py` (`/stock/lookup`); `services/master.py`, `product_barcodes.py`, `product_images.py`, `stock_simple.py` | `products`, `product_barcodes`, `inventory_balances` |
| Stock In / Stock Out | `routers/stock.py`; `services/stock_moves.py` → `services/inventory.py` | `stock_receipts`, `stock_issues`, `batches`, `inventory_movements`, `inventory_balances` |
| Dealers and prices | `routers/master.py`, `routers/stock.py`; `services/supplier_prices.py`, `price_review.py` | `suppliers`, `supplier_prices`, `price_decisions` |
| Purchase Orders | `routers/procurement.py`; `services/procurement.py` | `purchase_orders`, `purchase_order_items` |
| Alerts | `routers/stock.py`, `routers/insight.py`; `services/low_stock.py`, `alerts.py`, `alert_engine.py` | `alerts`, `alert_rules`, `alert_events` |
| Dashboard, Reports | `routers/stock.py` (`/stock/dashboard`, `/stock/analytics`), `routers/insight.py` (`/reports`); `services/stock_insight.py`, `reports.py`, `report_defs.py`, `reports_simple.py` | read-only queries |
| Users, warehouses, sessions | `routers/auth.py`, `users.py`, `roles.py`, `warehouses.py`, `audit.py`; matching services | `users`, `roles`, `role_permissions`, `auth_sessions`, `warehouses`, `audit_logs` |

**Data flow of a stock change** (Stock Out as the example):
1. The form validates its input and shows the FIFO preview (`GET /stock/issues/preview`).
2. `POST /api/v1/stock/issues` goes through the Vite proxy to FastAPI. Authentication, the `stock.issue` permission and the `Idempotency-Key` are checked.
3. `stock_moves.stock_out` locks the product, plans FIFO and writes the `stock_issues` document.
4. `inventory.issue_fifo` locks the batch and balance rows, re-checks quantities, appends `STOCK_OUT` movements and updates balances.
5. The audit entry, the low-stock alert update and the idempotency record are written, and everything commits in one transaction on Supabase.
6. React Query refreshes the affected screens.

Stock In works the same way: each receipt creates a `stock_receipts` document, a new batch and one `STOCK_IN` ledger row. Simple Stock In does not change a purchase order's status.

## 8. Earlier functionality that remains in the backend

The repository also contains the earlier perishable-goods warehouse workflow (migrations `0001`–`0008`):
- goods receipts, quality inspection and grading, putaway;
- transfers, adjustments, stock counts, wastage;
- sales orders, FEFO/FIFO allocation, picking, dispatch, traceability;
- a rule-based alert engine, analytics and offline device synchronization.

Its endpoints are registered under `/api/v1`, protected by permissions and covered by the backend tests. The current web app has **no screens** for them: the old pages are in `frontend/src/features` and are not routed. The role editor and the audit-log viewer are also reachable only through the API.

### 8.1 Insight layer

- `services/analytics.py`: dashboard KPIs, distribution, movements, aging, expiry classes and valuation (read-only SQL aggregations).
- `services/reports.py` with `report_defs.py`: a registry of report definitions (one SQL query each). Filtering, search, sorting, totals, pagination and CSV/PDF export are applied generically, capped by `REPORT_EXPORT_MAX_ROWS`. The current Reports screen uses `GET /reports`, `/reports/{key}` and `/reports/{key}/export`.
- `services/alert_engine.py`: rule evaluators with an idempotent apply step (refresh, raise, auto-resolve), serialized with `pg_advisory_xact_lock`. Run by `POST /alerts/evaluate`, automatically when a page opens and the last run is older than `ALERT_AUTO_EVALUATE_MINUTES`, and by `python -m app.cli evaluate-alerts`.

### 8.2 Offline and synchronization (switched off in the web app)

**Status:**
- **Backend:** still implemented (`services/sync.py`, `services/sync_pull.py`, `api/v1/routers/sync.py`, tables `devices` and `sync_operations`).
- **Web app:** the offline layer in `frontend/src/lib/offline` is switched off (`OFFLINE_FEATURES = false` in `OfflineProvider.tsx`), and the offline pages are not routed. Only the app shell is cached by the service worker. `/api` responses are never cached.

**How it was designed:**
- **Principle:** PostgreSQL stays the single source of truth. A device sends *intentions*, never balances.
- **Replay:** `POST /sync/push` replays each intention through the same service the online screen uses, under the user's *current* permissions, inside a normal `WriteContext`. The client transaction UUID is the Idempotency-Key.
- **Outcome:** each transaction ends as ACCEPTED, REJECTED, CONFLICT (for supervisor review) or BLOCKED (waiting for its parent).
- **Snapshot:** `GET /sync/pull` returns a scoped read-only snapshot.

## 9. Environment and secrets

| File | Holds | Committed? |
|---|---|---|
| `backend/.env.example` | Documented template with placeholders | Yes |
| `backend/.env` | Supabase database URL, Supabase URL and server key, JWT secret, other settings | **No** (git-ignored) |
| `backend/.env.test` | Only `TEST_DATABASE_URL` (local test database) | **No** (git-ignored) |
| `frontend/.env.example` | Documented template (public values only) | Yes |
| `frontend/.env.local` | Optional public build-time values (`VITE_*`, `DEV_API_PROXY_TARGET`) | **No** (git-ignored) |

`.gitignore` covers `.env` and `.env.*` except the examples. Anything prefixed `VITE_` ends up in the browser bundle, so it must never contain secrets.

**Startup safety check.** With `APP_ENV=staging` or `production`, `create_app()` refuses to start with unsafe settings:
- no TLS on the database;
- a weak JWT secret;
- non-https CORS origins;
- a refresh cookie that is not Secure;
- local photo storage;
- DEBUG logging.

## 10. Local development architecture

**Start** (`start-invtrack.cmd` → `start-invtrack.ps1`):
1. Checks the prerequisites: `backend/.env`, `backend/.venv` and `frontend/node_modules`.
2. Refuses to start if port 8000 or 5173 is already in use.
3. Starts `uvicorn app.main:app --host 127.0.0.1 --port 8000` from `backend/` and waits until `/readyz` reports `ready`.
4. Starts the Vite dev server on port 5173, checks that it reaches the API, then opens the browser.
5. Records both process ids and start times in `%LOCALAPPDATA%\InvTrack\run\processes.json`; logs go to the same folder.
6. It never runs migrations and never changes data.

**Stop** (`stop-invtrack.ps1`) stops exactly the recorded processes. It checks both the id and the start time, so it never stops another program on the same port.

**Tests.**
- **Backend:** runs against a separate local PostgreSQL 17 test database (`TEST_DATABASE_URL`, from `backend/.env.test`). On the development machine that is a native PostgreSQL 17 on `127.0.0.1:5433`, Windows service `postgresql-x64-17`, started manually. The suite rebuilds the schema through the real migrations and refuses non-test databases. There is no default database.
- **Frontend:** Vitest runs without a backend.
- **Isolation:** neither suite reads `backend/.env` or touches Supabase.
