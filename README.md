# InvTrack Industrial

A web application for running a warehouse's stock: products and barcodes, dealers and their prices, purchase orders, stock in and stock out (first in, first out), low-stock alerts and reports.

**Version:** 0.9.0 (`APP_VERSION` in `backend/app/core/config.py`). The application runs on one computer (localhost). Its data and product photos are stored in **Supabase Cloud**. Nothing is deployed to a hosting service, and Docker is not used.

## What the application does

The sidebar has nine sections (`frontend/src/app/navigation.ts`). Each is shown only to users whose role has the listed permission; the API checks the same permissions on every request.

| Section | What users can do | Permission to see it |
|---|---|---|
| Dashboard | Stock at a glance, low-stock products, recent activity, pending purchase orders | `dashboard.read` |
| Scan Product | Scan a barcode with the camera or a USB scanner, or type a product code, to open the product | `products.read` |
| Products & Stock | Products, barcodes, photo, minimum stock level, preferred dealer, current stock | `products.read` |
| Stock In/Out | Receive stock into a new batch; issue stock first in, first out (with a preview); history and ledger | `inventory.read` |
| Dealers | Dealers, the products they supply, their prices and price history | `suppliers.read` |
| Purchase Orders | Draft, submit, approve (not an order you created, unless Super Admin) or reject, reopen, cancel; approval queue | `purchase_orders.read` |
| Alerts | Low-stock alerts and reorder suggestions | `alerts.read` |
| Reports | Stock reports and analytics, with CSV and PDF export | `reports.read` |
| Settings | Own account, password, theme; users and warehouses (for administrators) | signed in |

**Earlier functionality (API only).** The backend still contains the earlier, larger perishable-goods workflow: goods receipts, quality inspection, putaway, transfers, adjustments, stock counts, wastage, sales orders, picking, dispatch, traceability and offline synchronization, plus a role editor and an audit-log API. These endpoints are registered, permission-checked and tested, but the current web app has no screens for them. Their old screens remain in `frontend/src/features` and are not routed.

## Technology

| Layer | Technology |
|---|---|
| Frontend | React 19, TypeScript 7, Vite 8, React Router, TanStack Query, React Hook Form + Zod, Tailwind CSS 4, shadcn/ui (Radix UI), Recharts, sonner. Barcode decoding in the browser with `zxing-wasm` (self-hosted WebAssembly). vite-plugin-pwa for the app shell. Tests: Vitest; lint: oxlint |
| Backend | Python 3.12 (managed by `uv`), FastAPI, Pydantic 2, pydantic-settings, SQLAlchemy 2, Alembic, psycopg 3, PyJWT, argon2-cffi, ReportLab (PDF), httpx (Supabase Storage). Tests: pytest; lint and format: Ruff; types: mypy (strict) |
| Database | Supabase PostgreSQL 17, private schema `invtrack` (13 Alembic migrations, `0001`–`0013`) |
| File storage | Supabase Storage, private bucket `product-media` |
| Local running | PowerShell start/stop scripts (`start-invtrack.*`, `stop-invtrack.*`) |

## Architecture

```
 Browser ──▶ http://localhost:5173   Vite dev server (React web app)
                └─ /api/*  forwarded to ──▶ http://127.0.0.1:8000   FastAPI (uvicorn)
                                               ├─ Supabase PostgreSQL  (session pooler, TLS)
                                               └─ Supabase Storage     (private bucket, server key)
```

- The browser talks only to its own origin (`/api/v1/...`). The Vite dev server forwards `/api` to the backend, so the sign-in cookie works with `SameSite=Strict` and no CORS setup is needed.
- Only the backend holds the database credentials and the Storage key, all in `backend/.env`. The browser never talks to Supabase.
- Details: [docs/architecture.md](docs/architecture.md). Decisions: [docs/decisions.md](docs/decisions.md).

## Repository layout

```
backend/
  app/            FastAPI application
    main.py       app factory: middleware, exception handlers, CORS, health probes, /api/v1
    core/         settings, security, permissions, middleware, error handlers, logging, time
    api/          dependencies (auth, permissions, Idempotency-Key) and v1 routers
    schemas/      Pydantic request/response models
    services/     business rules and transactions (stock writes only via services/inventory.py)
    models/       SQLAlchemy models (schema "invtrack")
    db/           declarative base, engine and sessions
    cli.py        administrative commands
  alembic/        database migrations 0001–0013
  scripts/        read-only helper scripts (compare_databases.py, supabase_preflight.py)
  tests/          pytest suite
frontend/
  src/app/        router, sidebar navigation, layout
  src/features/   pages (current screens: features/simple, procurement/po-*, admin/users, master/pages)
  src/lib/        API client, auth, scanner, validation, helpers
  src/components/ shared and shadcn/ui components
docs/             architecture, decisions, database design, local setup, audits; old documents in docs/archive/
start-invtrack.cmd / .ps1, stop-invtrack.cmd / .ps1   start and stop the local application
```

## Supabase

**Database.**
- **Connection:** `DATABASE_URL` is the Supabase **session pooler** connection string (port 5432, `sslmode=require`), with the driver prefix `postgresql+psycopg://`.
- **Schema:** all tables live in the schema `invtrack`, which Supabase's auto-generated REST API does not expose.
- **Lockdown:** row-level security is enabled on every application table with no policies, so Supabase's public roles (`anon`, `authenticated`) have no access. The API connects as the table owner.
- **Connections:** every connection sets `search_path=invtrack,public` and `timezone=UTC`. Server-side prepared statements are disabled, so the pooler works.

**Photo storage.**
- **Where:** with `MEDIA_STORAGE=supabase`, product photos and thumbnails are stored in the private bucket `product-media` as `products/<key>.jpg` and `products/<key>-thumb.jpg`.
- **Access:** the backend uses the server-only key (`SUPABASE_SERVICE_ROLE_KEY`). The browser gets photos only through the API (`GET /api/v1/products/{id}/image`), after sign-in and the normal permission check.

## Sign-in and permissions

- **Accounts:** there is no self-registration and no default account. The first Super Admin is created on the server with `create-superadmin` (below), and further users are created in Settings → Users.
- **Passwords:** hashed with Argon2id; at least 10 characters, with letters and digits. Repeated failures lock the account temporarily, and sign-in and refresh are rate-limited.
- **Sessions:** a short-lived JWT access token (15 minutes by default) is kept in page memory only. A rotating refresh token sits in an HttpOnly cookie scoped to `/api/v1/auth`. Signing out revokes the session at once.
- **Permissions:** role-based. Each user has one role and a warehouse scope. Permissions are declared in `backend/app/core/permissions.py` (72 permissions). The UI only hides what a user cannot do; the API enforces it.

Built-in roles (`DEFAULT_ROLES`):

| Role | Summary |
|---|---|
| Super Admin | Everything, including role management. The role cannot be modified, and the last active Super Admin cannot be deactivated |
| Admin | Everything except role management; manages users, master data, purchasing and stock; approves purchase orders |
| Warehouse Manager | Stock In/Out, purchase orders (not approval), alerts, reports and exports, for assigned warehouses |
| Warehouse Staff | Scanning, Stock In/Out, viewing stock, purchase orders, alerts and reports; no dealers |
| Quality Inspector | Read-only use of the current screens (quality workflow is API only) |
| Sales Staff | Read-only stock views, alerts, reports with export (sales workflow is API only) |

## Local development setup (Windows)

### Prerequisites

- **Python** via [uv](https://docs.astral.sh/uv/): `python -m pip install --user uv`. uv installs Python 3.12 for `backend/` (`backend/.python-version`).
- **Node.js 24** and npm.
- **A Supabase project** with the database and Storage bucket described above. Its connection details go into `backend/.env`.
- **For backend tests only:** a local PostgreSQL 17 with a separate test database (see [Testing](#testing)).

### 1. Install dependencies (once)

```
cd backend
python -m uv sync          # creates backend/.venv with Python 3.12 and all dependencies
cd ..\frontend
npm ci
```

### 2. Configure the backend

Copy `backend/.env.example` to `backend/.env` and fill in the empty values:
- `DATABASE_URL`;
- `SUPABASE_URL`;
- `SUPABASE_SERVICE_ROLE_KEY`;
- `JWT_SECRET`.

Every setting is explained in the example file. `backend/.env` is git-ignored.

The frontend needs no configuration. `frontend/.env.example` lists its optional settings, which are public values only (`VITE_API_BASE_URL`, `VITE_API_TIMEOUT_MS`, `DEV_API_PROXY_TARGET`). Copy it to `frontend/.env.local` only if you need to change one.

### 3. First time on a new, empty Supabase project only

```
cd backend
python -m uv run alembic upgrade head                 # creates the invtrack schema (migrations 0001–0013)
python -m uv run python -m app.cli storage-setup      # creates the private product-media bucket
python -m uv run python -m app.cli create-superadmin --email you@company.com --name "Your Name"
```

`create-superadmin` asks for the password twice, or reads it from the environment variable `INVTRACK_BOOTSTRAP_PASSWORD`. It refuses to create a second Super Admin unless `--allow-additional` is given.

### 4. Start and stop

From the project folder, double-click or run:

| | |
|---|---|
| Start | `start-invtrack.cmd` (or `powershell -File start-invtrack.ps1`; `-NoBrowser` skips opening the browser) |
| Stop | `stop-invtrack.cmd` (or `powershell -File stop-invtrack.ps1`) |

**What Start does:**
1. Checks that ports 8000 and 5173 are free.
2. Starts the backend on `127.0.0.1:8000` and waits until `/readyz` reports the database as connected.
3. Starts the web app, checks that it reaches the backend, and opens http://localhost:5173.

Start never runs migrations and never changes data. **Stop** stops only the two processes Start recorded. Logs are written to `%LOCALAPPDATA%\InvTrack\run\`. Details: [docs/local-with-supabase.md](docs/local-with-supabase.md).

**Starting the two parts by hand**, for example for development with reload:

```
cd backend
python -m uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

cd frontend
npm run dev                # http://localhost:5173, /api is forwarded to 127.0.0.1:8000
```

**Backend endpoints for checks:**
- `GET /healthz`: the process is up.
- `GET /readyz` and `GET /api/v1/health/ready`: the database answers.
- `GET /api/v1/health`: version and server time.
- API documentation at http://127.0.0.1:8000/api/docs (disabled when `APP_ENV=production`).

## Database and migrations

- **Location:** migrations are in `backend/alembic/versions` (`0001_baseline` … `0013_rls_on_newer_tables`). Alembic keeps its version table in the `invtrack` schema.
- **Which database:** Alembic uses `MIGRATION_DATABASE_URL`, or `DATABASE_URL` when that is empty. With the current configuration, that is **the Supabase database with the real data**.
- **When:** migrations are run by hand only, never by the start script. Review the SQL first:

```
cd backend
python -m uv run alembic current                             # shows the current revision
python -m uv run alembic upgrade head --sql > upgrade.sql    # review the SQL first
python -m uv run alembic upgrade head                        # only with the owner's approval
```

## Testing

The automated tests never use `backend/.env` or Supabase.

**Backend.**
- **What it needs:** a local PostgreSQL 17 test database, given by `TEST_DATABASE_URL`. It is read from the environment or from the git-ignored `backend/.env.test`, which holds one line:

  ```
  TEST_DATABASE_URL=postgresql+psycopg://<user>:<password>@127.0.0.1:<port>/<name>_test
  ```

- **Wiped on every run:** the suite drops and rebuilds the `invtrack` schema, then runs all migrations up, down and up again. It therefore refuses any database that is not local or whose name does not contain `test`. A remote throwaway database is accepted only when declared with `INVTRACK_TEST_DB_DISPOSABLE=<host>/<database>`. There is no built-in default database.
- **On the development machine:** the test database is a native PostgreSQL 17 on `127.0.0.1:5433` (Windows service `postgresql-x64-17`, started manually).

```
cd backend
python -m uv run pytest -q
```

**Frontend.** The tests need no backend.

```
cd frontend
npm test                   # Vitest
```

## Build and validation commands

| Where | Command | Checks |
|---|---|---|
| `backend/` | `python -m uv run ruff check .` | Lint |
| `backend/` | `python -m uv run ruff format --check .` | Formatting |
| `backend/` | `python -m uv run mypy app tests` | Types (strict) |
| `backend/` | `python -m uv run pytest -q` | Test suite (needs the test database) |
| `frontend/` | `npm run typecheck` | TypeScript (`tsc -b`) |
| `frontend/` | `npm run lint` | oxlint |
| `frontend/` | `npm test` | Vitest |
| `frontend/` | `npm run build` | Production build (`tsc -b && vite build`) |
| `frontend/` | `npm run check` | All four frontend checks in one go |

## Ground rules in the code

- All stock changes go through `services/inventory.py`. The ledger (`inventory_movements`) and the audit log (`audit_logs`) are append-only: the database rejects edits and deletes.
- Every write request carries an `Idempotency-Key` header; a retry with the same key returns the original result.
- Timestamps are stored in UTC; business dates use `Asia/Karachi`.
- Permissions are enforced by the API on every request; the UI only hides what a user cannot do.
- Secrets live only in `backend/.env`. Never put a secret in a `VITE_*` variable: those are embedded in the browser code.

## Documentation

- [Architecture](docs/architecture.md)
- [Decision log](docs/decisions.md)
- [Database design](docs/database-design.md)
- [Running locally with Supabase](docs/local-with-supabase.md): start/stop, configuration, security, migrations, the migration record
- [Phase 8 final audit](docs/PHASE_8_FINAL_AUDIT.md)
- [Complete technical and functional documentation](docs/Complete_Project_Technical_and_Functional_Documentation.md) (also as PDF), written 16 Dec 2026, before the Docker setup was removed
- [Archive](docs/archive/): earlier phase documents, the roadmap, the old project and functional guides, the Phase 9 UI audit
