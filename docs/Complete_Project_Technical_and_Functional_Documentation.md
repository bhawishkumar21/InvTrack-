<!--cover-->
<div class="band"></div>
<div class="inner">
  <div class="kicker">Complete Project Documentation</div>
  <h1 class="title">InvTrack Industrial</h1>
  <div class="subtitle">Technical and functional documentation of the inventory and stock-management system: architecture, roles and permissions, modules, database, barcode scanner, API, workflows, security, setup and testing.</div>
  <div class="stack"><span>React 19</span><span>TypeScript</span><span>Vite 8</span><span>Tailwind CSS 4</span><span>FastAPI</span><span>SQLAlchemy 2</span><span>PostgreSQL 17</span><span>Alembic</span><span>Supabase</span><span>zxing-wasm</span><span>JWT + Argon2id</span><span>PWA</span></div>
</div>
<div class="meta">
  <b>Repository</b><span>InvTrack- (backend + frontend), last commit <code style="background:none;color:#dce5f5">ed92b87</code> plus uncommitted working-tree changes</span>
  <b>Application version</b><span>Backend 0.9.0 (<code style="background:none;color:#dce5f5">backend/pyproject.toml</code>), database revision 0013</span>
  <b>Prepared</b><span>16 December 2026, from a full inspection of the source code</span>
  <b>Audience</b><span>New developers, project evaluators and technical reviewers</span>
</div>
<!--/cover-->

# How to Read This Document

This document describes the InvTrack repository as it exists in the working tree on 16 December 2026. It was written by reading the source code, the database models and migrations, the API routers, the services and the frontend, and by tracing how they call each other. Existing README files and design notes were used only as pointers; every statement below was checked against the code.

**Status labels used throughout**

| Label | Meaning |
|---|---|
| <span class="badge b-impl">Implemented</span> | Implemented in the backend and reachable from the current user interface. |
| <span class="badge b-unrouted">API only</span> | Implemented and tested in the backend (and usually with screens in `frontend/src/features`), but **not reachable** from the current user interface, because the router does not include those screens. Usable through the API. |
| <span class="badge b-part">Partial</span> | Works, with a documented limitation. |
| <span class="badge b-plan">Planned / not implemented</span> | Mentioned in plans or comments, but not present in the code. |
| *Not verified in codebase* | Something that could not be confirmed from the code. |

**Where the numbers come from.** Counts of tables, columns, endpoints, permissions and roles were produced by a read-only script that loads the application's own SQLAlchemy metadata and FastAPI route table (no database connection), so they match the code exactly:

| Item | Count | Source |
|---|---|---|
| Database tables (application) | **53** (+ `alembic_version` = 54 in the database) | `app/models/*.py`, migrations 0001–0013 |
| Table columns | **818** | ORM metadata |
| ORM relationships | **72** | SQLAlchemy mappers |
| API operations | **236** (233 under `/api/v1` + 3 unversioned probes) | FastAPI route table |
| State-changing operations requiring an `Idempotency-Key` | **112** | `writer()` dependency |
| Permissions | **72** | `app/core/permissions.py` (`P` enum) |
| Built-in roles | **6** | `DEFAULT_ROLES` |
| Backend test functions / collected tests | **479 / 619** (+ 22 new database-outage tests, see Chapter 16) | `backend/tests` |
| Frontend unit tests | **145** in 4 files | `frontend/src/**/*.test.ts` |
| Frontend page components | **86** exported, **17** routed | `frontend/src/features`, `src/app/router.tsx` |

**Screenshots.** The screenshots in this document were taken from the real application running on the developer machine against the disposable local test database (`invtrack_test` on PostgreSQL 17), filled with clearly fictitious demo data through the application's own API. No production data was used.

**Secrets.** This document contains no passwords, keys, tokens or connection strings. Configuration variables are named, never given values.

# Chapter 1 – Project Introduction

## 1.1 What InvTrack is, in simple words

InvTrack is a web application that helps a business keep track of the goods in its store or warehouse. It answers four everyday questions:

1. **What do we have, and how much?** Every product has a current stock figure, calculated from every delivery received and every quantity issued.
2. **Where did it come from, and what did it cost?** Each delivery is recorded as a *batch* with its dealer (supplier), purchase price, received date and optional lot and expiry information.
3. **What should we reorder, and from whom?** When a product drops to its minimum level, the system raises a low-stock alert and suggests a reorder quantity and the cheapest active dealer, and the user can turn that into a purchase order.
4. **Who did what, and when?** Every change is written to an append-only stock ledger and an audit log, so nothing silently disappears.

Staff use it in a browser on a PC or phone. They can find a product by **scanning its barcode** with the device camera (or a USB barcode scanner), receive stock (*Stock In*), issue stock (*Stock Out*, oldest stock first), manage dealers and their prices, raise and approve purchase orders, and view dashboards, alerts and exportable reports.

## 1.2 The problem it solves

Small and medium businesses commonly track stock in spreadsheets or paper registers. That causes the problems InvTrack is built to remove:

| Problem | How InvTrack addresses it (in the code) |
|---|---|
| Stock figures drift from reality because edits overwrite history | Stock changes only by appending rows to `inventory_movements`; a database trigger rejects `UPDATE`, `DELETE` and `TRUNCATE` on that table (migration 0004). Balances are kept in `inventory_balances` in the same transaction. |
| Older stock is forgotten and expires | Stock Out always takes the **oldest batch first** (FIFO by received date: `services/inventory.py::fifo_slots`), and the preview warns when expired stock would be issued. |
| Nobody notices a product is running out | Low-stock alerts are re-evaluated after every Stock In/Out and product change (`services/low_stock.py`); reorder suggestions list what to buy and from which dealer. |
| Price increases from dealers go unnoticed | Dealer price history is append-only; an increase over the last accepted price raises a *price warning* that must be accepted or rejected (`services/price_review.py`). |
| Duplicate entries from double-clicks or poor networks | Every write carries an `Idempotency-Key`; a repeated request replays the first answer instead of doing the work twice (`services/idempotency.py`). |
| Anyone can change anything | Role-based access control with 72 fine-grained permissions, checked on the server for every request (`app/api/deps.py::require`). |
| Typing long product codes is slow and error-prone | Barcode scanning through the browser camera (zxing-cpp compiled to WebAssembly) or a USB scanner (`frontend/src/lib/scanner`). |

## 1.3 Objectives

- Keep **accurate, auditable stock** per product, batch, warehouse and storage bin.
- Make **receiving and issuing** fast and safe (validation, FIFO, no negative stock, no double posting).
- Support **purchasing**: dealer price comparison, price-increase control and an approval step for purchase orders.
- Give managers **visibility**: dashboard, low-stock alerts, analytics and CSV/PDF reports.
- Be **secure by default**: server-side authorization, hashed passwords, short-lived tokens, audit log.
- Work on ordinary hardware: a laptop webcam or phone camera as the barcode scanner; installable as a Progressive Web App.

## 1.4 Target users

The six built-in roles describe the intended users (details in Chapter 4):

| Role | Typical person |
|---|---|
| Super Admin | The system owner / IT administrator. |
| Admin | Office or operations administrator who manages users and master data. |
| Warehouse Manager | Store or warehouse manager who approves operations and purchase orders. |
| Warehouse Staff | Store keeper who receives and issues stock and scans products. |
| Quality Inspector | Quality-control staff (used by the earlier quality workflow). |
| Sales Staff | Sales staff who check availability and create sales orders. |

## 1.5 How the project evolved (important for understanding the code)

The repository contains **two generations** of functionality, and this explains why the backend is much larger than the visible user interface:

1. **Phases 1–7: a full perishable-goods warehouse system** (migrations 0001–0008). Products were tracked in crates and kilograms, with goods receipts (GRN), quality inspection and grading, batch creation, putaway into bins, transfers, adjustments, stock counts, wastage, sales orders, FEFO/FIFO allocation, picking, dispatch, customer traceability, a rule-based alert engine, analytics and an offline-first PWA with device synchronization.
2. **The simplified stock system** (migrations 0009–0012; the code calls it the "university edition" in `services/stock_simple.py`). It re-uses the same ledger, batches and balances, but presents a much smaller workflow: products counted in whole units, dealers and prices, Stock In / Stock Out with FIFO, barcode scanning, low-stock alerts, purchase orders with price warnings, reports and settings.

The **current frontend router only exposes the simplified system** (nine sidebar sections, `frontend/src/app/navigation.ts`). The earlier screens are still in `frontend/src/features` but are not routed (the comment at the top of `src/app/router.tsx` says so explicitly). Their backend endpoints are still registered, protected by permissions and covered by the test suite. This document therefore documents both, and labels the earlier functionality <span class="badge b-unrouted">API only</span>.

## 1.6 Major functionality at a glance

| Area | What the user can do | Status |
|---|---|---|
| Sign-in and sessions | Sign in, stay signed in (refresh cookie), sign out, change password | <span class="badge b-impl">Implemented</span> |
| Dashboard | Stock at a glance, low-stock products, recent activity, pending purchase orders | <span class="badge b-impl">Implemented</span> |
| Scan Product | Scan with camera or USB scanner, or type a code; opens the product | <span class="badge b-impl">Implemented</span> |
| Products & Stock | Product list with stock, create/edit products, barcodes, photo, minimum level, preferred dealer, price warning | <span class="badge b-impl">Implemented</span> |
| Stock In / Out | Receive into new batches; issue FIFO with preview; history, batches, ledger | <span class="badge b-impl">Implemented</span> |
| Dealers | Dealer list and details, prices, price history, cheapest dealer | <span class="badge b-impl">Implemented</span> |
| Purchase Orders | Draft, submit, approve/reject (not your own), reopen, cancel; approval queue | <span class="badge b-impl">Implemented</span> |
| Alerts | Low-stock alerts, refresh, reorder suggestions, create PO from suggestion | <span class="badge b-impl">Implemented</span> |
| Reports | Stock reports and analytics, search/sort/paginate, CSV and PDF export | <span class="badge b-impl">Implemented</span> |
| Settings | Account, password, theme, users, warehouses | <span class="badge b-impl">Implemented</span> |
| Role editor, audit-log viewer | Create roles / edit role permissions; browse the audit log | <span class="badge b-unrouted">API only</span> |
| GRN, quality, putaway, transfers, adjustments, counts, wastage, sales, picking, dispatch, traceability, offline sync | Earlier warehouse workflow | <span class="badge b-unrouted">API only</span> |
| Registration, password reset by e-mail, e-mail verification | Not present | <span class="badge b-plan">Not implemented</span> |

<div class="shot"><img src="documentation-assets/screenshots/dashboard.png" alt="Dashboard"><div class="cap">Figure 1.1 – The Dashboard of the current application (demo data in the local test database).</div></div>

# Chapter 2 – Technology Stack

## 2.1 The stack in one paragraph

InvTrack is a **single-page web application** (React + TypeScript, built with Vite) that talks over HTTPS/JSON to a **REST API** written in Python with **FastAPI**. The API stores everything in **PostgreSQL** (in the current localhost deployment: a Supabase-hosted PostgreSQL 17 database; in tests: a local PostgreSQL 17 database) through the **SQLAlchemy 2** ORM, with **Alembic** migrations. Product photos are files in a **media store** (a local folder in development, a private **Supabase Storage** bucket in the current setup). Barcode scanning happens entirely **in the browser** with **zxing-cpp compiled to WebAssembly** (`zxing-wasm`), or with a USB scanner acting as a keyboard.

## 2.2 Frontend technologies

Versions are those installed in `frontend/node_modules` (from `package-lock.json`).

| Technology | Version | Purpose | Where it is used | Why it is used | Talks to |
|---|---|---|---|---|---|
| TypeScript | 7.0.2 | Typed JavaScript | All of `frontend/src` | Catches errors at build time (`tsc -b`) | Compiled by Vite |
| React | 19.3.1 | UI component library | All pages and components | Declarative, component-based UI | React Router, React Query |
| React DOM | 19.3.1 | Renders React into the browser DOM | `src/main.tsx` | — | Browser |
| React Router | 8.5.1 | Client-side routing | `src/app/router.tsx` (`createBrowserRouter`) | URL-based pages, lazy-loaded chunks, redirects | Pages |
| TanStack React Query | 5.108.0 | Server-state cache: fetching, caching, retries, invalidation | `src/main.tsx` (QueryClient), `src/lib/api/hooks.ts`, pages | Avoids hand-written loading/caching logic | `src/lib/api/client.ts` |
| React Hook Form | 7.92.0 | Form state and submission | Forms (products, stock, PO, users) | Performant controlled forms | Zod resolver |
| Zod | 4.6.7 | Schema validation in the browser | `src/lib/validation.ts`, `src/lib/forms.ts` | Same rules as the server before sending | React Hook Form via `@hookform/resolvers` 7.0.7 |
| Tailwind CSS | 4.3.5 | Utility-first styling | `src/styles/globals.css`, all components | Consistent design tokens, dark/light themes | Vite plugin `@tailwindcss/vite` |
| shadcn / Radix UI | shadcn 4.23.0, radix-ui 1.8.1 | Accessible UI primitives (dialog, tabs, select, tooltip, sidebar) | `src/components/ui/*` | Accessible, unstyled building blocks | Tailwind |
| class-variance-authority | 0.7.1 | Component style variants | `src/components/ui/*` | Typed variants for buttons etc. | Tailwind |
| lucide-react | 1.75.0 | Icons | Sidebar, buttons | Consistent icon set | — |
| Recharts | 3.10.0 | Charts | Dashboard and analytics (`stock-charts.tsx`, `reports.tsx`) | Declarative SVG charts | API data |
| Sonner | 2.0.8 | Toast notifications | `src/main.tsx` (`<Toaster>`) | Success/error feedback | — |
| Geist (fontsource) | 5.3.0 | Typeface | `globals.css` | Self-hosted font (works offline) | — |
| **zxing-wasm** | **3.1.8** | **Barcode decoding (zxing-cpp in WebAssembly)** | `src/lib/scanner/detector.ts` | Reads EAN-13/EAN-8/UPC-A/UPC-E/Code 128 from camera frames in every browser | Camera frames (canvas) |
| Dexie | 4.4.7 | IndexedDB wrapper | `src/lib/offline/*` | Offline cache and queued work (earlier offline workflow; also remembers the last session for offline start) | Browser IndexedDB |
| vite-plugin-pwa / Workbox | 2.0.0 / workbox-build 7.4.1 | Service worker and web-app manifest | `vite.config.ts` | App shell works offline; installable | Browser |
| Vite | 8.3.8 | Dev server and bundler | `vite.config.ts` | Fast builds; dev proxy `/api` → backend | Backend (dev proxy) |
| Vitest | 5.1.0 | Unit tests | `src/**/*.test.ts`, `vitest.config.ts` | Same config as Vite | fake-indexeddb 6.2.8 |
| oxlint | 1.94.0 | Linter | `npm run lint` | Fast lint | — |

## 2.3 Backend technologies

Versions are those installed in `backend/.venv` (resolved by `uv.lock`; minimums in `backend/pyproject.toml`). Python runtime: **3.12.16** (the Docker image uses `python:3.12-slim`).

| Technology | Version | Purpose | Where it is used | Why it is used | Talks to |
|---|---|---|---|---|---|
| Python | 3.12 | Language | `backend/app` | — | — |
| FastAPI | 0.163.2 | Web framework: routing, dependency injection, validation, OpenAPI | `app/main.py`, `app/api/v1/routers/*` | Type-driven endpoints, automatic docs at `/api/docs` | Starlette, Pydantic |
| Starlette | 1.10.0 | ASGI toolkit under FastAPI | Middleware, responses | — | Uvicorn |
| Uvicorn | 0.54.0 | ASGI server | `start-invtrack.ps1`, `Dockerfile` | Production-grade async server | Browser / proxy |
| Pydantic | 2.14.3 | Request/response schemas and validation | `app/schemas/*` | Strict input validation, typed output | FastAPI |
| pydantic-settings | 2.16.3 | Configuration from environment / `.env` | `app/core/config.py` | Typed, validated settings | Environment |
| SQLAlchemy | 2.1.9 | ORM and SQL toolkit | `app/models/*`, `app/services/*`, `app/db/session.py` | Typed models, transactions, row locks | psycopg |
| psycopg (v3) | 3.3.9 | PostgreSQL driver | `postgresql+psycopg://` URLs | Modern driver, binary wheels | PostgreSQL |
| Alembic | 1.20.1 | Database migrations | `backend/alembic`, 13 revisions | Versioned schema changes (up and down) | PostgreSQL |
| PyJWT | 2.15.1 | JSON Web Tokens (HS256) | `app/core/security.py` | Short-lived access tokens | — |
| argon2-cffi | 25.1.0 | Password hashing (Argon2id) | `app/core/security.py` | Memory-hard password hashes | — |
| ReportLab | 5.1.0 | PDF generation | `services/reports.py` (PDF export), `services/labels.py` (batch labels) | Server-side PDFs | — |
| Pillow | 13.0.0 (installed as a ReportLab dependency) | Image decoding/re-encoding | `services/product_images.py` | Validate and sanitise uploaded photos | — |
| httpx | 0.28.1 | HTTP client | `services/media_storage.py` (Supabase Storage) | Server-side calls to the storage API | Supabase Storage |
| tzdata | 2026.6 | Time-zone database | `core/time.py` (business time zone `Asia/Karachi`) | Correct local business dates on Windows | — |
| pytest | 9.2.0 | Test runner | `backend/tests` | — | Test database |
| Ruff | 0.17.5 | Linter and formatter | `ruff check`, `ruff format` | — | — |
| mypy | 2.4.1 | Static type checker | `mypy app` | — | — |
| pypdf | dev dependency | Reading PDFs in tests | report/label tests | — | — |

## 2.4 Data, storage and environment

| Technology | Version | Purpose | Where | Notes |
|---|---|---|---|---|
| PostgreSQL | 17 | Relational database | Schema `invtrack` | Production data: Supabase project (session pooler, SSL required). Tests: native PostgreSQL 17.12 on `127.0.0.1:5433` (`invtrack_test`) or the older Docker container. Docker stack: `postgres:17-alpine`. |
| Supabase (Postgres + Storage) | Cloud service | Hosted database and private object storage | `DATABASE_URL`, `MEDIA_STORAGE=supabase` | The browser never talks to Supabase; only the API does (Chapter 14). Row Level Security is enabled on every application table with no policies, so Supabase's public Data API cannot read or write them. |
| Docker / Docker Compose | — | Optional containerised stack | `docker-compose.yml` (db, migrate, api, web), `docker-compose.prod.yml`, `backend/Dockerfile`, `frontend/Dockerfile` | The current day-to-day setup is **localhost without Docker** (`start-invtrack.ps1`); Docker files are kept. |
| nginx | — | Static hosting + `/api` reverse proxy in the Docker `web` service | `frontend/nginx.conf`, `invtrack_proxy.conf`, `invtrack_headers.conf` | Same-origin setup: no CORS needed. |
| uv | 0.13.9 (Docker) | Python package manager | `uv.lock`, `python -m uv` | Reproducible installs. |
| Node.js | 24 (on the developer machine) | Frontend tooling | `npm` scripts | — |
| PowerShell scripts | — | Start/stop the local app | `start-invtrack.ps1`, `stop-invtrack.ps1` (+ `.cmd` launchers) | Start backend on `127.0.0.1:8000` and Vite on `localhost:5173`, wait for readiness. |

## 2.5 How the pieces connect

```mermaid
flowchart LR
  subgraph Device["User device (browser or installed PWA)"]
    UI["React 19 SPA<br/>React Router · React Query<br/>Tailwind / Radix UI"]
    SC["Barcode scanner<br/>getUserMedia + zxing-wasm<br/>or USB keyboard-wedge"]
    SW["Service worker<br/>(app shell cache)"]
    IDB[("IndexedDB<br/>Dexie")]
  end
  subgraph Host["Developer PC (localhost)"]
    VITE["Vite dev server<br/>localhost:5173<br/>proxy /api → :8000"]
    API["FastAPI app (Uvicorn)<br/>127.0.0.1:8000<br/>/api/v1/*"]
  end
  subgraph Cloud["Supabase (cloud)"]
    PG[("PostgreSQL 17<br/>schema invtrack")]
    ST[("Storage bucket<br/>product-media (private)")]
  end
  UI -- "fetch JSON + Bearer token<br/>refresh cookie (HttpOnly)" --> VITE
  VITE -- "HTTP proxy" --> API
  SC -. "decoded code" .-> UI
  UI <--> IDB
  SW -.-> UI
  API -- "SQLAlchemy / psycopg 3<br/>session pooler, TLS" --> PG
  API -- "httpx, service key<br/>(server side only)" --> ST
```

- The browser only ever calls **its own origin** (`/api/v1/...`). In development the Vite server proxies those calls to the API (`vite.config.ts`: `proxy: { '/api': { target: DEV_API_PROXY_TARGET || 'http://127.0.0.1:8000' } }`); in the Docker stack nginx does the same. Because the app is same-origin, the refresh cookie works with `SameSite=Strict`.
- The API is the **only** component that holds database credentials and the storage key.
- Barcode decoding needs **no server**: the WebAssembly file is served by the app itself (never a CDN).

# Chapter 3 – System Architecture

## 3.1 Architecture overview

InvTrack is a classic **three-tier** system with a strict layering inside the backend:

```mermaid
flowchart TB
  subgraph Presentation["Presentation tier (browser)"]
    P1["Pages (src/features/simple, procurement, admin, master)"]
    P2["Shared components (src/components)"]
    P3["API client (src/lib/api/client.ts)<br/>+ React Query hooks"]
    P4["Auth context (src/lib/auth)"]
    P5["Scanner (src/lib/scanner)"]
  end
  subgraph Application["Application tier (FastAPI)"]
    A1["Middleware: request id, logging,<br/>security headers, CORS"]
    A2["Routers (app/api/v1/routers)<br/>HTTP shape only"]
    A3["Dependencies (app/api/deps.py)<br/>auth · RBAC · Idempotency-Key"]
    A4["Services (app/services)<br/>business rules, transactions"]
    A5["InventoryService (services/inventory.py)<br/>only writer of stock"]
    A6["Exception handlers (app/core/handlers.py)"]
  end
  subgraph Data["Data tier"]
    D1[("PostgreSQL: 53 tables<br/>constraints, triggers, RLS")]
    D2[("Media store: local folder<br/>or Supabase Storage")]
  end
  P1 --> P3 --> A1 --> A2 --> A3 --> A4 --> A5 --> D1
  A4 --> D1
  A4 --> D2
  A4 -. "DomainError" .-> A6
```

**Layer rules (enforced by convention and by the code structure):**

1. **Routers** translate HTTP to Python calls. They declare the permission they need, the request/response schema, and call one service function. Example: `POST /api/v1/stock/receipts` → `create_receipt(body, w: Receiver)` → `stock_moves.stock_in(w, body)` (`app/api/v1/routers/stock.py`).
2. **Dependencies** (`app/api/deps.py`) authenticate the caller (`get_actor`), check permissions (`require(...)`), and for writes build a `WriteContext` (`writer(...)`) that also requires an `Idempotency-Key`.
3. **Services** hold all business rules, re-check warehouse access, lock rows, write audit entries and flush. They never commit on their own for normal writes: `WriteContext.run()` commits the business change, the audit entries and the idempotency record **in one transaction**.
4. **`InventoryService`** (`services/inventory.py`) is documented as "the ONLY code allowed to write inventory movements and balances". Every stock change goes through it.
5. **The database** backs the rules with CHECK constraints, UNIQUE indexes, foreign keys and append-only triggers.

## 3.2 How one request travels through the system

The example is a user confirming a **Stock Out** of 150 units.

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant FE as React page (stock.tsx)
  participant AC as API client (client.ts)
  participant VP as Vite proxy
  participant MW as Middleware
  participant DP as Dependencies (deps.py)
  participant RT as Router (stock.py)
  participant SV as stock_moves.stock_out
  participant IN as InventoryService
  participant DB as PostgreSQL
  U->>FE: Click "Confirm issue"
  FE->>AC: api.post('/stock/issues', body)
  AC->>VP: POST /api/v1/stock/issues<br/>Authorization: Bearer JWT<br/>Idempotency-Key: UUID
  VP->>MW: forward to 127.0.0.1:8000
  MW->>MW: assign X-Request-ID, start timer
  MW->>DP: route matched
  DP->>DB: get_actor: decode JWT, check session family alive, load user + role
  DP->>DP: require(stock.issue), read Idempotency-Key
  DP->>RT: WriteContext
  RT->>SV: w.run(201, stock_out)
  SV->>DB: idempotency replay check
  SV->>DB: pg_advisory_xact_lock(product)
  SV->>DB: fifo_slots: balances ordered by received date
  SV->>DB: INSERT stock_issues
  SV->>IN: issue_fifo(...)
  IN->>DB: lock batch + balance rows, re-check quantity
  IN->>DB: INSERT inventory_movements (STOCK_OUT per batch), UPDATE inventory_balances
  SV->>DB: INSERT audit_logs, sync low-stock alert
  RT->>DB: INSERT idempotency_records, COMMIT
  RT-->>MW: 201 JSON (StockIssueOut)
  MW-->>AC: + X-Request-ID, security headers, log line
  AC-->>FE: parsed JSON
  FE->>FE: invalidate React Query caches, toast, show result
```

**What happens at each stage**

| Stage | Code | What it does |
|---|---|---|
| 1. UI event | `frontend/src/features/simple/stock.tsx` | The form (React Hook Form + Zod) has validated the inputs and shown the FIFO preview from `GET /stock/issues/preview`. |
| 2. API client | `frontend/src/lib/api/client.ts` (`request`, `rawFetch`) | Adds `Authorization: Bearer <access token>` (kept in memory), a new `Idempotency-Key` UUID for non-GET requests, a 15 s timeout, `credentials: 'include'` for the refresh cookie. On `401` it refreshes the session once and retries with the same key. |
| 3. Proxy | `vite.config.ts` (dev) / nginx (Docker) | Same-origin forwarding of `/api` to the backend. |
| 4. Middleware | `app/core/middleware.py` (`request_context`) | Accepts or creates `X-Request-ID` (stored in a context variable used by every log line and audit entry), catches unhandled exceptions as a generic 500 JSON, adds security headers and `Cache-Control: no-store`, logs `METHOD path -> status (ms)`. CORS is handled by Starlette's `CORSMiddleware` (origins from `CORS_ORIGINS`). |
| 5. Authentication | `app/api/deps.py::get_actor` → `services/auth.py::load_actor` | Decodes and verifies the JWT (HS256, issuer `invtrack`, audience `invtrack-api`, type `access`), then checks in `auth_sessions` that the login session (token family) is still alive and the user is active. Builds an `Actor` with the permission set and warehouse scope. |
| 6. Authorization | `require(P.STOCK_ISSUE)` inside `writer(...)` | Missing permission → `403 {"code": "forbidden"}`. |
| 7. Idempotency | `idempotency_key()` + `WriteContext` | Missing/invalid header → `400`. A repeated key replays the stored response (`Idempotent-Replay: true`). |
| 8. Service | `services/stock_moves.py::stock_out` | Validates, locks the product (`pg_advisory_xact_lock`), plans FIFO, writes the `stock_issues` document. |
| 9. Ledger | `services/inventory.py::issue_fifo` | Locks the batch and balance rows, re-checks quantities under lock, appends one `STOCK_OUT` movement per batch/bin, updates balances. |
| 10. Side effects | `services/audit.py::record`, `services/low_stock.py::sync` | Audit entry (same transaction); low-stock alert raised/refreshed/resolved. |
| 11. Commit | `WriteContext.run` | Stores the idempotency record and commits everything at once; on any error, rolls back everything. |
| 12. Errors | `app/core/handlers.py` | `DomainError` subclasses become JSON errors with stable `code` values (`not_found`, `conflict`, `invalid`, `forbidden`, `unauthorized`, `rate_limited`...). Constraint violations become 409/422 without leaking SQL. Database connection failures become `503 database_unavailable`. |
| 13. UI update | React Query | Related queries are invalidated and refetched; a toast confirms the result. |

## 3.3 Frontend architecture

```mermaid
flowchart TB
  M["main.tsx<br/>ThemeProvider → QueryClientProvider → AuthProvider<br/>→ OfflineProvider → TooltipProvider → RouterProvider"]
  R["router.tsx<br/>/login · RequireAuth → AppLayout → 16 lazy pages"]
  L["AppLayout + AppSidebar<br/>nav items filtered by permission"]
  PG["Feature pages<br/>features/simple/* · procurement/po-* · admin/users · master/pages"]
  CMP["Components<br/>components/ui (shadcn) · resource · data · forms"]
  LIB["lib/api (client, hooks, types) · lib/auth · lib/scanner<br/>lib/stock · lib/validation · lib/offline"]
  M --> R --> L --> PG --> CMP
  PG --> LIB
```

- **Entry point** `src/main.tsx` creates one `QueryClient` (queries are fresh for 30 s, not refetched on window focus, and retried once only for network/5xx errors) and nests the providers shown above.
- **Routing** `src/app/router.tsx`: `/login` is public; everything else is wrapped in `RequireAuth` (redirects anonymous users to `/login`, remembering the original address) and `AppLayout` (sidebar + header). Pages are code-split with `React.lazy`.
- **Navigation** `src/app/navigation.ts` defines the nine sidebar sections; each has an optional `permission`, and `visibleItems(can)` hides items the user cannot use. This is **only a convenience**: the API enforces access independently.
- **State**: server data lives in React Query; session state in `AuthProvider` (`src/lib/auth/AuthProvider.tsx`); the access token in a module variable (`src/lib/auth/token.ts`), never in `localStorage`.

## 3.4 Backend architecture

| Package | Responsibility | Key files |
|---|---|---|
| `app/main.py` | `create_app()`: logging, configuration safety check (refuses to start a staging/production deployment with unsafe settings), FastAPI instance (docs at `/api/docs` except in production), middleware, exception handlers, CORS, root probes, `/api/v1` router | — |
| `app/core` | Cross-cutting: settings, security primitives, permissions catalog, middleware, exception handlers, rate limiting, logging, time zone helpers, GS1 barcode maths | `config.py`, `security.py`, `permissions.py`, `middleware.py`, `handlers.py`, `ratelimit.py`, `logging.py`, `time.py`, `gs1.py` |
| `app/api` | HTTP layer: `deps.py` (auth/RBAC/idempotency) and 15 router modules (+ `_common.py`) under `v1/routers` | `deps.py`, `v1/__init__.py` |
| `app/schemas` | Pydantic request/response models and shared validators (`common.py`: codes, phone, e-mail, barcode, unit) | 11 modules |
| `app/services` | Business logic (46 modules), e.g. `auth`, `users`, `roles`, `master`, `procurement`, `stock_moves`, `stock_simple`, `inventory`, `low_stock`, `price_review`, `reports_simple`, `alert_engine`, `sync`, `media_storage` | — |
| `app/models` | SQLAlchemy ORM models (13 modules, 53 tables) | `identity.py`, `master.py`, `inventory.py`, `stock_moves.py`, ... |
| `app/db` | `Base` (schema `invtrack`, naming convention), engine and session factory | `base.py`, `session.py` |
| `app/cli.py` | Administrative commands: `create-superadmin`, `openapi`, `evaluate-alerts`, `storage-setup`, `storage-copy` | — |
| `alembic/` | 13 migrations (0001 baseline → 0013 RLS on newer tables) | `alembic/versions/*` |

## 3.5 Database architecture

- One PostgreSQL schema, **`invtrack`**, created by migration 0001; the engine sets `search_path=invtrack,public` and `timezone=UTC` on every connection (`app/db/session.py`).
- **UUID primary keys** (`UUIDPrimaryKeyMixin`) everywhere except a few natural keys (`document_sequences`, association tables).
- **Optimistic locking**: most master-data tables carry a `version` column; updates must send the version they edited (`VersionedUpdate` schemas) and stale updates are refused.
- **Append-only history**: `inventory_movements` and `audit_logs` are protected by `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE` triggers.
- **Integrity in the database, not only in code**: 818 columns, numerous CHECK constraints (e.g. balances never negative, movement sign matches movement type), UNIQUE keys (e.g. one Stock In document per batch, one idempotency key per document) and partial UNIQUE indexes (e.g. one open alert per condition).
- **Row Level Security** is enabled on all 53 application tables with no policies (Supabase's `anon`/`authenticated` roles get nothing); the API connects as the table owner, which RLS does not restrict.
- **Connection pooling**: SQLAlchemy pool (`DB_POOL_SIZE` + `DB_MAX_OVERFLOW`, `pool_pre_ping=True`); server-side prepared statements are disabled (`prepare_threshold=None`) so the app works behind PgBouncer-style poolers such as Supabase's.

## 3.6 API communication architecture

- **Style:** REST over JSON, versioned under `/api/v1`. OpenAPI schema at `/api/openapi.json`, Swagger UI at `/api/docs` (not in production).
- **Authentication:** `Authorization: Bearer <JWT>` on every protected call; the refresh token travels only as the `invtrack_refresh` HttpOnly cookie on `/api/v1/auth/*`.
- **Writes:** every `POST`/`PUT`/`PATCH`/`DELETE` that changes data requires `Idempotency-Key: <UUID>` (112 operations).
- **Optimistic concurrency:** updates carry `version`.
- **Pagination:** list endpoints accept `page` (from 1) and `page_size` (1–500, default 25), plus `q` (search, max 100 characters), `is_active` and endpoint-specific filters (`app/api/v1/routers/_common.py::list_params`), and return `Page[T]` = `{items, total, page, page_size}` (`app/schemas/common.py`).
- **Errors:** `{"detail": "...", "code": "...", "field": "..."}` for domain errors; FastAPI's validation list for 422 schema errors.
- **Tracing:** every response carries `X-Request-ID`; the same id is in the server log and in `audit_logs.request_id`.

## 3.7 External service architecture

```mermaid
flowchart LR
  API["FastAPI"] -- "postgresql+psycopg://…<br/>session pooler :5432, sslmode=require" --> SPG[("Supabase PostgreSQL")]
  API -- "HTTPS + service-role key<br/>PUT/GET/DELETE /storage/v1/object/product-media/…" --> SST[("Supabase Storage<br/>private bucket")]
  BR["Browser"] -- "GET /api/v1/products/{id}/image<br/>(signed-in, permission checked)" --> API
  BR -. "never" .-x SST
```

There are no other external services: no e-mail provider, no payment provider, no third-party barcode API, no analytics or tracking scripts (Chapter 14).

## 3.8 Data flow summary

```mermaid
flowchart LR
  subgraph Inputs
    I1["Scan / type code"]
    I2["Stock In form"]
    I3["Stock Out form"]
    I4["Dealer price"]
    I5["Purchase order"]
  end
  subgraph Core["Core records"]
    B["batches"]
    BAL["inventory_balances"]
    MOV["inventory_movements (ledger)"]
    SR["stock_receipts / stock_issues"]
    SP["supplier_prices / price_decisions"]
    PO["purchase_orders / items"]
  end
  subgraph Outputs
    O1["Dashboard"]
    O2["Alerts & reorder suggestions"]
    O3["Reports (CSV / PDF)"]
    O4["Audit log"]
  end
  I1 -->|lookup| P["products / product_barcodes"]
  I2 --> SR --> B --> BAL
  I3 --> SR
  SR --> MOV --> BAL
  I4 --> SP
  I5 --> PO
  BAL --> O1 & O2 & O3
  MOV --> O1 & O3
  SP --> O2
  PO --> O1
  SR --> O4
```

# Chapter 4 – User Roles and Permissions

## 4.1 How authorization is designed

InvTrack uses **role-based access control (RBAC) with fine-grained permissions**:

- A **permission** is a short code such as `stock.issue` or `purchase_orders.approve`. All **72 permissions** are declared once, in code, in the `P` enum of `backend/app/core/permissions.py`, with a category and description in `PERMISSION_CATALOG`. Migrations copy the catalog into the `permissions` table; a test checks that code and database stay in sync.
- A **role** is a named set of permissions (`roles` + `role_permissions`). Six built-in roles are seeded from `DEFAULT_ROLES` in the same file. Further roles can be created through the API (`roles.manage`).
- Every **user** has exactly **one role** (`users.role_id`, NOT NULL) and a **warehouse scope**: either *all warehouses* (`users.all_warehouses = true`) or an explicit list (`user_warehouses`).
- Every protected endpoint declares the permission(s) it needs, and the server checks them on **every request**.

```mermaid
erDiagram
  users }o--|| roles : "role_id (one role per user)"
  roles ||--o{ role_permissions : grants
  permissions ||--o{ role_permissions : "granted by"
  users ||--o{ user_warehouses : "scoped to"
  warehouses ||--o{ user_warehouses : ""
  users {
    uuid id PK
    string email
    uuid role_id FK
    bool all_warehouses
    bool is_active
  }
  roles {
    uuid id PK
    string code
    string name
    bool is_system
  }
  permissions {
    uuid id PK
    string code
    string category
  }
```

**Only roles that exist in the code are documented here.** There is no "Company Manager" or "Regular User" role in InvTrack; the six roles below are the complete built-in set (`DEFAULT_ROLES`).

## 4.2 The six built-in roles

| Role code | Name | Description in code | Permissions (default) | Endpoints reachable by static permission* | Sidebar sections visible |
|---|---|---|---|---|---|
| `SUPER_ADMIN` | Super Admin | "Full system access. Cannot be modified." | **all 72** (implicitly) | 219 of 219 | all 9 |
| `ADMIN` | Admin | "Manages users and operational master data." | 71 (all except `roles.manage`) | 216 | all 9 |
| `WAREHOUSE_MANAGER` | Warehouse Manager | "Manages locations and views master data for assigned warehouses." | 56 | 176 | all 9 |
| `WAREHOUSE_STAFF` | Warehouse Staff | "Operational access to assigned warehouses. No administration." | 28 | 121 | 8 (no Dealers) |
| `QUALITY_INSPECTOR` | Quality Inspector | "Quality workflows (later phases). Read access to product master data." | 18 | 95 | all 9 (read-only) |
| `SALES_STAFF` | Sales Staff | "Sales orders: create, edit and submit; check availability; customer traceability." | 17 | 76 | 7 (no Dealers, no Purchase Orders) |

<p class="small">* Of the 228 endpoints that require sign-in, 219 declare a static permission; the other 9 (own profile, change password and seven <em>cancel/reopen</em> actions) are open to any signed-in user at the router and checked inside the service (section 4.6).</p>

### 4.2.1 Super Admin (`SUPER_ADMIN`)

1. **What it is:** the owner account with unrestricted access.
2. **Who has it:** the first account, created on the server with `python -m app.cli create-superadmin --email ... --name ...` (`app/cli.py`). The command refuses to create a second Super Admin unless `--allow-additional` is given. Another Super Admin can also create one in the Users screen.
3. **Purpose:** system administration, including role definitions.
4. **Access:** everything. `services/auth.py::build_actor` gives this role *every* permission in the `P` enum and *all warehouses*, regardless of what is stored in `role_permissions`.
5. **Actions:** all actions, including creating/editing roles (`roles.manage`), which no other built-in role has.
6. **Restrictions:** the Super Admin **role itself** cannot be modified (`services/roles.py`: "The Super Admin role cannot be modified."). The **last active Super Admin cannot be deactivated or demoted** (`services/users.py`).
7. **Pages:** all nine sidebar sections, including Settings → Users and Settings → Warehouses.
8. **User management:** creates, edits, deactivates and resets passwords of any user, including other Super Admins. Only a Super Admin can create, edit or reset a Super Admin.
9. **Enforcement:** server-side, via `require(...)` (which always passes for this role) and the service-level guards above.
10. **Endpoints:** all 236 (see Chapter 9).

### 4.2.2 Admin (`ADMIN`)

1. **What it is:** an administrator for day-to-day operations.
2. **Who:** office/operations administrators, created by a Super Admin or another Admin.
3. **Purpose:** manage users, master data (products, dealers, warehouses), purchasing and stock.
4. **Access:** every permission **except `roles.manage`** (71 of 72). Warehouse scope as assigned (an Admin can be given "all warehouses" only by someone who has it).
5. **Actions:** create/edit products, barcodes, photos and categories; dealers and prices; warehouses and locations; Stock In/Out; purchase orders including **approval** (`purchase_orders.approve`); alerts; reports and exports; user administration; view the audit log (API).
6. **Restricted:** cannot create or edit roles; cannot create/edit/reset a Super Admin; cannot grant a role holding permissions the Admin lacks (the Super Admin role holds `roles.manage`, so an Admin can never make someone Super Admin); cannot change their **own** role, warehouses or active status.
7. **Pages:** all nine sections.
8. **User management:** yes (`users.manage`), within the guards above.
9. **Enforcement:** server-side (`require`, `services/users.py` guards).
10. **Endpoints:** 216 by static permission (all except the role-management writes) plus the service-checked ones.

**Super Admin vs Admin – the exact difference**

| Capability | Super Admin | Admin |
|---|---|---|
| Permissions | All 72, always (hard-coded in `build_actor`) | 71 stored in `role_permissions` (no `roles.manage`) |
| Warehouse scope | Always all warehouses | As assigned |
| Create / edit roles and role permissions | Yes | No |
| Create, edit, reset or deactivate a Super Admin | Yes | No |
| Can its role definition be changed? | No (locked) | Yes, by a Super Admin |
| Can be the last remaining administrator? | Yes: the last active Super Admin cannot be deactivated or demoted | No such protection |

### 4.2.3 Warehouse Manager (`WAREHOUSE_MANAGER`)

1. **What it is:** the manager of one or more warehouses.
2. **Who:** store / warehouse managers.
3. **Purpose:** run stock operations, manage storage locations, prepare purchase orders, supervise alerts and reports.
4. **Access (56 permissions):** read access to all master data, dealers and customers; `locations.manage`; full procurement except approval (`purchase_orders.read/manage`, goods receipts incl. verify and over-receipt approval); all inventory operations incl. approvals (transfers, adjustments, counts, wastage); sales, allocation, picking, dispatch, traceability; dashboard, analytics, reports and exports; alerts read/manage/dismiss; offline use and sync review; `stock.receive`, `stock.issue`.
5. **Actions in the current UI:** Stock In / Stock Out, create and submit purchase orders, refresh/act on alerts, reports with CSV/PDF export, view dealers and prices.
6. **Restricted:** **cannot approve purchase orders** (no `purchase_orders.approve`); cannot create/edit products, dealers or warehouses; no user, role or audit access; cannot configure alert rules.
7. **Pages:** all nine sections (Settings shows only the account part: no Users).
8. **User management:** no.
9. **Enforcement:** server-side; warehouse scope limits which warehouses' stock and documents are visible.
10. **Endpoints:** 176 by static permission.

### 4.2.4 Warehouse Staff (`WAREHOUSE_STAFF`)

1. **What it is:** operational store staff.
2. **Who:** store keepers, receiving and issuing clerks.
3. **Purpose:** scan products, receive and issue stock.
4. **Access (28 permissions):** read products, grades, crate types, warehouses, locations, purchase orders, goods receipts, batches, inventory, sales orders, picking; `goods_receipts.manage`, `putaway.manage`, request transfers/adjustments, create counts, record wastage, complete transfers and picking, create dispatches; dashboard, reports (view), alerts (view); offline use; **`stock.receive`, `stock.issue`**.
5. **Actions in the current UI:** scan, view products and stock, **Stock In** and **Stock Out**, view purchase orders, alerts and reports.
6. **Restricted:** no dealer/price access (no `suppliers.read`), cannot create or approve purchase orders, cannot export reports, no administration, no analytics.
7. **Pages:** eight sections (Dealers hidden).
8. **User management:** no.
9. **Enforcement:** server-side, scoped to assigned warehouses.
10. **Endpoints:** 121 by static permission.

### 4.2.5 Quality Inspector (`QUALITY_INSPECTOR`)

1. **What it is:** quality-control staff of the earlier perishable-goods workflow.
2. **Who:** QC inspectors.
3. **Purpose:** record quality inspections and grade received goods (creates batches) <span class="badge b-unrouted">API only</span>.
4. **Access (18 permissions):** read master data, dealers, warehouses, purchase orders, goods receipts, batches, inventory; `quality.read`, `quality.inspect`; record wastage; traceability; dashboard, reports, alerts (view); offline use.
5. **Actions in the current UI:** view-only use of the simplified pages (dashboard, scan, products & stock, stock history, dealers, purchase orders, alerts, reports). The quality screens themselves are not routed.
6. **Restricted:** no Stock In/Out, no purchase-order changes, no exports, no administration.
7. **Pages:** all nine sections, read-only (action buttons are hidden because the permissions are missing).
8. **User management:** no.
9. **Enforcement:** server-side.
10. **Endpoints:** 95 by static permission.

### 4.2.6 Sales Staff (`SALES_STAFF`)

1. **What it is:** sales personnel.
2. **Who:** sales office staff.
3. **Purpose:** create and submit sales orders, check availability, trace batches to customers <span class="badge b-unrouted">API only</span>.
4. **Access (17 permissions):** read products, grades, customers, warehouses, batches, inventory, sales orders, picking; create/edit/submit sales orders; stock availability; traceability; dashboard, reports and **exports**; alerts (view).
5. **Actions in the current UI:** dashboard, scan and view products with stock, stock history, alerts, reports with export.
6. **Restricted:** no Stock In/Out, no dealers, no purchase orders, no administration.
7. **Pages:** seven sections (no Dealers, no Purchase Orders).
8. **User management:** no.
9. **Enforcement:** server-side.
10. **Endpoints:** 76 by static permission.

<div class="shot"><img src="documentation-assets/screenshots/role-sales-dashboard.png" alt="Sales staff view"><div class="cap">Figure 4.1 – The same dashboard signed in as Sales Staff: Dealers and Purchase Orders are not in the sidebar because the role lacks <code>suppliers.read</code> and <code>purchase_orders.read</code>.</div></div>

## 4.3 Page access by role (current user interface)

| Page / action | Required permission | SA | AD | WM | WS | QI | SS |
|---|---|:-:|:-:|:-:|:-:|:-:|:-:|
| Dashboard | `dashboard.read` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| Scan Product | `products.read` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| Products & Stock (view) | `products.read` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| Create / edit products, barcodes, photos | `products.manage` | ✔ | ✔ | · | · | · | · |
| Stock In/Out page (view history, batches) | `inventory.read` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| Record Stock In | `stock.receive` | ✔ | ✔ | ✔ | ✔ | · | · |
| Record Stock Out | `stock.issue` | ✔ | ✔ | ✔ | ✔ | · | · |
| Dealers (view, prices) | `suppliers.read` | ✔ | ✔ | ✔ | · | ✔ | · |
| Create / edit dealers, record prices | `suppliers.manage` | ✔ | ✔ | · | · | · | · |
| Accept / reject a dealer's price increase | `purchase_orders.manage` (`POST /supplier-prices/decisions`) | ✔ | ✔ | ✔ | · | · | · |
| Purchase Orders (view) | `purchase_orders.read` | ✔ | ✔ | ✔ | ✔ | ✔ | · |
| Create / edit / submit PO | `purchase_orders.manage` | ✔ | ✔ | ✔ | · | · | · |
| Approve / reject / reopen PO | `purchase_orders.approve` | ✔ | ✔ | · | · | · | · |
| Alerts (view, reorder suggestions) | `alerts.read` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| Reports (view) | `reports.read` | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| Export CSV / PDF | `reports.export` | ✔ | ✔ | ✔ | · | · | ✔ |
| Settings → account, password, theme | signed in | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| Settings → Users | `users.read` / `users.manage` | ✔ | ✔ | · | · | · | · |
| Settings → Warehouses (view / manage) | `warehouses.read` / `warehouses.manage` | ✔ / ✔ | ✔ / ✔ | ✔ / · | ✔ / · | ✔ / · | ✔ / · |
| Role editor, audit log (API only) | `roles.manage`, `audit.read` | ✔ | · / ✔ | · | · | · | · |

<p class="small">Abbreviations: SA Super Admin, AD Admin, WM Warehouse Manager, WS Warehouse Staff, QI Quality Inspector, SS Sales Staff. Some report types additionally need the permission of the data they show (e.g. valuation needs <code>analytics.read</code>; dealer-price reports need <code>suppliers.read</code>), see <code>services/reports_simple.py</code>.</p>

## 4.4 Full role-versus-permission matrix (default grants)

The matrix is generated from `DEFAULT_ROLES`. ✔ = granted by default, · = not granted. Because role permissions are stored in the database, an administrator holding `roles.manage` can change the grants of every role except Super Admin; the live grants can therefore differ from these defaults.

<div class="matrix">

| Permission | Category | SA | AD | WM | WS | QI | SS |
|---|---|:-:|:-:|:-:|:-:|:-:|:-:|
| `users.read` | Administration | ✔ | ✔ | · | · | · | · |
| `users.manage` | Administration | ✔ | ✔ | · | · | · | · |
| `roles.read` | Administration | ✔ | ✔ | · | · | · | · |
| `roles.manage` | Administration | ✔ | · | · | · | · | · |
| `audit.read` | Administration | ✔ | ✔ | · | · | · | · |
| `products.read` | Products | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `products.manage` | Products | ✔ | ✔ | · | · | · | · |
| `grades.read` | Products | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `grades.manage` | Products | ✔ | ✔ | · | · | · | · |
| `shelf_life.read` | Products | ✔ | ✔ | ✔ | · | ✔ | · |
| `shelf_life.manage` | Products | ✔ | ✔ | · | · | · | · |
| `crate_types.read` | Products | ✔ | ✔ | ✔ | ✔ | ✔ | · |
| `crate_types.manage` | Products | ✔ | ✔ | · | · | · | · |
| `suppliers.read` | Partners | ✔ | ✔ | ✔ | · | ✔ | · |
| `suppliers.manage` | Partners | ✔ | ✔ | · | · | · | · |
| `customers.read` | Partners | ✔ | ✔ | ✔ | · | · | ✔ |
| `customers.manage` | Partners | ✔ | ✔ | · | · | · | · |
| `warehouses.read` | Warehouses | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `warehouses.manage` | Warehouses | ✔ | ✔ | · | · | · | · |
| `locations.read` | Warehouses | ✔ | ✔ | ✔ | ✔ | · | · |
| `locations.manage` | Warehouses | ✔ | ✔ | ✔ | · | · | · |
| `purchase_orders.read` | Procurement | ✔ | ✔ | ✔ | ✔ | ✔ | · |
| `purchase_orders.manage` | Procurement | ✔ | ✔ | ✔ | · | · | · |
| `purchase_orders.approve` | Procurement | ✔ | ✔ | · | · | · | · |
| `goods_receipts.read` | Receiving | ✔ | ✔ | ✔ | ✔ | ✔ | · |
| `goods_receipts.manage` | Receiving | ✔ | ✔ | ✔ | ✔ | · | · |
| `goods_receipts.verify` | Receiving | ✔ | ✔ | ✔ | · | · | · |
| `goods_receipts.approve_over_receipt` | Receiving | ✔ | ✔ | ✔ | · | · | · |
| `quality.read` | Quality | ✔ | ✔ | ✔ | · | ✔ | · |
| `quality.inspect` | Quality | ✔ | ✔ | · | · | ✔ | · |
| `batches.read` | Inventory | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `putaway.manage` | Inventory | ✔ | ✔ | ✔ | ✔ | · | · |
| `inventory.read` | Inventory | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `transfers.request` | Stock control | ✔ | ✔ | ✔ | ✔ | · | · |
| `transfers.approve` | Stock control | ✔ | ✔ | ✔ | · | · | · |
| `transfers.complete` | Stock control | ✔ | ✔ | ✔ | ✔ | · | · |
| `adjustments.request` | Stock control | ✔ | ✔ | ✔ | ✔ | · | · |
| `adjustments.approve` | Stock control | ✔ | ✔ | ✔ | · | · | · |
| `adjustments.apply` | Stock control | ✔ | ✔ | ✔ | · | · | · |
| `stock_counts.create` | Stock control | ✔ | ✔ | ✔ | ✔ | · | · |
| `stock_counts.review` | Stock control | ✔ | ✔ | ✔ | · | · | · |
| `wastage.record` | Stock control | ✔ | ✔ | ✔ | ✔ | ✔ | · |
| `wastage.approve` | Stock control | ✔ | ✔ | ✔ | · | · | · |
| `wastage.apply` | Stock control | ✔ | ✔ | ✔ | · | · | · |
| `sales_orders.read` | Sales | ✔ | ✔ | ✔ | ✔ | · | ✔ |
| `sales_orders.create` | Sales | ✔ | ✔ | ✔ | · | · | ✔ |
| `sales_orders.edit` | Sales | ✔ | ✔ | ✔ | · | · | ✔ |
| `sales_orders.submit` | Sales | ✔ | ✔ | ✔ | · | · | ✔ |
| `sales_orders.confirm` | Sales | ✔ | ✔ | ✔ | · | · | · |
| `stock.availability` | Sales | ✔ | ✔ | ✔ | ✔ | · | ✔ |
| `stock.allocate` | Sales | ✔ | ✔ | ✔ | · | · | · |
| `reservations.release` | Sales | ✔ | ✔ | ✔ | · | · | · |
| `picking.read` | Picking & dispatch | ✔ | ✔ | ✔ | ✔ | · | ✔ |
| `picking.assign` | Picking & dispatch | ✔ | ✔ | ✔ | · | · | · |
| `picking.complete` | Picking & dispatch | ✔ | ✔ | ✔ | ✔ | · | · |
| `picking.exceptions` | Picking & dispatch | ✔ | ✔ | ✔ | · | · | · |
| `dispatch.create` | Picking & dispatch | ✔ | ✔ | ✔ | ✔ | · | · |
| `dispatch.confirm` | Picking & dispatch | ✔ | ✔ | ✔ | · | · | · |
| `traceability.read` | Sales | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `dashboard.read` | Insight | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `analytics.read` | Insight | ✔ | ✔ | ✔ | · | · | · |
| `reports.read` | Insight | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `reports.export` | Insight | ✔ | ✔ | ✔ | · | · | ✔ |
| `alerts.read` | Insight | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| `alerts.manage` | Insight | ✔ | ✔ | ✔ | · | · | · |
| `alerts.dismiss` | Insight | ✔ | ✔ | ✔ | · | · | · |
| `alerts.configure` | Insight | ✔ | ✔ | · | · | · | · |
| `offline.use` | Offline | ✔ | ✔ | ✔ | ✔ | ✔ | · |
| `sync.review` | Offline | ✔ | ✔ | ✔ | · | · | · |
| `devices.manage` | Offline | ✔ | ✔ | · | · | · | · |
| `stock.receive` | Stock | ✔ | ✔ | ✔ | ✔ | · | · |
| `stock.issue` | Stock | ✔ | ✔ | ✔ | ✔ | · | · |
| **Total** | | 72 | 71 | 56 | 28 | 18 | 17 |

</div>

## 4.5 Permission catalog

| Permission code | Category | Meaning (from `PERMISSION_CATALOG`) |
|---|---|---|
| `users.read` | Administration | View user accounts |
| `users.manage` | Administration | Create users, edit roles/warehouses, reset passwords |
| `roles.read` | Administration | View roles and their permissions |
| `roles.manage` | Administration | Create roles and change role permissions |
| `audit.read` | Administration | View the audit log |
| `products.read` | Products | View products and categories |
| `products.manage` | Products | Create and edit products and categories |
| `grades.read` | Products | View product grades |
| `grades.manage` | Products | Create and edit product grades |
| `shelf_life.read` | Products | View estimated shelf-life configuration |
| `shelf_life.manage` | Products | Edit estimated shelf-life configuration |
| `crate_types.read` | Products | View crate types |
| `crate_types.manage` | Products | Create and edit crate types |
| `suppliers.read` | Partners | View suppliers |
| `suppliers.manage` | Partners | Create and edit suppliers |
| `customers.read` | Partners | View customers |
| `customers.manage` | Partners | Create and edit customers |
| `warehouses.read` | Warehouses | View assigned warehouses |
| `warehouses.manage` | Warehouses | Create and edit warehouses |
| `locations.read` | Warehouses | View locations in assigned warehouses |
| `locations.manage` | Warehouses | Manage zones, racks and bins in assigned warehouses |
| `purchase_orders.read` | Procurement | View purchase orders |
| `purchase_orders.manage` | Procurement | Create and edit draft purchase orders, submit for approval |
| `purchase_orders.approve` | Procurement | Approve, reject, reopen and cancel purchase orders |
| `goods_receipts.read` | Receiving | View goods receiving notes |
| `goods_receipts.manage` | Receiving | Record deliveries: create, edit and submit GRNs |
| `goods_receipts.verify` | Receiving | Verify, return and reverse GRNs (updates PO received totals) |
| `goods_receipts.approve_over_receipt` | Receiving | Authorize receiving more than the remaining ordered quantity |
| `quality.read` | Quality | View quality inspections |
| `quality.inspect` | Quality | Record and complete quality inspections (creates batches) |
| `batches.read` | Inventory | View batches, traceability and print batch labels |
| `putaway.manage` | Inventory | Put away batches into bins and quarantine locations |
| `inventory.read` | Inventory | View stock balances, movements and quarantine stock |
| `transfers.request` | Stock control | Request stock transfers |
| `transfers.approve` | Stock control | Approve or reject stock transfers |
| `transfers.complete` | Stock control | Dispatch, receive and complete approved transfers |
| `adjustments.request` | Stock control | Request stock adjustments |
| `adjustments.approve` | Stock control | Approve or reject stock adjustments |
| `adjustments.apply` | Stock control | Apply approved stock adjustments to the ledger |
| `stock_counts.create` | Stock control | Create stock counts and record physical quantities |
| `stock_counts.review` | Stock control | Review stock counts and approve variances |
| `wastage.record` | Stock control | Record wastage and spoilage |
| `wastage.approve` | Stock control | Approve or reject wastage records |
| `wastage.apply` | Stock control | Apply approved wastage to the ledger |
| `sales_orders.read` | Sales | View sales orders |
| `sales_orders.create` | Sales | Create sales orders |
| `sales_orders.edit` | Sales | Edit draft sales orders |
| `sales_orders.submit` | Sales | Submit sales orders for confirmation |
| `sales_orders.confirm` | Sales | Confirm, cancel and short-close sales orders |
| `stock.availability` | Sales | Check saleable stock availability |
| `stock.allocate` | Sales | Allocate (reserve) stock to confirmed orders (FEFO/FIFO) |
| `reservations.release` | Sales | Release stock reservations |
| `picking.read` | Picking & dispatch | View picking tasks |
| `picking.assign` | Picking & dispatch | Generate picking tasks and assign pickers |
| `picking.complete` | Picking & dispatch | Scan, pick, report exceptions and complete picking |
| `picking.exceptions` | Picking & dispatch | Review and resolve picking exceptions |
| `dispatch.create` | Picking & dispatch | Prepare dispatches from picked stock |
| `dispatch.confirm` | Picking & dispatch | Confirm dispatches (deducts stock) |
| `traceability.read` | Sales | View customer forward traceability |
| `dashboard.read` | Insight | View the operational dashboard |
| `analytics.read` | Insight | View inventory analytics, aging, expiry monitoring and valuation |
| `reports.read` | Insight | View operational reports |
| `reports.export` | Insight | Export reports to CSV and PDF |
| `alerts.read` | Insight | View alerts |
| `alerts.manage` | Insight | Acknowledge, resolve and re-evaluate alerts |
| `alerts.dismiss` | Insight | Dismiss alerts |
| `alerts.configure` | Insight | Configure alert rules and thresholds |
| `offline.use` | Offline | Register this device, work offline and synchronize queued work |
| `sync.review` | Offline | Review synchronization history and resolve sync conflicts |
| `devices.manage` | Offline | Rename and deactivate registered devices |
| `stock.receive` | Stock | Receive stock into new batches (Stock In) |
| `stock.issue` | Stock | Issue stock first-in, first-out (Stock Out) |

## 4.6 How roles are stored, assigned and checked

**Storage.** `roles` (code, name, description, `is_system`), `permissions` (code, category, description), `role_permissions` (role_id, permission_id; composite primary key, both `ON DELETE CASCADE`), and `users.role_id`. Warehouse scope: `users.all_warehouses` and `user_warehouses` (user_id, warehouse_id).

**Assignment.** Roles are assigned when a user is created or edited (`POST /api/v1/users`, `PATCH /api/v1/users/{id}`; Settings → Users). The guards in `services/users.py` apply:

- nobody can grant a role that holds permissions they do not hold themselves;
- only a Super Admin can create, edit or reset a Super Admin;
- users cannot change their own role, warehouses or active status;
- "All warehouses" can only be granted by someone who has it;
- warehouse assignments are limited to warehouses the acting user can access, and assignments outside the actor's scope are preserved, not silently removed;
- the last active Super Admin cannot be deactivated or demoted.

Role definitions (`services/roles.py`): Super Admin is locked; built-in (`is_system`) roles cannot be deleted; a role still assigned to users cannot be deleted; nobody can grant or modify permissions they do not hold; the code `SUPER_ADMIN` is reserved.

**Checking, step by step** (`app/api/deps.py`, `services/auth.py`):

```mermaid
flowchart TD
  A["Request with Authorization: Bearer JWT"] --> B{"Token present?"}
  B -- no --> E401["401 Not signed in."]
  B -- yes --> C{"JWT valid?<br/>signature, exp, iss, aud, typ=access"}
  C -- no --> E401b["401 Session expired. Please sign in again."]
  C -- yes --> D{"Session family alive?<br/>auth_sessions: not revoked, not expired"}
  D -- no --> E401b
  D -- yes --> F{"User exists and is active?"}
  F -- no --> E401b
  F -- yes --> G["build_actor: permissions from role<br/>(all for SUPER_ADMIN), warehouse scope"]
  G --> H{"require(...): has ALL listed permissions?"}
  H -- no --> E403["403 You do not have permission to perform this action."]
  H -- yes --> I["Service: warehouse scope and ownership checks<br/>e.g. can_access_warehouse, cannot approve own PO"]
  I -- refused --> E403b["403 / 404 / 422 with a specific message"]
  I -- ok --> OK["Business logic"]
```

- **Static checks** happen in the router dependency `require(*permissions)`: the user must hold **all** listed permissions.
- **Dynamic checks** happen in services where the rule depends on the data, for example: only the requester (`transfers.request`) or an approver (`transfers.approve`) may cancel a transfer; a purchase order cannot be approved by the user who created it; an approved PO can only be cancelled by an approver; data outside the user's warehouses is treated as not found.
- **Effect of a change** is immediate: permissions are loaded from the database on every request, so a changed role or a deactivated user takes effect on the next request (a deactivated user's sessions are also refused by `load_actor`).

## 4.7 What happens on unauthorized access

| Situation | Server response | What the user sees |
|---|---|---|
| No token / expired token | `401 {"detail": "Not signed in." \| "Session expired. Please sign in again.", "code": "unauthorized"}` with `WWW-Authenticate: Bearer` | The client tries one silent refresh; if that is rejected, the session is cleared and the router sends the user to `/login`, remembering the page. |
| Signed in, permission missing | `403 {"detail": "You do not have permission to perform this action.", "code": "forbidden"}`; logged as `permission_denied` | Pages check `can(...)` first and show "You do not have access to this page" (Figure 4.2); buttons for forbidden actions are hidden. |
| Data outside the user's warehouses | Usually `404 Not found` (existence is not revealed) or a `403/422` with a specific reason | An error message. |
| Navigating to an unknown address | — | `NotFoundPage`. |

<div class="shot"><img src="documentation-assets/screenshots/role-sales-users-denied.png" alt="Access denied"><div class="cap">Figure 4.2 – A Sales Staff user opening Settings → Users: the page itself checks the permission and shows the access-denied panel. The API would also refuse the request (403).</div></div>

**Frontend, backend, or both?** Both, with different purposes:

- **Backend (authoritative):** every endpoint enforces permissions; services enforce warehouse scope and data-dependent rules. This is the real security boundary.
- **Frontend (usability):** `AuthProvider.can(permission)` reads the permission list returned by `/auth/login` and `/auth/refresh`; the sidebar (`visibleItems`) and pages hide what the user cannot do. The code comments state this explicitly: "Permission needed to see the item (UI only; the API enforces access)."

# Chapter 5 – Authentication and Authorization Flow

## 5.1 Summary of the mechanism

| Aspect | Implementation | Code |
|---|---|---|
| Registration | **Not implemented.** There is no sign-up endpoint; accounts are created by administrators (Settings → Users / `POST /users`) or by the `create-superadmin` CLI command. | `services/users.py`, `app/cli.py` |
| Login | E-mail + password → access token (JSON) + refresh token (HttpOnly cookie) | `POST /api/v1/auth/login`, `services/auth.py::login` |
| Password hashing | **Argon2id** (`argon2-cffi` `PasswordHasher`, RFC 9106 low-memory profile); hashes are upgraded on login when parameters change (`password_needs_rehash`) | `core/security.py` |
| Timing safety | Unknown e-mails are verified against a dummy hash, so response time does not reveal whether an account exists; the message is always "Invalid email or password." | `verify_password`, `_DUMMY_HASH` |
| Account lockout | After `LOGIN_MAX_FAILED_ATTEMPTS` (default 5) wrong passwords the account is locked for `LOGIN_LOCKOUT_MINUTES` (default 15) | `services/auth.py::login` |
| Rate limiting | Per client address: `LOGIN_RATE_LIMIT_PER_MINUTE` (30) on login, `REFRESH_RATE_LIMIT_PER_MINUTE` (60) on refresh; sliding one-minute window in memory; `429` with `Retry-After` | `core/ratelimit.py` |
| Access token | JWT, **HS256**, signed with `JWT_SECRET` (≥ 32 characters); claims `sub` (user id), `sid` (session family), `typ=access`, `iss=invtrack`, `aud=invtrack-api`, `iat`, `nbf`, `exp`, `jti`; lifetime `ACCESS_TOKEN_MINUTES` (default **15**) | `core/security.py` |
| Refresh token | Opaque random token (`secrets.token_urlsafe(48)`); only its **SHA-256** is stored (`auth_sessions.refresh_token_hash`); lifetime `REFRESH_TOKEN_DAYS` (default **14**) | `core/security.py`, `models/identity.py::AuthSession` |
| Token storage (browser) | Access token **in memory only** (module variable); refresh token in cookie `invtrack_refresh`: `HttpOnly`, `SameSite=Strict`, `Path=/api/v1/auth`, `Secure` unless `REFRESH_COOKIE_SECURE=false` (plain-http localhost) | `lib/auth/token.ts`, `routers/auth.py` |
| Rotation | Every refresh issues a new refresh token and revokes the old one (`revoked_reason='rotated'`, `replaced_by_id`) within the same session family | `services/auth.py::refresh` |
| Reuse detection | Presenting an already-rotated token more than 20 s after rotation (`ROTATION_GRACE`) revokes the **whole family** and writes a `TOKEN_REUSE_DETECTED` audit entry | `services/auth.py::refresh` |
| Logout | Revokes the session family (from the cookie, or from the access token's `sid`) and clears the cookie; effective immediately because every request checks that the family is alive | `POST /api/v1/auth/logout` |
| Password change | Requires the current password; new one must differ and pass the policy; **all other sessions are revoked** | `POST /api/v1/auth/change-password` |
| Password policy | Length `PASSWORD_MIN_LENGTH` (default 10) to 128; must contain letters and digits; must not equal the e-mail | `validate_password_policy` |
| Admin password reset | `PUT /api/v1/users/{id}/password` (`users.manage`), subject to the user-management guards | `services/users.py::reset_password` |
| Password reset by e-mail, e-mail verification, MFA | **Not implemented** (no e-mail integration exists) | — |
| Audit | `LOGIN`, `LOGIN_FAILED` (with reason), `LOGOUT`, `TOKEN_REUSE_DETECTED`, `PASSWORD_CHANGED` entries in `audit_logs` | `services/audit.py` |

## 5.2 Login flow

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant LP as LoginPage.tsx
  participant AP as AuthProvider
  participant API as POST /auth/login
  participant SV as services/auth.login
  participant DB as PostgreSQL
  U->>LP: e-mail + password, Sign in
  LP->>AP: login(email, password)
  AP->>API: JSON body (rate limited per client)
  API->>SV: login(db, email, password, meta)
  SV->>DB: SELECT user WHERE email (FOR UPDATE)
  alt locked
    SV->>DB: audit LOGIN_FAILED (locked)
    SV-->>API: 401 "Account temporarily locked…"
  else wrong password / unknown e-mail
    SV->>DB: failed_login_count + 1 (lock at 5), audit LOGIN_FAILED
    SV-->>API: 401 "Invalid email or password."
  else inactive
    SV-->>API: 401 "This account is deactivated…"
  else success
    SV->>DB: reset counters, last_login_at, rehash if needed
    SV->>DB: INSERT auth_sessions (new family, SHA-256 of refresh token)
    SV->>DB: audit LOGIN, COMMIT
    SV-->>API: tokens
    API-->>AP: 200 {access_token, expires_in, user{…permissions}}<br/>Set-Cookie: invtrack_refresh (HttpOnly)
    AP->>AP: setSession() → token in memory, user + permissions in context
    AP-->>LP: navigate to the page the user wanted
  end
```

A real login response (token redacted) from the demo instance:

<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/auth/login</span><span class="ex-status s2">200</span></div>

Request body:

```json
{
  "email": "demo.admin@invtrack.local",
  "password": "<redacted>"
}
```

Response:

```json
{
  "access_token": "<redacted>",
  "token_type": "bearer",
  "expires_in": 900,
  "user": {
    "id": "d0524a77-7162-4f77-8d05-af5d53a6182f",
    "email": "demo.admin@invtrack.local",
    "full_name": "Demo Admin",
    "role": {
      "id": "96ec14e3-579a-467d-b219-a6ee0215db1f",
      "code": "SUPER_ADMIN",
      "name": "Super Admin"
    },
    "permissions": [
      "adjustments.apply",
      "adjustments.approve",
      "adjustments.request",
      "… 1 more"
    ],
    "all_warehouses": true,
    "warehouses": [],
    "last_login_at": "2026-12-15T21:04:18.332395Z"
  }
}
```

Response header:

```text
Set-Cookie: invtrack_refresh=<redacted>; HttpOnly; Path=/api/v1/auth; SameSite=strict; Max-Age=1209600
```

</div>


## 5.3 Every later request, token expiry and refresh

```mermaid
sequenceDiagram
  autonumber
  participant P as Page
  participant C as client.ts request()
  participant API as API
  P->>C: api.get('/stock/dashboard')
  C->>API: GET with Bearer access token
  alt token valid and session alive
    API-->>C: 200 data
  else 401 (access token expired after 15 min)
    API-->>C: 401
    C->>C: restoreSession(): one refresh at a time<br/>(Web Locks API across tabs)
    C->>API: POST /auth/refresh (cookie sent automatically)
    alt refresh ok
      API-->>C: 200 new access token + rotated cookie
      C->>API: retry the original request (same Idempotency-Key)
      API-->>C: 200 data
    else refresh rejected (401)
      C->>C: setSession(null) → RequireAuth redirects to /login
    else server unreachable (network error, 502/503/504)
      C->>C: keep the session ("unreachable"), show the error
    end
  end
```

- **Page reload:** the access token is lost (it is only in memory). On start, `AuthProvider` calls `restoreSession()` → `POST /auth/refresh`; the HttpOnly cookie restores the session silently. If the server cannot be reached, the app can resume the **last signed-in user in offline mode** from the cached public profile (name, role, permissions) kept in IndexedDB by `lib/offline/device`.
- **Several tabs:** refreshes are serialized with `navigator.locks` so two tabs do not rotate the same token at once; a 20-second grace window tolerates the remaining races.
- **Database outages:** the server answers `503 database_unavailable` (handler in `app/core/handlers.py`), which the client treats as "unreachable", so a short outage does not sign the user out (Chapter 13).

## 5.4 Backend authentication dependencies

| Dependency (`app/api/deps.py`) | Used for | Behaviour |
|---|---|---|
| `get_actor` / `CurrentActor` | Every protected endpoint | Bearer token → `decode_access_token` → `load_actor` (session family alive, user active) → `Actor` |
| `require(*P)` | Read endpoints | `Actor` must hold all permissions, else `403` |
| `writer(*P)` | Write endpoints | `require` + mandatory `Idempotency-Key` + request fingerprint → `WriteContext` |
| `optional_claims` | `POST /auth/logout` | Accepts a valid token if present, never fails |
| `refresh_limit`, `login_limit` | `/auth/refresh`, `/auth/login` | Rate limiting per client address |
| `get_request_meta` | Audit | Request id, client IP (validated), user agent |

## 5.5 Protected routes in the frontend

- `RequireAuth` (`src/components/RequireAuth.tsx`) wraps every page except `/login`. While the session is restored it shows "Restoring session…"; anonymous users are redirected to `/login` with `state.from` so they return to the same page after signing in.
- Pages check permissions with `useAuth().can(...)` and render an `AccessDenied` panel when a permission is missing (Figure 4.2).
- The user menu (`UserMenu.tsx`) offers *Change password* (`ChangePasswordDialog.tsx`) and *Sign out*.

<div class="shot"><img src="documentation-assets/screenshots/login.png" alt="Login page"><div class="cap">Figure 5.1 – The sign-in page (<code>src/features/auth/LoginPage.tsx</code>).</div></div>

# Chapter 6 – Application Modules

The current user interface has **nine modules** (the sidebar sections) plus sign-in and the shared product picker. The backend additionally contains **fourteen earlier modules** that are implemented, permission-protected and tested, but not routed in the current UI (section 6.12). In total **25 modules** are documented in this chapter.

Each module below lists: purpose, users, frontend route and source, backend endpoints, tables, operations, validation, business rules, dependencies and the working flow. Endpoint paths are relative to `/api/v1`.

## 6.1 Authentication (sign-in, session, password)

| Item | Details |
|---|---|
| Purpose | Identify the user and keep them signed in safely |
| Users | Everyone |
| Frontend | `/login` → `src/features/auth/LoginPage.tsx`; session logic `src/lib/auth/AuthProvider.tsx`, `token.ts`; `UserMenu.tsx`, `ChangePasswordDialog.tsx` |
| Endpoints | `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `GET /auth/me`, `POST /auth/change-password` |
| Tables | `users`, `auth_sessions`, `roles`, `role_permissions`, `permissions`, `audit_logs` |
| Operations | Create session (login), rotate (refresh), revoke (logout), read own profile, update own password |
| Validation | E-mail format and length; password policy (10–128 characters, letters and digits, not equal to e-mail) |
| Business rules | Lockout after 5 failures for 15 minutes; rate limits; refresh-token rotation with reuse detection; logout immediate; password change revokes other sessions |
| Flow | See Chapter 5 |

## 6.2 Dashboard

| Item | Details |
|---|---|
| Purpose | "Stock at a glance": the home page |
| Users | `dashboard.read` (all six roles) |
| Frontend | `/` → `src/features/simple/dashboard.tsx` (`SimpleDashboardPage`), chart `stock-charts.tsx` |
| Endpoints | `GET /stock/dashboard` (figures, low-stock list, recent receipts/issues, pending POs); `GET /stock/analytics/movements?bucket=day\|week\|month` (chart) |
| Tables (read-only) | `products`, `inventory_balances`, `batches`, `inventory_movements`, `stock_receipts`, `stock_issues`, `alerts`, `purchase_orders` |
| Operations | Read only |
| Business rules | One shared definition of stock (`services/stock_insight.py`): *on hand* = sum of balances outside quarantine; *available* = on hand − reserved; *value* = on hand × the batch's purchase cost (unpriced batches are not valued). Only the user's warehouses are counted. |
| Main figures | Active products, stock on hand, available stock, stock value (Rs.), low-stock products, out of stock, active batches, active alerts, Stock In / Stock Out / movements in the last 30 days, pending purchase orders; chart of Stock In vs Stock Out per day/week/month |

<div class="shot"><img src="documentation-assets/screenshots/dashboard-full.png" alt="Dashboard full"><div class="cap">Figure 6.1 – Dashboard (full page).</div></div>

## 6.3 Scan Product

Covered in depth in Chapter 8. Summary:

| Item | Details |
|---|---|
| Purpose | Find a product instantly by its barcode or product code |
| Users | `products.read` (all six roles) |
| Frontend | `/scan` → `src/features/simple/scan.tsx` (`ScanPage`), `camera-scanner.tsx` (`useCameraScanner`), `src/lib/scanner/*` |
| Endpoint | `GET /stock/lookup?code=…` (read-only) |
| Tables | `product_barcodes`, `products`, `inventory_balances` |
| Result | Opens `/products/{id}` with a "Found by … " banner; unknown codes show "Product not found" |

## 6.4 Products & Stock

| Item | Details |
|---|---|
| Purpose | Maintain the product catalogue and see current stock per product |
| Users | View: `products.read`; create/edit/deactivate, barcodes, photo: `products.manage` (Super Admin, Admin) |
| Frontend | `/products` → `ProductsPage`, `/products/:id` → `ProductDetailPage` (`src/features/simple/products.tsx`); photo and barcodes `product-media.tsx`; price warning `price-warning.tsx` |
| Endpoints | `GET/POST /products`, `GET/PATCH /products/{id}`, `GET /stock/levels`, `GET /stock/products/{id}`, `GET /product-barcodes/check`, `PUT/DELETE/GET /products/{id}/image`, categories `GET/POST /product-categories`, `PATCH /product-categories/{id}` |
| Tables | `products`, `product_barcodes`, `product_categories`, `supplier_prices`, `price_decisions`, `audit_logs`; photos in the media store |
| Create / Read / Update / Delete | Create, read, update; **no hard delete**: products are deactivated (`is_active=false`) so history stays intact |

**Fields of the product form** (`ProductCreate` / `ProductUpdate`, `app/schemas/master.py`): product code `sku` (unique, upper-case, cannot be changed later), name, unit (`pcs`, `box`, `kg`…, stored lower-case), minimum stock (`min_stock_level`, 0 = no alert), reorder quantity (`reorder_qty`), category, description, barcodes (list), preferred dealer (`preferred_supplier_id`), active flag. The simplified UI creates **counted** products (`track_crates=true`, `track_weight=false`); quantities are whole units stored in the ledger's integer column.

**Validation and rules**

- **Barcodes** (`services/product_barcodes.py`, `schemas/common.py::_barcode`): 1–64 printable characters without spaces; an all-digit code of 8, 12 or 13 digits must have a **valid GS1 check digit** ("The check digit of this 13-digit barcode is wrong…"); a product can have several barcodes; each active barcode belongs to **exactly one** product, and registering one that another product has is refused with that product's name; equivalent GS1 forms (UPC-A = EAN-13 with a leading 0, UPC-E ↔ UPC-A) count as the same barcode. The form checks availability as you type via `GET /product-barcodes/check`.
- **Photo** (`services/product_images.py`): sent as the raw request body (`image/jpeg`, `image/png` or `image/webp`), max `PRODUCT_IMAGE_MAX_BYTES` (default 5 MB; 413 if larger, 415 if another type), at least 32 px per side and at most 50 megapixels; decoded and **re-encoded** with Pillow (camera rotation applied, EXIF metadata such as GPS location removed), stored as a JPEG of at most 1600 px plus a 320 px thumbnail under a new random key; old files are deleted only after the database change commits.
- **Optimistic locking**: edits send the `version` they loaded; a stale edit gets `409`.
- **Low-stock re-evaluation**: saving a product re-checks its low-stock alert (its minimum may have changed).
- **Audit**: create, update and deactivate are written to `audit_logs` with before/after values (a no-op update writes nothing).

**Product detail page actions** (traced in `products.tsx`): *Stock In* / *Stock Out* buttons (shown with `stock.receive` / `stock.issue`) open the Stock In/Out page with the product pre-selected; *Deactivate*/*Activate* and *Edit* (with `products.manage`); *Scan another product* after a scan; the **Preferred dealer** card shows the dealer, the price warning when that dealer's price went up, alternatives (cheaper active dealers) and buttons to accept/reject the increase or to create a purchase order (opens `/purchase-orders/new` pre-filled).

<div class="shot"><img src="documentation-assets/screenshots/products.png" alt="Products"><div class="cap">Figure 6.2 – Products & Stock list with current stock and status.</div></div>

<div class="shot"><img src="documentation-assets/screenshots/product-detail-full.png" alt="Product detail"><div class="cap">Figure 6.3 – Product details: barcodes, preferred dealer and the price-increase warning (dealer raised the price from Rs. 12.50 to Rs. 14.10).</div></div>

## 6.5 Stock In / Out

| Item | Details |
|---|---|
| Purpose | Receive stock into new batches, issue stock oldest-first, and see every movement |
| Users | View history and batches: `inventory.read`; Stock In: `stock.receive`; Stock Out: `stock.issue` |
| Frontend | `/stock?tab=in\|out\|history\|batches` → `src/features/simple/stock.tsx` (`StockPage`), product picker `product-picker.tsx` |
| Endpoints | `POST /stock/receipts`, `GET /stock/receipts`, `GET /stock/receipts/{id}`, `GET /stock/receipts/purchase-orders`; `GET /stock/issues/preview`, `POST /stock/issues`, `GET /stock/issues`, `GET /stock/issues/{id}`; `GET /stock/movements`, `GET /stock/movements/actors`; `GET /stock/batches`, `GET /stock/batches/{id}`; `GET /stock/warehouses`, `GET /stock/dealers` |
| Tables | `stock_receipts`, `stock_issues`, `batches`, `inventory_balances`, `inventory_movements`, `warehouse_locations`, `document_sequences`, `audit_logs`, `alerts`, `alert_events`, `idempotency_records` |
| Operations | Create receipts and issues; read history; **never edit or delete**: "History is never edited: corrections are new movements." |

**Stock In** (`services/stock_moves.py::stock_in`), fields: product, dealer, warehouse (omitted when the user can see only one), bin (default: the warehouse's first active bin), quantity (whole number 1–10,000,000), unit cost (> 0), received date, optional purchase-order link, lot number, manufacturing date, expiry date, reference (delivery note/invoice) and notes.

1. Validate quantity and cost; the product must be active and counted; lock the product's stock (`pg_advisory_xact_lock`).
2. The dealer must exist and be active. Dates: the received date cannot be in the future or more than a year ago; manufacturing date not after the received date; expiry not before manufacturing.
3. If a purchase order is linked: it must be `APPROVED` or `PARTIALLY_RECEIVED`, order this product, and belong to the same dealer and warehouse.
4. Resolve the warehouse (user must have access) and the receiving bin.
5. Take the next number `RCV-YYYY-NNNNN` (`document_sequences`, row-locked).
6. Create a **new batch** (batch code = receipt number, status `PUT_AWAY`, `unit_price` = cost, `received_date`, expiry → `supplier_best_before`).
7. Create the `stock_receipts` document (UNIQUE `batch_id`, UNIQUE `idempotency_key`).
8. `InventoryService.stock_in` appends one `STOCK_IN` ledger row and creates the balance.
9. Audit `RECEIVE`; re-evaluate the product's low-stock alert; commit.

**Stock Out** (`services/stock_moves.py::stock_out`), fields: product, warehouse, quantity, reason (`GENERAL`, `INTERNAL_USE`, `DAMAGED`, `EXPIRED`, `OTHER` – "Other" requires remarks), reference ("issued to"), remarks.

1. *Preview first*: `GET /stock/issues/preview` returns the batches FIFO would use ("Batches that will be used"), whether stock is sufficient and whether expired stock would be issued. The user must review and confirm (Figure 6.5).
2. On confirm: validate; lock the product; compute available = sum of free quantities in FIFO slots; if insufficient → `422 "Not enough stock of … Nothing was issued."`.
3. Create the `stock_issues` document (`ISS-YYYY-NNNNN`).
4. `InventoryService.issue_fifo` takes from the oldest batches first (received date, then receiving time, creation time, batch code, id; within a batch bins by code), one `STOCK_OUT` row per batch/bin, re-checking each balance **under row lock** so stock can never go negative or be issued twice.
5. Audit `ISSUE` (with the batches used); re-evaluate low stock; commit.

**FIFO, not FEFO:** expired stock is *not* skipped; the preview warns about it instead (comment in `inventory.fifo_slots`).

<div class="shot"><img src="documentation-assets/screenshots/stock-in-prefilled.png" alt="Stock In form"><div class="cap">Figure 6.4 – Stock In form, opened from a product page (product pre-selected).</div></div>

<div class="shot"><img src="documentation-assets/screenshots/stock-out-confirm.png" alt="Stock Out confirmation"><div class="cap">Figure 6.5 – Stock Out confirmation: 150 pcs are taken from the oldest batch (RCV-2026-00002, received 07 Dec, fully used) and then from the next one (RCV-2026-00003).</div></div>

<div class="shot"><img src="documentation-assets/screenshots/stock-history.png" alt="Movement history"><div class="cap">Figure 6.6 – Movement History: the append-only ledger with filters.</div></div>

<div class="shot"><img src="documentation-assets/screenshots/stock-batches.png" alt="Batches"><div class="cap">Figure 6.7 – Batches in FIFO order with remaining quantity.</div></div>

## 6.6 Dealers (suppliers) and prices

| Item | Details |
|---|---|
| Purpose | Maintain dealers, record their prices, compare and choose the cheapest active dealer |
| Users | View: `suppliers.read`; create/edit dealers and record prices: `suppliers.manage`; decide on a price increase: `purchase_orders.manage` |
| Frontend | `/dealers` → `DealersPage`, `/dealers/:id` → `DealerDetailPage` (`src/features/simple/dealers.tsx`), prices `prices.tsx`, `price-warning.tsx` |
| Endpoints | `GET/POST /suppliers`, `GET/PATCH /suppliers/{id}`; `GET/POST /supplier-prices`, `GET /supplier-prices/current`, `GET /supplier-prices/review`, `GET/POST /supplier-prices/decisions` |
| Tables | `suppliers`, `supplier_prices`, `price_decisions`, `products`, `audit_logs` |
| Operations | Create/read/update dealers (deactivate instead of delete); **append-only** prices (never edited or deleted) |
| Validation | Code (upper-case, unique), name, contact person, phone (`^[0-9+()\-.\s]{3,40}$`), e-mail, address; price > 0 |

**Business rules** (`services/supplier_prices.py`, `services/price_review.py`):

- A dealer "supplies" a product once at least one price is recorded for the pair. The latest row is the current price, the row before it is the previous price.
- Comparison ("lowest") only considers **active** dealers.
- **Price warning:** a dealer's latest price is compared with its **last accepted price** (baseline). A price at or below the baseline is accepted implicitly; a higher price is an **increase** that must be **accepted** (it becomes the new baseline) or **rejected** (`price_decisions`, one decision per price-change event).
- **Purchase-order guard** (`check_po_line`): ordering from the preferred dealer above the last accepted price while an increase is **undecided** is refused; ordering above it after the increase was **rejected** requires the explicit `confirm_price_override` flag, which is audited.

<div class="shot"><img src="documentation-assets/screenshots/dealers.png" alt="Dealers"><div class="cap">Figure 6.8 – Dealers list.</div></div>

<div class="shot"><img src="documentation-assets/screenshots/dealer-detail.png" alt="Dealer detail"><div class="cap">Figure 6.9 – Dealer details with the products it supplies and its current prices.</div></div>

## 6.7 Purchase Orders

| Item | Details |
|---|---|
| Purpose | Order goods from dealers with an approval step |
| Users | View: `purchase_orders.read`; create/edit/submit/cancel drafts: `purchase_orders.manage`; approve/reject/reopen and cancel approved: `purchase_orders.approve` |
| Frontend | `/purchase-orders` (`PurchaseOrderListPage`), `/purchase-orders/approvals` (approval queue), `/purchase-orders/new` and `/:id/edit` (`PurchaseOrderFormPage`), `/purchase-orders/:id` (`PurchaseOrderDetailPage`) – `src/features/procurement/po-*.tsx` |
| Endpoints | `GET/POST /purchase-orders`, `GET/PUT /purchase-orders/{id}`, `POST /purchase-orders/{id}/submit\|approve\|reject\|reopen\|cancel` (+ `GET /purchase-orders/receivable` of the GRN workflow) |
| Tables | `purchase_orders`, `purchase_order_items`, `suppliers`, `warehouses`, `products`, `supplier_prices`, `document_sequences`, `audit_logs` |
| Operations | Create, read, update (drafts only), state changes; no delete (cancel instead) |
| Validation | 1–200 lines; per line: product, quantity (1–1,000,000), unit price, optional reference price; dates |

**Lifecycle** (`services/procurement.py`):

```mermaid
stateDiagram-v2
  [*] --> DRAFT: create (purchase_orders.manage)
  DRAFT --> DRAFT: edit (PUT, version)
  DRAFT --> PENDING_APPROVAL: submit (≥ 1 line)
  PENDING_APPROVAL --> APPROVED: approve (purchase_orders.approve, not the creator)
  PENDING_APPROVAL --> DRAFT: reject (reason)
  APPROVED --> DRAFT: reopen (reason, approver, no active GRN)
  APPROVED --> PARTIALLY_RECEIVED: verified GRN (earlier workflow)
  PARTIALLY_RECEIVED --> FULLY_RECEIVED: verified GRN
  DRAFT --> CANCELLED: cancel
  PENDING_APPROVAL --> CANCELLED: cancel
  APPROVED --> CANCELLED: cancel (approver only)
  PARTIALLY_RECEIVED --> CANCELLED: cancel (approver only)
```

- **Segregation of duties:** "You cannot approve a purchase order you created. Ask another approver."
- Numbers `PO-YYYY-NNNNN`. The UI note: "A draft is never sent until you approve it." (InvTrack does not e-mail POs; *Not verified in codebase*: any sending mechanism – none exists.)
- A **Stock In** can be linked to an approved PO line (`GET /stock/receipts/purchase-orders`); the PO itself is not changed by the simplified Stock In ("the order is not changed"), and the *Purchase orders* report compares ordered vs received through Stock In.
- POs can be **pre-filled** from a reorder suggestion or a price warning (`navigate('/purchase-orders/new', { state: { prefill } })`).

<div class="shot"><img src="documentation-assets/screenshots/po-list.png" alt="PO list"><div class="cap">Figure 6.10 – Purchase orders list (statuses Draft, Pending approval, Approved).</div></div>

<div class="shot"><img src="documentation-assets/screenshots/po-detail.png" alt="PO detail"><div class="cap">Figure 6.11 – Purchase order details with its history of state changes.</div></div>

## 6.8 Alerts (low stock and reorder suggestions)

| Item | Details |
|---|---|
| Purpose | Warn when a product is at or below its minimum and suggest what to reorder |
| Users | `alerts.read` (all roles), which also allows *Refresh* |
| Frontend | `/alerts` → `src/features/simple/alerts.tsx` |
| Endpoints | `GET /stock/alerts?status=active\|resolved`, `POST /stock/alerts/refresh`, `GET /stock/reorder-suggestions`, `GET /alerts/{id}` (history) |
| Tables | `alerts`, `alert_events`, `products`, `inventory_balances`, `supplier_prices` |
| Operations | Raise / refresh / auto-resolve alerts (system); read |

**Rules** (`services/low_stock.py`): an alert of type `LOW_STOCK` exists for a product while *available ≤ min_stock_level* (only products with a minimum above 0). A partial UNIQUE index allows **one open alert per product**. Alerts are re-evaluated after every Stock In/Out of the product (same transaction), after product edits, and on *Refresh* (all products). When stock is replenished the alert is **auto-resolved** (`AUTO_RESOLVED` event); a later shortage raises a new alert. Reorder suggestions list low products, most urgent first, with the suggested quantity (`reorder_qty`) and the dealer to reorder from (preferred dealer, otherwise the cheapest active one); "Create purchase order" opens a pre-filled PO form.

There is **no background scheduler**: alerts change only through these triggers (and the earlier rule engine's `POST /alerts/evaluate` or the CLI command `evaluate-alerts`).

<div class="shot"><img src="documentation-assets/screenshots/alerts-full.png" alt="Alerts"><div class="cap">Figure 6.12 – Alerts page: active low-stock alerts and reorder suggestions.</div></div>

## 6.9 Reports and analytics

| Item | Details |
|---|---|
| Purpose | Stock reports with search, sorting, paging, totals and CSV/PDF export; analytics charts |
| Users | `reports.read`; export `reports.export`; per report extra permission (`inventory.read`, `suppliers.read`, `analytics.read`, `purchase_orders.read`) |
| Frontend | `/reports` (tabs *Reports* and *Analytics*), `/reports/:key` → `src/features/simple/reports.tsx` |
| Endpoints | `GET /reports?suite=simple`, `GET /reports/{key}`, `GET /reports/{key}/export?format=csv\|pdf`, `GET /stock/analytics/movements`, `GET /stock/analytics/inventory` |
| Tables (read-only) | `inventory_balances`, `batches`, `inventory_movements`, `stock_receipts`, `stock_issues`, `products`, `suppliers`, `supplier_prices`, `purchase_orders`, `purchase_order_items` |

The **12 reports** of the simplified suite (`services/reports_simple.py`, keys as used in URLs): `stock-summary` (Inventory summary), `product-inventory` (Product-wise inventory), `stock-in` (Stock In history), `stock-out` (Stock Out history), `stock-ledger` (Stock movements), `batch-aging` (Batch inventory and aging), `valuation` (Stock valuation), `low-stock` (Low-stock products), `reorder` (Reorder suggestions), `purchase-orders` (Purchase orders: ordered vs received), `dealer-purchases` (Dealer purchasing), `price-history` (Dealer price history).

Every report is **one SQL query**; the report engine (`services/reports.py`) applies search, sorting, pagination, totals and exports to that same query, "so an export always matches the screen". Exports are capped at `REPORT_EXPORT_MAX_ROWS` (default 10,000); PDFs are produced with ReportLab.

<div class="shot"><img src="documentation-assets/screenshots/reports.png" alt="Reports"><div class="cap">Figure 6.13 – Report catalogue.</div></div>

<div class="shot"><img src="documentation-assets/screenshots/reports-analytics-full.png" alt="Analytics"><div class="cap">Figure 6.14 – Analytics tab: stock movements over time, stock by product, batch aging and valuation.</div></div>

## 6.10 Settings (account, users, warehouses)

| Item | Details |
|---|---|
| Purpose | Personal settings and administration |
| Users | Account: everyone; Users: `users.read`/`users.manage`; Warehouses: `warehouses.read`/`warehouses.manage` |
| Frontend | `/settings` (`src/features/simple/settings.tsx`), `/settings/users` (`src/features/admin/users.tsx`), `/settings/warehouses` (`src/features/master/pages.tsx::WarehousesPage`) |
| Endpoints | `POST /auth/change-password`; `GET/POST /users`, `GET/PATCH /users/{id}`, `PUT /users/{id}/password`, `GET /roles`; `GET/POST /warehouses`, `GET/PATCH /warehouses/{id}`; locations `GET/POST /locations`, `GET/PATCH /locations/{id}` |
| Tables | `users`, `user_warehouses`, `roles`, `auth_sessions`, `warehouses`, `warehouse_locations`, `audit_logs` |
| Rules | User-management guards (Chapter 4.6). Warehouses are deactivated, not deleted. Locations form a tree ZONE → RACK → BIN (plus QUARANTINE), codes `^[A-Z0-9]{1,12}$`, `full_code` such as `A-01-01`. |

The theme (light/dark) is stored in the browser (`src/lib/theme.tsx`).

<div class="shot"><img src="documentation-assets/screenshots/users.png" alt="Users"><div class="cap">Figure 6.15 – Settings → Users (demo users with different roles and warehouse scope).</div></div>

## 6.11 Shared building blocks

| Block | File | Used by |
|---|---|---|
| Product picker (search by name/code/barcode, Enter = exact lookup, camera button) | `src/features/simple/product-picker.tsx` | Stock In/Out, purchase-order lines |
| Generic list / resource pages, data tables, form fields | `src/components/resource`, `src/components/data`, `src/components/forms` | Warehouses, users, lists |
| Backend health badge ("Connected") | `src/components/BackendStatus.tsx`, `src/lib/api/health.ts` | Header |
| Document numbers | `services/numbering.py` (`document_sequences`, row-locked per prefix and year) | PO, RCV, ISS, … |
| Audit | `services/audit.py::record` (same transaction, sensitive columns removed) | All writes |

## 6.12 Earlier warehouse modules (implemented, API only)

These modules are fully implemented in the backend (routers, services, tables, tests). Their screens exist in `frontend/src/features` but are **not routed**, so in the current product they are reachable only through the API (for example from `/api/docs`).

| Module | Purpose | Endpoints (count) | Main tables | Frontend source (unrouted) |
|---|---|---|---|---|
| Goods receipts (GRN) | Record deliveries against POs (crates/kg), verify, return, reverse; over-receipt approval | 9 | `goods_receipts`, `goods_receipt_items` | `features/procurement/grn-*.tsx` |
| Quality inspection | Inspect received goods, grade, accept/reject; creates batches | 9 | `quality_inspections`, `inspection_results`, `batches` | `features/quality/*` |
| Batches & labels | Batch list, traceability, PDF labels (100×60 mm) and SVG barcodes of batch codes | 5 | `batches` | `features/inventory/batches.tsx` |
| Putaway | Place batches into bins / quarantine | 1 (+ views) | `putaway_operations`, `putaway_lines` | `features/inventory/putaway.tsx` |
| Inventory views | Stock by location/batch, quarantine, movements | 5 | `inventory_balances`, `inventory_movements` | `features/inventory/*` |
| Transfers | Request → approve → dispatch/receive or complete | 11 | `stock_transfers` | `features/stock-control/transfers.tsx` |
| Adjustments | Request → approve → apply corrections | 9 | `stock_adjustments` | `features/stock-control/adjustments.tsx` |
| Stock counts | Count sheets, variance review, reconciliation | 9 | `stock_counts`, `stock_count_lines` | `features/stock-control/counts.tsx` |
| Wastage | Record → approve → apply spoilage | 9 | `wastage_records` | `features/stock-control/wastage.tsx` |
| Sales orders & allocation | Orders, confirmation, FEFO/FIFO reservation | 15 | `sales_orders`, `sales_order_lines`, `stock_reservations` | `features/sales/orders.tsx`, `allocation.tsx` |
| Picking & dispatch | Picking tasks, scan-to-pick, exceptions, dispatch confirmation | 20 | `picking_tasks`, `picking_task_lines`, `picking_exceptions`, `dispatches`, `dispatch_lines` | `features/sales/picking.tsx`, `dispatch.tsx` |
| Traceability | Batch → customers forward traceability | 2 | `dispatch_lines`, `batches` | `features/sales/trace.tsx` |
| Rule-based alerts, analytics, dashboard | Expiry, stock-level, wastage and workflow alerts with configurable rules; warehouse analytics | 17 (+ 3 report endpoints shared with the current UI) | `alerts`, `alert_rules`, `alert_evaluations`, `alert_events` | `features/insight/*`, `features/dashboard/*` |
| Offline sync & devices | Device registration, queued offline operations replayed through the same services, conflict review | 11 | `devices`, `sync_operations` | `features/offline/*` |
| Role editor & audit viewer | Create roles, edit permissions; browse audit log | 6 + 1 | `roles`, `role_permissions`, `audit_logs` | `features/admin/roles.tsx`, `audit.tsx` |

**Dependencies between modules (current UI)**

```mermaid
flowchart LR
  AUTH["Authentication"] --> ALL["every module"]
  PROD["Products & barcodes"] --> SCAN["Scan Product"]
  PROD --> STOCK["Stock In / Out"]
  DEAL["Dealers & prices"] --> STOCK
  DEAL --> PO["Purchase Orders"]
  PROD --> PO
  WH["Warehouses & bins (Settings)"] --> STOCK
  WH --> PO
  PO -. "optional link" .-> STOCK
  STOCK --> ALERT["Alerts"]
  PROD --> ALERT
  ALERT -- "create PO" --> PO
  DEAL -- "price warning" --> PO
  STOCK --> DASH["Dashboard"]
  STOCK --> REP["Reports & analytics"]
  PO --> REP
  DEAL --> REP
```

# Chapter 7 – Database Design and Entity Relationships

All numbers in this chapter were produced by loading the SQLAlchemy metadata of the backend (`app/models/*.py`, `Base.metadata`) and reading every table, column, constraint and index from it. The Alembic migrations in `backend/alembic/versions/` (13 revisions, `0001` baseline to `0013` RLS on newer tables) create exactly this schema; the test suite checks that the migrated database and the models do not drift apart.

## 7.1 Overview

| Item | Value | Source |
|---|---|---|
| Database engine | PostgreSQL 17 (Docker image `postgres:17-alpine` locally; Supabase PostgreSQL in the cloud setup) | `docker-compose.yml`, `README.md` |
| Schema | `invtrack` (all application tables; `MetaData(schema=…)`, ADR-013) | `app/db/base.py` |
| Application tables | **53** (54 including `alembic_version`) | metadata |
| Columns | 818 | metadata |
| Foreign keys | 235 (222 `RESTRICT`, 12 `CASCADE`, 1 `SET NULL`) | metadata |
| Check constraints | 159 | metadata |
| Unique constraints | 55, plus unique indexes | metadata |
| Indexes | 96 (6 of them partial, e.g. "only active rows") | metadata |
| ORM relationships | 72 | metadata |
| Primary keys | UUID on every table (`UUIDPrimaryKeyMixin`: generated by the server, or supplied by offline clients) | `app/db/base.py` |
| Timestamps | `timestamptz`, stored in UTC; the business day is computed in the configured business time zone (`business_today()`) | `app/core/time.py` |
| Concurrency control | optimistic `version` column on editable master data (sent back by the client, `409` on mismatch); row locks (`SELECT … FOR UPDATE`) and per-product advisory locks (`pg_advisory_xact_lock`) on stock writes | services |
| Row-Level Security | enabled on the tables, **no policies**; the backend connects as the table owner, so RLS blocks only direct access by other database roles (e.g. Supabase's public API roles) | migrations, Chapter 13 |

### Design principles visible in the schema

1. **Nothing is deleted that matters.** Master data has an `is_active` flag (deactivate, never delete). Business documents are cancelled or reversed, not deleted. `RESTRICT` on 222 of 235 foreign keys means a row that is still referenced cannot be removed.
2. **The stock ledger is the truth.** Every quantity change is a row in `inventory_movements`. The table is **append-only**: a database trigger (`reject_ledger_change`, migration `0004`) rejects `UPDATE`, `DELETE` and `TRUNCATE`. `inventory_balances` holds the current quantity per batch and bin and is updated in the same transaction as the ledger row.
3. **The audit trail is append-only too.** `audit_logs` is protected by the trigger `reject_audit_log_change` (migration `0002`).
4. **Every write is idempotent.** `idempotency_records` stores the result of each write request by its `Idempotency-Key`, so a retried request (double click, network retry, offline replay) returns the first result instead of writing twice.
5. **Constraints in the database, not only in code.** 159 check constraints guard quantities (`>= 0`), statuses (enumerated values), date order and similar rules, so even a bug in the application cannot store impossible values.

## 7.2 Relationships explained

### One-to-many (the normal case)

Almost every relationship is one-to-many: one **product** has many **batches**, one **batch** has many **movements**, one **purchase order** has many **items**, one **warehouse** has many **locations**, one **user** has many **sessions**, and so on. The "many" side holds the foreign key. The diagrams in section 7.4 show each of them with crow's-foot notation (`||--o{`).

### One-to-one

Seven foreign keys are also unique, which makes them one-to-one links:

| Table.column | Points to | Meaning |
|---|---|---|
| `stock_receipts.batch_id` | `batches` | every Stock In creates exactly one new batch |
| `batches.inspection_result_id` | `inspection_results` | (earlier workflow) a batch comes from one inspection result |
| `inventory_movements.putaway_line_id` | `putaway_lines` | (earlier workflow) one ledger row per putaway line |
| `dispatch_lines.movement_id` | `inventory_movements` | (earlier workflow) one ledger row per dispatched line |
| `stock_adjustments.movement_id` | `inventory_movements` | (earlier workflow) one ledger row per adjustment |
| `stock_adjustments.stock_count_line_id` | `stock_count_lines` | (earlier workflow) an adjustment produced by a count line |
| `wastage_records.movement_id` | `inventory_movements` | (earlier workflow) one ledger row per wastage record |

### Many-to-many (junction tables)

| Junction table | Connects | Purpose |
|---|---|---|
| `role_permissions` | `roles` ↔ `permissions` | which permissions a role grants (`ON DELETE CASCADE` on both sides) |
| `user_warehouses` | `users` ↔ `warehouses` | which warehouses a user may work in (warehouse scoping, `ON DELETE CASCADE`) |
| `supplier_prices` | `suppliers` ↔ `products` | price history of a product from a dealer (also behaves as an associative table with its own data) |

`product_barcodes` is one-to-many (a product can have several barcodes – EAN-13, UPC-A, …; an active barcode belongs to one product). A user has exactly **one role** (`users.role_id`, many-to-one), not several.

### Self-references

| Column | Meaning |
|---|---|
| `users.created_by` | the user who created this user |
| `auth_sessions.replaced_by_id` | the refresh-token rotation chain (`SET NULL` on delete) |
| `warehouse_locations.parent_id` | location tree: warehouse → zone → aisle → rack → bin |
| `goods_receipts.corrects_grn_id` | (earlier workflow) a correcting GRN |
| `inventory_movements.related_movement_id` | links paired ledger rows (e.g. the two sides of a transfer, a reversal) |

### Cascade and restrict behaviour

Only twelve foreign keys cascade, and all of them connect a document to its own lines or a junction row to its owner:

- `role_permissions` → `roles`, `permissions`; `user_warehouses` → `users`, `warehouses`; `auth_sessions` → `users`
- document lines → their header: `purchase_order_items` → `purchase_orders`, `goods_receipt_items` → `goods_receipts`, `inspection_results` → `quality_inspections`, `stock_count_lines` → `stock_counts`, `putaway_lines` → `putaway_operations`, `sales_order_lines` → `sales_orders`, `dispatch_lines` → `dispatches`

Everything else is `RESTRICT`. In practice the application never deletes these rows; it deactivates or cancels them.

### Created-by / updated-by columns

Most tables carry `created_by` (and many `updated_by`) foreign keys to `users`. They are left out of the ER diagrams below to keep them readable; the table reference in 7.5 lists them.

### Example: what one Stock In writes

The following sequence is implemented by `services/stock_moves.py::stock_in` and `services/inventory.py::stock_in` / `_post`. All of it happens in **one transaction**; if any step fails, nothing is written.

```mermaid
sequenceDiagram
  autonumber
  participant API as POST /stock/receipts
  participant S as stock_moves.stock_in
  participant DB as PostgreSQL (schema invtrack)
  API->>DB: idempotency_records – is this Idempotency-Key already done?
  S->>DB: pg_advisory_xact_lock(product) – serialize stock writes of this product
  S->>DB: read products, suppliers (active?), purchase_orders/items (if linked)
  S->>DB: document_sequences – next number RCV-YYYY-NNNNN
  S->>DB: INSERT batches (batch_code = receipt number)
  S->>DB: INSERT stock_receipts (quantity, unit_cost, dates, lot, reference)
  S->>DB: UPSERT + lock inventory_balances (batch, bin)
  S->>DB: INSERT inventory_movements (STOCK_IN, +quantity, balance after)
  S->>DB: INSERT audit_logs (action RECEIVE, before/after)
  S->>DB: low_stock.sync – raise/resolve rows in alerts
  API->>DB: idempotency_records – store the response, COMMIT
```

**Column re-use in the simplified system.** The simplified Stock In stores its data in the batch columns created for the earlier perishable-goods workflow: the received quantity in `batches.initial_crates`, the manufacturing date in `batches.harvest_date` and the expiry date in `batches.supplier_best_before`; `initial_kg` is `0` and the batch status is set directly to `PUT_AWAY`. The column names therefore do not always match the labels on screen (Chapter 17 lists this as a maintainability point).

### Example: what one Stock Out writes

`services/stock_moves.py::stock_out` locks the product, takes the FIFO slots of the warehouse (`inventory.fifo_slots`, oldest received date first), and for each batch it takes stock from writes one `STOCK_OUT` row in `inventory_movements` and updates `inventory_balances`. One `stock_issues` row (number `ISS-YYYY-NNNNN`) records the document; the audit log and `alerts` are updated in the same transaction. If the warehouse does not hold enough stock the whole request is rejected with `422` and nothing is written.

## 7.3 Table inventory by domain

| Domain | Model file | Tables | Used by the routed (simplified) UI |
|---|---|---|---|
| Identity, roles and sessions | `app/models/identity.py` | `auth_sessions`, `permissions`, `role_permissions`, `roles`, `user_warehouses`, `users` | all |
| Audit log | `app/models/audit.py` | `audit_logs` | all |
| Idempotency records | `app/models/idempotency.py` | `idempotency_records` | all |
| Master data: products, dealers, customers, prices | `app/models/master.py` | `crate_types`, `customers`, `price_decisions`, `product_barcodes`, `product_categories`, `product_grades`, `products`, `shelf_life_rules`, `supplier_prices`, `suppliers` | `price_decisions`, `product_barcodes`, `product_categories`, `products`, `supplier_prices`, `suppliers` |
| Warehouses and locations | `app/models/warehouse.py` | `warehouse_locations`, `warehouses` | all |
| Procurement: purchase orders and goods receipts | `app/models/procurement.py` | `document_sequences`, `goods_receipt_items`, `goods_receipts`, `purchase_order_items`, `purchase_orders` | `document_sequences`, `purchase_order_items`, `purchase_orders` |
| Quality inspections and batches | `app/models/quality.py` | `batches`, `inspection_results`, `quality_inspections` | `batches` |
| Inventory ledger, balances and putaway | `app/models/inventory.py` | `inventory_balances`, `inventory_movements`, `putaway_lines`, `putaway_operations` | `inventory_balances`, `inventory_movements` |
| Stock In / Stock Out documents (simplified system) | `app/models/stock_moves.py` | `stock_issues`, `stock_receipts` | all |
| Stock operations: transfers, adjustments, counts, wastage | `app/models/stock_ops.py` | `stock_adjustments`, `stock_count_lines`, `stock_counts`, `stock_transfers`, `wastage_records` | none (API only) |
| Sales, reservations, picking and dispatch | `app/models/sales.py` | `dispatch_lines`, `dispatches`, `picking_exceptions`, `picking_task_lines`, `picking_tasks`, `sales_order_lines`, `sales_orders`, `stock_reservations` | none (API only) |
| Alerts | `app/models/alerts.py` | `alert_evaluations`, `alert_events`, `alert_rules`, `alerts` | all |
| Offline devices and synchronization | `app/models/sync.py` | `devices`, `sync_operations` | none (API only) |

**Total: 53 application tables** in the `invtrack` schema, plus Alembic's own `alembic_version` table (54 in the database).

## 7.4 Entity-relationship diagrams

The diagrams are generated from the SQLAlchemy metadata (foreign keys). To keep them readable, the `created_by` / `updated_by` audit columns that point at `users` from almost every table are omitted (they are listed in the table reference). Notation: `||--o{` one-to-many with a mandatory parent, `|o--o{` one-to-many with an optional parent, `||--o|` one-to-one (the foreign key is UNIQUE).

### Identity, roles and sessions

```mermaid
erDiagram
    auth_sessions |o--o{ auth_sessions : "replaced_by_id"
    permissions ||--o{ role_permissions : "permission_id"
    roles ||--o{ role_permissions : "role_id"
    roles ||--o{ users : "role_id"
    users ||--o{ auth_sessions : "user_id"
    users ||--o{ user_warehouses : "user_id"
    warehouses ||--o{ user_warehouses : "warehouse_id"
    auth_sessions {
        uuid user_id FK
        uuid family_id
        varchar refresh_token_hash
        timestamptz issued_at
        timestamptz expires_at
        timestamptz last_used_at
        timestamptz revoked_at
        varchar revoked_reason
        uuid replaced_by_id FK
        uuid id PK
    }
    permissions {
        varchar code
        varchar category
        varchar description
        uuid id PK
    }
    role_permissions {
        uuid role_id PK
        uuid permission_id PK
    }
    roles {
        varchar code
        varchar name
        text description
        boolean is_system
        uuid id PK
    }
    user_warehouses {
        uuid user_id PK
        uuid warehouse_id PK
    }
    users {
        varchar email
        varchar full_name
        varchar password_hash
        uuid role_id FK
        boolean is_active
        boolean all_warehouses
        integer failed_login_count
        timestamptz locked_until
        timestamptz last_login_at
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
```

### Audit log

```mermaid
erDiagram

    audit_logs {
        bigint id PK
        timestamptz occurred_at
        uuid actor_user_id FK
        varchar action
        varchar entity_type
        varchar entity_id
        jsonb before
        jsonb after
        varchar request_id
    }
```

### Idempotency records

```mermaid
erDiagram
    users |o--o{ idempotency_records : "user_id"
    idempotency_records {
        uuid idempotency_key
        uuid user_id FK
        varchar method
        varchar path
        varchar request_hash
        integer response_status
        jsonb response_body
        uuid id PK
    }
    users {
        uuid id PK
    }
```

### Master data: products, dealers, customers, prices

```mermaid
erDiagram
    crate_types |o--o{ products : "default_crate_type_id"
    product_categories |o--o{ products : "category_id"
    product_categories |o--o{ shelf_life_rules : "category_id"
    product_grades |o--o{ shelf_life_rules : "grade_id"
    products |o--o{ shelf_life_rules : "product_id"
    products ||--o{ price_decisions : "product_id"
    products ||--o{ product_barcodes : "product_id"
    products ||--o{ supplier_prices : "product_id"
    supplier_prices ||--o{ price_decisions : "baseline_price_id"
    supplier_prices ||--o{ price_decisions : "product_id"
    supplier_prices ||--o{ price_decisions : "supplier_id"
    supplier_prices ||--o| price_decisions : "supplier_price_id"
    suppliers |o--o{ products : "preferred_supplier_id"
    suppliers ||--o{ price_decisions : "supplier_id"
    suppliers ||--o{ supplier_prices : "supplier_id"
    crate_types {
        varchar code
        varchar name
        text description
        numeric tare_weight_kg
        uuid id PK
        boolean is_active
        integer version
    }
    customers {
        uuid id PK
        varchar code
        varchar name
        varchar contact_person
        varchar phone
        varchar email
        text address
        boolean is_active
        integer version
    }
    price_decisions {
        uuid supplier_price_id FK
        uuid baseline_price_id FK
        uuid supplier_id FK
        uuid product_id FK
        numeric baseline_price
        numeric new_price
        varchar decision
        text note
        uuid decided_by FK
        uuid id PK
    }
    product_barcodes {
        uuid product_id FK
        varchar barcode
        boolean is_active
        timestamptz deactivated_at
        uuid deactivated_by FK
        uuid id PK
    }
    product_categories {
        varchar code
        varchar name
        text description
        uuid id PK
        boolean is_active
        integer version
    }
    product_grades {
        varchar code
        varchar name
        text description
        boolean is_rejection
        integer sort_order
        uuid id PK
        boolean is_active
        integer version
    }
    products {
        varchar sku
        varchar name
        text description
        uuid category_id FK
        boolean track_crates
        boolean track_weight
        uuid default_crate_type_id FK
        varchar barcode
        varchar unit
        uuid preferred_supplier_id FK
        uuid id PK
    }
    shelf_life_rules {
        uuid product_id FK
        uuid category_id FK
        uuid grade_id FK
        integer duration_value
        varchar duration_unit
        varchar storage_conditions
        text notes
        uuid id PK
        boolean is_active
    }
    supplier_prices {
        uuid supplier_id FK
        uuid product_id FK
        numeric unit_price
        timestamptz recorded_at
        uuid recorded_by FK
        text notes
        uuid id PK
    }
    suppliers {
        uuid id PK
        varchar code
        varchar name
        varchar contact_person
        varchar phone
        varchar email
        text address
        boolean is_active
        integer version
    }
```

### Warehouses and locations

```mermaid
erDiagram
    warehouse_locations |o--o{ warehouse_locations : "parent_id"
    warehouse_locations |o--o{ warehouse_locations : "parent_type"
    warehouse_locations ||--o{ warehouse_locations : "warehouse_id"
    warehouses ||--o{ warehouse_locations : "warehouse_id"
    warehouse_locations {
        uuid warehouse_id FK
        uuid parent_id FK
        varchar parent_type FK
        varchar location_type
        varchar code
        varchar full_code
        varchar name
        text description
        uuid id PK
    }
    warehouses {
        varchar code
        varchar name
        text address
        text description
        uuid id PK
        boolean is_active
        integer version
    }
```

### Procurement: purchase orders and goods receipts

```mermaid
erDiagram
    crate_types |o--o{ goods_receipt_items : "crate_type_id"
    goods_receipts |o--o{ goods_receipts : "corrects_grn_id"
    goods_receipts ||--o{ goods_receipt_items : "grn_id"
    goods_receipts ||--o{ goods_receipt_items : "po_id"
    product_grades |o--o{ purchase_order_items : "grade_id"
    products ||--o{ goods_receipt_items : "product_id"
    products ||--o{ purchase_order_items : "product_id"
    purchase_order_items ||--o{ goods_receipt_items : "po_id"
    purchase_order_items ||--o{ goods_receipt_items : "po_item_id"
    purchase_order_items ||--o{ goods_receipt_items : "product_id"
    purchase_orders ||--o{ goods_receipts : "po_id"
    purchase_orders ||--o{ goods_receipts : "supplier_id"
    purchase_orders ||--o{ goods_receipts : "warehouse_id"
    purchase_orders ||--o{ purchase_order_items : "po_id"
    supplier_prices |o--o{ purchase_order_items : "reference_price_id"
    suppliers ||--o{ goods_receipts : "supplier_id"
    suppliers ||--o{ purchase_orders : "supplier_id"
    warehouses ||--o{ goods_receipts : "warehouse_id"
    warehouses ||--o{ purchase_orders : "warehouse_id"
    crate_types {
        uuid id PK
    }
    document_sequences {
        varchar scope PK
        integer last_value
    }
    goods_receipt_items {
        uuid grn_id FK
        uuid po_id FK
        uuid po_item_id FK
        uuid product_id FK
        integer line_no
        uuid crate_type_id FK
        integer received_crates
        varchar weight_method
        numeric gross_kg
        uuid id PK
    }
    goods_receipts {
        varchar grn_number
        uuid po_id FK
        uuid supplier_id FK
        uuid warehouse_id FK
        timestamptz received_at
        uuid received_by FK
        varchar delivery_reference
        varchar vehicle_no
        varchar driver_name
        uuid submitted_by FK
        uuid verified_by FK
        uuid over_receipt_approved_by FK
        uuid cancelled_by FK
        uuid corrects_grn_id FK
        uuid id PK
    }
    product_grades {
        uuid id PK
    }
    products {
        uuid id PK
    }
    purchase_order_items {
        uuid po_id FK
        integer line_no
        uuid product_id FK
        uuid grade_id FK
        integer ordered_crates
        numeric ordered_kg
        numeric unit_price
        varchar price_unit
        integer received_crates
        uuid reference_price_id FK
        uuid id PK
    }
    purchase_orders {
        varchar po_number
        uuid supplier_id FK
        uuid warehouse_id FK
        date order_date
        date expected_date
        varchar status
        text notes
        timestamptz submitted_at
        uuid submitted_by FK
        uuid approved_by FK
        uuid rejected_by FK
        uuid cancelled_by FK
        uuid id PK
    }
    supplier_prices {
        uuid id PK
    }
    suppliers {
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
```

### Quality inspections and batches

```mermaid
erDiagram
    devices |o--o{ batches : "origin_device_id"
    goods_receipt_items |o--o{ batches : "grn_item_id"
    goods_receipt_items ||--o{ quality_inspections : "grn_id"
    goods_receipt_items ||--o{ quality_inspections : "grn_item_id"
    goods_receipt_items ||--o{ quality_inspections : "product_id"
    goods_receipts |o--o{ batches : "grn_id"
    inspection_results |o--o| batches : "inspection_result_id"
    product_grades |o--o{ batches : "grade_id"
    product_grades ||--o{ inspection_results : "grade_id"
    products ||--o{ batches : "product_id"
    products ||--o{ quality_inspections : "product_id"
    purchase_order_items |o--o{ batches : "po_item_id"
    purchase_orders |o--o{ batches : "po_id"
    quality_inspections |o--o{ batches : "inspection_id"
    quality_inspections ||--o{ inspection_results : "inspection_id"
    shelf_life_rules |o--o{ batches : "shelf_life_rule_id"
    suppliers ||--o{ batches : "supplier_id"
    suppliers ||--o{ quality_inspections : "supplier_id"
    warehouses ||--o{ batches : "warehouse_id"
    warehouses ||--o{ quality_inspections : "warehouse_id"
    batches {
        varchar batch_code
        uuid product_id FK
        uuid grade_id FK
        uuid supplier_id FK
        uuid warehouse_id FK
        uuid po_id FK
        uuid po_item_id FK
        uuid grn_id FK
        uuid grn_item_id FK
        uuid inspection_id FK
        uuid inspection_result_id FK
        uuid shelf_life_rule_id FK
        uuid origin_device_id FK
        uuid id PK
    }
    devices {
        uuid id PK
    }
    goods_receipt_items {
        uuid id PK
    }
    goods_receipts {
        uuid id PK
    }
    inspection_results {
        uuid inspection_id FK
        integer line_no
        uuid grade_id FK
        boolean is_rejection
        integer crates
        numeric kg
        text rejection_reason
        uuid id PK
    }
    product_grades {
        uuid id PK
    }
    products {
        uuid id PK
    }
    purchase_order_items {
        uuid id PK
    }
    purchase_orders {
        uuid id PK
    }
    quality_inspections {
        varchar inspection_number
        uuid grn_id FK
        uuid grn_item_id FK
        uuid product_id FK
        uuid supplier_id FK
        uuid warehouse_id FK
        varchar status
        timestamptz inspected_at
        uuid inspector_id FK
        uuid completed_by FK
        uuid cancelled_by FK
        uuid id PK
    }
    shelf_life_rules {
        uuid id PK
    }
    suppliers {
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
```

### Inventory ledger, balances and putaway

```mermaid
erDiagram
    batches ||--o{ inventory_balances : "batch_id"
    batches ||--o{ inventory_balances : "is_quarantine"
    batches ||--o{ putaway_operations : "batch_id"
    inventory_balances ||--o{ inventory_movements : "batch_id"
    inventory_balances ||--o{ inventory_movements : "location_id"
    inventory_movements |o--o{ inventory_movements : "related_movement_id"
    products ||--o{ inventory_balances : "product_id"
    products ||--o{ inventory_movements : "product_id"
    putaway_lines |o--o| inventory_movements : "putaway_line_id"
    putaway_operations ||--o{ putaway_lines : "putaway_id"
    sales_orders |o--o{ inventory_movements : "sales_order_id"
    warehouse_locations |o--o{ inventory_movements : "from_location_id"
    warehouse_locations |o--o{ inventory_movements : "to_location_id"
    warehouse_locations ||--o{ inventory_balances : "location_id"
    warehouse_locations ||--o{ inventory_balances : "location_type"
    warehouse_locations ||--o{ inventory_balances : "warehouse_id"
    warehouse_locations ||--o{ putaway_lines : "location_id"
    warehouses ||--o{ inventory_movements : "warehouse_id"
    warehouses ||--o{ putaway_operations : "warehouse_id"
    batches {
        uuid id PK
    }
    inventory_balances {
        uuid batch_id FK
        boolean is_quarantine FK
        uuid warehouse_id FK
        uuid location_id FK
        varchar location_type FK
        uuid product_id FK
        integer crates
        numeric kg
        integer reserved_crates
        uuid id PK
    }
    inventory_movements {
        varchar movement_type
        uuid batch_id FK
        uuid product_id FK
        uuid warehouse_id FK
        uuid location_id FK
        integer crates_delta
        numeric kg_delta
        integer balance_after_crates
        numeric balance_after_kg
        uuid putaway_line_id FK
        uuid from_location_id FK
        uuid to_location_id FK
        uuid sales_order_id FK
        uuid related_movement_id FK
        uuid actor_id FK
        uuid id PK
    }
    products {
        uuid id PK
    }
    putaway_lines {
        uuid putaway_id FK
        integer line_no
        uuid location_id FK
        integer crates
        numeric kg
        uuid id PK
    }
    putaway_operations {
        varchar putaway_number
        uuid batch_id FK
        uuid warehouse_id FK
        uuid performed_by FK
        timestamptz performed_at
        text notes
        uuid idempotency_key
        uuid id PK
    }
    sales_orders {
        uuid id PK
    }
    warehouse_locations {
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
```

### Stock In / Stock Out documents (simplified system)

```mermaid
erDiagram
    batches ||--o| stock_receipts : "batch_id"
    products ||--o{ stock_issues : "product_id"
    products ||--o{ stock_receipts : "product_id"
    purchase_order_items |o--o{ stock_receipts : "po_item_id"
    purchase_orders |o--o{ stock_receipts : "po_id"
    suppliers ||--o{ stock_receipts : "supplier_id"
    warehouse_locations ||--o{ stock_receipts : "location_id"
    warehouses ||--o{ stock_issues : "warehouse_id"
    warehouses ||--o{ stock_receipts : "warehouse_id"
    batches {
        uuid id PK
    }
    products {
        uuid id PK
    }
    purchase_order_items {
        uuid id PK
    }
    purchase_orders {
        uuid id PK
    }
    stock_issues {
        varchar issue_number
        uuid product_id FK
        uuid warehouse_id FK
        integer quantity
        varchar reason
        varchar reference
        text notes
        uuid performed_by FK
        timestamptz performed_at
        uuid id PK
    }
    stock_receipts {
        varchar receipt_number
        uuid batch_id FK
        uuid product_id FK
        uuid supplier_id FK
        uuid warehouse_id FK
        uuid location_id FK
        uuid po_id FK
        uuid po_item_id FK
        integer quantity
        uuid performed_by FK
        uuid id PK
    }
    suppliers {
        uuid id PK
    }
    warehouse_locations {
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
```

### Stock operations: transfers, adjustments, counts, wastage

```mermaid
erDiagram
    batches ||--o{ stock_adjustments : "batch_id"
    batches ||--o{ stock_count_lines : "batch_id"
    batches ||--o{ stock_transfers : "batch_id"
    batches ||--o{ wastage_records : "batch_id"
    inventory_movements |o--o{ stock_transfers : "in_movement_id"
    inventory_movements |o--o{ stock_transfers : "out_movement_id"
    inventory_movements |o--o| stock_adjustments : "movement_id"
    inventory_movements |o--o| wastage_records : "movement_id"
    stock_count_lines |o--o| stock_adjustments : "stock_count_line_id"
    stock_counts ||--o{ stock_count_lines : "count_id"
    warehouse_locations |o--o{ stock_counts : "location_id"
    warehouse_locations ||--o{ stock_adjustments : "location_id"
    warehouse_locations ||--o{ stock_count_lines : "location_id"
    warehouse_locations ||--o{ stock_transfers : "dest_location_id"
    warehouse_locations ||--o{ stock_transfers : "source_location_id"
    warehouse_locations ||--o{ wastage_records : "location_id"
    warehouses ||--o{ stock_adjustments : "warehouse_id"
    warehouses ||--o{ stock_counts : "warehouse_id"
    warehouses ||--o{ stock_transfers : "dest_warehouse_id"
    warehouses ||--o{ stock_transfers : "source_warehouse_id"
    warehouses ||--o{ wastage_records : "warehouse_id"
    batches {
        uuid id PK
    }
    inventory_movements {
        uuid id PK
    }
    stock_adjustments {
        varchar adjustment_number
        uuid batch_id FK
        uuid warehouse_id FK
        uuid location_id FK
        varchar adjustment_type
        integer crates_delta
        numeric kg_delta
        text reason
        text notes
        uuid stock_count_line_id FK
        uuid requested_by FK
        uuid approved_by FK
        uuid rejected_by FK
        uuid applied_by FK
        uuid cancelled_by FK
        uuid movement_id FK
    }
    stock_count_lines {
        uuid count_id FK
        integer line_no
        uuid batch_id FK
        uuid location_id FK
        integer system_crates
        numeric system_kg
        integer physical_crates
        numeric physical_kg
        uuid counted_by FK
        uuid id PK
    }
    stock_counts {
        varchar count_number
        uuid warehouse_id FK
        uuid location_id FK
        varchar status
        text notes
        uuid submitted_by FK
        timestamptz submitted_at
        uuid reviewed_by FK
        timestamptz reviewed_at
        uuid cancelled_by FK
        uuid id PK
    }
    stock_transfers {
        varchar transfer_number
        uuid batch_id FK
        uuid source_warehouse_id FK
        uuid source_location_id FK
        uuid dest_warehouse_id FK
        uuid dest_location_id FK
        integer crates
        numeric kg
        text reason
        uuid requested_by FK
        uuid approved_by FK
        uuid rejected_by FK
        uuid dispatched_by FK
        uuid completed_by FK
        uuid cancelled_by FK
        uuid out_movement_id FK
    }
    warehouse_locations {
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
    wastage_records {
        varchar wastage_number
        uuid batch_id FK
        uuid warehouse_id FK
        uuid location_id FK
        integer crates
        numeric kg
        varchar reason
        text description
        timestamptz occurred_at
        uuid reported_by FK
        uuid approved_by FK
        uuid rejected_by FK
        uuid applied_by FK
        uuid cancelled_by FK
        uuid movement_id FK
        uuid id PK
    }
```

### Sales, reservations, picking and dispatch

```mermaid
erDiagram
    batches ||--o{ dispatch_lines : "batch_id"
    batches ||--o{ picking_task_lines : "batch_id"
    batches ||--o{ stock_reservations : "batch_id"
    customers ||--o{ dispatches : "customer_id"
    customers ||--o{ sales_orders : "customer_id"
    dispatches ||--o{ dispatch_lines : "dispatch_id"
    inventory_movements |o--o| dispatch_lines : "movement_id"
    picking_task_lines ||--o{ dispatch_lines : "picking_line_id"
    picking_task_lines ||--o{ picking_exceptions : "task_line_id"
    picking_tasks ||--o{ picking_exceptions : "task_id"
    picking_tasks ||--o{ picking_task_lines : "task_id"
    product_grades |o--o{ sales_order_lines : "grade_id"
    products ||--o{ sales_order_lines : "product_id"
    sales_order_lines ||--o{ dispatch_lines : "order_line_id"
    sales_order_lines ||--o{ picking_task_lines : "order_line_id"
    sales_order_lines ||--o{ stock_reservations : "order_line_id"
    sales_orders ||--o{ dispatches : "order_id"
    sales_orders ||--o{ picking_tasks : "order_id"
    sales_orders ||--o{ sales_order_lines : "order_id"
    sales_orders ||--o{ stock_reservations : "order_id"
    stock_reservations ||--o{ dispatch_lines : "reservation_id"
    stock_reservations ||--o{ picking_task_lines : "reservation_id"
    warehouse_locations ||--o{ dispatch_lines : "location_id"
    warehouse_locations ||--o{ picking_task_lines : "location_id"
    warehouse_locations ||--o{ stock_reservations : "location_id"
    warehouses ||--o{ dispatches : "warehouse_id"
    warehouses ||--o{ picking_tasks : "warehouse_id"
    warehouses ||--o{ sales_orders : "warehouse_id"
    warehouses ||--o{ stock_reservations : "warehouse_id"
    batches {
        uuid id PK
    }
    customers {
        uuid id PK
    }
    dispatch_lines {
        uuid dispatch_id FK
        integer line_no
        uuid order_line_id FK
        uuid reservation_id FK
        uuid picking_line_id FK
        uuid batch_id FK
        uuid location_id FK
        integer crates
        numeric kg
        uuid movement_id FK
        uuid id PK
    }
    dispatches {
        varchar dispatch_number
        uuid order_id FK
        uuid customer_id FK
        uuid warehouse_id FK
        varchar status
        varchar vehicle_no
        varchar driver_name
        varchar driver_phone
        varchar reference
        uuid ready_by FK
        uuid dispatched_by FK
        uuid cancelled_by FK
        uuid id PK
    }
    inventory_movements {
        uuid id PK
    }
    picking_exceptions {
        uuid task_line_id FK
        uuid task_id FK
        varchar exception_type
        integer crates
        numeric kg
        varchar scanned_code
        text notes
        varchar status
        uuid reported_by FK
        uuid resolved_by FK
        uuid id PK
    }
    picking_task_lines {
        uuid task_id FK
        uuid reservation_id FK
        uuid order_line_id FK
        uuid batch_id FK
        uuid location_id FK
        integer sequence
        integer to_pick_crates
        numeric to_pick_kg
        integer picked_crates
        uuid scanned_by FK
        uuid picked_by FK
        uuid id PK
    }
    picking_tasks {
        varchar picking_number
        uuid order_id FK
        uuid warehouse_id FK
        varchar status
        uuid assigned_to FK
        uuid assigned_by FK
        timestamptz assigned_at
        timestamptz started_at
        uuid completed_by FK
        uuid cancelled_by FK
        uuid id PK
    }
    product_grades {
        uuid id PK
    }
    products {
        uuid id PK
    }
    sales_order_lines {
        uuid order_id FK
        integer line_no
        uuid product_id FK
        uuid grade_id FK
        integer ordered_crates
        numeric ordered_kg
        numeric unit_price
        varchar price_unit
        text notes
        uuid id PK
    }
    sales_orders {
        varchar order_number
        uuid customer_id FK
        uuid warehouse_id FK
        date order_date
        date requested_delivery_date
        text delivery_address
        varchar status
        text notes
        uuid submitted_by FK
        uuid confirmed_by FK
        uuid cancelled_by FK
        uuid short_closed_by FK
        uuid id PK
    }
    stock_reservations {
        uuid order_id FK
        uuid order_line_id FK
        uuid batch_id FK
        uuid warehouse_id FK
        uuid location_id FK
        integer reserved_crates
        numeric reserved_kg
        integer consumed_crates
        numeric consumed_kg
        uuid released_by FK
        uuid id PK
    }
    warehouse_locations {
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
```

### Alerts

```mermaid
erDiagram
    alerts ||--o{ alert_events : "alert_id"
    products |o--o{ alert_rules : "product_id"
    products |o--o{ alerts : "product_id"
    warehouses |o--o{ alert_rules : "warehouse_id"
    warehouses |o--o{ alerts : "warehouse_id"
    alert_evaluations {
        timestamptz started_at
        timestamptz finished_at
        uuid triggered_by FK
        varchar source
        integer raised
        integer updated
        integer resolved
        uuid id PK
    }
    alert_events {
        uuid alert_id FK
        varchar event
        uuid actor_id FK
        timestamptz at
        text note
        uuid id PK
    }
    alert_rules {
        varchar rule_type
        uuid warehouse_id FK
        uuid product_id FK
        numeric threshold_kg
        integer threshold_crates
        numeric threshold_pct
        integer threshold_days
        integer threshold_hours
        varchar severity
        uuid id PK
    }
    alerts {
        varchar alert_type
        varchar severity
        varchar title
        text description
        varchar entity_type
        uuid entity_id
        varchar entity_label
        varchar condition_key
        uuid warehouse_id FK
        uuid product_id FK
        uuid acknowledged_by FK
        uuid resolved_by FK
        uuid dismissed_by FK
        uuid id PK
    }
    products {
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
```

### Offline devices and synchronization

```mermaid
erDiagram
    devices ||--o{ sync_operations : "device_id"
    users ||--o{ sync_operations : "user_id"
    warehouses |o--o{ sync_operations : "warehouse_id"
    devices {
        varchar code
        varchar name
        uuid registered_by FK
        varchar user_agent
        boolean is_active
        timestamptz last_seen_at
        timestamptz last_sync_at
        integer last_batch_seq
        uuid deactivated_by FK
        uuid id PK
    }
    sync_operations {
        uuid id PK
        uuid device_id FK
        uuid user_id FK
        uuid warehouse_id FK
        varchar op_type
        jsonb payload
        _____ depends_on
        varchar request_hash
        timestamptz client_created_at
        uuid reviewed_by FK
    }
    users {
        uuid id PK
    }
    warehouses {
        uuid id PK
    }
```

## 7.5 Table-by-table reference

Every column below is taken from the ORM model. **Null** = nullable. **Default** shows server defaults (`now()`, `gen_random_uuid()` and so on) or Python-side defaults (`py:`). **Key** shows `PK`, or the foreign-key target with its `ON DELETE` rule. Notes come from the `#:` comments in the model source. Tables marked *API only* are not used by any page of the current (simplified) frontend.

### 7.5.1 Identity, roles and sessions

<p class="small">Source: <code>backend/app/models/identity.py</code></p>

#### `permissions` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `Permission`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `code` | varchar(64) | no |  |  |  |
| `category` | varchar(64) | no |  |  |  |
| `description` | varchar(255) | no |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_permissions_code`: (code)

#### `roles` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `Role`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `code` | varchar(40) | no |  |  |  |
| `name` | varchar(100) | no |  |  |  |
| `description` | text | yes |  |  |  |
| `is_system` | boolean | no | false |  | Seeded roles: code cannot change and role cannot be deleted. |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_roles_code`: (code)
- **Check** `ck_roles_code_format`: `code ~ '^[A-Z][A-Z0-9_]{1,39}$'`

#### `role_permissions` <span class="badge b-impl">used by the UI</span>

Association (junction) table, declared as a plain `Table` in `app/models/identity.py`.

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `role_id` | uuid | no |  | PK FK → roles.id (CASCADE) |  |
| `permission_id` | uuid | no |  | PK FK → permissions.id (CASCADE) |  |

#### `users` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `User`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `email` | varchar(254) | no |  |  |  |
| `full_name` | varchar(150) | no |  |  |  |
| `password_hash` | varchar(255) | no |  |  |  |
| `role_id` | uuid | no |  | FK → roles.id (RESTRICT) |  |
| `is_active` | boolean | no | true |  |  |
| `all_warehouses` | boolean | no | false |  | Access to every warehouse (current and future) instead of explicit assignments. |
| `failed_login_count` | integer | no | 0 |  |  |
| `locked_until` | timestamptz | yes |  |  |  |
| `last_login_at` | timestamptz | yes |  |  |  |
| `password_changed_at` | timestamptz | no | now() |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_users_email`: (email)
- **Check** `ck_users_failed_login_count_nonneg`: `failed_login_count >= 0`
- **Check** `ck_users_email_lowercase`: `email = lower(email)`
- **Index** `ix_invtrack_users_role_id`: (role_id)

#### `auth_sessions` <span class="badge b-impl">used by the UI</span>

One row per refresh token. Rotation links tokens of a login into one `family_id`. *(class `AuthSession`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `user_id` | uuid | no |  | FK → users.id (CASCADE) |  |
| `family_id` | uuid | no |  |  |  |
| `refresh_token_hash` | varchar(64) | no |  |  |  |
| `issued_at` | timestamptz | no | now() |  |  |
| `expires_at` | timestamptz | no |  |  |  |
| `last_used_at` | timestamptz | yes |  |  |  |
| `revoked_at` | timestamptz | yes |  |  |  |
| `revoked_reason` | varchar(40) | yes |  |  |  |
| `replaced_by_id` | uuid | yes |  | FK → auth_sessions.id (SET NULL) |  |
| `ip` | inet | yes |  |  |  |
| `user_agent` | varchar(400) | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_auth_sessions_refresh_token_hash`: (refresh_token_hash)
- **Index** `ix_auth_sessions_family_id`: (family_id)
- **Index** `ix_invtrack_auth_sessions_user_id`: (user_id)

#### `user_warehouses` <span class="badge b-impl">used by the UI</span>

Association (junction) table, declared as a plain `Table` in `app/models/identity.py`.

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `user_id` | uuid | no |  | PK FK → users.id (CASCADE) |  |
| `warehouse_id` | uuid | no |  | PK FK → warehouses.id (CASCADE) |  |

- **Index** `ix_invtrack_user_warehouses_warehouse_id`: (warehouse_id)

### 7.5.2 Audit log

<p class="small">Source: <code>backend/app/models/audit.py</code></p>

#### `audit_logs` <span class="badge b-impl">used by the UI</span>

Append-only. A database trigger rejects UPDATE, DELETE and TRUNCATE. *(class `AuditLog`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `id` | bigint | no | Identity(always=True) | PK |  |
| `occurred_at` | timestamptz | no | now() |  |  |
| `actor_user_id` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `action` | varchar(40) | no |  |  |  |
| `entity_type` | varchar(60) | no |  |  |  |
| `entity_id` | varchar(64) | yes |  |  |  |
| `before` | jsonb | yes |  |  |  |
| `after` | jsonb | yes |  |  |  |
| `request_id` | varchar(64) | yes |  |  |  |
| `ip` | inet | yes |  |  |  |
| `user_agent` | varchar(400) | yes |  |  |  |

- **Index** `ix_audit_logs_actor`: (actor_user_id, occurred_at)
- **Index** `ix_audit_logs_occurred_at`: (occurred_at)
- **Index** `ix_audit_logs_entity`: (entity_type, entity_id)

### 7.5.3 Idempotency records

<p class="small">Source: <code>backend/app/models/idempotency.py</code></p>

#### `idempotency_records` <span class="badge b-impl">used by the UI</span>

Stored result of a completed write, keyed by the client's Idempotency-Key. *(class `IdempotencyRecord`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `idempotency_key` | uuid | no |  |  |  |
| `user_id` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `method` | varchar(10) | no |  |  |  |
| `path` | varchar(300) | no |  |  |  |
| `request_hash` | varchar(64) | no |  |  |  |
| `response_status` | integer | no |  |  |  |
| `response_body` | jsonb | yes |  |  |  |
| `created_at` | timestamptz | no | now() |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_idempotency_records_idempotency_key`: (idempotency_key)
- **Index** `ix_idempotency_records_created_at`: (created_at)

### 7.5.4 Master data: products, dealers, customers, prices

<p class="small">Source: <code>backend/app/models/master.py</code></p>

#### `crate_types` <span class="badge b-unrouted">API only</span>

Tare = empty-crate weight for THIS crate type. Actual tare is still weighed at GRN. *(class `CrateType`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `code` | varchar(32) | no |  |  |  |
| `name` | varchar(120) | no |  |  |  |
| `description` | text | yes |  |  |  |
| `tare_weight_kg` | numeric(8, 3) | no |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_crate_types_code`: (code)
- **Check** `ck_crate_types_tare_weight_range`: `tare_weight_kg > 0 AND tare_weight_kg < 1000`
- **Check** `ck_crate_types_code_format`: `code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'`

#### `customers` <span class="badge b-unrouted">API only</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `Customer`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `id` | uuid | no | py: uuid4 | PK |  |
| `code` | varchar(32) | no |  |  |  |
| `name` | varchar(150) | no |  |  |  |
| `contact_person` | varchar(120) | yes |  |  |  |
| `phone` | varchar(40) | yes |  |  |  |
| `email` | varchar(254) | yes |  |  |  |
| `address` | text | yes |  |  |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_customers_code`: (code)
- **Check** `ck_customers_code_format`: `code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'`
- **Index** `ix_customers_name`: (name)

#### `product_categories` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `ProductCategory`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `code` | varchar(32) | no |  |  |  |
| `name` | varchar(120) | no |  |  |  |
| `description` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_product_categories_code`: (code)
- **Check** `ck_product_categories_code_format`: `code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'`

#### `product_grades` <span class="badge b-unrouted">API only</span>

Configurable quality classification (A / B / C / Rejected ...). *(class `ProductGrade`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `code` | varchar(32) | no |  |  |  |
| `name` | varchar(80) | no |  |  |  |
| `description` | text | yes |  |  |  |
| `is_rejection` | boolean | no | false |  |  |
| `sort_order` | integer | no | 0 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_product_grades_code`: (code)
- **Check** `ck_product_grades_code_format`: `code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'`

#### `suppliers` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `Supplier`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `id` | uuid | no | py: uuid4 | PK |  |
| `code` | varchar(32) | no |  |  |  |
| `name` | varchar(150) | no |  |  |  |
| `contact_person` | varchar(120) | yes |  |  |  |
| `phone` | varchar(40) | yes |  |  |  |
| `email` | varchar(254) | yes |  |  |  |
| `address` | text | yes |  |  |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_suppliers_code`: (code)
- **Check** `ck_suppliers_code_format`: `code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'`
- **Index** `ix_suppliers_name`: (name)

#### `products` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `Product`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `sku` | varchar(32) | no |  |  |  |
| `name` | varchar(150) | no |  |  |  |
| `description` | text | yes |  |  |  |
| `category_id` | uuid | yes |  | FK → product_categories.id (RESTRICT) |  |
| `track_crates` | boolean | no | true |  | Default tracking units. Crates and kg are always independent measured quantities. |
| `track_weight` | boolean | no | true |  |  |
| `default_crate_type_id` | uuid | yes |  | FK → crate_types.id (RESTRICT) |  |
| `barcode` | varchar(64) | yes |  |  | Simplified stock system: product-level barcode (EAN-13 / EAN-8 / UPC-A / Code 128). |
| `unit` | varchar(20) | no | pcs |  | Display unit for whole-number quantities ("pcs", "box", "pack", ...). |
| `min_stock_level` | integer | no | 0 |  | Low-stock alert when available quantity <= this level (0 = no alert). |
| `reorder_qty` | integer | no | 1 |  | Quantity suggested on a reorder / draft purchase order. |
| `image_key` | varchar(32) | yes |  |  | Product photo (migration 0010). The image itself is a file in the media folder (services/product_images); the database keeps only its random file key and metadata. |
| `image_size_bytes` | integer | yes |  |  |  |
| `image_width` | integer | yes |  |  |  |
| `image_height` | integer | yes |  |  |  |
| `image_updated_at` | timestamptz | yes |  |  |  |
| `preferred_supplier_id` | uuid | yes |  | FK → suppliers.id (RESTRICT) | Dealer chosen by the user for reorders (migration 0012). Never changed automatically: a cheaper dealer is only shown as an alternative. NULL = none chosen (the cheapest active dealer is suggested instead). |
| `id` | uuid | no | py: uuid4 | PK |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_products_sku`: (sku)
- **Check** `ck_products_barcode_format`: `barcode IS NULL OR barcode ~ '^[!-~]{1,64}$'`
- **Check** `ck_products_sku_format`: `sku ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'`
- **Check** `ck_products_min_stock_level_nonneg`: `min_stock_level >= 0`
- **Check** `ck_products_reorder_qty_positive`: `reorder_qty > 0`
- **Check** `ck_products_tracks_at_least_one_unit`: `track_crates OR track_weight`
- **Check** `ck_products_image_key_format`: `image_key IS NULL OR image_key ~ '^[0-9a-f]{32}$'`
- **Unique index** `uq_products_barcode`: (barcode) WHERE `barcode IS NOT NULL`
- **Index** `ix_invtrack_products_category_id`: (category_id)
- **Index** `ix_products_preferred_supplier_id`: (preferred_supplier_id)

#### `product_barcodes` <span class="badge b-impl">used by the UI</span>

One barcode registered for a product (migration 0010). A product may have several (for example the same item from different manufacturers or pack designs). A barcode identifies the PRODUCT, not a unit: ten packets with the same barcode are one row here. *(class `ProductBarcode`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `barcode` | varchar(64) | no |  |  |  |
| `is_active` | boolean | no | true |  |  |
| `created_at` | timestamptz | no | now() |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `deactivated_at` | timestamptz | yes |  |  |  |
| `deactivated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_product_barcodes_deactivated_when_inactive`: `is_active OR deactivated_at IS NOT NULL`
- **Check** `ck_product_barcodes_barcode_format`: `barcode ~ '^[!-~]{1,64}$'`
- **Index** `ix_product_barcodes_product_id`: (product_id)
- **Unique index** `uq_product_barcodes_active_barcode`: (barcode) WHERE `is_active`

#### `shelf_life_rules` <span class="badge b-unrouted">API only</span>

ESTIMATED shelf life used to compute an estimated best-before date. Not a prediction. *(class `ShelfLifeRule`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `product_id` | uuid | yes |  | FK → products.id (RESTRICT) |  |
| `category_id` | uuid | yes |  | FK → product_categories.id (RESTRICT) |  |
| `grade_id` | uuid | yes |  | FK → product_grades.id (RESTRICT) |  |
| `duration_value` | integer | no |  |  |  |
| `duration_unit` | varchar(10) | no | DAYS |  |  |
| `storage_conditions` | varchar(200) | yes |  |  |  |
| `notes` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Check** `ck_shelf_life_rules_exactly_one_target`: `num_nonnulls(product_id, category_id) = 1`
- **Check** `ck_shelf_life_rules_duration_unit_valid`: `duration_unit IN ('HOURS', 'DAYS', 'WEEKS')`
- **Check** `ck_shelf_life_rules_duration_range`: `duration_value > 0 AND duration_value <= 3650`
- **Unique index** `uq_shelf_life_rules_active_target`: (product_id, category_id, grade_id) WHERE `is_active`
- **Index** `ix_invtrack_shelf_life_rules_category_id`: (category_id)
- **Index** `ix_invtrack_shelf_life_rules_product_id`: (product_id)

#### `supplier_prices` <span class="badge b-impl">used by the UI</span>

A dealer's (supplier's) price for a product, recorded at a point in time. *(class `SupplierPrice`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `supplier_id` | uuid | no |  | FK → suppliers.id (RESTRICT) |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `unit_price` | numeric(14, 2) | no |  |  |  |
| `recorded_at` | timestamptz | no | now() |  |  |
| `recorded_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `notes` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_supplier_prices_ref`: (id, supplier_id, product_id)
- **Check** `ck_supplier_prices_unit_price_nonneg`: `unit_price >= 0`
- **Index** `ix_supplier_prices_supplier_id`: (supplier_id)
- **Index** `ix_supplier_prices_product_supplier`: (product_id, supplier_id, recorded_at)

#### `price_decisions` <span class="badge b-impl">used by the UI</span>

A user's accept / reject decision on one dealer price INCREASE (migration 0012). *(class `PriceDecision`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `supplier_price_id` | uuid | no |  | FK → supplier_prices.id (RESTRICT) |  |
| `baseline_price_id` | uuid | no |  | FK → supplier_prices.id (RESTRICT) |  |
| `supplier_id` | uuid | no |  | FK → supplier_prices.supplier_id (RESTRICT), suppliers.id (RESTRICT), supplier_prices.supplier_id (RESTRICT) |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT), supplier_prices.product_id (RESTRICT), supplier_prices.product_id (RESTRICT) |  |
| `baseline_price` | numeric(14, 2) | no |  |  | Copies of the two prices at decision time (the rows themselves are never edited). |
| `new_price` | numeric(14, 2) | no |  |  |  |
| `decision` | varchar(10) | no |  |  |  |
| `note` | text | yes |  |  |  |
| `decided_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `decided_at` | timestamptz | no | now() |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_price_decisions_supplier_price_id`: (supplier_price_id)
- **Check** `ck_price_decisions_decision_valid`: `decision IN ('ACCEPTED', 'REJECTED')`
- **Check** `ck_price_decisions_distinct_prices`: `supplier_price_id <> baseline_price_id`
- **Check** `ck_price_decisions_is_increase`: `new_price > baseline_price`
- **Index** `ix_price_decisions_product_supplier`: (product_id, supplier_id)

### 7.5.5 Warehouses and locations

<p class="small">Source: <code>backend/app/models/warehouse.py</code></p>

#### `warehouses` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `Warehouse`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `code` | varchar(32) | no |  |  |  |
| `name` | varchar(150) | no |  |  |  |
| `address` | text | yes |  |  |  |
| `description` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_warehouses_code`: (code)
- **Check** `ck_warehouses_code_format`: `code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'`

#### `warehouse_locations` <span class="badge b-impl">used by the UI</span>

A zone, rack, bin or quarantine area. Hierarchy validity is enforced by the database: *(class `WarehouseLocation`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `warehouse_id` | uuid | no |  | FK → warehouse_locations.warehouse_id (RESTRICT), warehouses.id (RESTRICT) |  |
| `parent_id` | uuid | yes |  | FK → warehouse_locations.id (RESTRICT) |  |
| `parent_type` | varchar(10) | yes |  | FK → warehouse_locations.location_type (RESTRICT) |  |
| `location_type` | varchar(10) | no |  |  |  |
| `code` | varchar(12) | no |  |  |  |
| `full_code` | varchar(64) | no |  |  |  |
| `name` | varchar(120) | yes |  |  |  |
| `description` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `is_active` | boolean | no | true |  |  |
| `version` | integer | no | 1 |  |  |
| `created_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_warehouse_locations_ref`: (id, warehouse_id, location_type)
- **Unique** `uq_warehouse_locations_full_code`: (warehouse_id, full_code)
- **Check** `ck_warehouse_locations_code_format`: `code ~ '^[A-Z0-9]{1,12}$'`
- **Check** `ck_warehouse_locations_location_type_valid`: `location_type IN ('ZONE', 'RACK', 'BIN', 'QUARANTINE')`
- **Check** `ck_warehouse_locations_hierarchy_valid`: `(location_type IN ('ZONE', 'QUARANTINE') AND parent_id IS NULL AND parent_type IS NULL) OR (location_type = 'RACK' AND parent_id IS NOT NULL AND parent_type = 'ZONE') OR (location_type = 'BIN' AND parent_id IS NOT NULL AND parent_type = 'RACK')`
- **Index** `ix_warehouse_locations_parent_id`: (parent_id)

### 7.5.6 Procurement: purchase orders and goods receipts

<p class="small">Source: <code>backend/app/models/procurement.py</code></p>

#### `document_sequences` <span class="badge b-impl">used by the UI</span>

Per-scope counters for human-readable document numbers (e.g. scope 'PO-2026'). *(class `DocumentSequence`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `scope` | varchar(40) | no |  | PK |  |
| `last_value` | integer | no |  |  |  |

#### `purchase_orders` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `PurchaseOrder`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `po_number` | varchar(20) | no |  |  |  |
| `supplier_id` | uuid | no |  | FK → suppliers.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `order_date` | date | no |  |  | Business dates (Asia/Karachi). |
| `expected_date` | date | yes |  |  |  |
| `status` | varchar(20) | no | DRAFT |  |  |
| `notes` | text | yes |  |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `submitted_at` | timestamptz | yes |  |  |  |
| `submitted_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `approved_at` | timestamptz | yes |  |  |  |
| `approved_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `rejected_at` | timestamptz | yes |  |  | Last rejection (PO returned to draft by an approver). |
| `rejected_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `rejection_reason` | text | yes |  |  |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancel_reason` | text | yes |  |  |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_purchase_orders_po_number`: (po_number)
- **Unique** `uq_purchase_orders_ref`: (id, supplier_id, warehouse_id)
- **Check** `ck_purchase_orders_approval_recorded`: `status NOT IN ('APPROVED', 'PARTIALLY_RECEIVED', 'FULLY_RECEIVED') OR (approved_at IS NOT NULL AND approved_by IS NOT NULL)`
- **Check** `ck_purchase_orders_status_valid`: `status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'PARTIALLY_RECEIVED', 'FULLY_RECEIVED', 'CANCELLED')`
- **Check** `ck_purchase_orders_cancellation_recorded`: `status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)`
- **Check** `ck_purchase_orders_expected_after_order`: `expected_date IS NULL OR expected_date >= order_date`
- **Index** `ix_purchase_orders_status`: (status)
- **Index** `ix_purchase_orders_order_date`: (order_date)
- **Index** `ix_purchase_orders_supplier_id`: (supplier_id)
- **Index** `ix_purchase_orders_warehouse_id`: (warehouse_id)

#### `goods_receipts` <span class="badge b-unrouted">API only</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `GoodsReceipt`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `grn_number` | varchar(20) | no |  |  |  |
| `po_id` | uuid | no |  | FK → purchase_orders.id (RESTRICT) |  |
| `supplier_id` | uuid | no |  | FK → purchase_orders.supplier_id (RESTRICT), suppliers.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → purchase_orders.warehouse_id (RESTRICT), warehouses.id (RESTRICT) |  |
| `received_at` | timestamptz | no |  |  |  |
| `received_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `delivery_reference` | varchar(80) | yes |  |  |  |
| `vehicle_no` | varchar(30) | yes |  |  |  |
| `driver_name` | varchar(80) | yes |  |  |  |
| `notes` | text | yes |  |  |  |
| `status` | varchar(20) | no | DRAFT |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `submitted_at` | timestamptz | yes |  |  |  |
| `submitted_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `returned_at` | timestamptz | yes |  |  | Last time a verifier sent a submitted GRN back to draft, and why. |
| `return_reason` | text | yes |  |  |  |
| `verified_at` | timestamptz | yes |  |  |  |
| `verified_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `over_receipt_reason` | text | yes |  |  |  |
| `over_receipt_approved_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `over_receipt_approved_at` | timestamptz | yes |  |  |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancel_reason` | text | yes |  |  |  |
| `reversed_at` | timestamptz | yes |  |  | Set when a VERIFIED GRN is reversed (it then becomes CANCELLED). |
| `corrects_grn_id` | uuid | yes |  | FK → goods_receipts.id (RESTRICT) | A corrected GRN points at the reversed GRN it replaces. |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_goods_receipts_grn_number`: (grn_number)
- **Unique** `uq_goods_receipts_ref`: (id, po_id)
- **Check** `ck_goods_receipts_verification_recorded`: `status <> 'VERIFIED' OR (verified_at IS NOT NULL AND verified_by IS NOT NULL)`
- **Check** `ck_goods_receipts_cancellation_recorded`: `status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)`
- **Check** `ck_goods_receipts_status_valid`: `status IN ('DRAFT', 'SUBMITTED', 'VERIFIED', 'CANCELLED')`
- **Check** `ck_goods_receipts_reversal_only_of_verified`: `reversed_at IS NULL OR (status = 'CANCELLED' AND verified_at IS NOT NULL)`
- **Check** `ck_goods_receipts_over_receipt_reason_required`: `over_receipt_approved_by IS NULL OR over_receipt_reason IS NOT NULL`
- **Index** `ix_goods_receipts_po_id`: (po_id)
- **Index** `ix_goods_receipts_received_at`: (received_at)
- **Index** `ix_goods_receipts_status`: (status)
- **Index** `ix_goods_receipts_warehouse_id`: (warehouse_id)

#### `purchase_order_items` <span class="badge b-impl">used by the UI</span>

Ordered quantities are never changed by receiving. `received_*` are running totals of VERIFIED GRN lines only, updated in the same transaction as verification/reversal. *(class `PurchaseOrderItem`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `po_id` | uuid | no |  | FK → purchase_orders.id (CASCADE) |  |
| `line_no` | integer | no |  |  |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `grade_id` | uuid | yes |  | FK → product_grades.id (RESTRICT) |  |
| `ordered_crates` | integer | yes |  |  |  |
| `ordered_kg` | numeric(12, 3) | yes |  |  |  |
| `unit_price` | numeric(14, 2) | yes |  |  |  |
| `price_unit` | varchar(10) | yes |  |  |  |
| `received_crates` | integer | no | 0 |  |  |
| `received_kg` | numeric(12, 3) | no | 0 |  |  |
| `notes` | text | yes |  |  |  |
| `reference_price_id` | uuid | yes |  | FK → supplier_prices.id (RESTRICT) | The recorded dealer price this line's price was based on (migration 0012), so the difference from the dealer's latest price stays visible. NULL = typed without one. |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_purchase_order_items_line`: (po_id, line_no)
- **Unique** `uq_purchase_order_items_ref`: (id, po_id, product_id)
- **Check** `ck_purchase_order_items_kg_positive`: `ordered_kg IS NULL OR ordered_kg > 0`
- **Check** `ck_purchase_order_items_received_nonneg`: `received_crates >= 0 AND received_kg >= 0`
- **Check** `ck_purchase_order_items_price_nonneg`: `unit_price IS NULL OR unit_price >= 0`
- **Check** `ck_purchase_order_items_line_no_positive`: `line_no > 0`
- **Check** `ck_purchase_order_items_crates_positive`: `ordered_crates IS NULL OR ordered_crates > 0`
- **Check** `ck_purchase_order_items_price_unit_with_price`: `(unit_price IS NULL) = (price_unit IS NULL)`
- **Check** `ck_purchase_order_items_orders_something`: `ordered_crates IS NOT NULL OR ordered_kg IS NOT NULL`
- **Check** `ck_purchase_order_items_price_unit`: `price_unit IS NULL OR price_unit IN ('KG', 'CRATE')`
- **Unique index** `uq_purchase_order_items_product_grade`: (po_id, product_id, grade_id)
- **Index** `ix_purchase_order_items_reference_price_id`: (reference_price_id)

#### `goods_receipt_items` <span class="badge b-unrouted">API only</span>

What arrived for one PO line. Crates and kilograms are independent measurements. *(class `GoodsReceiptItem`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `grn_id` | uuid | no |  | FK → goods_receipts.id (CASCADE) |  |
| `po_id` | uuid | no |  | FK → purchase_order_items.po_id (RESTRICT), goods_receipts.po_id (CASCADE) |  |
| `po_item_id` | uuid | no |  | FK → purchase_order_items.id (RESTRICT) |  |
| `product_id` | uuid | no |  | FK → purchase_order_items.product_id (RESTRICT), products.id (RESTRICT) |  |
| `line_no` | integer | no |  |  |  |
| `crate_type_id` | uuid | yes |  | FK → crate_types.id (RESTRICT) |  |
| `received_crates` | integer | yes |  |  |  |
| `weight_method` | varchar(12) | yes |  |  |  |
| `gross_kg` | numeric(12, 3) | yes |  |  |  |
| `tare_kg` | numeric(12, 3) | yes |  |  |  |
| `net_kg` | numeric(12, 3) | yes |  |  |  |
| `damaged_crates` | integer | yes |  |  |  |
| `damaged_kg` | numeric(12, 3) | yes |  |  |  |
| `notes` | text | yes |  |  |  |
| `ordered_crates_at_verify` | integer | yes |  |  |  |
| `ordered_kg_at_verify` | numeric(12, 3) | yes |  |  |  |
| `prev_received_crates_at_verify` | integer | yes |  |  |  |
| `prev_received_kg_at_verify` | numeric(12, 3) | yes |  |  |  |
| `over_crates` | integer | yes |  |  |  |
| `over_kg` | numeric(12, 3) | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_goods_receipt_items_po_item`: (grn_id, po_item_id)
- **Unique** `uq_goods_receipt_items_ref`: (id, grn_id, product_id)
- **Unique** `uq_goods_receipt_items_line`: (grn_id, line_no)
- **Check** `ck_goods_receipt_items_receives_something`: `COALESCE(received_crates, 0) > 0 OR COALESCE(net_kg, 0) > 0`
- **Check** `ck_goods_receipt_items_weight_consistent`: `(net_kg IS NULL AND weight_method IS NULL AND gross_kg IS NULL AND tare_kg IS NULL) OR (weight_method = 'NET' AND net_kg IS NOT NULL     AND gross_kg IS NULL AND tare_kg IS NULL) OR (weight_method = 'GROSS_TARE' AND gross_kg IS NOT NULL AND tare_kg IS NOT N…`
- **Check** `ck_goods_receipt_items_damaged_crates_within_received`: `damaged_crates IS NULL OR (damaged_crates >= 0 AND damaged_crates <= COALESCE(received_crates, 0))`
- **Check** `ck_goods_receipt_items_crates_nonneg`: `received_crates IS NULL OR received_crates >= 0`
- **Check** `ck_goods_receipt_items_line_no_positive`: `line_no > 0`
- **Check** `ck_goods_receipt_items_damaged_kg_within_received`: `damaged_kg IS NULL OR (damaged_kg >= 0 AND damaged_kg <= COALESCE(net_kg, 0))`
- **Check** `ck_goods_receipt_items_net_nonneg`: `net_kg IS NULL OR net_kg >= 0`
- **Index** `ix_goods_receipt_items_po_item_id`: (po_item_id)

### 7.5.7 Quality inspections and batches

<p class="small">Source: <code>backend/app/models/quality.py</code></p>

#### `quality_inspections` <span class="badge b-unrouted">API only</span>

Inspection of (part of) one verified GRN line. *(class `QualityInspection`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `inspection_number` | varchar(20) | no |  |  |  |
| `grn_id` | uuid | no |  | FK → goods_receipt_items.grn_id (RESTRICT) |  |
| `grn_item_id` | uuid | no |  | FK → goods_receipt_items.id (RESTRICT) |  |
| `product_id` | uuid | no |  | FK → goods_receipt_items.product_id (RESTRICT), products.id (RESTRICT) |  |
| `supplier_id` | uuid | no |  | FK → suppliers.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `status` | varchar(12) | no | DRAFT |  |  |
| `inspected_at` | timestamptz | no |  |  |  |
| `inspector_id` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `observations` | text | yes |  |  |  |
| `notes` | text | yes |  |  |  |
| `harvest_date` | date | yes |  |  | Actual dates supplied by the supplier / on the packaging (not estimates). |
| `supplier_best_before` | date | yes |  |  |  |
| `is_final` | boolean | no | false |  |  |
| `unaccounted_crates` | integer | yes |  |  |  |
| `unaccounted_kg` | numeric(12, 3) | yes |  |  |  |
| `variance_reason` | text | yes |  |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `completed_at` | timestamptz | yes |  |  |  |
| `completed_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancel_reason` | text | yes |  |  |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |

- **Unique** `uq_quality_inspections_inspection_number`: (inspection_number)
- **Check** `ck_quality_inspections_unaccounted_only_when_final`: `is_final OR (unaccounted_crates IS NULL AND unaccounted_kg IS NULL)`
- **Check** `ck_quality_inspections_variance_reason_required`: `COALESCE(unaccounted_crates, 0) = 0 AND COALESCE(unaccounted_kg, 0) = 0 OR variance_reason IS NOT NULL`
- **Check** `ck_quality_inspections_status_valid`: `status IN ('DRAFT', 'COMPLETED', 'CANCELLED')`
- **Check** `ck_quality_inspections_cancellation_recorded`: `status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)`
- **Check** `ck_quality_inspections_completion_recorded`: `status <> 'COMPLETED' OR (completed_at IS NOT NULL AND completed_by IS NOT NULL)`
- **Check** `ck_quality_inspections_unaccounted_nonneg`: `(unaccounted_crates IS NULL OR unaccounted_crates >= 0) AND (unaccounted_kg IS NULL OR unaccounted_kg >= 0)`
- **Index** `ix_quality_inspections_status`: (status)
- **Index** `ix_quality_inspections_grn_item_id`: (grn_item_id)
- **Unique index** `uq_quality_inspections_final_per_line`: (grn_item_id) WHERE `is_final AND status = 'COMPLETED'`
- **Index** `ix_quality_inspections_warehouse_id`: (warehouse_id)

#### `inspection_results` <span class="badge b-unrouted">API only</span>

One grade's share of an inspection. Crates and kg are measured independently. *(class `InspectionResult`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `inspection_id` | uuid | no |  | FK → quality_inspections.id (CASCADE) |  |
| `line_no` | integer | no |  |  |  |
| `grade_id` | uuid | no |  | FK → product_grades.id (RESTRICT) |  |
| `is_rejection` | boolean | no |  |  | Snapshot of the grade's rejection flag when the result was recorded. |
| `crates` | integer | yes |  |  |  |
| `kg` | numeric(12, 3) | yes |  |  |  |
| `rejection_reason` | text | yes |  |  |  |
| `created_at` | timestamptz | no | now() |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_inspection_results_grade`: (inspection_id, grade_id)
- **Unique** `uq_inspection_results_line`: (inspection_id, line_no)
- **Check** `ck_inspection_results_classifies_something`: `COALESCE(crates, 0) > 0 OR COALESCE(kg, 0) > 0`
- **Check** `ck_inspection_results_rejection_reason_required`: `NOT is_rejection OR rejection_reason IS NOT NULL`
- **Check** `ck_inspection_results_kg_nonneg`: `kg IS NULL OR kg >= 0`
- **Check** `ck_inspection_results_line_no_positive`: `line_no > 0`
- **Check** `ck_inspection_results_crates_nonneg`: `crates IS NULL OR crates >= 0`

#### `batches` <span class="badge b-impl">used by the UI</span>

A traceable lot created from ONE inspection result (one grade of one inspection). *(class `Batch`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `batch_code` | varchar(48) | no |  |  |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `grade_id` | uuid | yes |  | FK → product_grades.id (RESTRICT) |  |
| `supplier_id` | uuid | no |  | FK → suppliers.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) | Receiving warehouse. Stock may later be transferred elsewhere (see inventory_balances). |
| `po_id` | uuid | yes |  | FK → purchase_orders.id (RESTRICT) |  |
| `po_item_id` | uuid | yes |  | FK → purchase_order_items.id (RESTRICT) |  |
| `grn_id` | uuid | yes |  | FK → goods_receipts.id (RESTRICT) |  |
| `grn_item_id` | uuid | yes |  | FK → goods_receipt_items.id (RESTRICT) |  |
| `inspection_id` | uuid | yes |  | FK → quality_inspections.id (RESTRICT) |  |
| `inspection_result_id` | uuid | yes |  | FK → inspection_results.id (RESTRICT) | UNIQUE: one batch per inspection result, so re-submitting cannot create duplicates. |
| `unit_price` | numeric(14, 2) | yes |  |  | Purchase price per unit (simplified stock system; NULL for workflow batches). |
| `is_quarantine` | boolean | no |  |  |  |
| `status` | varchar(20) | no | PENDING_PUTAWAY |  |  |
| `initial_crates` | integer | yes |  |  |  |
| `initial_kg` | numeric(12, 3) | yes |  |  |  |
| `unassigned_crates` | integer | no | 0 |  |  |
| `unassigned_kg` | numeric(12, 3) | no | 0 |  |  |
| `received_at` | timestamptz | no |  |  |  |
| `received_date` | date | no |  |  | Business date (Asia/Karachi) of receipt; basis for the estimated expiry. |
| `harvest_date` | date | yes |  |  |  |
| `supplier_best_before` | date | yes |  |  |  |
| `estimated_expiry_date` | date | yes |  |  |  |
| `shelf_life_rule_id` | uuid | yes |  | FK → shelf_life_rules.id (RESTRICT) |  |
| `shelf_life_value` | integer | yes |  |  |  |
| `shelf_life_unit` | varchar(10) | yes |  |  |  |
| `origin_device_id` | uuid | yes |  | FK → devices.id (RESTRICT) | Device that created the batch offline (device-prefixed batch code, ADR-002). |
| `created_offline` | boolean | no | false |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_batches_quarantine_ref`: (id, is_quarantine)
- **Unique** `uq_batches_batch_code`: (batch_code)
- **Unique** `uq_batches_inspection_result_id`: (inspection_result_id)
- **Check** `ck_batches_unassigned_kg_range`: `unassigned_kg >= 0 AND unassigned_kg <= COALESCE(initial_kg, 0)`
- **Check** `ck_batches_unit_price_nonneg`: `unit_price IS NULL OR unit_price >= 0`
- **Check** `ck_batches_batch_code_format`: `batch_code ~ '^[A-Z0-9][A-Z0-9_-]{3,47}$'`
- **Check** `ck_batches_status_valid`: `status IN ('PENDING_PUTAWAY', 'PARTIALLY_PUT_AWAY', 'PUT_AWAY')`
- **Check** `ck_batches_initial_crates_nonneg`: `initial_crates IS NULL OR initial_crates >= 0`
- **Check** `ck_batches_initial_kg_nonneg`: `initial_kg IS NULL OR initial_kg >= 0`
- **Check** `ck_batches_unassigned_crates_range`: `unassigned_crates >= 0 AND unassigned_crates <= COALESCE(initial_crates, 0)`
- **Index** `ix_batches_supplier_id`: (supplier_id)
- **Index** `ix_batches_product_grade`: (product_id, grade_id)
- **Index** `ix_batches_warehouse_status`: (warehouse_id, status)
- **Index** `ix_batches_grn_id`: (grn_id)

### 7.5.8 Inventory ledger, balances and putaway

<p class="small">Source: <code>backend/app/models/inventory.py</code></p>

#### `inventory_balances` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `InventoryBalance`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `is_quarantine` | boolean | no |  | FK → batches.is_quarantine (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouse_locations.warehouse_id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `location_type` | varchar(10) | no |  | FK → warehouse_locations.location_type (RESTRICT) |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `crates` | integer | no | 0 |  |  |
| `kg` | numeric(12, 3) | no | 0 |  |  |
| `reserved_crates` | integer | no | 0 |  | Set aside for sales orders; available = on hand - reserved. Physical stock is unchanged. |
| `reserved_kg` | numeric(12, 3) | no | 0 |  |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_inventory_balances_batch_location`: (batch_id, location_id)
- **Check** `ck_inventory_balances_reserved_within_on_hand`: `reserved_crates >= 0 AND reserved_crates <= crates AND reserved_kg >= 0 AND reserved_kg <= kg`
- **Check** `ck_inventory_balances_crates_nonneg`: `crates >= 0`
- **Check** `ck_inventory_balances_location_matches_quarantine`: `(is_quarantine AND location_type = 'QUARANTINE') OR (NOT is_quarantine AND location_type = 'BIN')`
- **Check** `ck_inventory_balances_kg_nonneg`: `kg >= 0`
- **Index** `ix_inventory_balances_product_warehouse`: (product_id, warehouse_id)
- **Index** `ix_inventory_balances_location_id`: (location_id)

#### `putaway_operations` <span class="badge b-unrouted">API only</span>

One confirmed putaway of a batch, possibly split across several locations. *(class `PutawayOperation`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `putaway_number` | varchar(20) | no |  |  |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `performed_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `performed_at` | timestamptz | no | now() |  |  |
| `notes` | text | yes |  |  |  |
| `idempotency_key` | uuid | no |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_putaway_operations_idempotency_key`: (idempotency_key)
- **Unique** `uq_putaway_operations_putaway_number`: (putaway_number)
- **Index** `ix_putaway_operations_batch_id`: (batch_id)

#### `putaway_lines` <span class="badge b-unrouted">API only</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `PutawayLine`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `putaway_id` | uuid | no |  | FK → putaway_operations.id (CASCADE) |  |
| `line_no` | integer | no |  |  |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `crates` | integer | no |  |  |  |
| `kg` | numeric(12, 3) | no |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_putaway_lines_location`: (putaway_id, location_id)
- **Unique** `uq_putaway_lines_line`: (putaway_id, line_no)
- **Check** `ck_putaway_lines_line_no_positive`: `line_no > 0`
- **Check** `ck_putaway_lines_moves_something`: `crates > 0 OR kg > 0`
- **Check** `ck_putaway_lines_qty_nonneg`: `crates >= 0 AND kg >= 0`

#### `inventory_movements` <span class="badge b-impl">used by the UI</span>

Append-only stock ledger entry. Signed deltas; balance_after_* = state after the entry. *(class `InventoryMovement`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `movement_type` | varchar(30) | no |  |  |  |
| `batch_id` | uuid | no |  | FK → inventory_balances.batch_id (RESTRICT) |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → inventory_balances.location_id (RESTRICT) |  |
| `crates_delta` | integer | no |  |  |  |
| `kg_delta` | numeric(12, 3) | no |  |  |  |
| `balance_after_crates` | integer | no |  |  |  |
| `balance_after_kg` | numeric(12, 3) | no |  |  |  |
| `reference_type` | varchar(30) | no |  |  |  |
| `reference_id` | uuid | no |  |  |  |
| `putaway_line_id` | uuid | yes |  | FK → putaway_lines.id (RESTRICT) | The putaway line that produced this entry (putaway movements only). |
| `dedupe_key` | varchar(120) | no |  |  | UNIQUE per source posting (e.g. "transfer:<id>:out", "wastage:<id>"): the same document line can never post twice, whatever the request path. |
| `from_location_id` | uuid | yes |  | FK → warehouse_locations.id (RESTRICT) | For transfers: where stock came from / went to (the balance changed is `location_id`). |
| `to_location_id` | uuid | yes |  | FK → warehouse_locations.id (RESTRICT) |  |
| `sales_order_id` | uuid | yes |  | FK → sales_orders.id (RESTRICT) | DISPATCH rows: the customer order they fulfil. |
| `related_movement_id` | uuid | yes |  | FK → inventory_movements.id (RESTRICT) | TRANSFER_IN points at its TRANSFER_OUT. |
| `actor_id` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `occurred_at` | timestamptz | no | now() |  |  |
| `notes` | text | yes |  |  |  |
| `idempotency_key` | uuid | no |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_inventory_movements_dedupe_key`: (dedupe_key)
- **Unique** `uq_inventory_movements_putaway_line_id`: (putaway_line_id)
- **Check** `ck_inventory_movements_delta_sign_matches_type`: `(movement_type IN ('PUTAWAY', 'QUARANTINE_PLACEMENT', 'TRANSFER_IN', 'ADJUSTMENT_INCREASE', 'RECONCILIATION_INCREASE', 'STOCK_IN') AND crates_delta >= 0 AND kg_delta >= 0) OR (movement_type IN ('TRANSFER_OUT', 'ADJUSTMENT_DECREASE', 'RECONCILIATION_DECREASE…`
- **Check** `ck_inventory_movements_changes_something`: `crates_delta <> 0 OR kg_delta <> 0`
- **Check** `ck_inventory_movements_movement_type_valid`: `movement_type IN ('PUTAWAY', 'QUARANTINE_PLACEMENT', 'TRANSFER_OUT', 'TRANSFER_IN', 'ADJUSTMENT_INCREASE', 'ADJUSTMENT_DECREASE', 'RECONCILIATION_INCREASE', 'RECONCILIATION_DECREASE', 'WASTAGE', 'DISPATCH', 'STOCK_IN', 'STOCK_OUT')`
- **Check** `ck_inventory_movements_balance_after_nonneg`: `balance_after_crates >= 0 AND balance_after_kg >= 0`
- **Index** `ix_inventory_movements_reference`: (reference_type, reference_id)
- **Index** `ix_inventory_movements_warehouse`: (warehouse_id, occurred_at)
- **Index** `ix_inventory_movements_batch`: (batch_id, occurred_at)

### 7.5.9 Stock In / Stock Out documents (simplified system)

<p class="small">Source: <code>backend/app/models/stock_moves.py</code></p>

#### `stock_issues` <span class="badge b-impl">used by the UI</span>

A confirmed Stock Out. Its per-batch quantities are its STOCK_OUT ledger rows. *(class `StockIssue`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `issue_number` | varchar(20) | no |  |  |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `quantity` | integer | no |  |  |  |
| `reason` | varchar(20) | no |  |  |  |
| `reference` | varchar(80) | yes |  |  | Who / what the stock was issued to (requisition, department, job number ...). |
| `notes` | text | yes |  |  |  |
| `performed_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `performed_at` | timestamptz | no | now() |  |  |
| `idempotency_key` | uuid | no |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_stock_issues_issue_number`: (issue_number)
- **Unique** `uq_stock_issues_idempotency_key`: (idempotency_key)
- **Check** `ck_stock_issues_quantity_positive`: `quantity > 0`
- **Check** `ck_stock_issues_reason_valid`: `reason IN ('GENERAL', 'INTERNAL_USE', 'DAMAGED', 'EXPIRED', 'OTHER')`
- **Check** `ck_stock_issues_other_needs_notes`: `reason <> 'OTHER' OR notes IS NOT NULL`
- **Index** `ix_stock_issues_product`: (product_id, performed_at)
- **Index** `ix_stock_issues_warehouse_id`: (warehouse_id)

#### `stock_receipts` <span class="badge b-impl">used by the UI</span>

A confirmed Stock In: received quantity, purchase cost and where it came from. *(class `StockReceipt`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `receipt_number` | varchar(20) | no |  |  |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `supplier_id` | uuid | no |  | FK → suppliers.id (RESTRICT) | The dealer the stock came from (a batch always has a supplier). |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) | The bin the stock was placed in. |
| `po_id` | uuid | yes |  | FK → purchase_orders.id (RESTRICT) | Optional link to the purchase order this delivery belongs to (the order is not changed). |
| `po_item_id` | uuid | yes |  | FK → purchase_order_items.id (RESTRICT) |  |
| `quantity` | integer | no |  |  |  |
| `unit_cost` | numeric(14, 2) | no |  |  | Purchase cost per unit. |
| `received_date` | date | no |  |  | Business date (Asia/Karachi) the stock was received; the FIFO priority of its batch. |
| `lot_number` | varchar(64) | yes |  |  | The dealer's own batch / lot number, as printed on the goods (free text). |
| `reference` | varchar(80) | yes |  |  | Delivery note / invoice number. |
| `notes` | text | yes |  |  |  |
| `performed_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `performed_at` | timestamptz | no | now() |  |  |
| `idempotency_key` | uuid | no |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_stock_receipts_batch_id`: (batch_id)
- **Unique** `uq_stock_receipts_receipt_number`: (receipt_number)
- **Unique** `uq_stock_receipts_idempotency_key`: (idempotency_key)
- **Check** `ck_stock_receipts_po_item_needs_po`: `po_item_id IS NULL OR po_id IS NOT NULL`
- **Check** `ck_stock_receipts_unit_cost_positive`: `unit_cost > 0`
- **Check** `ck_stock_receipts_quantity_positive`: `quantity > 0`
- **Index** `ix_stock_receipts_product`: (product_id, received_date)
- **Index** `ix_stock_receipts_po_id`: (po_id)
- **Index** `ix_stock_receipts_supplier_id`: (supplier_id)

### 7.5.10 Stock operations: transfers, adjustments, counts, wastage

<p class="small">Source: <code>backend/app/models/stock_ops.py</code></p>

#### `stock_counts` <span class="badge b-unrouted">API only</span>

Physical count session. Never changes stock: approval generates adjustments. *(class `StockCount`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `count_number` | varchar(20) | no |  |  |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `location_id` | uuid | yes |  | FK → warehouse_locations.id (RESTRICT) | Scope: NULL = whole warehouse, else a zone / rack / bin / quarantine area (incl. children). |
| `status` | varchar(12) | no | OPEN |  |  |
| `notes` | text | yes |  |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `submitted_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `submitted_at` | timestamptz | yes |  |  |  |
| `reviewed_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `reviewed_at` | timestamptz | yes |  |  |  |
| `review_notes` | text | yes |  |  |  |
| `returned_at` | timestamptz | yes |  |  |  |
| `return_reason` | text | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancel_reason` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |

- **Unique** `uq_stock_counts_count_number`: (count_number)
- **Check** `ck_stock_counts_review_recorded`: `status <> 'APPROVED' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)`
- **Check** `ck_stock_counts_status_valid`: `status IN ('OPEN', 'SUBMITTED', 'APPROVED', 'CANCELLED')`
- **Index** `ix_stock_counts_warehouse_status`: (warehouse_id, status)

#### `stock_count_lines` <span class="badge b-unrouted">API only</span>

Expected (system) quantity snapshot at session creation vs physically counted values. *(class `StockCountLine`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `count_id` | uuid | no |  | FK → stock_counts.id (CASCADE) |  |
| `line_no` | integer | no |  |  |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `system_crates` | integer | no |  |  |  |
| `system_kg` | numeric(12, 3) | no |  |  |  |
| `physical_crates` | integer | yes |  |  |  |
| `physical_kg` | numeric(12, 3) | yes |  |  |  |
| `counted_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `counted_at` | timestamptz | yes |  |  |  |
| `notes` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_stock_count_lines_physical_nonneg`: `(physical_crates IS NULL OR physical_crates >= 0) AND (physical_kg IS NULL OR physical_kg >= 0)`
- **Check** `ck_stock_count_lines_system_nonneg`: `system_crates >= 0 AND system_kg >= 0`
- **Unique index** `uq_stock_count_lines_line`: (count_id, line_no)
- **Unique index** `uq_stock_count_lines_balance`: (count_id, batch_id, location_id)

#### `stock_adjustments` <span class="badge b-unrouted">API only</span>

Signed correction of one (batch, location) balance. *(class `StockAdjustment`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `adjustment_number` | varchar(20) | no |  |  |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `adjustment_type` | varchar(30) | no |  |  |  |
| `crates_delta` | integer | no |  |  |  |
| `kg_delta` | numeric(12, 3) | no |  |  |  |
| `reason` | text | no |  |  |  |
| `notes` | text | yes |  |  |  |
| `status` | varchar(20) | no | DRAFT |  |  |
| `expected_crates` | integer | yes |  |  | For count reconciliations: the system quantity the variance was measured against. |
| `expected_kg` | numeric(12, 3) | yes |  |  |  |
| `stock_count_line_id` | uuid | yes |  | FK → stock_count_lines.id (RESTRICT) |  |
| `requested_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `submitted_at` | timestamptz | yes |  |  |  |
| `approved_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `approved_at` | timestamptz | yes |  |  |  |
| `rejected_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `rejected_at` | timestamptz | yes |  |  |  |
| `rejection_reason` | text | yes |  |  |  |
| `applied_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `applied_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancel_reason` | text | yes |  |  |  |
| `balance_before_crates` | integer | yes |  |  | Balance immediately before / after application (also in the ledger and audit log). |
| `balance_before_kg` | numeric(12, 3) | yes |  |  |  |
| `balance_after_crates` | integer | yes |  |  |  |
| `balance_after_kg` | numeric(12, 3) | yes |  |  |  |
| `movement_id` | uuid | yes |  | FK → inventory_movements.id (RESTRICT) |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |

- **Unique** `uq_stock_adjustments_movement_id`: (movement_id)
- **Unique** `uq_stock_adjustments_stock_count_line_id`: (stock_count_line_id)
- **Unique** `uq_stock_adjustments_adjustment_number`: (adjustment_number)
- **Check** `ck_stock_adjustments_rejection_reason_required`: `status <> 'REJECTED' OR rejection_reason IS NOT NULL`
- **Check** `ck_stock_adjustments_status_valid`: `status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'APPLIED', 'CANCELLED')`
- **Check** `ck_stock_adjustments_type_valid`: `adjustment_type IN ('QUANTITY_CORRECTION', 'PHYSICAL_COUNT', 'DATA_ENTRY', 'OTHER')`
- **Check** `ck_stock_adjustments_changes_something`: `crates_delta <> 0 OR kg_delta <> 0`
- **Check** `ck_stock_adjustments_reason_required`: `length(trim(reason)) >= 3`
- **Check** `ck_stock_adjustments_approval_recorded`: `status NOT IN ('APPROVED', 'APPLIED') OR approved_by IS NOT NULL`
- **Check** `ck_stock_adjustments_applied_state`: `status <> 'APPLIED' OR (movement_id IS NOT NULL AND applied_at IS NOT NULL)`
- **Index** `ix_stock_adjustments_status`: (status)
- **Index** `ix_stock_adjustments_warehouse_id`: (warehouse_id)
- **Index** `ix_stock_adjustments_batch_id`: (batch_id)

#### `stock_transfers` <span class="badge b-unrouted">API only</span>

Move part of a batch's balance from one location to another (same or other warehouse). *(class `StockTransfer`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `transfer_number` | varchar(20) | no |  |  |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `source_warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `source_location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `dest_warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `dest_location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `crates` | integer | no |  |  |  |
| `kg` | numeric(12, 3) | no |  |  |  |
| `reason` | text | no |  |  |  |
| `notes` | text | yes |  |  |  |
| `status` | varchar(20) | no | DRAFT |  |  |
| `requested_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `submitted_at` | timestamptz | yes |  |  |  |
| `approved_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `approved_at` | timestamptz | yes |  |  |  |
| `rejected_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `rejected_at` | timestamptz | yes |  |  |  |
| `rejection_reason` | text | yes |  |  |  |
| `dispatched_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `dispatched_at` | timestamptz | yes |  |  |  |
| `completed_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `completed_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancel_reason` | text | yes |  |  |  |
| `out_movement_id` | uuid | yes |  | FK → inventory_movements.id (RESTRICT) |  |
| `in_movement_id` | uuid | yes |  | FK → inventory_movements.id (RESTRICT) |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |

- **Unique** `uq_stock_transfers_transfer_number`: (transfer_number)
- **Check** `ck_stock_transfers_qty_positive`: `crates >= 0 AND kg >= 0 AND (crates > 0 OR kg > 0)`
- **Check** `ck_stock_transfers_different_locations`: `source_location_id <> dest_location_id`
- **Check** `ck_stock_transfers_approval_recorded`: `status NOT IN ('APPROVED', 'IN_TRANSIT', 'COMPLETED') OR approved_by IS NOT NULL`
- **Check** `ck_stock_transfers_in_transit_state`: `status <> 'IN_TRANSIT' OR (out_movement_id IS NOT NULL AND in_movement_id IS NULL)`
- **Check** `ck_stock_transfers_completed_state`: `status <> 'COMPLETED' OR (out_movement_id IS NOT NULL AND in_movement_id IS NOT NULL)`
- **Check** `ck_stock_transfers_status_valid`: `status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'IN_TRANSIT', 'COMPLETED', 'REJECTED', 'CANCELLED')`
- **Check** `ck_stock_transfers_rejection_reason_required`: `status <> 'REJECTED' OR rejection_reason IS NOT NULL`
- **Index** `ix_stock_transfers_batch_id`: (batch_id)
- **Index** `ix_stock_transfers_dest_wh`: (dest_warehouse_id)
- **Index** `ix_stock_transfers_status`: (status)
- **Index** `ix_stock_transfers_source_wh`: (source_warehouse_id)

#### `wastage_records` <span class="badge b-unrouted">API only</span>

Loss of stock from one (batch, location). Same lifecycle as adjustments. *(class `WastageRecord`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `wastage_number` | varchar(20) | no |  |  |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `crates` | integer | no |  |  |  |
| `kg` | numeric(12, 3) | no |  |  |  |
| `reason` | varchar(30) | no |  |  |  |
| `description` | text | no |  |  |  |
| `occurred_at` | timestamptz | no |  |  |  |
| `status` | varchar(20) | no | DRAFT |  |  |
| `reported_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `submitted_at` | timestamptz | yes |  |  |  |
| `approved_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `approved_at` | timestamptz | yes |  |  |  |
| `rejected_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `rejected_at` | timestamptz | yes |  |  |  |
| `rejection_reason` | text | yes |  |  |  |
| `applied_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `applied_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancel_reason` | text | yes |  |  |  |
| `balance_before_crates` | integer | yes |  |  |  |
| `balance_before_kg` | numeric(12, 3) | yes |  |  |  |
| `balance_after_crates` | integer | yes |  |  |  |
| `balance_after_kg` | numeric(12, 3) | yes |  |  |  |
| `movement_id` | uuid | yes |  | FK → inventory_movements.id (RESTRICT) |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |

- **Unique** `uq_wastage_records_movement_id`: (movement_id)
- **Unique** `uq_wastage_records_wastage_number`: (wastage_number)
- **Check** `ck_wastage_records_applied_state`: `status <> 'APPLIED' OR (movement_id IS NOT NULL AND applied_at IS NOT NULL)`
- **Check** `ck_wastage_records_rejection_reason_required`: `status <> 'REJECTED' OR rejection_reason IS NOT NULL`
- **Check** `ck_wastage_records_status_valid`: `status IN ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED', 'APPLIED', 'CANCELLED')`
- **Check** `ck_wastage_records_reason_valid`: `reason IN ('SPOILAGE', 'PHYSICAL_DAMAGE', 'HANDLING_LOSS', 'QUALITY_DETERIORATION', 'OTHER')`
- **Check** `ck_wastage_records_qty_positive`: `crates >= 0 AND kg >= 0 AND (crates > 0 OR kg > 0)`
- **Check** `ck_wastage_records_description_required`: `length(trim(description)) >= 3`
- **Check** `ck_wastage_records_approval_recorded`: `status NOT IN ('APPROVED', 'APPLIED') OR approved_by IS NOT NULL`
- **Index** `ix_wastage_records_status`: (status)
- **Index** `ix_wastage_records_warehouse_id`: (warehouse_id)
- **Index** `ix_wastage_records_batch_id`: (batch_id)

### 7.5.11 Sales, reservations, picking and dispatch

<p class="small">Source: <code>backend/app/models/sales.py</code></p>

#### `sales_orders` <span class="badge b-unrouted">API only</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `SalesOrder`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `order_number` | varchar(20) | no |  |  |  |
| `customer_id` | uuid | no |  | FK → customers.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `order_date` | date | no |  |  |  |
| `requested_delivery_date` | date | yes |  |  |  |
| `delivery_address` | text | yes |  |  |  |
| `status` | varchar(24) | no | DRAFT |  |  |
| `notes` | text | yes |  |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `submitted_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `submitted_at` | timestamptz | yes |  |  |  |
| `confirmed_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `confirmed_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancel_reason` | text | yes |  |  |  |
| `short_closed_by` | uuid | yes |  | FK → users.id (RESTRICT) | Partially dispatched orders closed without the remainder (reason required). |
| `short_closed_at` | timestamptz | yes |  |  |  |
| `short_close_reason` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |

- **Unique** `uq_sales_orders_order_number`: (order_number)
- **Check** `ck_sales_orders_delivery_after_order`: `requested_delivery_date IS NULL OR requested_delivery_date >= order_date`
- **Check** `ck_sales_orders_cancel_recorded`: `status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)`
- **Check** `ck_sales_orders_status_valid`: `status IN ('DRAFT', 'SUBMITTED', 'CONFIRMED', 'PARTIALLY_RESERVED', 'RESERVED', 'PICKING', 'PARTIALLY_DISPATCHED', 'DISPATCHED', 'CANCELLED')`
- **Check** `ck_sales_orders_confirmation_recorded`: `status NOT IN ('CONFIRMED', 'PARTIALLY_RESERVED', 'RESERVED', 'PICKING', 'PARTIALLY_DISPATCHED', 'DISPATCHED') OR confirmed_by IS NOT NULL`
- **Index** `ix_sales_orders_status`: (status)
- **Index** `ix_sales_orders_warehouse`: (warehouse_id)
- **Index** `ix_sales_orders_customer`: (customer_id)

#### `dispatches` <span class="badge b-unrouted">API only</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `Dispatch`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `dispatch_number` | varchar(20) | no |  |  |  |
| `order_id` | uuid | no |  | FK → sales_orders.id (RESTRICT) |  |
| `customer_id` | uuid | no |  | FK → customers.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `status` | varchar(12) | no | DRAFT |  |  |
| `vehicle_no` | varchar(40) | yes |  |  |  |
| `driver_name` | varchar(120) | yes |  |  |  |
| `driver_phone` | varchar(40) | yes |  |  |  |
| `reference` | varchar(80) | yes |  |  |  |
| `notes` | text | yes |  |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `ready_at` | timestamptz | yes |  |  |  |
| `ready_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `dispatched_at` | timestamptz | yes |  |  |  |
| `dispatched_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancel_reason` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |

- **Unique** `uq_dispatches_dispatch_number`: (dispatch_number)
- **Check** `ck_dispatches_status_valid`: `status IN ('DRAFT', 'READY', 'DISPATCHED', 'CANCELLED')`
- **Check** `ck_dispatches_dispatch_recorded`: `status <> 'DISPATCHED' OR (dispatched_at IS NOT NULL AND dispatched_by IS NOT NULL)`
- **Index** `ix_dispatches_customer`: (customer_id)
- **Index** `ix_dispatches_order`: (order_id)
- **Index** `ix_dispatches_warehouse_status`: (warehouse_id, status)

#### `picking_tasks` <span class="badge b-unrouted">API only</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `PickingTask`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `picking_number` | varchar(20) | no |  |  |  |
| `order_id` | uuid | no |  | FK → sales_orders.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `status` | varchar(20) | no | PENDING |  |  |
| `assigned_to` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `assigned_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `assigned_at` | timestamptz | yes |  |  |  |
| `started_at` | timestamptz | yes |  |  |  |
| `completed_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `completed_at` | timestamptz | yes |  |  |  |
| `cancelled_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `cancelled_at` | timestamptz | yes |  |  |  |
| `cancel_reason` | text | yes |  |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `id` | uuid | no | py: uuid4 | PK |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |

- **Unique** `uq_picking_tasks_picking_number`: (picking_number)
- **Check** `ck_picking_tasks_assignee_present`: `status NOT IN ('ASSIGNED', 'IN_PROGRESS') OR assigned_to IS NOT NULL`
- **Check** `ck_picking_tasks_status_valid`: `status IN ('PENDING', 'ASSIGNED', 'IN_PROGRESS', 'PARTIALLY_PICKED', 'PICKED', 'EXCEPTION', 'CANCELLED')`
- **Index** `ix_picking_tasks_order`: (order_id)
- **Index** `ix_picking_tasks_assignee`: (assigned_to)
- **Index** `ix_picking_tasks_warehouse_status`: (warehouse_id, status)

#### `sales_order_lines` <span class="badge b-unrouted">API only</span>

Customer-requested quantities. Never changed after submission. *(class `SalesOrderLine`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `order_id` | uuid | no |  | FK → sales_orders.id (CASCADE) |  |
| `line_no` | integer | no |  |  |  |
| `product_id` | uuid | no |  | FK → products.id (RESTRICT) |  |
| `grade_id` | uuid | yes |  | FK → product_grades.id (RESTRICT) | NULL = any saleable grade. |
| `ordered_crates` | integer | yes |  |  |  |
| `ordered_kg` | numeric(12, 3) | yes |  |  |  |
| `unit_price` | numeric(12, 2) | yes |  |  |  |
| `price_unit` | varchar(5) | no | KG |  |  |
| `notes` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_sales_order_lines_price_nonneg`: `unit_price IS NULL OR unit_price >= 0`
- **Check** `ck_sales_order_lines_line_no_positive`: `line_no > 0`
- **Check** `ck_sales_order_lines_price_unit_valid`: `price_unit IN ('KG', 'CRATE')`
- **Check** `ck_sales_order_lines_qty_present`: `ordered_crates IS NOT NULL OR ordered_kg IS NOT NULL`
- **Check** `ck_sales_order_lines_qty_positive`: `(ordered_crates IS NULL OR ordered_crates > 0) AND (ordered_kg IS NULL OR ordered_kg > 0)`
- **Unique index** `uq_sales_order_lines_line`: (order_id, line_no)

#### `stock_reservations` <span class="badge b-unrouted">API only</span>

Stock set aside on one (batch, location) for one order line. Never moves stock. *(class `StockReservation`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `order_id` | uuid | no |  | FK → sales_orders.id (RESTRICT) |  |
| `order_line_id` | uuid | no |  | FK → sales_order_lines.id (RESTRICT) |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `warehouse_id` | uuid | no |  | FK → warehouses.id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `reserved_crates` | integer | no |  |  |  |
| `reserved_kg` | numeric(12, 3) | no |  |  |  |
| `consumed_crates` | integer | no | 0 |  |  |
| `consumed_kg` | numeric(12, 3) | no | 0 |  |  |
| `released_crates` | integer | no | 0 |  |  |
| `released_kg` | numeric(12, 3) | no | 0 |  |  |
| `status` | varchar(20) | no | ACTIVE |  |  |
| `allocation_basis` | varchar(20) | no |  |  | Which date ranked this batch (FEFO) or FIFO fallback, and its value. |
| `allocation_date` | date | no |  |  |  |
| `allocation_rank` | integer | no |  |  |  |
| `created_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `created_at` | timestamptz | no | now() |  |  |
| `released_at` | timestamptz | yes |  |  |  |
| `released_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `release_reason` | text | yes |  |  |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_stock_reservations_reserved_nonneg`: `reserved_crates >= 0 AND reserved_kg >= 0`
- **Check** `ck_stock_reservations_usage_within_reserved`: `consumed_crates + released_crates <= reserved_crates AND consumed_kg + released_kg <= reserved_kg`
- **Check** `ck_stock_reservations_status_valid`: `status IN ('ACTIVE', 'PARTIALLY_CONSUMED', 'CONSUMED', 'RELEASED', 'CANCELLED')`
- **Check** `ck_stock_reservations_reserves_something`: `reserved_crates > 0 OR reserved_kg > 0`
- **Check** `ck_stock_reservations_basis_valid`: `allocation_basis IN ('BEST_BEFORE', 'ESTIMATED_EXPIRY', 'RECEIVED_DATE')`
- **Check** `ck_stock_reservations_usage_nonneg`: `consumed_crates >= 0 AND consumed_kg >= 0 AND released_crates >= 0 AND released_kg >= 0`
- **Index** `ix_stock_reservations_line`: (order_line_id)
- **Index** `ix_stock_reservations_order`: (order_id)
- **Index** `ix_stock_reservations_balance`: (batch_id, location_id)

#### `picking_task_lines` <span class="badge b-unrouted">API only</span>

One reservation to pick. `to_pick_*` NULL = unit not reserved (measured only). *(class `PickingTaskLine`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `task_id` | uuid | no |  | FK → picking_tasks.id (RESTRICT) |  |
| `reservation_id` | uuid | no |  | FK → stock_reservations.id (RESTRICT) |  |
| `order_line_id` | uuid | no |  | FK → sales_order_lines.id (RESTRICT) |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `sequence` | integer | no |  |  |  |
| `to_pick_crates` | integer | yes |  |  |  |
| `to_pick_kg` | numeric(12, 3) | yes |  |  |  |
| `picked_crates` | integer | no | 0 |  |  |
| `picked_kg` | numeric(12, 3) | no | 0 |  |  |
| `dispatched_crates` | integer | no | 0 |  |  |
| `dispatched_kg` | numeric(12, 3) | no | 0 |  |  |
| `status` | varchar(20) | no | PENDING |  |  |
| `scanned_code` | varchar(64) | yes |  |  |  |
| `scanned_at` | timestamptz | yes |  |  |  |
| `scanned_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `picked_at` | timestamptz | yes |  |  |  |
| `picked_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_picking_task_lines_dispatch_within_picked`: `dispatched_crates >= 0 AND dispatched_kg >= 0 AND dispatched_crates <= picked_crates AND dispatched_kg <= picked_kg`
- **Check** `ck_picking_task_lines_picked_nonneg`: `picked_crates >= 0 AND picked_kg >= 0`
- **Check** `ck_picking_task_lines_to_pick_nonneg`: `(to_pick_crates IS NULL OR to_pick_crates >= 0) AND (to_pick_kg IS NULL OR to_pick_kg >= 0)`
- **Check** `ck_picking_task_lines_status_valid`: `status IN ('PENDING', 'PARTIALLY_PICKED', 'PICKED', 'EXCEPTION', 'SHORT', 'CANCELLED')`
- **Check** `ck_picking_task_lines_no_over_pick`: `(to_pick_crates IS NULL OR picked_crates <= to_pick_crates) AND (to_pick_kg IS NULL OR picked_kg <= to_pick_kg)`
- **Index** `ix_picking_task_lines_task`: (task_id)
- **Index** `ix_picking_task_lines_reservation`: (reservation_id)

#### `picking_exceptions` <span class="badge b-unrouted">API only</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `PickingException`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `task_line_id` | uuid | no |  | FK → picking_task_lines.id (RESTRICT) |  |
| `task_id` | uuid | no |  | FK → picking_tasks.id (RESTRICT) |  |
| `exception_type` | varchar(24) | no |  |  |  |
| `crates` | integer | yes |  |  |  |
| `kg` | numeric(12, 3) | yes |  |  |  |
| `scanned_code` | varchar(64) | yes |  |  |  |
| `notes` | text | no |  |  |  |
| `status` | varchar(10) | no | OPEN |  |  |
| `reported_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `reported_at` | timestamptz | no | now() |  |  |
| `resolution` | varchar(20) | yes |  |  |  |
| `resolution_notes` | text | yes |  |  |  |
| `resolved_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `resolved_at` | timestamptz | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_picking_exceptions_type_valid`: `exception_type IN ('SHORTAGE', 'DAMAGED', 'LOCATION_DISCREPANCY', 'WRONG_BATCH')`
- **Check** `ck_picking_exceptions_qty_nonneg`: `(crates IS NULL OR crates >= 0) AND (kg IS NULL OR kg >= 0)`
- **Check** `ck_picking_exceptions_status_valid`: `status IN ('OPEN', 'RESOLVED')`
- **Check** `ck_picking_exceptions_notes_required`: `length(trim(notes)) >= 3`
- **Check** `ck_picking_exceptions_resolution_valid`: `resolution IS NULL OR resolution IN ('RELEASE_SHORTFALL', 'REPICK', 'ACCEPT_AS_IS')`
- **Check** `ck_picking_exceptions_resolution_recorded`: `status <> 'RESOLVED' OR (resolution IS NOT NULL AND resolved_by IS NOT NULL)`
- **Index** `ix_picking_exceptions_status`: (status)
- **Index** `ix_picking_exceptions_line`: (task_line_id)

#### `dispatch_lines` <span class="badge b-unrouted">API only</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `DispatchLine`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `dispatch_id` | uuid | no |  | FK → dispatches.id (CASCADE) |  |
| `line_no` | integer | no |  |  |  |
| `order_line_id` | uuid | no |  | FK → sales_order_lines.id (RESTRICT) |  |
| `reservation_id` | uuid | no |  | FK → stock_reservations.id (RESTRICT) |  |
| `picking_line_id` | uuid | no |  | FK → picking_task_lines.id (RESTRICT) |  |
| `batch_id` | uuid | no |  | FK → batches.id (RESTRICT) |  |
| `location_id` | uuid | no |  | FK → warehouse_locations.id (RESTRICT) |  |
| `crates` | integer | no |  |  |  |
| `kg` | numeric(12, 3) | no |  |  |  |
| `movement_id` | uuid | yes |  | FK → inventory_movements.id (RESTRICT) |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_dispatch_lines_movement_id`: (movement_id)
- **Check** `ck_dispatch_lines_qty_positive`: `crates >= 0 AND kg >= 0 AND (crates > 0 OR kg > 0)`
- **Index** `ix_dispatch_lines_picking_line`: (picking_line_id)
- **Index** `ix_dispatch_lines_batch`: (batch_id)
- **Unique index** `uq_dispatch_lines_line`: (dispatch_id, line_no)

### 7.5.12 Alerts

<p class="small">Source: <code>backend/app/models/alerts.py</code></p>

#### `alert_evaluations` <span class="badge b-impl">used by the UI</span>

One evaluation run (for 'last evaluated' and throttling). *(class `AlertEvaluation`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `started_at` | timestamptz | no | now() |  |  |
| `finished_at` | timestamptz | yes |  |  |  |
| `triggered_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `source` | varchar(10) | no |  |  |  |
| `raised` | integer | no | 0 |  |  |
| `updated` | integer | no | 0 |  |  |
| `resolved` | integer | no | 0 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Index** `ix_alert_evaluations_started`: (started_at)

#### `alert_rules` <span class="badge b-impl">used by the UI</span>

Configurable thresholds. warehouse_id / product_id NULL = applies to all; the most specific enabled rule wins (product+warehouse > product > warehouse > global). *(class `AlertRule`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `rule_type` | varchar(32) | no |  |  |  |
| `warehouse_id` | uuid | yes |  | FK → warehouses.id (RESTRICT) |  |
| `product_id` | uuid | yes |  | FK → products.id (RESTRICT) |  |
| `threshold_kg` | numeric(14, 3) | yes |  |  |  |
| `threshold_crates` | integer | yes |  |  |  |
| `threshold_pct` | numeric(5, 2) | yes |  |  |  |
| `threshold_days` | integer | yes |  |  |  |
| `threshold_hours` | integer | yes |  |  |  |
| `severity` | varchar(10) | no |  |  |  |
| `is_enabled` | boolean | no | true |  |  |
| `description` | text | yes |  |  |  |
| `updated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_alert_rules_type_valid`: `rule_type IN ('EXPIRING', 'EXPIRED', 'LOW_STOCK', 'OVERSTOCK', 'HIGH_WASTAGE', 'PENDING_QC', 'PENDING_PUTAWAY', 'DELAYED_PO', 'PENDING_GRN_VERIFICATION', 'SO_DELAYED', 'PICKING_EXCEPTION', 'PENDING_DISPATCH')`
- **Check** `ck_alert_rules_severity_valid`: `severity IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')`
- **Check** `ck_alert_rules_thresholds_nonneg`: `(threshold_kg IS NULL OR threshold_kg >= 0) AND (threshold_crates IS NULL OR threshold_crates >= 0) AND (threshold_pct IS NULL OR (threshold_pct >= 0 AND threshold_pct <= 100)) AND (threshold_days IS NULL OR threshold_days >= 0) AND (threshold_hours IS NULL…`
- **Unique index** `uq_alert_rules_scope`: (rule_type, warehouse_id, product_id)

#### `alerts` <span class="badge b-impl">used by the UI</span>

UUID PKs: clients (incl. offline devices) may supply them; server generates otherwise. *(class `Alert`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `alert_type` | varchar(32) | no |  |  |  |
| `severity` | varchar(10) | no |  |  |  |
| `title` | varchar(200) | no |  |  |  |
| `description` | text | no |  |  |  |
| `entity_type` | varchar(40) | no |  |  |  |
| `entity_id` | uuid | no |  |  |  |
| `entity_label` | varchar(120) | yes |  |  |  |
| `condition_key` | varchar(60) | no |  |  |  |
| `warehouse_id` | uuid | yes |  | FK → warehouses.id (RESTRICT) |  |
| `product_id` | uuid | yes |  | FK → products.id (RESTRICT) |  |
| `status` | varchar(14) | no | ACTIVE |  |  |
| `details` | jsonb | no | '{}'::jsonb |  |  |
| `first_seen_at` | timestamptz | no | now() |  |  |
| `last_seen_at` | timestamptz | no | now() |  |  |
| `occurrences` | integer | no | 1 |  |  |
| `condition_cleared_at` | timestamptz | yes |  |  |  |
| `acknowledged_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `acknowledged_at` | timestamptz | yes |  |  |  |
| `resolved_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `resolved_at` | timestamptz | yes |  |  |  |
| `resolution` | varchar(10) | yes |  |  |  |
| `resolution_note` | text | yes |  |  |  |
| `dismissed_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `dismissed_at` | timestamptz | yes |  |  |  |
| `dismiss_reason` | text | yes |  |  |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_alerts_resolved_recorded`: `status <> 'RESOLVED' OR (resolved_at IS NOT NULL AND resolution IS NOT NULL)`
- **Check** `ck_alerts_severity_valid`: `severity IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')`
- **Check** `ck_alerts_status_valid`: `status IN ('ACTIVE', 'ACKNOWLEDGED', 'RESOLVED', 'DISMISSED')`
- **Check** `ck_alerts_dismissed_recorded`: `status <> 'DISMISSED' OR (dismissed_at IS NOT NULL AND dismiss_reason IS NOT NULL)`
- **Check** `ck_alerts_type_valid`: `alert_type IN ('EXPIRING', 'EXPIRED', 'LOW_STOCK', 'OVERSTOCK', 'HIGH_WASTAGE', 'PENDING_QC', 'PENDING_PUTAWAY', 'DELAYED_PO', 'PENDING_GRN_VERIFICATION', 'SO_DELAYED', 'PICKING_EXCEPTION', 'PENDING_DISPATCH')`
- **Check** `ck_alerts_resolution_valid`: `resolution IS NULL OR resolution IN ('MANUAL', 'AUTO')`
- **Unique index** `uq_alerts_open_condition`: (alert_type, entity_type, entity_id, condition_key) WHERE `status IN ('ACTIVE', 'ACKNOWLEDGED') OR (status = 'DISMISSED' AND condition_cleared_at IS NULL)`
- **Index** `ix_alerts_status_severity`: (status, severity)
- **Index** `ix_alerts_type`: (alert_type)
- **Index** `ix_alerts_warehouse`: (warehouse_id)

#### `alert_events` <span class="badge b-impl">used by the UI</span>

Append-only alert history. *(class `AlertEvent`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `alert_id` | uuid | no |  | FK → alerts.id (RESTRICT) |  |
| `event` | varchar(16) | no |  |  |  |
| `actor_id` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `at` | timestamptz | no | now() |  |  |
| `note` | text | yes |  |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Check** `ck_alert_events_event_valid`: `event IN ('RAISED', 'ESCALATED', 'ACKNOWLEDGED', 'RESOLVED', 'AUTO_RESOLVED', 'DISMISSED', 'CLEARED')`
- **Index** `ix_alert_events_alert`: (alert_id, at)

### 7.5.13 Offline devices and synchronization

<p class="small">Source: <code>backend/app/models/sync.py</code></p>

#### `devices` <span class="badge b-unrouted">API only</span>

A browser/tablet registered for offline work. `code` (D001…) prefixes offline batch codes, so it is issued by the server and never reused. *(class `Device`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `code` | varchar(8) | no |  |  |  |
| `name` | varchar(120) | no |  |  |  |
| `registered_by` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `user_agent` | varchar(400) | yes |  |  |  |
| `is_active` | boolean | no | true |  |  |
| `last_seen_at` | timestamptz | yes |  |  |  |
| `last_sync_at` | timestamptz | yes |  |  |  |
| `last_batch_seq` | integer | no | 0 |  | Highest offline batch sequence the server has accepted from this device. |
| `deactivated_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `deactivated_at` | timestamptz | yes |  |  |  |
| `created_at` | timestamptz | no | now() |  |  |
| `updated_at` | timestamptz | no | now() |  |  |
| `version` | integer | no | 1 |  |  |
| `id` | uuid | no | py: uuid4 | PK |  |

- **Unique** `uq_devices_code`: (code)
- **Check** `ck_devices_code_format`: `code ~ '^D[0-9]{3,5}$'`

#### `sync_operations` <span class="badge b-unrouted">API only</span>

One offline transaction. The primary key IS the client-generated transaction UUID (also used as the Idempotency-Key), so a transaction can be recorded only once. *(class `SyncOperation`)*

| Column | Type | Null | Default | Key | Notes |
|---|---|---|---|---|---|
| `id` | uuid | no |  | PK |  |
| `device_id` | uuid | no |  | FK → devices.id (RESTRICT) |  |
| `user_id` | uuid | no |  | FK → users.id (RESTRICT) |  |
| `warehouse_id` | uuid | yes |  | FK → warehouses.id (RESTRICT) |  |
| `op_type` | varchar(32) | no |  |  |  |
| `payload` | jsonb | no |  |  | The operation exactly as the device sent it (never modified). |
| `depends_on` | ARRAY | no | {} |  |  |
| `request_hash` | varchar(64) | no |  |  |  |
| `client_created_at` | timestamptz | no |  |  |  |
| `received_at` | timestamptz | no | now() |  |  |
| `processed_at` | timestamptz | no | now() |  |  |
| `attempts` | integer | no | 1 |  |  |
| `status` | varchar(10) | no |  |  |  |
| `http_status` | integer | no |  |  |  |
| `error_code` | varchar(40) | yes |  |  |  |
| `error_message` | text | yes |  |  |  |
| `conflict_type` | varchar(32) | yes |  |  |  |
| `result` | jsonb | yes |  |  | Server response for accepted operations (what the online endpoint would have returned). |
| `entity_type` | varchar(40) | yes |  |  |  |
| `entity_id` | uuid | yes |  |  |  |
| `review_status` | varchar(10) | yes |  |  |  |
| `reviewed_by` | uuid | yes |  | FK → users.id (RESTRICT) |  |
| `reviewed_at` | timestamptz | yes |  |  |  |
| `review_notes` | text | yes |  |  |  |
| `version` | integer | no | 1 |  |  |

- **Check** `ck_sync_operations_review_status_valid`: `review_status IS NULL OR review_status IN ('OPEN', 'RESOLVED', 'DISMISSED')`
- **Check** `ck_sync_operations_op_type_valid`: `op_type IN ('grn.record', 'inspection.record', 'putaway.record', 'picking.scan', 'picking.pick', 'picking.exception', 'dispatch.record')`
- **Check** `ck_sync_operations_status_valid`: `status IN ('ACCEPTED', 'REJECTED', 'CONFLICT', 'BLOCKED')`
- **Check** `ck_sync_operations_review_only_conflicts`: `(status = 'CONFLICT') = (review_status IS NOT NULL)`
- **Check** `ck_sync_operations_conflict_type_valid`: `conflict_type IS NULL OR conflict_type IN ('INSUFFICIENT_STOCK', 'RESERVATION_CHANGED', 'BATCH_UNAVAILABLE', 'BATCH_CODE_COLLISION', 'LOCATION_INVALID', 'STALE_REFERENCE', 'INVALID_STATE', 'DISPATCH_REJECTED')`
- **Index** `ix_sync_operations_status`: (status, received_at)
- **Index** `ix_sync_operations_user`: (user_id, received_at)
- **Index** `ix_sync_operations_open_review`: (received_at) WHERE `review_status = 'OPEN'`
- **Index** `ix_sync_operations_device`: (device_id, received_at)

# Chapter 8 – Barcode Scanner: Deep Dive

<div class="ok"><b>Verified scanner technology.</b> InvTrack scans barcodes <b>in the browser, in software</b>. It uses <b>zxing-wasm 3.1.8</b> (the C++ library zxing-cpp compiled to WebAssembly, served by InvTrack itself) and, where the browser offers it and it supports all product formats, the browser's built-in <b>BarcodeDetector</b>. A <b>USB barcode scanner</b> (keyboard wedge) also works. No barcode SDK service, cloud API, native app or special hardware driver is used. QR codes are <b>not</b> read for products.</div>

Source files: `frontend/src/lib/scanner/` (`camera.ts`, `detector.ts`, `enhance.ts`, `reader.ts`, `presence.ts`, `keyboard.ts`, `feedback.ts`, `index.ts`, tests in `scanner.test.ts`), `frontend/src/features/simple/camera-scanner.tsx`, `frontend/src/features/simple/scan.tsx`; backend `backend/app/services/stock_simple.py::lookup`, `backend/app/services/product_barcodes.py`, `backend/app/core/gs1.py`.

## 8.1 Scanner technology

| Question | Answer (verified in code) |
|---|---|
| Library | `zxing-wasm` **3.1.8** (`frontend/package.json`), called directly through `zxing-wasm/reader` (`readBarcodes`), not through a wrapper. The comment in `detector.ts` explains why: the wrapper fixes `minLineCount` at 2, which let blurred frames decode as wrong but valid-looking numbers. |
| Second reader | The browser's own `BarcodeDetector` (Shape Detection API). It is used only if it exists **and** supports all five formats (`loadNativeDetector`); in practice Chrome on Android and macOS, not on Windows or Linux desktops. |
| Where the WebAssembly comes from | The `.wasm` file is bundled by Vite (`zxing_reader.wasm?url`) and served from InvTrack's own origin – "never from a CDN – so it works offline and under the site's Content-Security-Policy". The nginx CSP allows this with `script-src 'self' 'wasm-unsafe-eval'`. |
| When it is loaded | Lazily, the first time the camera is started (`loadDetector()`); a failed load can be retried. |
| Camera API | `navigator.mediaDevices.getUserMedia` with `{ width: { ideal: 1920 }, height: { ideal: 1080 } }` and `facingMode: { ideal: 'environment' }` (rear camera on phones) or a chosen `deviceId`. Continuous autofocus and auto exposure are switched on where the camera reports support (`enableAutofocus`). |
| Formats | `ean_13`, `ean_8`, `upc_a`, `upc_e`, `code_128` (`SCAN_FORMATS` in `camera.ts`). |
| USB scanner | Supported: such scanners type the code and press Enter. They work in the code box, and anywhere on the Scan page via `createKeyboardScanBuffer` (`keyboard.ts`). |
| Image upload scanning | *Not implemented.* Scanning works on the live camera, typed codes and USB scanners only. |
| Mobile | Works in mobile browsers (rear camera, autofocus); see Figure 8.5. Requires HTTPS or `http://localhost` (browser rule for camera access). |
| Permission policy | nginx sends `Permissions-Policy: camera=(self)` for the web app (`frontend/invtrack_headers.conf`); the API itself sends `camera=()`. |

## 8.2 How a camera scan works, step by step

```mermaid
flowchart TD
  A[User opens Scan Product<br/>/scan] --> B{products.read?}
  B -- no --> X[Access denied]
  B -- yes --> C[Press Start camera]
  C --> D{Secure context and<br/>getUserMedia available?}
  D -- no --> H[Help text: insecure / unsupported<br/>type the code instead]
  D -- yes --> E[getUserMedia 1080p, rear camera<br/>+ load zxing-wasm in parallel]
  E -- error --> H2[Help text: denied / no camera / busy / reader / failed]
  E --> F[runScanLoop every 30 ms]
  F --> G[createFrameReader.detect:<br/>next pass of the schedule]
  G --> I{Any barcode<br/>decoded?}
  I -- no --> P[presence check ≤ 2×/s:<br/>barcode-like pattern?]
  P --> F
  I -- yes --> J[cleanCode: trim, strip control chars]
  J --> K{createConfirmer:<br/>trusted pass or confirmed?}
  K -- not yet --> F
  K -- yes --> L{createScanGate:<br/>not busy, not blocked,<br/>not same code < 3 s?}
  L -- no --> F
  L -- yes --> M[GET /api/v1/stock/lookup?code=…]
  M -- 200 --> N[Success tone, camera off,<br/>open /products/:id with 'Found by …' banner]
  M -- 404/422 --> O[Message 'No product has the barcode …'<br/>gate.block code, keep scanning]
  M -- network/5xx --> R[Error message, retry allowed]
```

1. **Start.** `useCameraScanner` (in `camera-scanner.tsx`) checks `window.isSecureContext` and `navigator.mediaDevices` (`cameraSupport`). It then requests the camera and loads the readers in parallel. Each failure maps to one of seven help messages (`CAMERA_HELP`: *insecure, unsupported, denied, no-camera, busy, reader, failed*), and every message says the code can still be typed.
2. **Frame schedule.** `createFrameReader` (`reader.ts`) handles one frame per call and uses a different reading pass each time. Without a native detector the schedule is the five passes below. With one, the native detector runs between them: native, pass 1, native, pass 2, and so on.
3. **Image passes** (`enhance.ts`, `PASSES`). Webcams are often fixed-focus, so bars are blurred or only about 2 pixels wide. Each pass crops the centre of the frame, averages along the bars to remove noise, and sharpens across the bars:

| Pass | Region | Smoothing | Sharpening | `minLineCount` | Trusted? |
|---|---|---|---|---|---|
| full frame | 100 % × 100 % | – | – | 4 | **yes** |
| sharpen 3 | 80 % × 50 % | – | radius 3, ×1.5 | 4 | no |
| smooth + sharpen 2 | 80 % × 50 % | 4 rows | radius 2, ×2 | 12 | no |
| smooth + sharpen 4 | 80 % × 50 % | 4 rows | radius 4, ×2.5 | 12 | no |
| smooth + sharpen 6 | 80 % × 50 % | 5 rows | radius 6, ×1.5 | 12 | no |
| native (BarcodeDetector) | full | – | – | – | **yes** |

   The source comment records a measurement on generated webcam-like frames: the unprocessed frame alone read 34 of 55 cases; rotating through the passes read 42 of 55.
4. **Decoding.** zxing is called with `tryHarder`, `tryRotate`, `tryInvert` and `tryDownscale`, restricted to the five formats. Only results with `isValid` and a non-empty text are used.
5. **Confirmation against wrong reads** (`createConfirmer`, `camera.ts`). A blurred barcode can decode as a different number whose check digit happens to be valid. The rules:
   - A read from a **trusted** pass (unprocessed frame or native detector) is used at once.
   - A read from an **enhancement** pass is used only within a 2-second window, and only if all of these hold:
     - the value was read on 2 frames by different passes, or on 3 frames by one pass;
     - no trusted pass read a different value;
     - it is the most frequently read value;
     - no other value was accepted in the last 3 seconds (the previous barcode is probably still in view).
   - The source records a test: 70 simulated exposures gave 57 correct reads and no wrong value accepted.
6. **Duplicate-scan gate** (`createScanGate`):
   - Only one code is looked up at a time.
   - The same code is ignored for **3 seconds** after it was accepted.
   - A code that matched no product is **blocked**, so a wrong barcode held in front of the camera does not call the API again and again. The block is lifted when the user resets or scans another product.
7. **"Barcode in view but unreadable" feedback** (`presence.ts`). At most twice a second, the unprocessed frame is split into 16 × 16 tiles. Tiles with strong brightness changes across bars, weak changes along them and several dark/light alternations are counted as "bar-like". A run of at least 3 such tiles means something barcode-like is in view. Its width in pixels lets the page say the barcode is too small or too blurry. This check is **never** used to identify a product.
8. **Lookup and result.** On a valid code the page calls `GET /api/v1/stock/lookup?code=…`. If a product is found:
   - a short two-tone sound plays (`playSuccessTone`, Web Audio API, no sound file);
   - the camera stops;
   - the product page opens with the banner "Found by scanned (EAN-13): …" and a **Scan another product** button, which returns to `/scan` and restarts the camera.
9. **Leaving the page or hiding the tab** always turns the camera off (`visibilitychange`, effect cleanup).

<div class="shot"><img src="documentation-assets/screenshots/scan.png" alt="Scan page"><div class="cap">Figure 8.1 – Scan Product page before the camera is started: camera panel, code box for typed or USB-scanner input.</div></div>

<div class="shot"><img src="documentation-assets/screenshots/scan-camera.png" alt="Camera scanning"><div class="cap">Figure 8.2 – Camera running (the screenshot uses Chrome's simulated camera feed, not a real product).</div></div>

## 8.3 Typed codes and USB scanners

- **Typed code:** the code box on `/scan` sends the code to the same lookup endpoint. The banner then says "Found by typed".
- **USB scanner anywhere on the page:** `createKeyboardScanBuffer` collects keystrokes that arrive **less than 60 ms apart** and end with Enter. Such a burst of 6 to 64 characters counts as a scan. People type much slower than 60 ms per key, so normal typing is never mistaken for a scan. Keys typed into input fields are left to those fields.
- **Sound:** browsers allow audio only after a user gesture, so `unlockAudio()` is called on clicks and key presses.

## 8.4 Backend lookup (how a code becomes a product)

`GET /api/v1/stock/lookup?code=<code>` requires `products.read`, which all six default roles have. The endpoint is implemented in `stock_simple.lookup`:

```mermaid
flowchart LR
  A[code] --> B[strip spaces]
  B --> C{empty?}
  C -- yes --> E1[422 Enter a barcode or product code]
  C -- no --> D{> 64 chars or<br/>not printable?}
  D -- yes --> E2[422 not a valid barcode or product code]
  D -- no --> F[barcode_variants code<br/>GS1 equivalents]
  F --> G[product_barcodes.find_owner:<br/>active product_barcodes rows,<br/>then products.barcode]
  G -- found --> R[200 ProductLookup<br/>matched_by = barcode]
  G -- none --> H[products.sku = code.upper]
  H -- found --> R2[200 ProductLookup<br/>matched_by = code]
  H -- none --> E3[404 No product has the barcode<br/>or product code …]
```

- **GS1 equivalents** (`core/gs1.py::barcode_variants`): one product number can be printed or reported in several forms:
  - camera readers report a **UPC-A** as **EAN-13** with a leading `0`;
  - a **UPC-E** is reported in its expanded form;
  - people often save the 12-digit or 8-digit form.

  For an all-digit code the lookup therefore also tries the UPC-A form, the `0` + UPC-A form and the compressed UPC-E form. An exact match always wins.
- **Product code fallback:** if no barcode matches, the code is compared with the product code (`sku`). Product codes are stored in upper case, so this comparison ignores case.
- **Response** `ProductLookup`:
  - `product`, the full product record;
  - `matched_by`, either `barcode` or `code`;
  - `current_stock`, the available quantity, counting only warehouses the user may see;
  - `available_for_operations`, which is false for inactive products.
- **Read-only:** the lookup never creates anything. An unknown code returns 404.
- **Registering barcodes:** this happens on the product form (`product-media.tsx`). The form can use the same camera scanner, a USB scanner or typing. Each barcode is checked with `GET /product-barcodes/check`, and the check uses the same GS1 variants. A barcode that belongs to another active product is refused. Check digits are validated (`gs1_valid`).

<div class="shot"><img src="documentation-assets/screenshots/scan-result-product.png" alt="Scan result"><div class="cap">Figure 8.3 – Successful lookup: the product page opened by the scan, with the "Found by typed: 8901000000019" banner, the "scanned" badge on the matching barcode, and a dealer price-increase warning.</div></div>

<div class="shot"><img src="documentation-assets/screenshots/scan-not-found.png" alt="Not found"><div class="cap">Figure 8.4 – Unknown code (wrong check digit): the lookup returned 404 and the page offers to search products by name.</div></div>

## 8.5 After the scan: what the user can do

The product page (`/products/:id`) shows stock, batches in FIFO order and dealer prices. From it the user can start **Stock In** (pre-filled with the product) or **Stock Out**, and can see the price history. The buttons shown depend on the user's permissions. A scan therefore does not change stock by itself: every stock change still goes through the Stock In or Stock Out form, with its own validation and confirmation (Chapter 6.5).

<div class="shot shot-narrow"><img src="documentation-assets/screenshots/mobile-scan.png" alt="Mobile scan"><div class="cap">Figure 8.5 – Scan Product on a phone-sized screen (responsive layout).</div></div>

## 8.6 Error handling summary

| Situation | What the user sees | Where |
|---|---|---|
| Page opened over plain HTTP (not localhost) | "The camera needs a secure address", with advice to type the code | `CAMERA_HELP.insecure` |
| Camera permission refused | How to allow the camera in the address bar | `CAMERA_HELP.denied` |
| No camera / camera used by another app | "No camera found" / "The camera is in use" | `CAMERA_HELP` |
| WebAssembly reader failed to load | "The barcode reader could not be loaded", with advice to reload | `CAMERA_HELP.reader` |
| Barcode visible but too small or blurred | Hint to move closer or hold steadier (presence check) | `presence.ts`, `camera-scanner.tsx` |
| Code read but not registered | 404 message; the code is blocked for the camera | `scan.tsx`, `createScanGate.block` |
| Invalid code (too long, control characters) | 422 message | `stock_simple.lookup` |
| Network error or server problem | Error message; the same code can be retried | `scan.tsx` (`'retry'`) |
| Same barcode held in view | Looked up once; ignored for 3 seconds | `createScanGate` |

## 8.7 Accuracy, limitations and tests

- **Tests:** `src/lib/scanner/scanner.test.ts` has 50 test cases covering the pass schedule, confirmation rules, scan gate, keyboard buffer, presence detection and zxing decoding of generated images. Backend lookup and GS1 variants are covered by the backend tests (`tests/test_simple_stock_phase4.py`, `tests/test_product_images_barcodes.py`).
- **Physical limits** (stated in `enhance.ts`): codes with fewer than about 2 pixels per bar, or blur wider than one bar, cannot be read. Fixed-focus laptop webcams are sharp only from about 40 cm.
- **Not supported:**
  - QR or other 2D codes for products;
  - scanning from an uploaded image;
  - batch barcodes in the simplified UI (`GET /batches/lookup` exists in the API of the earlier workflow but is not routed);
  - torch control. *Not verified in codebase:* no torch or flash setting was found.
- **Real-device accuracy:** the screenshots in this document use a simulated camera feed and typed codes. Reading rates with specific phones or webcams were *not measured* for this document.

# Chapter 9 – API Documentation

The backend exposes **236 HTTP operations**: 233 under the versioned prefix `/api/v1`, and the three root probes `/health`, `/healthz` and `/readyz`. The tables in sections 9.4 – 9.34 were generated from the running FastAPI application's route table. For each operation the dependency closure was inspected to find the required permission, so every endpoint is listed and the permissions are those enforced by the code, not hand-copied.

Of the 236 operations:
- 8 are **public**: the health and readiness probes, login, refresh and logout.
- 228 require a signed-in user.
- 219 of those also check a specific permission.
- 112 are **idempotent writes** and require an `Idempotency-Key`.

The "Default roles" column applies the permission to the default role grants (Chapter 4). An administrator can change these grants at runtime.

## 9.1 Conventions

| Topic | Rule | Source |
|---|---|---|
| Base URL | `/api/v1` (same origin as the web app; nginx or the Vite dev proxy forwards `/api/` to the backend) | `app/api/v1/__init__.py` (`APIRouter(prefix="/api/v1")`), `frontend/nginx.conf`, `vite.config.ts` |
| Format | JSON request and response bodies (`application/json`); file endpoints return CSV, PDF, SVG or images | routers |
| Authentication | `Authorization: Bearer <access token>` (JWT, 15 min). The refresh token travels only in the `invtrack_refresh` HttpOnly cookie, path `/api/v1/auth` | Chapter 5 |
| Idempotency | Every state-changing endpoint built with `writer(...)` requires `Idempotency-Key: <UUID>`; the client reuses the same key when it retries | `app/api/deps.py`, `app/services/idempotency.py` |
| Replays | Same key, same user, same request → the stored response is returned again with header `Idempotent-Replay: true`; same key with a different body → `422`; same key by a different user → `409` | `idempotency.py` |
| Optimistic locking | Editable records carry `version`; an update must send the version it read, otherwise `409` | services |
| Pagination | `page` (≥ 1) and `page_size` (1 – 500, default 25); response `{"items": [...], "total": n, "page": p, "page_size": s}` | `app/schemas/common.py`, `app/api/deps.py` |
| Search and filters | `q` (text search), `is_active`, and per-endpoint filters (dates, product, dealer, warehouse, status) | routers |
| Identifiers | UUIDs in paths; human document numbers (`RCV-…`, `ISS-…`, `PO-…`) in responses | models |
| Money and quantities | Money as decimal strings (`"12.50"`); quantities of the simplified system as integers in the product's unit | schemas |
| Dates | ISO 8601; dates as `YYYY-MM-DD`, timestamps in UTC with `Z` | schemas |
| Request tracing | Every response carries `X-Request-ID` (taken from the request if valid, otherwise generated); it is written to logs and audit entries | `app/core/middleware.py` |
| Interactive docs | Swagger UI at `/api/docs` and the schema at `/api/openapi.json` – **only when `APP_ENV` is not `production`** | `app/main.py` |

## 9.2 Errors and status codes

Every application error has the same JSON shape (`app/services/errors.py`, `app/core/handlers.py`):

```json
{ "detail": "Human-readable message", "code": "machine_code", "field": "optional field name" }
```

Request-validation errors from FastAPI/Pydantic (`422`) keep FastAPI's standard list format (`detail` is an array of `{type, loc, msg, …}`). The web app shows the message next to the named field.

| Status | `code` | When |
|---|---|---|
| 200 / 201 / 204 | – | success (201 for created documents, 204 for actions without a body) |
| 400 | `bad_request` | missing or malformed `Idempotency-Key`, other malformed requests |
| 401 | `unauthorized` | no or invalid access token, expired session, wrong password (with `WWW-Authenticate: Bearer`) |
| 403 | `forbidden` | signed in but the role lacks the permission, or the warehouse is outside the user's scope |
| 404 | `not_found` | record does not exist or is not visible to the user |
| 409 | `conflict` | duplicate code/number, stale `version`, invalid state change, unique-constraint violation |
| 422 | `invalid` | business-rule violation (e.g. not enough stock, date rules) or request validation |
| 429 | `rate_limited` | too many login/refresh attempts (`Retry-After` header) |
| 500 | – | unexpected server error: generic message only, details only in the server log |
| 503 | `unavailable` / `database_unavailable` | authentication not configured, or the database cannot be reached (with `Retry-After: 5`) |

No SQL, stack trace or internal identifier is ever returned to the client. Integrity errors are translated into `409`/`422` messages (`from_integrity_error`).

## 9.3 Real request and response examples

The examples below were recorded against a local demo instance running on a disposable test database (`invtrack_test`), with invented demo data. Tokens, passwords and cookies are replaced by `<redacted>`, and long lists are shortened with `…`.

### 9.3.1 Sign in and current user

The sign-in request and response are shown in section 5.2. With the access token, the web app then reads the current user:

<div class="example"><div class="ex-head"><span class="ex-req">GET /api/v1/auth/me</span><span class="ex-status s2">200</span></div>

Response:

```json
{
  "id": "d0524a77-7162-4f77-8d05-af5d53a6182f",
  "email": "demo.admin@invtrack.local",
  "full_name": "Demo Admin",
  "role": {
    "id": "96ec14e3-579a-467d-b219-a6ee0215db1f",
    "code": "SUPER_ADMIN",
    "name": "Super Admin"
  },
  "permissions": [
    "adjustments.apply",
    "adjustments.approve",
    "adjustments.request",
    "… 1 more"
  ],
  "all_warehouses": true,
  "warehouses": [],
  "last_login_at": "2026-12-15T21:04:18.332395Z"
}
```

</div>


### 9.3.2 Look up a scanned barcode

<div class="example"><div class="ex-head"><span class="ex-req">GET /api/v1/stock/lookup?code=8901000000019</span><span class="ex-status s2">200</span></div>

Response:

```json
{
  "product": {
    "id": "605c04ae-b07d-4042-a974-243430963219",
    "is_active": true,
    "version": 2,
    "created_at": "2026-12-15T21:04:19.365642Z",
    "updated_at": "2026-12-15T21:04:20.484951Z",
    "sku": "BOLT-M8",
    "name": "Hex bolt M8 x 40",
    "description": null,
    "category": null,
    "track_crates": true,
    "track_weight": false,
    "default_crate_type": null,
    "barcode": "8901000000019",
    "barcodes": [
      {
        "id": "c2a2b15a-6708-4e82-9025-499733e9c169",
        "barcode": "8901000000019",
        "created_at": "2026-12-15T21:04:19.410610Z"
      }
    ],
    "unit": "pcs",
    "min_stock_level": 200,
    "reorder_qty": 500,
    "image_key": null,
    "image_width": null,
    "image_height": null,
    "image_size_bytes": null,
    "image_updated_at": null,
    "preferred_supplier": {
      "id": "596ae87c-0307-484a-8955-1648aafba10a",
      "code": "ALF",
      "name": "Al-Falah Traders",
      "is_active": true
    }
  },
  "matched_by": "barcode",
  "current_stock": 330,
  "available_for_operations": true
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">GET /api/v1/stock/lookup?code=0000000000000</span><span class="ex-status s4">404</span></div>

Response:

```json
{
  "detail": "No product has the barcode or product code 0000000000000.",
  "code": "not_found",
  "field": "code"
}
```

</div>


### 9.3.3 Stock In

<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/stock/receipts</span><span class="ex-status s2">201</span></div>

Request body:

```json
{
  "product_id": "605c04ae-b07d-4042-a974-243430963219",
  "supplier_id": "596ae87c-0307-484a-8955-1648aafba10a",
  "quantity": 300,
  "unit_cost": "12.50",
  "received_date": "2026-11-26",
  "reference": "DN-4100",
  "lot_number": "L2600",
  "warehouse_id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171"
}
```

Response:

```json
{
  "id": "73d45237-0725-4a12-9911-ffcc0564f52e",
  "receipt_number": "RCV-2026-00001",
  "batch_id": "e32b24c4-7396-49df-8f02-13f5c3bf546f",
  "batch_code": "RCV-2026-00001",
  "product": {
    "id": "605c04ae-b07d-4042-a974-243430963219",
    "sku": "BOLT-M8",
    "name": "Hex bolt M8 x 40",
    "unit": "pcs"
  },
  "supplier": {
    "id": "596ae87c-0307-484a-8955-1648aafba10a",
    "code": "ALF",
    "name": "Al-Falah Traders"
  },
  "warehouse": {
    "id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171",
    "code": "KHI1",
    "name": "Karachi Main Warehouse"
  },
  "location_code": "A-01-01",
  "purchase_order": null,
  "quantity": 300,
  "unit_cost": "12.50",
  "total_cost": "3750.00",
  "received_date": "2026-11-26",
  "lot_number": "L2600",
  "manufacturing_date": null,
  "expiry_date": null,
  "reference": "DN-4100",
  "notes": null,
  "batch_remaining": 300,
  "performed_by_name": "Demo Admin",
  "performed_at": "2026-12-15T21:04:21.172721Z"
}
```

</div>


### 9.3.4 Stock Out: FIFO preview and confirmation

<div class="example"><div class="ex-head"><span class="ex-req">GET /api/v1/stock/issues/preview?product_id=605c04ae-b07d-4042-a974-243430963219&quantity=420&warehouse_id=4fc4e8a0-440f-42f3-a0fa-bee46fe6d171</span><span class="ex-status s2">200</span></div>

Response:

```json
{
  "product": {
    "id": "605c04ae-b07d-4042-a974-243430963219",
    "sku": "BOLT-M8",
    "name": "Hex bolt M8 x 40",
    "unit": "pcs"
  },
  "warehouse": {
    "id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171",
    "code": "KHI1",
    "name": "Karachi Main Warehouse"
  },
  "requested": 420,
  "available": 750,
  "sufficient": true,
  "slices": [
    {
      "batch_id": "e32b24c4-7396-49df-8f02-13f5c3bf546f",
      "batch_code": "RCV-2026-00001",
      "location_code": "A-01-01",
      "received_date": "2026-11-26",
      "expiry_date": null,
      "is_expired": false,
      "unit_cost": "12.50",
      "available_before": 300,
      "quantity": 300,
      "remaining_after": 0
    },
    {
      "batch_id": "ba63a421-19b3-449a-a890-fce165056ac0",
      "batch_code": "RCV-2026-00002",
      "location_code": "A-01-01",
      "received_date": "2026-12-07",
      "expiry_date": null,
      "is_expired": false,
      "unit_cost": "12.20",
      "available_before": 250,
      "quantity": 120,
      "remaining_after": 130
    }
  ],
  "uses_expired_stock": false
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/stock/issues</span><span class="ex-status s2">201</span></div>

Request body:

```json
{
  "product_id": "605c04ae-b07d-4042-a974-243430963219",
  "quantity": 420,
  "reason": "GENERAL",
  "reference": "JOB-118",
  "warehouse_id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171"
}
```

Response:

```json
{
  "id": "108d2e2a-befc-4bda-b4ca-df3a271fc445",
  "issue_number": "ISS-2026-00001",
  "product": {
    "id": "605c04ae-b07d-4042-a974-243430963219",
    "sku": "BOLT-M8",
    "name": "Hex bolt M8 x 40",
    "unit": "pcs"
  },
  "warehouse": {
    "id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171",
    "code": "KHI1",
    "name": "Karachi Main Warehouse"
  },
  "quantity": 420,
  "reason": "GENERAL",
  "reference": "JOB-118",
  "notes": null,
  "lines": [
    {
      "batch_id": "e32b24c4-7396-49df-8f02-13f5c3bf546f",
      "batch_code": "RCV-2026-00001",
      "location_code": "A-01-01",
      "received_date": "2026-11-26",
      "expiry_date": null,
      "is_expired": false,
      "unit_cost": "12.50",
      "available_before": 300,
      "quantity": 300,
      "remaining_after": 0
    },
    {
      "batch_id": "ba63a421-19b3-449a-a890-fce165056ac0",
      "batch_code": "RCV-2026-00002",
      "location_code": "A-01-01",
      "received_date": "2026-12-07",
      "expiry_date": null,
      "is_expired": false,
      "unit_cost": "12.20",
      "available_before": 250,
      "quantity": 120,
      "remaining_after": 130
    }
  ],
  "performed_by_name": "Demo Admin",
  "performed_at": "2026-12-15T21:04:22.454540Z"
}
```

</div>


### 9.3.5 Purchase order: create, submit, approve

<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/purchase-orders</span><span class="ex-status s2">201</span></div>

Request body:

```json
{
  "supplier_id": "a59e8da0-836a-4c84-926b-916555f0e9e6",
  "warehouse_id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171",
  "expected_date": "2026-12-21",
  "notes": "Monthly cable order",
  "lines": [
    {
      "product_id": "64fb972a-7d41-47f6-806b-002354d5e110",
      "ordered_crates": 20,
      "unit_price": "5400.00",
      "price_unit": "CRATE"
    },
    {
      "product_id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
      "ordered_crates": 120,
      "unit_price": "175.00",
      "price_unit": "CRATE"
    }
  ]
}
```

Response:

```json
{
  "id": "b2f46948-0edc-4c56-9b5d-0a6ef31e3172",
  "po_number": "PO-2026-00001",
  "status": "DRAFT",
  "supplier": {
    "id": "a59e8da0-836a-4c84-926b-916555f0e9e6",
    "code": "MHR",
    "name": "Mehran Wholesale"
  },
  "warehouse": {
    "id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171",
    "code": "KHI1",
    "name": "Karachi Main Warehouse"
  },
  "order_date": "2026-12-16",
  "expected_date": "2026-12-21",
  "notes": "Monthly cable order",
  "created_by": {
    "id": "377de0c5-80e3-4074-b9d3-1bc853b1e28f",
    "full_name": "Demo Manager",
    "email": "demo.manager@invtrack.local"
  },
  "submitted_at": null,
  "submitted_by": null,
  "approved_at": null,
  "approved_by": null,
  "rejected_at": null,
  "rejected_by": null,
  "rejection_reason": null,
  "cancelled_at": null,
  "cancelled_by": null,
  "cancel_reason": null,
  "created_at": "2026-12-15T21:04:23.611392Z",
  "updated_at": "2026-12-15T21:04:23.611392Z",
  "version": 1,
  "totals": {
    "ordered_crates": 140,
    "ordered_kg": "0",
    "received_crates": 0,
    "received_kg": "0.000"
  },
  "total_value": "129000.00",
  "lines": [
    {
      "id": "de983702-e0a7-4cab-88f5-a6acf3fdf680",
      "line_no": 1,
      "product": {
        "id": "64fb972a-7d41-47f6-806b-002354d5e110",
        "sku": "CBL-25",
        "name": "Cable 2.5 mm (100 m)",
        "track_crates": true,
        "track_weight": false,
        "unit": "roll"
      },
      "grade": null,
      "ordered_crates": 20,
      "ordered_kg": null,
      "unit_price": "5400.00",
      "price_unit": "CRATE",
      "line_value": "108000.00",
      "received_crates": 0,
      "received_kg": "0.000",
      "remaining_crates": 20,
      "remaining_kg": null,
      "over_received_crates": 0,
      "over_received_kg": null,
      "notes": null,
      "reference_price_id": null,
      "reference_price": null,
      "latest_dealer_price": {
        "id": "b10abac9-c5a2-435a-ad03-d2b4ccdf6fff",
        "unit_price": "5400.00",
        "recorded_at": "2026-12-15T21:04:20.259965Z"
      },
      "difference_from_latest": "0.00"
    },
    {
      "id": "4c3e7fda-6c99-4615-946a-3d0d68590990",
      "line_no": 2,
      "product": {
        "id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
        "sku": "TAPE-48",
        "name": "Packing tape 48 mm",
        "track_crates": true,
        "track_weight": false,
        "unit": "roll"
      },
      "grade": null,
      "ordered_crates": 120,
      "ordered_kg": null,
      "unit_price": "175.00",
      "price_unit": "CRATE",
      "line_value": "21000.00",
      "received_crates": 0,
      "received_kg": "0.000",
      "remaining_crates": 120,
      "remaining_kg": null,
      "over_received_crates": 0,
      "over_received_kg": null,
      "notes": null,
      "reference_price_id": null,
      "reference_price": null,
      "latest_dealer_price": {
        "id": "4c48fafe-5c3b-4cad-9d0e-6751da4d1cc7",
        "unit_price": "175.00",
        "recorded_at": "2026-12-15T21:04:20.214108Z"
      },
      "difference_from_latest": "0.00"
    }
  ],
  "receipts": [],
  "actions": [
    "edit",
    "submit",
    "cancel"
  ]
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/purchase-orders/b2f46948-0edc-4c56-9b5d-0a6ef31e3172/submit</span><span class="ex-status s2">200</span></div>

Response:

```json
{
  "id": "b2f46948-0edc-4c56-9b5d-0a6ef31e3172",
  "po_number": "PO-2026-00001",
  "status": "PENDING_APPROVAL",
  "supplier": {
    "id": "a59e8da0-836a-4c84-926b-916555f0e9e6",
    "code": "MHR",
    "name": "Mehran Wholesale"
  },
  "warehouse": {
    "id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171",
    "code": "KHI1",
    "name": "Karachi Main Warehouse"
  },
  "order_date": "2026-12-16",
  "expected_date": "2026-12-21",
  "notes": "Monthly cable order",
  "created_by": {
    "id": "377de0c5-80e3-4074-b9d3-1bc853b1e28f",
    "full_name": "Demo Manager",
    "email": "demo.manager@invtrack.local"
  },
  "submitted_at": "2026-12-15T21:04:23.881682Z",
  "submitted_by": {
    "id": "377de0c5-80e3-4074-b9d3-1bc853b1e28f",
    "full_name": "Demo Manager",
    "email": "demo.manager@invtrack.local"
  },
  "approved_at": null,
  "approved_by": null,
  "rejected_at": null,
  "rejected_by": null,
  "rejection_reason": null,
  "cancelled_at": null,
  "cancelled_by": null,
  "cancel_reason": null,
  "created_at": "2026-12-15T21:04:23.611392Z",
  "updated_at": "2026-12-15T21:04:23.823511Z",
  "version": 2,
  "totals": {
    "ordered_crates": 140,
    "ordered_kg": "0",
    "received_crates": 0,
    "received_kg": "0.000"
  },
  "total_value": "129000.00",
  "lines": [
    {
      "id": "de983702-e0a7-4cab-88f5-a6acf3fdf680",
      "line_no": 1,
      "product": {
        "id": "64fb972a-7d41-47f6-806b-002354d5e110",
        "sku": "CBL-25",
        "name": "Cable 2.5 mm (100 m)",
        "track_crates": true,
        "track_weight": false,
        "unit": "roll"
      },
      "grade": null,
      "ordered_crates": 20,
      "ordered_kg": null,
      "unit_price": "5400.00",
      "price_unit": "CRATE",
      "line_value": "108000.00",
      "received_crates": 0,
      "received_kg": "0.000",
      "remaining_crates": 20,
      "remaining_kg": null,
      "over_received_crates": 0,
      "over_received_kg": null,
      "notes": null,
      "reference_price_id": null,
      "reference_price": null,
      "latest_dealer_price": {
        "id": "b10abac9-c5a2-435a-ad03-d2b4ccdf6fff",
        "unit_price": "5400.00",
        "recorded_at": "2026-12-15T21:04:20.259965Z"
      },
      "difference_from_latest": "0.00"
    },
    {
      "id": "4c3e7fda-6c99-4615-946a-3d0d68590990",
      "line_no": 2,
      "product": {
        "id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
        "sku": "TAPE-48",
        "name": "Packing tape 48 mm",
        "track_crates": true,
        "track_weight": false,
        "unit": "roll"
      },
      "grade": null,
      "ordered_crates": 120,
      "ordered_kg": null,
      "unit_price": "175.00",
      "price_unit": "CRATE",
      "line_value": "21000.00",
      "received_crates": 0,
      "received_kg": "0.000",
      "remaining_crates": 120,
      "remaining_kg": null,
      "over_received_crates": 0,
      "over_received_kg": null,
      "notes": null,
      "reference_price_id": null,
      "reference_price": null,
      "latest_dealer_price": {
        "id": "4c48fafe-5c3b-4cad-9d0e-6751da4d1cc7",
        "unit_price": "175.00",
        "recorded_at": "2026-12-15T21:04:20.214108Z"
      },
      "difference_from_latest": "0.00"
    }
  ],
  "receipts": [],
  "actions": [
    "cancel"
  ]
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/purchase-orders/b2f46948-0edc-4c56-9b5d-0a6ef31e3172/approve</span><span class="ex-status s2">200</span></div>

Response:

```json
{
  "id": "b2f46948-0edc-4c56-9b5d-0a6ef31e3172",
  "po_number": "PO-2026-00001",
  "status": "APPROVED",
  "supplier": {
    "id": "a59e8da0-836a-4c84-926b-916555f0e9e6",
    "code": "MHR",
    "name": "Mehran Wholesale"
  },
  "warehouse": {
    "id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171",
    "code": "KHI1",
    "name": "Karachi Main Warehouse"
  },
  "order_date": "2026-12-16",
  "expected_date": "2026-12-21",
  "notes": "Monthly cable order",
  "created_by": {
    "id": "377de0c5-80e3-4074-b9d3-1bc853b1e28f",
    "full_name": "Demo Manager",
    "email": "demo.manager@invtrack.local"
  },
  "submitted_at": "2026-12-15T21:04:23.881682Z",
  "submitted_by": {
    "id": "377de0c5-80e3-4074-b9d3-1bc853b1e28f",
    "full_name": "Demo Manager",
    "email": "demo.manager@invtrack.local"
  },
  "approved_at": "2026-12-15T21:04:23.970111Z",
  "approved_by": {
    "id": "d0524a77-7162-4f77-8d05-af5d53a6182f",
    "full_name": "Demo Admin",
    "email": "demo.admin@invtrack.local"
  },
  "rejected_at": null,
  "rejected_by": null,
  "rejection_reason": null,
  "cancelled_at": null,
  "cancelled_by": null,
  "cancel_reason": null,
  "created_at": "2026-12-15T21:04:23.611392Z",
  "updated_at": "2026-12-15T21:04:23.932068Z",
  "version": 3,
  "totals": {
    "ordered_crates": 140,
    "ordered_kg": "0",
    "received_crates": 0,
    "received_kg": "0.000"
  },
  "total_value": "129000.00",
  "lines": [
    {
      "id": "de983702-e0a7-4cab-88f5-a6acf3fdf680",
      "line_no": 1,
      "product": {
        "id": "64fb972a-7d41-47f6-806b-002354d5e110",
        "sku": "CBL-25",
        "name": "Cable 2.5 mm (100 m)",
        "track_crates": true,
        "track_weight": false,
        "unit": "roll"
      },
      "grade": null,
      "ordered_crates": 20,
      "ordered_kg": null,
      "unit_price": "5400.00",
      "price_unit": "CRATE",
      "line_value": "108000.00",
      "received_crates": 0,
      "received_kg": "0.000",
      "remaining_crates": 20,
      "remaining_kg": null,
      "over_received_crates": 0,
      "over_received_kg": null,
      "notes": null,
      "reference_price_id": null,
      "reference_price": null,
      "latest_dealer_price": {
        "id": "b10abac9-c5a2-435a-ad03-d2b4ccdf6fff",
        "unit_price": "5400.00",
        "recorded_at": "2026-12-15T21:04:20.259965Z"
      },
      "difference_from_latest": "0.00"
    },
    {
      "id": "4c3e7fda-6c99-4615-946a-3d0d68590990",
      "line_no": 2,
      "product": {
        "id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
        "sku": "TAPE-48",
        "name": "Packing tape 48 mm",
        "track_crates": true,
        "track_weight": false,
        "unit": "roll"
      },
      "grade": null,
      "ordered_crates": 120,
      "ordered_kg": null,
      "unit_price": "175.00",
      "price_unit": "CRATE",
      "line_value": "21000.00",
      "received_crates": 0,
      "received_kg": "0.000",
      "remaining_crates": 120,
      "remaining_kg": null,
      "over_received_crates": 0,
      "over_received_kg": null,
      "notes": null,
      "reference_price_id": null,
      "reference_price": null,
      "latest_dealer_price": {
        "id": "4c48fafe-5c3b-4cad-9d0e-6751da4d1cc7",
        "unit_price": "175.00",
        "recorded_at": "2026-12-15T21:04:20.214108Z"
      },
      "difference_from_latest": "0.00"
    }
  ],
  "receipts": [],
  "actions": [
    "reopen",
    "cancel",
    "receive"
  ]
}
```

</div>


### 9.3.6 Dealer price and price review

<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/supplier-prices</span><span class="ex-status s2">201</span></div>

Request body:

```json
{
  "supplier_id": "596ae87c-0307-484a-8955-1648aafba10a",
  "product_id": "605c04ae-b07d-4042-a974-243430963219",
  "unit_price": "12.50"
}
```

Response:

```json
{
  "id": "64eef12a-fc5d-4c74-9705-e5ce2c8b0ba4",
  "supplier": {
    "id": "596ae87c-0307-484a-8955-1648aafba10a",
    "code": "ALF",
    "name": "Al-Falah Traders",
    "is_active": true
  },
  "product": {
    "id": "605c04ae-b07d-4042-a974-243430963219",
    "sku": "BOLT-M8",
    "name": "Hex bolt M8 x 40",
    "unit": "pcs",
    "is_active": true
  },
  "unit_price": "12.50",
  "recorded_at": "2026-12-15T21:04:19.824096Z",
  "recorded_by_name": "Demo Admin",
  "notes": null
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">GET /api/v1/supplier-prices/review?product_id=605c04ae-b07d-4042-a974-243430963219</span><span class="ex-status s2">200</span></div>

Response:

```json
{
  "product": {
    "id": "605c04ae-b07d-4042-a974-243430963219",
    "sku": "BOLT-M8",
    "name": "Hex bolt M8 x 40",
    "unit": "pcs",
    "is_active": true
  },
  "prefill_allowed": true,
  "preferred_dealer": {
    "id": "596ae87c-0307-484a-8955-1648aafba10a",
    "code": "ALF",
    "name": "Al-Falah Traders",
    "is_active": true
  },
  "dealer": {
    "id": "596ae87c-0307-484a-8955-1648aafba10a",
    "code": "ALF",
    "name": "Al-Falah Traders",
    "is_active": true
  },
  "dealer_source": "PREFERRED",
  "status": "INCREASE_PENDING",
  "latest": {
    "id": "2e8b9150-0ca4-4795-b2ba-c7e001c3d6f2",
    "unit_price": "14.10",
    "recorded_at": "2026-12-15T21:04:21.092260Z"
  },
  "baseline": {
    "id": "64eef12a-fc5d-4c74-9705-e5ce2c8b0ba4",
    "unit_price": "12.50",
    "recorded_at": "2026-12-15T21:04:19.824096Z"
  },
  "event": {
    "id": "2e8b9150-0ca4-4795-b2ba-c7e001c3d6f2",
    "unit_price": "14.10",
    "recorded_at": "2026-12-15T21:04:21.092260Z"
  },
  "increase": "1.60",
  "increase_percent": "12.8",
  "decision": null,
  "can_decide": true,
  "alternatives": [
    {
      "supplier": {
        "id": "a59e8da0-836a-4c84-926b-916555f0e9e6",
        "code": "MHR",
        "name": "Mehran Wholesale",
        "is_active": true
      },
      "latest": {
        "id": "1d2f3872-e1b0-476c-9291-f352dfdba34b",
        "unit_price": "12.20",
        "recorded_at": "2026-12-15T21:04:19.930720Z"
      },
      "difference": "-1.90",
      "is_lowest": true,
      "review_status": "OK"
    },
    {
      "supplier": {
        "id": "ef82a93e-07a6-4aaa-96e4-8004012e1fdc",
        "code": "SHN",
        "name": "Shaheen Distributors",
        "is_active": true
      },
      "latest": {
        "id": "3554118f-88c7-4266-8380-a6bf2cdc5b3f",
        "unit_price": "13.00",
        "recorded_at": "2026-12-15T21:04:19.884679Z"
      },
      "difference": "-1.10",
      "is_lowest": false,
      "review_status": "OK"
    }
  ]
}
```

</div>


### 9.3.7 Dashboard and reorder suggestions

<div class="example"><div class="ex-head"><span class="ex-req">GET /api/v1/stock/dashboard</span><span class="ex-status s2">200</span></div>

Response:

```json
{
  "total_products": 6,
  "total_stock_quantity": 1780,
  "low_stock_count": 4,
  "low_stock": [
    {
      "product_id": "70db1455-4c84-4a48-97c5-e91f52e84ca2",
      "sku": "GLV-L",
      "name": "Safety gloves (L)",
      "unit": "pair",
      "available": 25,
      "min_stock_level": 40,
      "reorder_qty": 100
    },
    {
      "product_id": "83955cb7-0779-4309-8bd6-37e2dabf3b16",
      "sku": "LED-9W",
      "name": "LED bulb 9 W",
      "unit": "pcs",
      "available": 68,
      "min_stock_level": 80,
      "reorder_qty": 200
    },
    {
      "product_id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
      "sku": "TAPE-48",
      "name": "Packing tape 48 mm",
      "unit": "roll",
      "available": 50,
      "min_stock_level": 60,
      "reorder_qty": 120
    },
    "… 1 more"
  ],
  "pending_po_count": 2,
  "pending_purchase_orders": [
    {
      "id": "723fe2e7-50fc-495d-8784-ec954cd63c67",
      "po_number": "PO-2026-00003",
      "supplier_name": "Al-Falah Traders",
      "status": "DRAFT",
      "order_date": "2026-12-16"
    },
    {
      "id": "6cf10cd1-18c7-437e-9581-d7e23b844e37",
      "po_number": "PO-2026-00002",
      "supplier_name": "Shaheen Distributors",
      "status": "PENDING_APPROVAL",
      "order_date": "2026-12-16"
    }
  ],
  "recent_activity": [
    {
      "id": "97fc14ee-f4df-4f45-a660-03a930236fb8",
      "occurred_at": "2026-12-15T21:04:23.240717Z",
      "movement_type": "STOCK_OUT",
      "product_id": "83955cb7-0779-4309-8bd6-37e2dabf3b16",
      "product_name": "LED bulb 9 W",
      "sku": "LED-9W",
      "unit": "pcs",
      "batch_code": "RCV-2026-00009",
      "quantity": -52,
      "balance_after": 68,
      "actor_name": "Demo Admin"
    },
    {
      "id": "bc818d7d-a715-48b9-ae92-6167a4a3dcd2",
      "occurred_at": "2026-12-15T21:04:23.061962Z",
      "movement_type": "STOCK_OUT",
      "product_id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
      "product_name": "Packing tape 48 mm",
      "sku": "TAPE-48",
      "unit": "roll",
      "batch_code": "RCV-2026-00007",
      "quantity": -100,
      "balance_after": 50,
      "actor_name": "Demo Admin"
    },
    {
      "id": "92b96b7e-c32e-4a69-bf54-4cc89496e287",
      "occurred_at": "2026-12-15T21:04:22.877597Z",
      "movement_type": "STOCK_OUT",
      "product_id": "64fb972a-7d41-47f6-806b-002354d5e110",
      "product_name": "Cable 2.5 mm (100 m)",
      "sku": "CBL-25",
      "unit": "roll",
      "batch_code": "RCV-2026-00008",
      "quantity": -5,
      "balance_after": 7,
      "actor_name": "Demo Admin"
    },
    "… 1 more"
  ],
  "active_alert_count": 4,
  "recent_stock_in": [
    {
      "id": "4ac0ea4a-c110-43ed-9412-9923c0cea949",
      "number": "RCV-2026-00009",
      "performed_at": "2026-12-15T21:04:22.251288Z",
      "product_id": "83955cb7-0779-4309-8bd6-37e2dabf3b16",
      "product_name": "LED bulb 9 W",
      "sku": "LED-9W",
      "unit": "pcs",
      "quantity": 120,
      "detail": "Shaheen Distributors",
      "actor_name": "Demo Admin"
    },
    {
      "id": "36fcf99d-fd12-450e-857c-c97477ee3764",
      "number": "RCV-2026-00008",
      "performed_at": "2026-12-15T21:04:22.139166Z",
      "product_id": "64fb972a-7d41-47f6-806b-002354d5e110",
      "product_name": "Cable 2.5 mm (100 m)",
      "sku": "CBL-25",
      "unit": "roll",
      "quantity": 12,
      "detail": "Mehran Wholesale",
      "actor_name": "Demo Admin"
    },
    {
      "id": "c38554ff-1277-474a-817a-9e401fc06ba5",
      "number": "RCV-2026-00007",
      "performed_at": "2026-12-15T21:04:22.031335Z",
      "product_id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
      "product_name": "Packing tape 48 mm",
      "sku": "TAPE-48",
      "unit": "roll",
      "quantity": 150,
      "detail": "Mehran Wholesale",
      "actor_name": "Demo Admin"
    },
    "… 1 more"
  ],
  "recent_stock_out": [
    {
      "id": "6bc9bc25-9905-4b67-ab36-a2e254487e97",
      "number": "ISS-2026-00005",
      "performed_at": "2026-12-15T21:04:23.240717Z",
      "product_id": "83955cb7-0779-4309-8bd6-37e2dabf3b16",
      "product_name": "LED bulb 9 W",
      "sku": "LED-9W",
      "unit": "pcs",
      "quantity": 52,
      "detail": "DAMAGED",
      "actor_name": "Demo Admin"
    },
    {
      "id": "f8b24bfa-7e71-4a04-acd8-ee7a2ebaa51e",
      "number": "ISS-2026-00004",
      "performed_at": "2026-12-15T21:04:23.061962Z",
      "product_id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
      "product_name": "Packing tape 48 mm",
      "sku": "TAPE-48",
      "unit": "roll",
      "quantity": 100,
      "detail": "GENERAL",
      "actor_name": "Demo Admin"
    },
    {
      "id": "77ad0d97-273d-48da-b4d8-9a998b8ce9f2",
      "number": "ISS-2026-00003",
      "performed_at": "2026-12-15T21:04:22.877597Z",
      "product_id": "64fb972a-7d41-47f6-806b-002354d5e110",
      "product_name": "Cable 2.5 mm (100 m)",
      "sku": "CBL-25",
      "unit": "roll",
      "quantity": 5,
      "detail": "GENERAL",
      "actor_name": "Demo Admin"
    },
    "… 1 more"
  ],
  "on_hand_quantity": 1780,
  "available_quantity": 1780,
  "out_of_stock_count": 0,
  "active_batches": 8,
  "stock_value": "84846.00",
  "unpriced_quantity": 0,
  "period_days": 30,
  "period_from": "2026-11-17",
  "stock_in_quantity": 2392,
  "stock_in_count": 9,
  "stock_out_quantity": 612,
  "stock_out_count": 5,
  "movement_count": 15
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">GET /api/v1/stock/reorder-suggestions</span><span class="ex-status s2">200</span></div>

Response:

```json
[
  {
    "product": {
      "id": "70db1455-4c84-4a48-97c5-e91f52e84ca2",
      "sku": "GLV-L",
      "name": "Safety gloves (L)",
      "unit": "pair"
    },
    "current_stock": 25,
    "min_stock_level": 40,
    "suggested_qty": 100,
    "shortfall": 15,
    "preferred_dealer": {
      "id": "ef82a93e-07a6-4aaa-96e4-8004012e1fdc",
      "code": "SHN",
      "name": "Shaheen Distributors"
    },
    "preferred_price": "350.00",
    "last_purchase_cost": "350.00",
    "last_purchase_date": "2026-12-04",
    "last_dealer": {
      "id": "ef82a93e-07a6-4aaa-96e4-8004012e1fdc",
      "code": "SHN",
      "name": "Shaheen Distributors"
    },
    "open_po_count": 1,
    "alert_id": "51f8ac94-4749-4032-a1f2-3238a576e5f5",
    "estimated_amount": "35000.00",
    "price_status": "PRICED",
    "dealer_source": "PREFERRED",
    "configured_dealer": {
      "id": "ef82a93e-07a6-4aaa-96e4-8004012e1fdc",
      "code": "SHN",
      "name": "Shaheen Distributors"
    },
    "configured_dealer_active": true,
    "price_id": "1006a3d2-9b2b-4785-97b8-9ee91f88b80b",
    "review_status": "OK",
    "baseline_price": "350.00",
    "price_increase": null,
    "prefill_price_allowed": true
  },
  {
    "product": {
      "id": "83955cb7-0779-4309-8bd6-37e2dabf3b16",
      "sku": "LED-9W",
      "name": "LED bulb 9 W",
      "unit": "pcs"
    },
    "current_stock": 68,
    "min_stock_level": 80,
    "suggested_qty": 200,
    "shortfall": 12,
    "preferred_dealer": {
      "id": "ef82a93e-07a6-4aaa-96e4-8004012e1fdc",
      "code": "SHN",
      "name": "Shaheen Distributors"
    },
    "preferred_price": "290.00",
    "last_purchase_cost": "290.00",
    "last_purchase_date": "2026-12-10",
    "last_dealer": {
      "id": "ef82a93e-07a6-4aaa-96e4-8004012e1fdc",
      "code": "SHN",
      "name": "Shaheen Distributors"
    },
    "open_po_count": 1,
    "alert_id": "4a8080dd-5eea-4ef7-944b-19377015bd43",
    "estimated_amount": "58000.00",
    "price_status": "PRICED",
    "dealer_source": "PREFERRED",
    "configured_dealer": {
      "id": "ef82a93e-07a6-4aaa-96e4-8004012e1fdc",
      "code": "SHN",
      "name": "Shaheen Distributors"
    },
    "configured_dealer_active": true,
    "price_id": "f947182a-6a6d-4527-b4fc-47869e1023e7",
    "review_status": "OK",
    "baseline_price": "290.00",
    "price_increase": null,
    "prefill_price_allowed": true
  },
  {
    "product": {
      "id": "cf639885-0c7f-4760-9915-2e09d13fee2b",
      "sku": "TAPE-48",
      "name": "Packing tape 48 mm",
      "unit": "roll"
    },
    "current_stock": 50,
    "min_stock_level": 60,
    "suggested_qty": 120,
    "shortfall": 10,
    "preferred_dealer": {
      "id": "a59e8da0-836a-4c84-926b-916555f0e9e6",
      "code": "MHR",
      "name": "Mehran Wholesale"
    },
    "preferred_price": "175.00",
    "last_purchase_cost": "175.00",
    "last_purchase_date": "2026-12-09",
    "last_dealer": {
      "id": "a59e8da0-836a-4c84-926b-916555f0e9e6",
      "code": "MHR",
      "name": "Mehran Wholesale"
    },
    "open_po_count": 1,
    "alert_id": "65414ed7-b329-489d-b43f-9d7b9026b7fe",
    "estimated_amount": "21000.00",
    "price_status": "PRICED",
    "dealer_source": "PREFERRED",
    "configured_dealer": {
      "id": "a59e8da0-836a-4c84-926b-916555f0e9e6",
      "code": "MHR",
      "name": "Mehran Wholesale"
    },
    "configured_dealer_active": true,
    "price_id": "4c48fafe-5c3b-4cad-9d0e-6751da4d1cc7",
    "review_status": "OK",
    "baseline_price": "175.00",
    "price_increase": null,
    "prefill_price_allowed": true
  },
  "… 1 more"
]
```

</div>


### 9.3.8 Error responses

<div class="example"><div class="ex-head"><span class="ex-req">GET /api/v1/stock/dashboard (no Authorization header)</span><span class="ex-status s4">401</span></div>

Response:

```json
{
  "detail": "Not signed in.",
  "code": "unauthorized"
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/suppliers</span><span class="ex-status s4">403</span></div>

Request body:

```json
{
  "code": "ZZZ",
  "name": "Not allowed"
}
```

Response:

```json
{
  "detail": "You do not have permission to perform this action.",
  "code": "forbidden"
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/suppliers</span><span class="ex-status s4">409</span></div>

Request body:

```json
{
  "code": "ALF",
  "name": "Duplicate"
}
```

Response:

```json
{
  "detail": "A dealer with this code already exists.",
  "code": "conflict",
  "field": "code"
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/stock/issues</span><span class="ex-status s4">422</span></div>

Request body:

```json
{
  "product_id": "64fb972a-7d41-47f6-806b-002354d5e110",
  "quantity": 999,
  "reason": "GENERAL",
  "warehouse_id": "4fc4e8a0-440f-42f3-a0fa-bee46fe6d171"
}
```

Response:

```json
{
  "detail": "Not enough stock of Cable 2.5 mm (100 m) in KHI1: 7 roll available, 999 requested. Nothing was issued.",
  "code": "invalid",
  "field": "quantity"
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/stock/receipts (invalid body)</span><span class="ex-status s4">422</span></div>

Request body:

```json
{
  "product_id": "…",
  "quantity": 0
}
```

Response:

```json
{
  "detail": [
    {
      "type": "missing",
      "loc": [
        "body",
        "supplier_id"
      ],
      "msg": "Field required",
      "input": {
        "product_id": "07a4d4d3-10db-4ef3-9e7c-872e72bab140",
        "quantity": 0
      }
    },
    {
      "type": "greater_than",
      "loc": [
        "body",
        "quantity"
      ],
      "msg": "Input should be greater than 0",
      "input": 0,
      "ctx": {
        "gt": 0
      }
    },
    {
      "type": "missing",
      "loc": [
        "body",
        "unit_cost"
      ],
      "msg": "Field required",
      "input": {
        "product_id": "07a4d4d3-10db-4ef3-9e7c-872e72bab140",
        "quantity": 0
      }
    },
    "… 1 more"
  ]
}
```

</div>


<div class="example"><div class="ex-head"><span class="ex-req">POST /api/v1/suppliers (no Idempotency-Key header)</span><span class="ex-status s4">400</span></div>

Response:

```json
{
  "detail": "Idempotency-Key header is required"
}
```

</div>


## Endpoint reference

The tables below list every endpoint, grouped by functional area. Notes on reading them:
- **Permission(s)** is the static permission checked before the handler runs. "signed in" means any authenticated user (Default roles "see note" = every role, because no permission is required); "public" means no authentication.
- A few endpoints add warehouse-scope or ownership checks inside the service; those are described in Chapter 6.
- Groups marked *earlier workflow* are implemented and tested but not used by the current UI (Chapter 6.12).

### 9.4 Health and readiness (5 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/health.py</code>, <code>backend/app/main.py</code> · Related tables: none (the readiness probe runs <code>SELECT 1</code>)</p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/health (root)` | Liveness probe (unversioned alias) | public | anyone | — | `HealthOut` · 200 |
| **GET** | `/healthz (root)` | Liveness probe: the process is up (no database call) | public | anyone | — | `HealthOut` · 200 |
| **GET** | `/readyz (root)` | Readiness probe: 200 when the database answers, otherwise 503 | public | anyone | — | — · 200 |
| **GET** | `/health` | Liveness: process is up | public | anyone | — | `HealthOut` · 200 |
| **GET** | `/health/ready` | Readiness: verifies the database is reachable | public | anyone | — | `ReadinessOut` · 200 |

### 9.5 Authentication (5 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/auth.py</code> · Related tables: <code>users</code>, <code>auth_sessions</code>, <code>audit_logs</code>, <code>roles</code>, <code>permissions</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **POST** | `/auth/login` | Sign in with email and password | public | anyone | body: `LoginIn` | `TokenOut` · 200 |
| **POST** | `/auth/refresh` | Rotate the refresh token (cookie) | public | anyone | — | `TokenOut` · 200 |
| **POST** | `/auth/logout` | End this session | public (revokes the cookie's / token's session) | anyone | — | — · 204 |
| **GET** | `/auth/me` | Current user, permissions and warehouses | signed in (checked in the service) | see note | — | `MeOut` · 200 |
| **POST** | `/auth/change-password` | Change own password | signed in (checked in the service) | see note | body: `ChangePasswordIn` | — · 204 |

### 9.6 Users (5 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/users.py</code> · Related tables: <code>users</code>, <code>user_warehouses</code>, <code>roles</code>, <code>auth_sessions</code>, <code>audit_logs</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/users` | List users | `users.read` | SA AD | query: role_id, warehouse_id, q, is_active, page, page_size | `Page[UserOut]` · 200 |
| **GET** | `/users/{user_id}` | Get user | `users.read` | SA AD | path: user_id | `UserOut` · 200 |
| **POST** | `/users` | Register a user (administrators only) | `users.manage` | SA AD | body: `UserCreate`; `Idempotency-Key` | `UserOut` · 201 |
| **PATCH** | `/users/{user_id}` | Update user | `users.manage` | SA AD | path: user_id; body: `UserUpdate`; `Idempotency-Key` | `UserOut` · 200 |
| **PUT** | `/users/{user_id}/password` | Set a new password for a user | `users.manage` | SA AD | path: user_id; body: `PasswordResetIn`; `Idempotency-Key` | — · 204 |

### 9.7 Roles (6 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/roles.py</code> · Related tables: <code>roles</code>, <code>role_permissions</code>, <code>permissions</code>, <code>audit_logs</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/permissions` | List permissions | `roles.read` | SA AD | — | `list` · 200 |
| **GET** | `/roles` | List roles | `roles.read` | SA AD | — | `list` · 200 |
| **GET** | `/roles/{role_id}` | Get role | `roles.read` | SA AD | path: role_id | `RoleOut` · 200 |
| **POST** | `/roles` | Create role | `roles.manage` | SA | body: `RoleCreate`; `Idempotency-Key` | `RoleOut` · 201 |
| **PATCH** | `/roles/{role_id}` | Update role | `roles.manage` | SA | path: role_id; body: `RoleUpdate`; `Idempotency-Key` | `RoleOut` · 200 |
| **DELETE** | `/roles/{role_id}` | Delete a custom role that has no users | `roles.manage` | SA | path: role_id; `Idempotency-Key` | — · 204 |

### 9.8 Audit log (1 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/audit.py</code> · Related tables: <code>audit_logs</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/audit-logs` | List audit logs | `audit.read` | SA AD | query: entity_type, entity_id, actor_user_id, action, date_from, date_to, page, page_size | `Page[AuditLogOut]` · 200 |

### 9.9 Products, categories, grades, crate types, shelf life, barcodes, photos (24 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/master.py</code>, <code>backend/app/api/v1/routers/product_media.py</code> · Related tables: <code>products</code>, <code>product_barcodes</code>, <code>product_categories</code>, <code>product_grades</code>, <code>crate_types</code>, <code>shelf_life_rules</code>, <code>supplier_prices</code>, <code>audit_logs</code> (+ media storage for photos)</p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **PUT** | `/products/{product_id}/image` | Add or replace the product's photo | `products.manage` | SA AD | path: product_id; `Idempotency-Key` | `ProductOut` · 200 |
| **DELETE** | `/products/{product_id}/image` | Remove the product's photo | `products.manage` | SA AD | path: product_id; `Idempotency-Key` | `ProductOut` · 200 |
| **GET** | `/products/{product_id}/image` | The product's photo as JPEG | `products.read` | SA AD WM WS QI SS | path: product_id; query: size | file / stream · 200 |
| **GET** | `/product-barcodes/check` | Whether a barcode can be registered for a product: free, already registered for this | `products.read` | SA AD WM WS QI SS | query: code, product_id | `BarcodeCheck` · 200 |
| **GET** | `/product-categories` | List items | `products.read` | SA AD WM WS QI SS | query: q, is_active, page, page_size | `Page[CategoryOut]` · 200 |
| **GET** | `/product-categories/{item_id}` | Get item | `products.read` | SA AD WM WS QI SS | path: item_id | `CategoryOut` · 200 |
| **POST** | `/product-categories` | Create item | `products.manage` | SA AD | body: `CategoryCreate`; `Idempotency-Key` | `CategoryOut` · 201 |
| **PATCH** | `/product-categories/{item_id}` | Update item | `products.manage` | SA AD | path: item_id; body: `CategoryUpdate`; `Idempotency-Key` | `CategoryOut` · 200 |
| **GET** | `/products` | List items | `products.read` | SA AD WM WS QI SS | query: q, is_active, page, page_size, category_id | `Page[ProductOut]` · 200 |
| **GET** | `/products/{item_id}` | Get item | `products.read` | SA AD WM WS QI SS | path: item_id | `ProductOut` · 200 |
| **POST** | `/products` | Create item | `products.manage` | SA AD | body: `ProductCreate`; `Idempotency-Key` | `ProductOut` · 201 |
| **PATCH** | `/products/{item_id}` | Update item | `products.manage` | SA AD | path: item_id; body: `ProductUpdate`; `Idempotency-Key` | `ProductOut` · 200 |
| **GET** | `/product-grades` | List items | `grades.read` | SA AD WM WS QI SS | query: q, is_active, page, page_size | `Page[GradeOut]` · 200 |
| **GET** | `/product-grades/{item_id}` | Get item | `grades.read` | SA AD WM WS QI SS | path: item_id | `GradeOut` · 200 |
| **POST** | `/product-grades` | Create item | `grades.manage` | SA AD | body: `GradeCreate`; `Idempotency-Key` | `GradeOut` · 201 |
| **PATCH** | `/product-grades/{item_id}` | Update item | `grades.manage` | SA AD | path: item_id; body: `GradeUpdate`; `Idempotency-Key` | `GradeOut` · 200 |
| **GET** | `/shelf-life-rules` | List items | `shelf_life.read` | SA AD WM QI | query: q, is_active, page, page_size, product_id, category_id, grade_id | `Page[ShelfLifeOut]` · 200 |
| **GET** | `/shelf-life-rules/{item_id}` | Get item | `shelf_life.read` | SA AD WM QI | path: item_id | `ShelfLifeOut` · 200 |
| **POST** | `/shelf-life-rules` | Create item | `shelf_life.manage` | SA AD | body: `ShelfLifeCreate`; `Idempotency-Key` | `ShelfLifeOut` · 201 |
| **PATCH** | `/shelf-life-rules/{item_id}` | Update item | `shelf_life.manage` | SA AD | path: item_id; body: `ShelfLifeUpdate`; `Idempotency-Key` | `ShelfLifeOut` · 200 |
| **GET** | `/crate-types` | List items | `crate_types.read` | SA AD WM WS QI | query: q, is_active, page, page_size | `Page[CrateTypeOut]` · 200 |
| **GET** | `/crate-types/{item_id}` | Get item | `crate_types.read` | SA AD WM WS QI | path: item_id | `CrateTypeOut` · 200 |
| **POST** | `/crate-types` | Create item | `crate_types.manage` | SA AD | body: `CrateTypeCreate`; `Idempotency-Key` | `CrateTypeOut` · 201 |
| **PATCH** | `/crate-types/{item_id}` | Update item | `crate_types.manage` | SA AD | path: item_id; body: `CrateTypeUpdate`; `Idempotency-Key` | `CrateTypeOut` · 200 |

### 9.10 Dealers (suppliers) and customers (8 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/master.py</code> · Related tables: <code>suppliers</code>, <code>customers</code>, <code>audit_logs</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/suppliers` | List items | `suppliers.read` | SA AD WM QI | query: q, is_active, page, page_size | `Page[PartnerOut]` · 200 |
| **GET** | `/suppliers/{item_id}` | Get item | `suppliers.read` | SA AD WM QI | path: item_id | `PartnerOut` · 200 |
| **POST** | `/suppliers` | Create item | `suppliers.manage` | SA AD | body: `PartnerCreate`; `Idempotency-Key` | `PartnerOut` · 201 |
| **PATCH** | `/suppliers/{item_id}` | Update item | `suppliers.manage` | SA AD | path: item_id; body: `PartnerUpdate`; `Idempotency-Key` | `PartnerOut` · 200 |
| **GET** | `/customers` | List items | `customers.read` | SA AD WM SS | query: q, is_active, page, page_size | `Page[PartnerOut]` · 200 |
| **GET** | `/customers/{item_id}` | Get item | `customers.read` | SA AD WM SS | path: item_id | `PartnerOut` · 200 |
| **POST** | `/customers` | Create item | `customers.manage` | SA AD | body: `PartnerCreate`; `Idempotency-Key` | `PartnerOut` · 201 |
| **PATCH** | `/customers/{item_id}` | Update item | `customers.manage` | SA AD | path: item_id; body: `PartnerUpdate`; `Idempotency-Key` | `PartnerOut` · 200 |

### 9.11 Warehouses and locations (8 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/warehouses.py</code> · Related tables: <code>warehouses</code>, <code>warehouse_locations</code>, <code>user_warehouses</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/warehouses` | List warehouses | `warehouses.read` | SA AD WM WS QI SS | query: q, is_active, page, page_size | `Page[WarehouseOut]` · 200 |
| **GET** | `/warehouses/{warehouse_id}` | Get warehouse | `warehouses.read` | SA AD WM WS QI SS | path: warehouse_id | `WarehouseOut` · 200 |
| **POST** | `/warehouses` | Create warehouse | `warehouses.manage` | SA AD | body: `WarehouseCreate`; `Idempotency-Key` | `WarehouseOut` · 201 |
| **PATCH** | `/warehouses/{warehouse_id}` | Update warehouse | `warehouses.manage` | SA AD | path: warehouse_id; body: `WarehouseUpdate`; `Idempotency-Key` | `WarehouseOut` · 200 |
| **GET** | `/locations` | List locations | `locations.read` | SA AD WM WS | query: warehouse_id, parent_id, location_type, q, is_active, page, page_size | `Page[LocationOut]` · 200 |
| **GET** | `/locations/{location_id}` | Get location | `locations.read` | SA AD WM WS | path: location_id | `LocationOut` · 200 |
| **POST** | `/locations` | Create location | `locations.manage` | SA AD WM | body: `LocationCreate`; `Idempotency-Key` | `LocationOut` · 201 |
| **PATCH** | `/locations/{location_id}` | Update location | `locations.manage` | SA AD WM | path: location_id; body: `LocationUpdate`; `Idempotency-Key` | `LocationOut` · 200 |

### 9.12 Purchase orders (10 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/procurement.py</code> · Related tables: <code>purchase_orders</code>, <code>purchase_order_items</code>, <code>suppliers</code>, <code>supplier_prices</code>, <code>price_decisions</code>, <code>document_sequences</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/purchase-orders` | List purchase orders | `purchase_orders.read` | SA AD WM WS QI | query: q, status_, supplier_id, warehouse_id, date_from, date_to, sort, page… | `Page[POListItem]` · 200 |
| **GET** | `/purchase-orders/receivable` | Approved / partially received POs that goods can be received against | `goods_receipts.read` | SA AD WM WS QI | query: q | `list` · 200 |
| **GET** | `/purchase-orders/{po_id}` | Get purchase order | `purchase_orders.read` | SA AD WM WS QI | path: po_id | `POOut` · 200 |
| **POST** | `/purchase-orders` | Create a DRAFT purchase order | `purchase_orders.manage` | SA AD WM | body: `POWrite`; `Idempotency-Key` | `POOut` · 201 |
| **PUT** | `/purchase-orders/{po_id}` | Replace header and lines of a DRAFT purchase order (optimistic `version` required) | `purchase_orders.manage` | SA AD WM | path: po_id; body: `POUpdate`; `Idempotency-Key` | `POOut` · 200 |
| **POST** | `/purchase-orders/{po_id}/submit` | Submit purchase order | `purchase_orders.manage` | SA AD WM | path: po_id; `Idempotency-Key` | `POOut` · 200 |
| **POST** | `/purchase-orders/{po_id}/approve` | Approve purchase order | `purchase_orders.approve` | SA AD | path: po_id; `Idempotency-Key` | `POOut` · 200 |
| **POST** | `/purchase-orders/{po_id}/reject` | Return a pending PO to DRAFT with a reason | `purchase_orders.approve` | SA AD | path: po_id; body: `ReasonIn`; `Idempotency-Key` | `POOut` · 200 |
| **POST** | `/purchase-orders/{po_id}/reopen` | Controlled amendment: APPROVED PO without receipts back to DRAFT (needs re-approval) | `purchase_orders.approve` | SA AD | path: po_id; body: `ReasonIn`; `Idempotency-Key` | `POOut` · 200 |
| **POST** | `/purchase-orders/{po_id}/cancel` | Cancel a PO (for a partially received PO this cancels the remaining quantity) | `purchase_orders.read` | SA AD WM WS QI | path: po_id; body: `ReasonIn`; `Idempotency-Key` | `POOut` · 200 |

### 9.13 Goods receipts (GRN): earlier warehouse workflow (9 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/procurement.py</code> · Related tables: <code>goods_receipts</code>, <code>goods_receipt_items</code>, <code>purchase_order_items</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/goods-receipts` | List goods receipts | `goods_receipts.read` | SA AD WM WS QI | query: q, status_, po_id, supplier_id, warehouse_id, date_from, date_to, sort… | `Page[GRNListItem]` · 200 |
| **GET** | `/goods-receipts/{grn_id}` | Get goods receipt | `goods_receipts.read` | SA AD WM WS QI | path: grn_id | `GRNOut` · 200 |
| **POST** | `/goods-receipts` | Record a delivery (DRAFT) against an approved PO | `goods_receipts.manage` | SA AD WM WS | body: `GRNCreate`; `Idempotency-Key` | `GRNOut` · 201 |
| **PUT** | `/goods-receipts/{grn_id}` | Update goods receipt | `goods_receipts.manage` | SA AD WM WS | path: grn_id; body: `GRNUpdate`; `Idempotency-Key` | `GRNOut` · 200 |
| **POST** | `/goods-receipts/{grn_id}/submit` | Submit goods receipt | `goods_receipts.manage` | SA AD WM WS | path: grn_id; `Idempotency-Key` | `GRNOut` · 200 |
| **POST** | `/goods-receipts/{grn_id}/return` | Send a SUBMITTED GRN back to DRAFT for correction | `goods_receipts.verify` | SA AD WM | path: grn_id; body: `ReasonIn`; `Idempotency-Key` | `GRNOut` · 200 |
| **POST** | `/goods-receipts/{grn_id}/verify` | Verify a SUBMITTED GRN and add its quantities to the PO's received totals | `goods_receipts.verify` | SA AD WM | path: grn_id; body: `VerifyIn`; `Idempotency-Key` | `GRNOut` · 200 |
| **POST** | `/goods-receipts/{grn_id}/cancel` | Cancel a DRAFT or SUBMITTED GRN (requires manage or verify permission) | `goods_receipts.read` | SA AD WM WS QI | path: grn_id; body: `ReasonIn`; `Idempotency-Key` | `GRNOut` · 200 |
| **POST** | `/goods-receipts/{grn_id}/reverse` | Reverse a VERIFIED GRN: its quantities are removed from the PO totals and it becomes | `goods_receipts.verify` | SA AD WM | path: grn_id; body: `ReasonIn`; `Idempotency-Key` | `GRNOut` · 200 |

### 9.14 Quality inspections (9 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/quality.py</code> · Related tables: <code>quality_inspections</code>, <code>inspection_results</code>, <code>batches</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/quality/summary` | Quality summary | `quality.read` | SA AD WM QI | — | `QualitySummary` · 200 |
| **GET** | `/quality/pending` | Lines of verified receiving notes awaiting (further) inspection | `quality.read` | SA AD WM QI | query: q, warehouse_id, page, page_size | `Page[PendingLine]` · 200 |
| **GET** | `/quality/lines/{grn_item_id}` | A GRN line's received / classified / remaining quantities | `quality.read` | SA AD WM QI | path: grn_item_id | `PendingLine` · 200 |
| **GET** | `/quality/inspections` | List inspections | `quality.read` | SA AD WM QI | query: q, status_, grn_id, warehouse_id, sort, page, page_size | `Page[InspectionListItem]` · 200 |
| **GET** | `/quality/inspections/{inspection_id}` | Get inspection | `quality.read` | SA AD WM QI | path: inspection_id | `InspectionOut` · 200 |
| **POST** | `/quality/inspections` | Record a DRAFT inspection of a verified GRN line | `quality.inspect` | SA AD QI | body: `InspectionCreate`; `Idempotency-Key` | `InspectionOut` · 201 |
| **PUT** | `/quality/inspections/{inspection_id}` | Update inspection | `quality.inspect` | SA AD QI | path: inspection_id; body: `InspectionUpdate`; `Idempotency-Key` | `InspectionOut` · 200 |
| **POST** | `/quality/inspections/{inspection_id}/complete` | Complete the inspection and create one batch per grade result (atomically) | `quality.inspect` | SA AD QI | path: inspection_id; `Idempotency-Key` | `InspectionOut` · 200 |
| **POST** | `/quality/inspections/{inspection_id}/cancel` | Cancel inspection | `quality.inspect` | SA AD QI | path: inspection_id; body: `CancelIn`; `Idempotency-Key` | `InspectionOut` · 200 |

### 9.15 Batches and labels (5 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/quality.py</code> · Related tables: <code>batches</code>, <code>inventory_balances</code>, <code>inventory_movements</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/batches` | List batches | `batches.read` | SA AD WM WS QI SS | query: q, status_, quarantine, pending_putaway, product_id, grade_id, supplier_id, warehouse_id… | `Page[BatchListItem]` · 200 |
| **GET** | `/batches/lookup` | Resolve a scanned or typed batch code (case-insensitive, whitespace-tolerant) | `batches.read` | SA AD WM WS QI SS | query: code | `BatchLookup` · 200 |
| **GET** | `/batches/labels.pdf` | Printable PDF labels (100 x 60 mm), one page per label copy | `batches.read` | SA AD WM WS QI SS | query: ids, copies | file / stream · 200 |
| **GET** | `/batches/{batch_id}` | Batch with full traceability: inspection → GRN → PO → supplier, locations, ledger | `batches.read` | SA AD WM WS QI SS | path: batch_id | `BatchDetail` · 200 |
| **GET** | `/batches/{batch_id}/barcode.svg` | Batch barcode | `batches.read` | SA AD WM WS QI SS | path: batch_id; query: symbology | — · 200 |

### 9.16 Putaway (1 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/quality.py</code> · Related tables: <code>putaway_operations</code>, <code>putaway_lines</code>, <code>inventory_balances</code>, <code>inventory_movements</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **POST** | `/putaways` | Put away (part of) a batch, optionally split across several bins | `putaway.manage` | SA AD WM WS | body: `PutawayIn`; `Idempotency-Key` | `PutawayOut` · 201 |

### 9.17 Inventory views (5 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/quality.py</code>, <code>backend/app/api/v1/routers/stock_ops.py</code> · Related tables: <code>inventory_balances</code>, <code>inventory_movements</code>, <code>batches</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/inventory/summary` | Saleable, quarantine and pending quantities per warehouse and product | `inventory.read` | SA AD WM WS QI SS | query: warehouse_id, product_id | `list` · 200 |
| **GET** | `/inventory/dashboard` | Stock buckets (never summed into one figure), groupings and workflow queues | `inventory.read` | SA AD WM WS QI SS | query: warehouse_id, product_id | `Dashboard` · 200 |
| **GET** | `/inventory/balances` | Inventory balances | `inventory.read` | SA AD WM WS QI SS | query: q, warehouse_id, product_id, grade_id, location_id, batch_id, quarantine, expiry_before… | `Page[BalanceRow]` · 200 |
| **GET** | `/inventory/movements` | The append-only stock ledger (read-only; there are no write endpoints for it) | `inventory.read` | SA AD WM WS QI SS | query: q, batch_id, warehouse_id, product_id, location_id, movement_type, reference_type, reference_id… | `Page[MovementRow]` · 200 |
| **GET** | `/inventory/locations` | Stock per location of one warehouse; zones and racks include their children | `inventory.read` | SA AD WM WS QI SS | query: warehouse_id, product_id, grade_id, include_empty | `list` · 200 |

### 9.18 Stock transfers (11 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/stock_ops.py</code> · Related tables: <code>stock_transfers</code>, <code>inventory_movements</code>, <code>inventory_balances</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/transfers` | List transfers | `inventory.read` | SA AD WM WS QI SS | query: q, status_, warehouse_id, batch_id, product_id, kind, sort, page… | `Page[TransferOut]` · 200 |
| **GET** | `/transfers/{transfer_id}` | Get transfer | `inventory.read` | SA AD WM WS QI SS | path: transfer_id | `TransferOut` · 200 |
| **POST** | `/transfers` | Create transfer | `transfers.request` | SA AD WM WS | body: `TransferCreate`; `Idempotency-Key` | `TransferOut` · 201 |
| **PUT** | `/transfers/{transfer_id}` | Update transfer | `transfers.request` | SA AD WM WS | path: transfer_id; body: `TransferUpdate`; `Idempotency-Key` | `TransferOut` · 200 |
| **POST** | `/transfers/{transfer_id}/submit` | Submit transfer | `transfers.request` | SA AD WM WS | path: transfer_id; `Idempotency-Key` | `TransferOut` · 200 |
| **POST** | `/transfers/{transfer_id}/approve` | Approve transfer | `transfers.approve` | SA AD WM | path: transfer_id; `Idempotency-Key` | `TransferOut` · 200 |
| **POST** | `/transfers/{transfer_id}/reject` | Reject transfer | `transfers.approve` | SA AD WM | path: transfer_id; body: `ReasonIn`; `Idempotency-Key` | `TransferOut` · 200 |
| **POST** | `/transfers/{transfer_id}/cancel` | Requester (transfers.request) or an approver (transfers.approve) | signed in (checked in the service) | see note | path: transfer_id; body: `ReasonIn`; `Idempotency-Key` | `TransferOut` · 200 |
| **POST** | `/transfers/{transfer_id}/complete` | Same-warehouse transfer: move the stock (OUT + IN in one transaction) | `transfers.complete` | SA AD WM WS | path: transfer_id; `Idempotency-Key` | `TransferOut` · 200 |
| **POST** | `/transfers/{transfer_id}/dispatch` | Inter-warehouse: stock leaves the source and is in transit | `transfers.complete` | SA AD WM WS | path: transfer_id; `Idempotency-Key` | `TransferOut` · 200 |
| **POST** | `/transfers/{transfer_id}/receive` | Inter-warehouse: stock arrives at the destination location | `transfers.complete` | SA AD WM WS | path: transfer_id; `Idempotency-Key` | `TransferOut` · 200 |

### 9.19 Stock adjustments (9 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/stock_ops.py</code> · Related tables: <code>stock_adjustments</code>, <code>inventory_movements</code>, <code>inventory_balances</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/adjustments` | List adjustments | `inventory.read` | SA AD WM WS QI SS | query: q, status_, warehouse_id, batch_id, adjustment_type, from_count, sort, page… | `Page[AdjustmentOut]` · 200 |
| **GET** | `/adjustments/{adjustment_id}` | Get adjustment | `inventory.read` | SA AD WM WS QI SS | path: adjustment_id | `AdjustmentOut` · 200 |
| **POST** | `/adjustments` | Create adjustment | `adjustments.request` | SA AD WM WS | body: `AdjustmentCreate`; `Idempotency-Key` | `AdjustmentOut` · 201 |
| **PUT** | `/adjustments/{adjustment_id}` | Update adjustment | `adjustments.request` | SA AD WM WS | path: adjustment_id; body: `AdjustmentUpdate`; `Idempotency-Key` | `AdjustmentOut` · 200 |
| **POST** | `/adjustments/{adjustment_id}/submit` | Submit adjustment | `adjustments.request` | SA AD WM WS | path: adjustment_id; `Idempotency-Key` | `AdjustmentOut` · 200 |
| **POST** | `/adjustments/{adjustment_id}/approve` | Approve adjustment | `adjustments.approve` | SA AD WM | path: adjustment_id; `Idempotency-Key` | `AdjustmentOut` · 200 |
| **POST** | `/adjustments/{adjustment_id}/reject` | Reject adjustment | `adjustments.approve` | SA AD WM | path: adjustment_id; body: `ReasonIn`; `Idempotency-Key` | `AdjustmentOut` · 200 |
| **POST** | `/adjustments/{adjustment_id}/cancel` | Cancel adjustment | signed in (checked in the service) | see note | path: adjustment_id; body: `ReasonIn`; `Idempotency-Key` | `AdjustmentOut` · 200 |
| **POST** | `/adjustments/{adjustment_id}/apply` | Post an approved adjustment to the stock ledger (once) | `adjustments.apply` | SA AD WM | path: adjustment_id; `Idempotency-Key` | `AdjustmentOut` · 200 |

### 9.20 Stock counts (9 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/stock_ops.py</code> · Related tables: <code>stock_counts</code>, <code>stock_count_lines</code>, <code>stock_adjustments</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/stock-counts` | List counts | `inventory.read` | SA AD WM WS QI SS | query: q, status_, warehouse_id, page, page_size | `Page[CountOut]` · 200 |
| **GET** | `/stock-counts/{count_id}` | Get count | `inventory.read` | SA AD WM WS QI SS | path: count_id | `CountOut` · 200 |
| **POST** | `/stock-counts` | Open a count session and snapshot system quantities in scope | `stock_counts.create` | SA AD WM WS | body: `CountCreate`; `Idempotency-Key` | `CountOut` · 201 |
| **PUT** | `/stock-counts/{count_id}/lines` | Enter physical quantities | `stock_counts.create` | SA AD WM WS | path: count_id; body: `CountLinesIn`; `Idempotency-Key` | `CountOut` · 200 |
| **POST** | `/stock-counts/{count_id}/refresh` | Refresh count | `stock_counts.create` | SA AD WM WS | path: count_id; `Idempotency-Key` | `CountOut` · 200 |
| **POST** | `/stock-counts/{count_id}/submit` | Submit count | `stock_counts.create` | SA AD WM WS | path: count_id; `Idempotency-Key` | `CountOut` · 200 |
| **POST** | `/stock-counts/{count_id}/return` | Return count | `stock_counts.review` | SA AD WM | path: count_id; body: `ReasonIn`; `Idempotency-Key` | `CountOut` · 200 |
| **POST** | `/stock-counts/{count_id}/approve` | Generate (and, with apply=true, apply) one adjustment per variance line | `stock_counts.review` | SA AD WM | path: count_id; body: `CountApproveIn`; `Idempotency-Key` | `CountOut` · 200 |
| **POST** | `/stock-counts/{count_id}/cancel` | Cancel count | signed in (checked in the service) | see note | path: count_id; body: `ReasonIn`; `Idempotency-Key` | `CountOut` · 200 |

### 9.21 Wastage (9 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/stock_ops.py</code> · Related tables: <code>wastage_records</code>, <code>inventory_movements</code>, <code>inventory_balances</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/wastage` | List wastage | `inventory.read` | SA AD WM WS QI SS | query: q, status_, reason, warehouse_id, batch_id, product_id, date_from, date_to… | `Page[WastageOut]` · 200 |
| **GET** | `/wastage/{wastage_id}` | Get wastage | `inventory.read` | SA AD WM WS QI SS | path: wastage_id | `WastageOut` · 200 |
| **POST** | `/wastage` | Create wastage | `wastage.record` | SA AD WM WS QI | body: `WastageCreate`; `Idempotency-Key` | `WastageOut` · 201 |
| **PUT** | `/wastage/{wastage_id}` | Update wastage | `wastage.record` | SA AD WM WS QI | path: wastage_id; body: `WastageUpdate`; `Idempotency-Key` | `WastageOut` · 200 |
| **POST** | `/wastage/{wastage_id}/submit` | Submit wastage | `wastage.record` | SA AD WM WS QI | path: wastage_id; `Idempotency-Key` | `WastageOut` · 200 |
| **POST** | `/wastage/{wastage_id}/approve` | Approve wastage | `wastage.approve` | SA AD WM | path: wastage_id; `Idempotency-Key` | `WastageOut` · 200 |
| **POST** | `/wastage/{wastage_id}/reject` | Reject wastage | `wastage.approve` | SA AD WM | path: wastage_id; body: `ReasonIn`; `Idempotency-Key` | `WastageOut` · 200 |
| **POST** | `/wastage/{wastage_id}/cancel` | Cancel wastage | signed in (checked in the service) | see note | path: wastage_id; body: `ReasonIn`; `Idempotency-Key` | `WastageOut` · 200 |
| **POST** | `/wastage/{wastage_id}/apply` | Post approved wastage to the stock ledger (once) | `wastage.apply` | SA AD WM | path: wastage_id; `Idempotency-Key` | `WastageOut` · 200 |

### 9.22 Sales orders (10 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/sales.py</code> · Related tables: <code>sales_orders</code>, <code>sales_order_lines</code>, <code>customers</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/sales-orders` | List orders | `sales_orders.read` | SA AD WM WS SS | query: q, status_, customer_id, warehouse_id, date_from, date_to, sort, page… | `Page[OrderListItem]` · 200 |
| **GET** | `/sales-orders/summary` | Order counts by status (for the sales dashboard) | `sales_orders.read` | SA AD WM WS SS | query: warehouse_id | `dict` · 200 |
| **GET** | `/sales-orders/{order_id}` | Get order | `sales_orders.read` | SA AD WM WS SS | path: order_id | `OrderOut` · 200 |
| **POST** | `/sales-orders` | Creating an order never changes stock | `sales_orders.create` | SA AD WM SS | body: `OrderCreate`; `Idempotency-Key` | `OrderOut` · 201 |
| **PUT** | `/sales-orders/{order_id}` | Update order | `sales_orders.edit` | SA AD WM SS | path: order_id; body: `OrderUpdate`; `Idempotency-Key` | `OrderOut` · 200 |
| **POST** | `/sales-orders/{order_id}/submit` | Submit order | `sales_orders.submit` | SA AD WM SS | path: order_id; `Idempotency-Key` | `OrderOut` · 200 |
| **POST** | `/sales-orders/{order_id}/reopen` | Submitted → draft (sales_orders.edit or sales_orders.confirm) | signed in (checked in the service) | see note | path: order_id; body: `ReasonIn`; `Idempotency-Key` | `OrderOut` · 200 |
| **POST** | `/sales-orders/{order_id}/confirm` | Not by the order's creator | `sales_orders.confirm` | SA AD WM | path: order_id; `Idempotency-Key` | `OrderOut` · 200 |
| **POST** | `/sales-orders/{order_id}/cancel` | Releases every reservation; refused once anything has been dispatched | signed in (checked in the service) | see note | path: order_id; body: `ReasonIn`; `Idempotency-Key` | `OrderOut` · 200 |
| **POST** | `/sales-orders/{order_id}/short-close` | Close a partially dispatched order; the undispatched remainder is released | `sales_orders.confirm` | SA AD WM | path: order_id; body: `ReasonIn`; `Idempotency-Key` | `OrderOut` · 200 |

### 9.23 Availability and allocation (3 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/sales.py</code> · Related tables: <code>inventory_balances</code>, <code>stock_reservations</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/sales-orders/{order_id}/allocation-preview` | FEFO/FIFO plan for the still-unreserved quantities | `stock.availability` | SA AD WM WS SS | path: order_id | `AllocationResult` · 200 |
| **POST** | `/sales-orders/{order_id}/allocate` | Reserve eligible stock FEFO/FIFO; shortages are reported, quantities never altered | `stock.allocate` | SA AD WM | path: order_id; `Idempotency-Key` | `AllocationResult` · 200 |
| **GET** | `/stock/availability` | Physical, reserved, available, expired, quarantine, in-transit and pending-putaway | `stock.availability` | SA AD WM WS SS | query: product_id, warehouse_id, grade_id | `Availability` · 200 |

### 9.24 Reservations (2 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/sales.py</code> · Related tables: <code>stock_reservations</code>, <code>inventory_balances</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/reservations` | List reservations | `sales_orders.read` | SA AD WM WS SS | query: q, status_, warehouse_id, order_id, batch_id, page, page_size | `Page[ReservationOut]` · 200 |
| **POST** | `/reservations/{reservation_id}/release` | Release reservation | `reservations.release` | SA AD WM | path: reservation_id; body: `ReasonIn`; `Idempotency-Key` | `ReservationOut` · 200 |

### 9.25 Picking (13 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/sales.py</code> · Related tables: <code>picking_tasks</code>, <code>picking_task_lines</code>, <code>picking_exceptions</code>, <code>stock_reservations</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **POST** | `/sales-orders/{order_id}/picking-tasks` | One task with a line per reservation not yet being picked, in location order | `picking.assign` | SA AD WM | path: order_id; `Idempotency-Key` | `TaskOut` · 201 |
| **GET** | `/picking-tasks` | List tasks | `picking.read` | SA AD WM WS SS | query: q, status_, warehouse_id, order_id, mine, page, page_size | `Page[TaskOut]` · 200 |
| **GET** | `/picking-tasks/{task_id}` | Get task | `picking.read` | SA AD WM WS SS | path: task_id | `TaskOut` · 200 |
| **GET** | `/picking-tasks/{task_id}/pickers` | Task pickers | `picking.assign` | SA AD WM | path: task_id | `list` · 200 |
| **POST** | `/picking-tasks/{task_id}/assign` | Assign task | `picking.assign` | SA AD WM | path: task_id; body: `AssignIn`; `Idempotency-Key` | `TaskOut` · 200 |
| **POST** | `/picking-tasks/{task_id}/start` | Start task | `picking.complete` | SA AD WM WS | path: task_id; `Idempotency-Key` | `TaskOut` · 200 |
| **POST** | `/picking-tasks/{task_id}/lines/{line_id}/scan` | Verify a scanned batch label against the line | `picking.complete` | SA AD WM WS | path: task_id, line_id; body: `ScanIn`; `Idempotency-Key` | `ScanResult` · 200 |
| **POST** | `/picking-tasks/{task_id}/lines/{line_id}/pick` | Record the actually picked crates / kg (requires a matching scan; never over reserved) | `picking.complete` | SA AD WM WS | path: task_id, line_id; body: `PickIn`; `Idempotency-Key` | `TaskOut` · 200 |
| **POST** | `/picking-tasks/{task_id}/lines/{line_id}/exceptions` | Report exception | `picking.complete` | SA AD WM WS | path: task_id, line_id; body: `ExceptionIn`; `Idempotency-Key` | `TaskOut` · 200 |
| **POST** | `/picking-tasks/{task_id}/complete` | Complete task | `picking.complete` | SA AD WM WS | path: task_id; `Idempotency-Key` | `TaskOut` · 200 |
| **POST** | `/picking-tasks/{task_id}/cancel` | Cancel task | `picking.assign` | SA AD WM | path: task_id; body: `ReasonIn`; `Idempotency-Key` | `TaskOut` · 200 |
| **GET** | `/picking-exceptions` | List exceptions | `picking.read` | SA AD WM WS SS | query: status_, warehouse_id, page, page_size | `Page[ExceptionOut]` · 200 |
| **POST** | `/picking-exceptions/{exception_id}/resolve` | RELEASE_SHORTFALL gives back the unpicked part of the reservation; REPICK clears the | `picking.exceptions` | SA AD WM | path: exception_id; body: `ResolveIn`; `Idempotency-Key` | `ExceptionOut` · 200 |

### 9.26 Dispatch (7 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/sales.py</code> · Related tables: <code>dispatches</code>, <code>dispatch_lines</code>, <code>inventory_movements</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/sales-orders/{order_id}/dispatchable` | Dispatchable | `dispatch.create` | SA AD WM WS | path: order_id | `list` · 200 |
| **GET** | `/dispatches` | List dispatches | `sales_orders.read` | SA AD WM WS SS | query: q, status_, warehouse_id, customer_id, order_id, date_from, date_to, page… | `Page[DispatchOut]` · 200 |
| **GET** | `/dispatches/{dispatch_id}` | Get dispatch | `sales_orders.read` | SA AD WM WS SS | path: dispatch_id | `DispatchOut` · 200 |
| **POST** | `/dispatches` | Draft from picked, not-yet-dispatched quantities | `dispatch.create` | SA AD WM WS | body: `DispatchCreate`; `Idempotency-Key` | `DispatchOut` · 201 |
| **POST** | `/dispatches/{dispatch_id}/ready` | Ready dispatch | `dispatch.create` | SA AD WM WS | path: dispatch_id; `Idempotency-Key` | `DispatchOut` · 200 |
| **POST** | `/dispatches/{dispatch_id}/confirm` | Goods leave: DISPATCH ledger rows deduct crates and kg; reservations are consumed | `dispatch.confirm` | SA AD WM | path: dispatch_id; `Idempotency-Key` | `DispatchOut` · 200 |
| **POST** | `/dispatches/{dispatch_id}/cancel` | Cancel dispatch | signed in (checked in the service) | see note | path: dispatch_id; body: `ReasonIn`; `Idempotency-Key` | `DispatchOut` · 200 |

### 9.27 Traceability (2 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/sales.py</code> · Related tables: <code>batches</code>, <code>dispatch_lines</code>, <code>dispatches</code>, <code>customers</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/traceability` | Dispatched batch quantities with their full source chain | `traceability.read` | SA AD WM WS QI SS | query: q, customer_id, order_id, dispatch_id, batch_id, product_id, page, page_size | `Page[TraceRow]` · 200 |
| **GET** | `/traceability/batches/{batch_id}` | Batch trace | `traceability.read` | SA AD WM WS QI SS | path: batch_id | `BatchTrace` · 200 |

### 9.28 Dashboard (earlier warehouse dashboard) (5 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/insight.py</code> · Related tables: read-only views over inventory, documents and alerts</p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/dashboard/summary` | KPI cards | `dashboard.read` | SA AD WM WS QI SS | query: warehouse_id, product_id, grade_id, batch_status, date_from, date_to | `DashboardSummary` · 200 |
| **GET** | `/dashboard/inventory` | Stock distribution by product, grade, warehouse and storage zone (crates and kg) | `dashboard.read` | SA AD WM WS QI SS | query: warehouse_id, product_id, grade_id, batch_status, date_from, date_to | `Distribution` · 200 |
| **GET** | `/dashboard/movements` | Flows per period | `dashboard.read` | SA AD WM WS QI SS | query: granularity, warehouse_id, product_id, grade_id, batch_status, date_from, date_to | `MovementAnalytics` · 200 |
| **GET** | `/dashboard/aging` | Dashboard aging | `dashboard.read` | SA AD WM WS QI SS | query: warehouse_id, product_id, grade_id, batch_status, date_from, date_to | `Aging` · 200 |
| **GET** | `/dashboard/expiry` | Expiry class totals plus the 10 most urgent batches | `dashboard.read` | SA AD WM WS QI SS | query: warehouse_id, product_id, grade_id, batch_status, date_from, date_to | `ExpiryMonitor` · 200 |

### 9.29 Analytics (earlier warehouse analytics) (2 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/insight.py</code> · Related tables: read-only views over <code>inventory_balances</code>, <code>batches</code>, <code>inventory_movements</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/analytics/expiry` | Analytics expiry | `analytics.read` | SA AD WM | query: expiry_class, page, page_size, warehouse_id, product_id, grade_id, batch_status, date_from… | `ExpiryMonitor` · 200 |
| **GET** | `/analytics/valuation` | Only batches whose purchase-order line has a unit price are valued; coverage shown | `analytics.read` | SA AD WM | query: warehouse_id, product_id, grade_id, batch_status, date_from, date_to | `Valuation` · 200 |

### 9.30 Reports and exports (3 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/insight.py</code> · Related tables: read-only report queries (see <code>services/report_defs.py</code>, <code>services/reports_simple.py</code>)</p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/reports` | Reports of one suite (the original warehouse workflow by default; `simple` for the | `reports.read` | SA AD WM WS QI SS | query: suite | `list` · 200 |
| **GET** | `/reports/{key}` | Run report | `reports.read` | SA AD WM WS QI SS | path: key; query: sort, page, page_size, q, warehouse_id, product_id, grade_id, date_from… | `ReportResult` · 200 |
| **GET** | `/reports/{key}/export` | Same query and filters as the report view (up to the configured row cap) | `reports.export` | SA AD WM SS | path: key; query: format, sort, q, warehouse_id, product_id, grade_id, date_from, date_to… | file / stream · 200 |

### 9.31 Alerts (rule-based engine) (10 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/insight.py</code> · Related tables: <code>alerts</code>, <code>alert_events</code>, <code>alert_rules</code>, <code>alert_evaluations</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/alerts` | List alerts | `alerts.read` | SA AD WM WS QI SS | query: q, status, severity, alert_type, warehouse_id, page, page_size | `Page[AlertOut]` · 200 |
| **POST** | `/alerts/evaluate` | only_if_stale=true (any alert reader): runs if the last evaluation is older than the | `alerts.read` | SA AD WM WS QI SS | body: `EvaluateIn`; `Idempotency-Key` | `EvaluationOut` · 200 |
| **GET** | `/alerts/{alert_id}` | Get alert | `alerts.read` | SA AD WM WS QI SS | path: alert_id | `AlertOut` · 200 |
| **POST** | `/alerts/{alert_id}/acknowledge` | Acknowledge alert | `alerts.manage` | SA AD WM | path: alert_id; body: `NoteIn`; `Idempotency-Key` | `AlertOut` · 200 |
| **POST** | `/alerts/{alert_id}/resolve` | Resolve alert | `alerts.manage` | SA AD WM | path: alert_id; body: `NoteIn`; `Idempotency-Key` | `AlertOut` · 200 |
| **POST** | `/alerts/{alert_id}/dismiss` | Not for CRITICAL alerts | `alerts.dismiss` | SA AD WM | path: alert_id; body: `ReasonIn`; `Idempotency-Key` | `AlertOut` · 200 |
| **GET** | `/alert-rules` | List rules | `alerts.read` | SA AD WM WS QI SS | — | `list` · 200 |
| **POST** | `/alert-rules` | A warehouse- and/or product-specific threshold overriding the global rule | `alerts.configure` | SA AD | body: `AlertRuleCreate`; `Idempotency-Key` | `AlertRuleOut` · 201 |
| **PUT** | `/alert-rules/{rule_id}` | Update rule | `alerts.configure` | SA AD | path: rule_id; body: `AlertRuleUpdate`; `Idempotency-Key` | `AlertRuleOut` · 200 |
| **DELETE** | `/alert-rules/{rule_id}` | Overrides only; global rules can be disabled but not deleted | `alerts.configure` | SA AD | path: rule_id; `Idempotency-Key` | — · 204 |

### 9.32 Offline devices and synchronization (11 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/sync.py</code> · Related tables: <code>devices</code>, <code>sync_operations</code> (+ the business tables the replayed operation touches)</p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **POST** | `/sync/devices` | Register this browser for offline work | `offline.use` | SA AD WM WS QI | body: `DeviceRegister`; `Idempotency-Key` | `DeviceOut` · 201 |
| **GET** | `/sync/devices/{device_id}` | Get device | `offline.use` | SA AD WM WS QI | path: device_id | `DeviceOut` · 200 |
| **GET** | `/devices` | List devices | `devices.manage` | SA AD | query: page, page_size | `Page[DeviceOut]` · 200 |
| **PUT** | `/devices/{device_id}` | Update device | `devices.manage` | SA AD | path: device_id; body: `DeviceUpdate`; `Idempotency-Key` | `DeviceOut` · 200 |
| **GET** | `/sync/pull` | Read-only snapshot for the offline cache (scoped to the user's warehouses and | `offline.use` | SA AD WM WS QI | query: warehouse_id | `PullOut` · 200 |
| **POST** | `/sync/push` | Replay queued offline operations, in order, through the existing services | `offline.use` | SA AD WM WS QI | body: `PushIn` | `PushOut` · 200 |
| **GET** | `/sync/status` | Sync status | `offline.use` | SA AD WM WS QI | query: device_id | `SyncStatusOut` · 200 |
| **GET** | `/sync/history` | Synchronized transactions: your own, or (with sync.review) all in your warehouses | `offline.use` | SA AD WM WS QI | query: status_, device_id, op_type, mine, page, page_size | `Page[OperationOut]` · 200 |
| **GET** | `/sync/history/{op_id}` | Get operation | `offline.use` | SA AD WM WS QI | path: op_id | `OperationOut` · 200 |
| **GET** | `/sync/conflicts` | Conflicts | `sync.review` | SA AD WM | query: review_status, page, page_size | `Page[OperationOut]` · 200 |
| **POST** | `/sync/conflicts/{op_id}/resolve` | Record the supervisor's decision | `sync.review` | SA AD WM | path: op_id; body: `ReviewIn`; `Idempotency-Key` | `OperationOut` · 200 |

### 9.33 Simplified stock system: Stock In/Out, lookup, dashboard, analytics, low-stock alerts (23 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/stock.py</code> · Related tables: <code>stock_receipts</code>, <code>stock_issues</code>, <code>batches</code>, <code>inventory_balances</code>, <code>inventory_movements</code>, <code>products</code>, <code>product_barcodes</code>, <code>alerts</code>, <code>alert_events</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/stock/dashboard` | Totals and short lists for the home page | `dashboard.read` | SA AD WM WS QI SS | — | `StockDashboard` · 200 |
| **GET** | `/stock/lookup` | Find a product by barcode or product code (camera scan and typed entry) | `products.read` | SA AD WM WS QI SS | query: code | `ProductLookup` · 200 |
| **GET** | `/stock/levels` | Current stock of every product that has any (product id -> quantity), for the product | `products.read` | SA AD WM WS QI SS | — | `dict` · 200 |
| **GET** | `/stock/products/{product_id}` | Current stock of one product | `products.read` | SA AD WM WS QI SS | path: product_id | `ProductStock` · 200 |
| **GET** | `/stock/warehouses` | Active warehouses the user may receive into / issue from (one = chosen automatically) | `products.read` | SA AD WM WS QI SS | — | `list` · 200 |
| **GET** | `/stock/dealers` | Active dealers to receive stock from (names only; prices need dealer access) | `stock.receive` | SA AD WM WS | — | `list` · 200 |
| **POST** | `/stock/receipts` | Stock In: receive stock into a NEW batch | `stock.receive` | SA AD WM WS | body: `StockReceiptCreate`; `Idempotency-Key` | `StockReceiptOut` · 201 |
| **GET** | `/stock/receipts` | Receiving history, newest first | `inventory.read` | SA AD WM WS QI SS | query: product_id, supplier_id, po_id, date_from, date_to, q, is_active, page… | `Page[StockReceiptOut]` · 200 |
| **GET** | `/stock/receipts/purchase-orders` | Approved purchase orders that order this product (to link a Stock In to) | `purchase_orders.read`, `stock.receive` | SA AD WM WS | query: product_id, supplier_id | `list` · 200 |
| **GET** | `/stock/receipts/{receipt_id}` | Get receipt | `inventory.read` | SA AD WM WS QI SS | path: receipt_id | `StockReceiptOut` · 200 |
| **GET** | `/stock/issues/preview` | Which batches a Stock Out would use, oldest first (FIFO) | `stock.issue` | SA AD WM WS | query: product_id, quantity, warehouse_id | `IssuePreview` · 200 |
| **POST** | `/stock/issues` | Stock Out: issue first in, first out | `stock.issue` | SA AD WM WS | body: `StockIssueCreate`; `Idempotency-Key` | `StockIssueOut` · 201 |
| **GET** | `/stock/issues` | Issue history, newest first, with the batches each issue used | `inventory.read` | SA AD WM WS QI SS | query: product_id, reason, date_from, date_to, q, is_active, page, page_size | `Page[StockIssueOut]` · 200 |
| **GET** | `/stock/issues/{issue_id}` | Get issue | `inventory.read` | SA AD WM WS QI SS | path: issue_id | `StockIssueOut` · 200 |
| **GET** | `/stock/movements` | The stock ledger, newest first | `inventory.read` | SA AD WM WS QI SS | query: product_id, movement_type, batch_id, batch, reference, actor_id, date_from, date_to… | `Page[MovementOut]` · 200 |
| **GET** | `/stock/movements/actors` | People who have moved stock (for the history's user filter) | `inventory.read` | SA AD WM WS QI SS | — | `list` · 200 |
| **GET** | `/stock/batches` | Batches in FIFO order (oldest received first) with received / issued / remaining | `inventory.read` | SA AD WM WS QI SS | query: product_id, supplier_id, stock, q, is_active, page, page_size | `Page[BatchOut]` · 200 |
| **GET** | `/stock/batches/{batch_id}` | One batch with its complete ledger history | `inventory.read` | SA AD WM WS QI SS | path: batch_id | `BatchDetail` · 200 |
| **GET** | `/stock/alerts` | Low-stock alerts: active (open) or resolved | `alerts.read` | SA AD WM WS QI SS | query: status_, product_id, q, is_active, page, page_size | `Page[LowStockAlertOut]` · 200 |
| **POST** | `/stock/alerts/refresh` | Re-check every product against its minimum stock level: raises missing alerts and | `alerts.read` | SA AD WM WS QI SS | `Idempotency-Key` | `AlertRefreshOut` · 200 |
| **GET** | `/stock/reorder-suggestions` | Products at or below their minimum stock with a suggested reorder quantity | `alerts.read` | SA AD WM WS QI SS | — | `list` · 200 |
| **GET** | `/stock/analytics/movements` | Stock In, Stock Out and net movement per period (default: the last 30 days), and the | `dashboard.read` | SA AD WM WS QI SS | query: granularity, date_from, date_to, product_id, warehouse_id | `MovementTrends` · 200 |
| **GET** | `/stock/analytics/inventory` | Snapshot: stock by product, batch aging, valuation (values need analytics access) and | `dashboard.read` | SA AD WM WS QI SS | query: warehouse_id | `StockInventoryAnalytics` · 200 |

### 9.34 Dealer prices and price warnings (6 endpoints)

<p class="small">Router: <code>backend/app/api/v1/routers/stock.py</code> · Related tables: <code>supplier_prices</code>, <code>price_decisions</code>, <code>products</code>, <code>suppliers</code></p>

| Method | Endpoint | Purpose | Permission(s) | Default roles | Input | Output / status |
|---|---|---|---|---|---|---|
| **GET** | `/supplier-prices` | Price history, newest first | `suppliers.read` | SA AD WM QI | query: product_id, supplier_id, q, is_active, page, page_size | `Page[SupplierPriceOut]` · 200 |
| **GET** | `/supplier-prices/current` | Latest price of each dealer for each product, with the previous price and how it compares | `suppliers.read` | SA AD WM QI | query: product_id, supplier_id | `list` · 200 |
| **POST** | `/supplier-prices` | Record a dealer's price for a product | `suppliers.manage` | SA AD | body: `SupplierPriceCreate`; `Idempotency-Key` | `SupplierPriceOut` · 201 |
| **GET** | `/supplier-prices/review` | The product's preferred dealer (or the dealer asked for): latest price against the last | `suppliers.read` | SA AD WM QI | query: product_id, supplier_id | `PriceReviewOut` · 200 |
| **GET** | `/supplier-prices/decisions` | Accept / reject decisions on a product's price increases, newest first | `suppliers.read` | SA AD WM QI | query: product_id | `list` · 200 |
| **POST** | `/supplier-prices/decisions` | Accept or reject the preferred dealer's current price increase | `purchase_orders.manage` | SA AD WM | body: `PriceDecisionCreate`; `Idempotency-Key` | `PriceDecisionOut` · 201 |

# Chapter 10 – End-to-End Workflows by Role

This chapter follows the work of each role through the **current user interface**. Each workflow names:
- the pages used;
- the API calls made;
- the permissions checked;
- the data written.

The workflows of the earlier warehouse modules (goods receipts, quality inspection, putaway, sales/picking/dispatch, transfers, counts) exist only in the API. They are summarised in section 10.9.

## 10.1 One-time system setup (Super Admin)

```mermaid
flowchart TD
  A[Server: alembic upgrade head<br/>creates schema + seeds 72 permissions and 6 roles] --> B[Server: python -m app.cli create-superadmin<br/>--email … --name …<br/>password typed interactively<br/>or INVTRACK_BOOTSTRAP_PASSWORD]
  B --> C[Sign in at /login]
  C --> D[Settings → Warehouses<br/>POST /warehouses]
  D --> E[Settings → Users<br/>POST /users: role + warehouses]
  E --> F[Dealers → New dealer<br/>POST /suppliers]
  F --> G[Products → New product<br/>POST /products: code, unit, min stock,<br/>reorder qty, barcodes, photo]
  G --> H[Dealer prices<br/>POST /supplier-prices]
  H --> I[First Stock In]
```

| Step | Page | Endpoint | Permission | Written |
|---|---|---|---|---|
| Create the first account | – (command line) | `app.cli create-superadmin` | server access | `users`, `audit_logs` |
| Create warehouse | Settings → Warehouses | `POST /warehouses` | `warehouses.manage` | `warehouses`, `audit_logs` |
| Create users | Settings → Users | `POST /users` | `users.manage` | `users`, `user_warehouses`, `audit_logs` |
| Create dealers | Dealers | `POST /suppliers` | `suppliers.manage` | `suppliers` |
| Create products, barcodes, photo | Products & Stock | `POST /products`, `PUT /products/{id}/image` | `products.manage` | `products`, `product_barcodes`, storage object |
| Record dealer prices | Dealer / product page | `POST /supplier-prices` | `suppliers.manage` | `supplier_prices` |

A storage bin is not needed before the first Stock In. If a warehouse has no bin yet, the first Stock In creates a default bin automatically (`_provision_default_bin` in `services/stock_moves.py`).

## 10.2 Receiving goods (Warehouse Staff / Manager / Admin)

```mermaid
sequenceDiagram
  autonumber
  actor U as Store user
  participant W as Web app
  participant A as API
  participant D as Database
  U->>W: Scan barcode (or open product)
  W->>A: GET /stock/lookup?code=…
  A-->>W: product + current stock
  U->>W: Stock In: dealer, quantity, unit cost,<br/>date, optional PO line, lot, expiry
  W->>A: POST /stock/receipts (Idempotency-Key)
  A->>D: new batch RCV-…, receipt, ledger STOCK_IN,<br/>balance, audit, low-stock sync (one transaction)
  A-->>W: 201 receipt (batch code, balance after)
  W-->>U: Confirmation, dashboard and alerts refresh
```

- Permission `stock.receive` (WS, WM, AD, SA).
- Rules:
  - the dealer must be active;
  - the received date may not be in the future or more than a year ago;
  - the manufacturing date may not be after the received date;
  - the expiry date may not be before the received date;
  - a linked PO must be `APPROVED` or `PARTIALLY_RECEIVED`, must order this product, and must be for the same dealer and warehouse.
- Each receipt creates a new batch, so stock is always traceable to one receipt.

## 10.3 Issuing goods with FIFO (Warehouse Staff / Manager / Admin)

```mermaid
sequenceDiagram
  autonumber
  actor U as Store user
  participant W as Web app
  participant A as API
  U->>W: Stock Out: product, warehouse, quantity, reason
  W->>A: GET /stock/issues/preview
  A-->>W: plan: which batches (oldest first), quantity from each, warnings (expired)
  U->>W: Confirm
  W->>A: POST /stock/issues (Idempotency-Key)
  A-->>W: 201 ISS-… with one STOCK_OUT row per batch
  Note over A: Not enough stock → 422, nothing issued
```

- Permission: `stock.issue`.
- The preview and the final issue use the same FIFO order. The order is the received date, then the receiving time, the creation time, the batch code, the id, and the bin code.
- If stock changed between preview and confirm, the server re-plans inside the locked transaction. It never issues more than is available.
- Expired batches are **not skipped**. The plan carries a warning instead (FIFO, not FEFO).

<div class="shot"><img src="documentation-assets/screenshots/stock-out-preview.png" alt="Stock Out preview"><div class="cap">Figure 10.1 – Stock Out form with the FIFO preview: 150 pcs come from RCV-2026-00002 (130) and RCV-2026-00003 (20).</div></div>

## 10.4 Purchasing with approval (Manager → Admin)

```mermaid
sequenceDiagram
  autonumber
  actor M as Warehouse Manager
  actor AD as Admin / Super Admin
  participant A as API
  M->>A: POST /purchase-orders (DRAFT, lines, prices)
  M->>A: POST /purchase-orders/{id}/submit → PENDING_APPROVAL
  AD->>A: GET /purchase-orders?status=PENDING_APPROVAL (Approvals page)
  alt approve (not the creator)
    AD->>A: POST /purchase-orders/{id}/approve → APPROVED
  else reject with reason
    AD->>A: POST /purchase-orders/{id}/reject → DRAFT
  end
  M->>A: POST /stock/receipts with po_id (Stock In against the order)
  Note over A: The PO status is not changed by the simplified Stock In.<br/>The Purchase orders report compares ordered vs received
```

- A user can never approve their own order. The server returns `403` with "You cannot approve a purchase order you created. Ask another approver."
- A purchase order can start from an alert (10.5) or a price warning (10.6). Either way the form is pre-filled, and the user still reviews and saves it.

## 10.5 Low stock → reorder suggestion → purchase order

```mermaid
flowchart LR
  A[Stock Out / product edit] --> B[low_stock.sync<br/>same transaction]
  B --> C{available ≤ min stock level?}
  C -- yes --> D[Open LOW_STOCK alert<br/>one per product]
  C -- no --> E[Resolve open alert<br/>AUTO_RESOLVED]
  D --> F[Alerts page:<br/>reorder suggestions<br/>qty = product reorder qty,<br/>cost from dealer price]
  F --> G[Create purchase order<br/>pre-filled]
```

Permissions involved:
- `alerts.read` to view alerts.
- Refreshing alerts (`POST /stock/alerts/refresh`) also needs only `alerts.read`.
- `purchase_orders.manage` to create the order.

No background scheduler is running. Alerts change after stock writes, when the Alerts page is refreshed, or when the command `python -m app.cli evaluate-alerts` is run (for example from a scheduled task).

## 10.6 Dealer price increase

1. A user with `suppliers.manage` records a new price (`POST /supplier-prices`).
2. If the new price is above the dealer's **last accepted** price, it is an increase. The product and dealer pages then show a warning, together with cheaper alternatives from other dealers.
3. A user with `purchase_orders.manage` accepts or rejects the increase (`POST /supplier-prices/decisions`):
   - an accepted price becomes the new baseline;
   - a rejected increase never does, so a later price that is still above the baseline raises a new warning.
4. A price at or below the baseline is accepted without a decision.

## 10.7 Read-only and reporting roles

| Role | Typical session |
|---|---|
| Quality Inspector | Dashboard → Scan / Products (view stock, batches) → Stock history → Alerts (view) → Reports (view, no export). Stock In/Out and PO buttons are hidden. |
| Sales Staff | Dashboard → Scan / Products (availability) → Stock history → Alerts → Reports with **CSV/PDF export** (`reports.export`). No Dealers or Purchase Orders in the sidebar. |
| Warehouse Manager (reporting) | Reports → choose one of 12 reports → filter → export; Analytics tab for valuation and trends. |

<div class="shot"><img src="documentation-assets/screenshots/role-sales-stock.png" alt="Sales staff stock page"><div class="cap">Figure 10.2 – Stock In/Out page as Sales Staff: history is visible, but there are no Stock In or Stock Out buttons (no <code>stock.receive</code>/<code>stock.issue</code>).</div></div>

## 10.8 Administration workflows (Admin / Super Admin)

- **New employee:** Settings → Users → New user. Enter the e-mail and name, set an initial password, choose a role and warehouses or "all warehouses", and save. The user changes the password from the user menu (`POST /auth/change-password`).
- **Employee leaves:** deactivate the user (`PATCH /users/{id}`, `is_active=false`). Sign-in and session refresh are refused for inactive users (`services/auth.py`), so the session ends when the current access token expires (at most 15 minutes). Users are never deleted; their audit history remains.
- **Forgotten password:** an administrator sets a new password (`PUT /users/{id}/password`). There is no e-mail reset.
- **Change role permissions** (Super Admin only, API): `PATCH /roles/{id}` with the permission list (custom roles: `POST /roles`, `DELETE /roles/{id}` when no user has the role). There is no role-editor screen in the current UI.

## 10.9 Workflows of the earlier warehouse system (API only)

These are implemented in the backend, covered by the tests, and permission-protected, but they have no routed screens:

```mermaid
flowchart LR
  PO[Approved PO] --> GRN[Goods receipt note<br/>draft → submitted → verified]
  GRN --> QI[Quality inspection<br/>grades → batches]
  QI --> PA[Putaway to bins]
  PA --> INV[(Ledger and balances)]
  INV --> TR[Transfers between warehouses]
  INV --> ADJ[Adjustments / counts / wastage<br/>with approval]
  SO[Sales order] --> AL[Allocation / reservations<br/>FEFO with FIFO fallback]
  AL --> PK[Picking tasks]
  PK --> DS[Dispatch]
  DS --> INV
```

Chapter 6.12 and the API reference (9.13 – 9.32) describe them.

# Chapter 11 – Frontend

## 11.1 Overview

The frontend is a single-page application. It is built with **React 19**, **TypeScript 7** and **Vite 8**, and lives in `frontend/`. It talks only to the FastAPI backend and never directly to the database or to Supabase. That rule is stated in `frontend/.env.example`: "The frontend talks only to the FastAPI backend, never to the database directly."

| Area | Implementation | Source |
|---|---|---|
| Entry point | `src/main.tsx`: QueryClient, ThemeProvider, AuthProvider, OfflineProvider, Router | `src/main.tsx` |
| Routing | React Router; every page is lazy-loaded; one public route (`/login`) and the protected tree under `RequireAuth` → `AppLayout` | `src/app/router.tsx` |
| Navigation | nine sidebar sections with the permission needed to see them | `src/app/navigation.ts` |
| Layout | sidebar, top bar, user menu, backend status indicator, responsive mobile drawer | `src/app/layout/`, `src/components/` |
| Server state | TanStack Query 5 (`staleTime` 30 s; retries once, never for 4xx errors) | `src/main.tsx`, `src/lib/api/hooks.ts` |
| HTTP client | typed `fetch` wrapper | `src/lib/api/client.ts` |
| Forms | React Hook Form with Zod schemas; server field errors are mapped back onto the form fields | `src/lib/forms.ts`, `src/lib/validation.ts` |
| UI components | shadcn/ui on Radix primitives, Tailwind CSS 4, lucide icons, Geist font (bundled locally) | `src/components/ui/` |
| Charts | stock charts on the dashboard and in reports | `src/features/simple/stock-charts.tsx` |
| Theme | light, dark or system, stored per browser | `src/lib/theme.tsx` |
| Scanner | see Chapter 8 | `src/lib/scanner/` |
| PWA | `vite-plugin-pwa` (prompt to update; the app shell is precached; `/api/` is never cached by the service worker) | `vite.config.ts` |
| Offline layer | Dexie/IndexedDB outbox and sync. The code is present but **switched off** (`OFFLINE_FEATURES = false`) in the simplified system | `src/lib/offline/OfflineProvider.tsx` |

## 11.2 Routes (current UI)

| URL | Page component | Sidebar section | Needed to see it |
|---|---|---|---|
| `/login` | `LoginPage` | – | public |
| `/` | `DashboardPage` | Dashboard | `dashboard.read` |
| `/scan` | `ScanPage` | Scan Product | `products.read` |
| `/products`, `/products/:id` | `ProductsPage`, `ProductDetailPage` | Products & Stock | `products.read` |
| `/stock` | `StockPage` (tabs: Stock In, Stock Out, history, batches) | Stock In/Out | `inventory.read` |
| `/dealers`, `/dealers/:id` | `DealersPage`, `DealerDetailPage` | Dealers | `suppliers.read` |
| `/purchase-orders`, `/approvals`, `/new`, `/:id`, `/:id/edit` | PO list, approvals, form, detail | Purchase Orders | `purchase_orders.read` |
| `/alerts` | `AlertsPage` | Alerts | `alerts.read` |
| `/reports`, `/reports/:key` | `ReportsPage`, `ReportViewPage` | Reports | `reports.read` |
| `/settings`, `/settings/users`, `/settings/warehouses` | `SettingsPage`, `UsersPage`, `WarehousesPage` | Settings | signed in; users/warehouses permissions |
| `/suppliers`, `/users`, `/warehouses` | redirects to the new URLs | – | – |
| `*` | `NotFoundPage` | – | – |

**Unrouted code.** The repository exports 86 `*Page` components. Only 17 of them are reachable: 16 through the router plus `LoginPage`. The other 69 belong to the earlier full warehouse system: goods receipts, quality, putaway, transfers, counts, sales, picking, dispatch, the sync centre, the audit viewer, the role editor and others. They remain in `src/features/` but are not routed. The Phase 8 audit counted 40 source files that cannot be reached from the router.

## 11.3 How the frontend calls the API

```mermaid
sequenceDiagram
  participant P as Page (useQuery / useMutation)
  participant C as api client (client.ts)
  participant T as token.ts (memory)
  participant B as Backend
  P->>C: api.get('/stock/lookup', {code})
  C->>T: access token
  C->>B: fetch(API_BASE_URL + path, Authorization, timeout 15 s)
  B-->>C: 401 (token expired)
  C->>B: POST /auth/refresh (cookie) – single flight,<br/>navigator.locks across tabs
  B-->>C: new access token
  C->>B: retry original request once
  B-->>C: 200 JSON
  C-->>P: typed data / ApiError(kind, status, detail, field, requestId)
```

- **Base URL:** `VITE_API_BASE_URL`, default `/api/v1`. The timeout is `VITE_API_TIMEOUT_MS`, default 15,000 ms. Both values are public, because they are built into the bundle; secrets never go there.
- **Idempotency:** every state-changing call sends an `Idempotency-Key` UUID. A retry of the same user action reuses the same key.
- **Errors:** `ApiError.kind` is one of `network`, `timeout` or `http`. With it the UI can say "server unreachable" or "server rejected the request" as appropriate. Field errors are shown next to the field.
- **Session:** the access token is kept **in memory only**, never in `localStorage`. After a page reload the session is restored with the HttpOnly refresh cookie.

## 11.4 Validation and messages

- **Client-side:** Zod schemas check required fields, number ranges, lengths, date order and barcode format before anything is sent. This improves usability only; the server checks everything again.
- **Server-side messages** are shown verbatim, for example "Not enough stock of … 7 roll available, 999 requested. Nothing was issued."
- **Confirmations:** stock changes happen only after an explicit confirmation dialog: "Confirm stock receipt" for Stock In, and the FIFO plan for Stock Out (`features/simple/stock.tsx`). Purchase-order state changes are confirmed in dialogs too (`features/procurement/po-*.tsx`).
- **Access denied:** pages that need a permission the user lacks show an "Access denied" panel, and actions without permission are hidden. The API enforces the same rules anyway.

## 11.5 Responsive design

The layout works from phone width upwards. The shadcn `SidebarProvider` turns the sidebar into a slide-in panel opened from the top bar on small screens (`src/app/layout/AppLayout.tsx`). Figures 8.5 and 11.1 show the phone layout.

<div class="shot shot-narrow"><img src="documentation-assets/screenshots/mobile-dashboard.png" alt="Mobile dashboard"><div class="cap">Figure 11.1 – Dashboard at phone width.</div></div>

## 11.6 Build and quality tools

| Command (`frontend/`) | Purpose |
|---|---|
| `npm run dev` | Vite dev server (default port 5173; proxies `/api` to `DEV_API_PROXY_TARGET`) |
| `npm run build` | `tsc -b` type check, then production build into `dist/` |
| `npm run lint` | oxlint |
| `npm test` | Vitest (4 test files, 145 tests) |
| `npm run check` | type check + lint + tests + build |

# Chapter 12 – Backend

## 12.1 Structure

```
backend/
  app/
    main.py            create_app(): settings check, middleware, handlers, CORS, routers
    cli.py             create-superadmin, openapi, evaluate-alerts, storage-setup, storage-copy
    api/deps.py        authentication, require(...), writer(...), Idempotency-Key, pagination
    api/v1/__init__.py APIRouter(prefix="/api/v1") including 15 routers
    api/v1/routers/    auth, users, roles, audit, master, product_media, warehouses,
                       procurement, quality, stock, stock_ops, sales, insight, sync, health
    core/              config, security (Argon2id, JWT), permissions (P enum, DEFAULT_ROLES),
                       middleware, handlers, ratelimit, logging, time, gs1
    db/                engine/session, Base with schema "invtrack" and naming convention
    models/            13 model modules, 53 tables
    schemas/           11 Pydantic schema modules (request/response contracts)
    services/          46 service modules (business rules, one transaction per write)
  alembic/versions/    13 migrations
  tests/               41 test files (pytest)
```

## 12.2 Request lifecycle

```mermaid
flowchart TD
  R[HTTP request] --> M1[Middleware: X-Request-ID,<br/>security headers, access log]
  M1 --> CO[CORS: CORS_ORIGINS only]
  CO --> RT[Router /api/v1/...]
  RT --> DP[Dependencies:<br/>current_actor JWT → Actor<br/>require permission<br/>writer: Idempotency-Key + WriteContext]
  DP --> SV[Service function<br/>validation, locks, business rules]
  SV --> DB[(PostgreSQL)]
  SV --> RS[Pydantic response model]
  SV -. DomainError .-> EH[Exception handlers<br/>JSON detail/code/field]
  DB -. connection failure .-> EH2[503 database_unavailable]
```

- **Actor:** `services/auth.py::build_actor` loads the user, role, permissions and warehouse scope from the database **on every request**. A permission change therefore applies immediately.
- **WriteContext.run** (`services/idempotency.py`, `services/context.py`) runs one write as a single transaction:
  - it checks the `Idempotency-Key`;
  - it calls the service;
  - it stores the response;
  - it commits once.
- **Service rules** live in `app/services/`. The routers are thin: they parse input, call a service and return its result.

## 12.3 Main services

| Area | Service modules |
|---|---|
| Identity | `auth.py` (login, refresh, lockout, sessions), `users.py`, `roles.py`, `audit.py` |
| Master data | `master.py`, `crud.py`, `product_barcodes.py`, `product_images.py`, `media_storage.py`, `media_copy.py`, `supplier_prices.py`, `price_review.py`, `warehouses.py` |
| Simplified stock | `stock_moves.py` (Stock In/Out, receipts, issues), `stock_simple.py` (lookup, dashboard, product stock), `low_stock.py`, `stock_insight.py`, `reports_simple.py`, `stock_docs.py` |
| Ledger | `inventory.py` (posting, balances, FIFO slots), `inventory_views.py`, `numbering.py` (document numbers) |
| Procurement | `procurement.py` (purchase orders), `receiving.py` (GRN, earlier workflow) |
| Earlier workflow | `quality.py`, `labels.py`, `transfers.py`, `adjustments.py`, `stock_counts.py`, `wastage.py`, `sales_orders.py`, `allocation.py`, `picking.py`, `dispatch.py`, `traceability.py`, `sync.py`, `sync_pull.py` |
| Insight | `analytics.py`, `reports.py`, `report_defs.py`, `alerts.py`, `alert_engine.py` |
| Infrastructure | `context.py`, `idempotency.py`, `errors.py` |

## 12.4 Configuration

The settings are read from the environment or from `backend/.env`, which is git-ignored, by `app/core/config.py` (pydantic-settings). Only the setting **names** are listed here. Values belong in the hosting environment and are not reproduced in this document.

| Group | Settings |
|---|---|
| Application | `APP_ENV` (development/test/staging/production), `APP_NAME`, `BUSINESS_TIMEZONE`, `LOG_LEVEL`, `LOG_FORMAT` |
| Database | `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_CONNECT_TIMEOUT_SECONDS` |
| Authentication | `JWT_SECRET`, `ACCESS_TOKEN_MINUTES`, `REFRESH_TOKEN_DAYS`, `LOGIN_MAX_FAILED_ATTEMPTS`, `LOGIN_LOCKOUT_MINUTES`, `PASSWORD_MIN_LENGTH`, `LOGIN_RATE_LIMIT_PER_MINUTE`, `REFRESH_RATE_LIMIT_PER_MINUTE`, `REFRESH_COOKIE_SECURE` |
| Web | `CORS_ORIGINS` |
| Media | `MEDIA_STORAGE` (local/supabase), `MEDIA_DIR`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_STORAGE_BUCKET`, `SUPABASE_STORAGE_TIMEOUT_SECONDS`, `PRODUCT_IMAGE_MAX_BYTES` |
| Alerts and reports | `ALERT_AUTO_EVALUATE_MINUTES`, `REPORT_EXPORT_MAX_ROWS` |

**Start-up safety check** (`Settings.configuration_problems`, `main.py`). In `staging` or `production` the API **refuses to start** if any of the following is true:
- the database URL lacks TLS (`sslmode`);
- `JWT_SECRET` is missing, shorter than 32 characters, or looks like a placeholder;
- the refresh cookie is not marked secure;
- a CORS origin is `*`, is not `https://`, or is localhost;
- media storage is not Supabase;
- the Supabase settings are missing;
- `LOG_LEVEL=DEBUG` is set.

In development the same problems are only logged as warnings.

## 12.5 Command-line tools

| Command (run in `backend/`) | Purpose |
|---|---|
| `python -m app.cli create-superadmin --email … --name … [--allow-additional]` | Create the first Super Admin. The password is typed in, or read from `INVTRACK_BOOTSTRAP_PASSWORD`. There is no default account. |
| `python -m app.cli openapi --out file.json` | Write the OpenAPI schema (used to generate the frontend TypeScript types) |
| `python -m app.cli evaluate-alerts [--if-stale]` | Evaluate the alert rules, for a scheduled task |
| `python -m app.cli storage-setup` | Create the private Supabase Storage bucket for product photos |
| `python -m app.cli storage-copy --from <dir> [--dry-run]` | Copy existing local photos into the configured storage |
| `alembic upgrade head` | Apply database migrations |

## 12.6 Logging and monitoring

- Logs are text or JSON (`LOG_FORMAT`). Each line carries the request id, so it can be matched with the audit log and with the `X-Request-ID` the client saw.
- The following events are logged as warnings: authentication failures, permission denials, rate limiting, and the database being unavailable. Tokens, passwords and request bodies are never logged.
- Health probes:
  - `/health` and `/healthz` show that the process is alive;
  - `/readyz` and `/api/v1/health/ready` also check the database.

  The start script and Docker use these probes to know when the service is ready.
- *Not verified in codebase:* external monitoring, metrics export or error tracking (for example Prometheus or Sentry). None is configured.

# Chapter 13 – Security

Each control below is marked as <span class="badge b-impl">implemented</span> (verified in code) or <span class="badge b-plan">recommendation</span> (not present; suggested). No secrets, passwords, keys or tokens are reproduced in this document.

## 13.1 Implemented controls

| Area | Control | Source |
|---|---|---|
| Passwords | Argon2id hashing (`argon2-cffi`, RFC 9106 defaults); policy 10–128 characters with letters and digits, not equal to the e-mail; no default accounts, no hard-coded passwords | `core/security.py`, `services/auth.py`, `cli.py` |
| Brute force | Account lockout after 5 failed sign-ins for 15 minutes; per-client rate limits of 30/min (login) and 60/min (refresh), answered with `429` and `Retry-After` | `services/auth.py`, `core/ratelimit.py` |
| Tokens | HS256 JWT access token lasting 15 min, with issuer, audience, `nbf`, `jti` and session id; the token is kept in browser memory only | `core/security.py`, `src/lib/auth/token.ts` |
| Sessions | Opaque refresh token stored as a SHA-256 hash; HttpOnly, `SameSite=Strict` cookie limited to `/api/v1/auth`; rotation on every refresh; reusing an old token revokes the whole session family; logout revokes the session | `services/auth.py` |
| Authorization | Every endpoint except 8 public ones requires sign-in. Permissions come from the database on every request. Warehouse scoping is applied in the services. A user cannot approve their own PO. The last Super Admin is protected | `api/deps.py`, `services/*` |
| Input validation | Pydantic schemas (types, lengths, patterns, ranges), service rules, 159 database check constraints | `schemas/`, `services/`, migrations |
| SQL injection | Only SQLAlchemy expressions with bound parameters; the rare raw SQL (`text()`) also uses bound parameters | `services/` |
| Error disclosure | Uniform JSON errors; no SQL or stack traces; a generic 500 response; integrity errors translated to safe messages | `core/handlers.py` |
| Idempotency | Every write needs an `Idempotency-Key`; replays return the stored response; a key reused with a different body is refused | `services/idempotency.py` |
| Integrity | Append-only ledger and audit log (database triggers); row and advisory locks against races; optimistic `version` checks | migrations `0002`, `0004`; services |
| Audit trail | Who, what, when, before/after values, request id and client metadata for every business write | `services/audit.py`, `audit_logs` |
| HTTP headers (API) | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, a restrictive `Permissions-Policy`, COOP `same-origin`, CSP `default-src 'none'`, `Cache-Control: no-store` on `/api/`, HSTS when deployed | `core/middleware.py` |
| HTTP headers (web) | CSP `default-src 'self'` with `wasm-unsafe-eval` only for the barcode reader, `frame-ancestors 'none'`, `camera=(self)` | `frontend/invtrack_headers.conf` |
| CORS | Only the origins listed in `CORS_ORIGINS`, with credentials; the allowed methods and headers are listed explicitly. In production the origins must be `https` and must not include `*` or localhost | `main.py`, `core/config.py` |
| Deployment guard | The API refuses to start in staging/production with unsafe settings (no TLS to the database, weak JWT secret, insecure cookie, bad CORS, DEBUG logging) | `core/config.py`, `main.py` |
| API docs | Swagger UI and `openapi.json` are disabled in production | `main.py` |
| File uploads | Product photos: size limit (default 5 MiB); only JPEG, PNG or WebP accepted; decoded and **re-encoded** to JPEG with Pillow (strips embedded content and metadata); random server-generated object names | `services/product_images.py`, `services/media_storage.py` |
| Storage | Private Supabase bucket, reached only by the server; the browser never sees a storage URL or key; photos are served through the API with the normal permission checks | `services/media_storage.py` |
| Database exposure | Row-Level Security enabled on the tables with no policies, so Supabase's public API roles cannot read or write them. The app connects as the owner | migrations `0001`–`0013` |
| Secrets in git | `.env` and `.env.*` are git-ignored (except `.env.example`) | `.gitignore` |
| Database outage | A lost connection returns `503 database_unavailable` with `Retry-After`; the session cookie is kept (fix D1, see Chapter 16) | `core/handlers.py` |

## 13.2 Findings and recommendations

| # | Finding | Recommendation |
|---|---|---|
| S1 | The rate limiter keeps its counters in process memory. With several worker processes each process counts separately | Add a limit at the reverse proxy, or use a shared store, when scaling out <span class="badge b-plan">recommendation</span> |
| S2 | No multi-factor authentication | Consider TOTP for administrators <span class="badge b-plan">recommendation</span> |
| S3 | No self-service password reset by e-mail; administrators reset passwords manually | Acceptable for a small team; add e-mail reset only together with an e-mail service <span class="badge b-plan">recommendation</span> |
| S4 | CSV exports do not neutralise cells that start with `=`, `+`, `-` or `@`. A product name or note starting with these characters could be treated as a formula when the CSV is opened in a spreadsheet program. *No such protection was found in `services/reports.py::to_csv`.* | Prefix such cells with `'` <span class="badge b-plan">recommendation</span> |
| S5 | Validation errors (`422`) echo the submitted `input` back to the same client (Phase 8 audit R5) | Strip `input` in a validation handler <span class="badge b-plan">recommendation</span> |
| S6 | A development default database password is committed as a fallback in `backend/tests/conftest.py` and is in the git history. It is used only for local test databases (value not reproduced here) | Remove the fallback, rotate any database that still uses it (Phase 8 audit R2) <span class="badge b-plan">recommendation</span> |
| S7 | `npm audit` (Phase 8 audit R1) reported 1 critical (`cross-spawn`) and 7 moderate advisories in **build-time** dependencies; none are shipped to the browser | Update or override the packages, then rebuild and retest <span class="badge b-plan">recommendation</span> |
| S8 | No Python dependency vulnerability scan (`pip-audit`) has been run (audit R3) | Run `pip-audit` periodically <span class="badge b-plan">recommendation</span> |
| S9 | The local start script runs uvicorn with its default `server` header (audit R4) | Add `--no-server-header` <span class="badge b-plan">recommendation</span> |
| S10 | HSTS is set by the API when deployed; on the nginx web container the line is still commented out ("Enable once the site is served only over HTTPS") | Enable HSTS on the web server once HTTPS is in place <span class="badge b-plan">recommendation</span> |
| S11 | The offline IndexedDB data would be unencrypted (audit M9), but offline features are currently switched off | Keep switched off, or encrypt before enabling <span class="badge b-plan">recommendation</span> |

# Chapter 14 – External Integrations

InvTrack has few external dependencies **by design**. Verified integrations:

| Integration | Used for | How | Configuration (names only) | Status |
|---|---|---|---|---|
| **PostgreSQL** (local Docker `postgres:17-alpine`, native PostgreSQL, or **Supabase PostgreSQL**) | all application data | SQLAlchemy + psycopg 3 over TCP; TLS (`sslmode`) required when deployed | `DATABASE_URL`, `MIGRATION_DATABASE_URL` | <span class="badge b-impl">implemented</span> |
| **Supabase Storage** | product photos (private bucket) | server-side REST calls to `/storage/v1` with `httpx` and a server-side key | `MEDIA_STORAGE=supabase`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_STORAGE_BUCKET` | <span class="badge b-impl">implemented</span> |
| Local file storage | product photos in development and tests | folder on disk | `MEDIA_STORAGE=local`, `MEDIA_DIR` | <span class="badge b-impl">implemented</span> |
| zxing-wasm | barcode reading in the browser | bundled WebAssembly, served from InvTrack's own origin | – | <span class="badge b-impl">implemented</span> |

Not used: the Supabase client libraries, Supabase Auth, Supabase Realtime and Supabase's auto-generated REST API. InvTrack has its own authentication and its own API.

**Not present (verified by search):** none of the following is implemented:
- e-mail or SMS sending;
- payment providers;
- external barcode or product databases;
- CDNs for scripts or fonts (fonts and WebAssembly are bundled);
- analytics or tracking scripts;
- error-tracking services;
- webhooks;
- third-party login (OAuth/SSO).

```mermaid
flowchart LR
  B[Browser<br/>React SPA + zxing-wasm] -- HTTPS /api/v1 --> API[FastAPI backend]
  API -- SQL over TLS --> DB[(PostgreSQL<br/>Supabase or local)]
  API -- REST /storage/v1<br/>server-side key --> ST[(Supabase Storage<br/>private bucket)]
  B -. never .-> DB
  B -. never .-> ST
```

# Chapter 15 – Installation and Setup

The commands below come from `README.md`, `start-invtrack.ps1`, `docker-compose*.yml` and the `.env.example` files. Replace placeholders such as `<…>` with your own values, and keep the values out of version control.

## 15.1 Requirements

| Component | Version used by the project |
|---|---|
| Python | 3.12 (`backend/.venv` created by `uv`) |
| uv | installed with `python -m pip install uv`; called as `python -m uv` |
| Node.js / npm | Node 24 was used for this documentation; any version supported by Vite 8 |
| PostgreSQL | 17 (Docker image `postgres:17-alpine`, a native install, or Supabase) |
| Docker (optional) | Docker Desktop / Compose v2 for the containerised setup |
| Browser | current Chrome, Edge, Firefox or Safari; the camera needs HTTPS or `localhost` |

## 15.2 Option A – Everything in Docker (README "Local Docker setup")

```bash
cp .env.example .env          # set POSTGRES_PASSWORD and JWT_SECRET (required; compose refuses to start without them)
docker compose up --build     # db, migrate (alembic upgrade head), api, web
docker compose exec api python -m app.cli create-superadmin --email <you@company.com> --name "<Your Name>"
# open http://localhost:8080
docker compose down           # stop; data stays in the pgdata volume
docker compose up -d          # start again
docker compose logs -f api    # logs
```

<div class="warn"><b>Data safety.</b> <code>docker compose down -v</code> deletes the database volume and all data. The README explains how to make a backup first (<code>pg_dump</code> inside the <code>db</code> container).</div>

The services are defined in `docker-compose.yml`:
- `db`: PostgreSQL 17 on `127.0.0.1:${DB_PORT:-54330}`;
- `migrate`: a one-off Alembic run;
- `api`: FastAPI on `127.0.0.1:${API_PORT:-8000}`;
- `web`: nginx with the built SPA on `${WEB_PORT:-8080}`.

`docker-compose.prod.yml` contains the `api` and `web` services for a deployment against an external database such as Supabase.

## 15.3 Option B – Manual development setup

```bash
# Backend
cd backend
cp .env.example .env                      # set DATABASE_URL and JWT_SECRET (see comments in the file)
python -m uv sync                         # creates backend/.venv (Python 3.12)
python -m uv run alembic upgrade head     # create / update the schema
python -m uv run python -m app.cli create-superadmin --email <you@company.com> --name "<Your Name>"
python -m uv run uvicorn app.main:app --reload --port 8000

# Frontend (second terminal)
cd frontend
cp .env.example .env.local                # optional; defaults work locally
npm install
npm run dev                               # http://localhost:5173, /api proxied to :8000
```

## 15.4 Option C – Windows start script (local app on Supabase)

`start-invtrack.ps1` starts the backend on `http://127.0.0.1:8000` (database and photos from `backend\.env`, for example Supabase) and the web app on `http://localhost:5173`:
- both processes run in the background;
- the script reports success only after the readiness probes answer;
- it never stops other programs to free a port;
- `stop-invtrack.ps1` stops exactly the processes the start script recorded.

`docs/local-with-supabase.md` describes this setup.

## 15.5 Environment variables

The backend variables are listed in Chapter 12.4 and the frontend variables in Chapter 11.3. Rules:
- copy `.env.example` and fill in your own values;
- never commit `.env`;
- `VITE_*` values are public;
- the Supabase service-role key and `JWT_SECRET` belong only in the server environment.

## 15.6 Common problems

| Symptom | Cause / fix |
|---|---|
| API refuses to start: "Refusing to start (production): …" | an unsafe setting (Chapter 12.4); fix the named setting |
| `503 database_unavailable` | the database is unreachable; check `DATABASE_URL`, network, or Supabase project status |
| Camera does not start | page not on HTTPS/localhost, permission denied, or the camera is in use (Chapter 8.6) |
| Port already in use | another program (for example the old Docker app) uses 8000/5173; stop it, or change the port |
| Sign-in works but the session is lost on reload | the refresh cookie is blocked: the API and the web app must be on the same site; check `CORS_ORIGINS` and `REFRESH_COOKIE_SECURE` |

# Chapter 16 – Testing and Quality Assurance

## 16.1 Test suites

| Suite | Tool | Size | Where |
|---|---|---|---|
| Backend integration and unit tests | pytest | 41 test files, **641 tests** | `backend/tests/` |
| Frontend unit tests | Vitest | 4 test files, **145 tests** (`scanner.test.ts` 50, plus `stock.test.ts`, `productMedia.test.ts`, `offline.test.ts`) | `frontend/src/**/*.test.ts` |
| Static checks (backend) | ruff (lint and format), mypy (strict typing) | whole `app/` and `tests/` | `backend/pyproject.toml` |
| Static checks (frontend) | TypeScript `tsc -b`, oxlint | whole `src/` | `frontend/package.json` |

The backend tests run against a **real PostgreSQL database** (`TEST_DATABASE_URL`, a disposable `invtrack_test` database), not against mocks:
- `tests/conftest.py` drops and recreates the schema with the Alembic migrations;
- it refuses to run against a database that does not look disposable;
- it forces the session time zone to UTC.

The tests cover:
- authentication, lockout and session rotation (`test_auth.py`, `test_security.py`, `test_hardening.py`);
- permissions per role and warehouse scoping (`test_users_roles.py`, `test_stock_warehouse_access.py`);
- idempotency (`test_idempotency.py`);
- every module of the simplified system (`test_simple_stock_phase2.py` … `phase6.py`, `test_dealer_price_phase7.py`);
- the earlier warehouse workflows;
- concurrency, where parallel requests must not oversell or double-post (`*_concurrency.py`);
- schema drift between the models and the migrations (`test_catalog.py`);
- storage (`test_media_storage.py`);
- behaviour during a database outage (`test_db_unavailable.py`).

## 16.2 Results recorded for this document

| Check | Result | When / how |
|---|---|---|
| Backend full suite | **641 passed**, 0 failed; 9 warnings (1 Starlette/httpx deprecation, 8 Alembic `path_separator` notices) | 16 Dec 2026, native PostgreSQL 17 test database, 18 min 13 s |
| Backend lint and types | ruff: all checks passed; ruff format: 157 files already formatted; mypy: no issues in 111 source files | 16 Dec 2026 |
| Frontend unit tests | **145 passed** (4 files) | 16 Dec 2026, Vitest 5.1 |
| Frontend type check | `tsc -b`: no errors | 16 Dec 2026 |
| Frontend lint | oxlint: 0 errors, 21 warnings (all `only-export-components`, a Fast Refresh hint) | 16 Dec 2026 |
| Earlier baseline | 619 backend tests passed before fix D1 and its 22 new tests; frontend production build OK | Phase 8 audit, 15 Dec 2026 |
| Code coverage | *Not measured* (no coverage tool is configured) | – |
| End-to-end browser tests | *None automated.* The screenshots in this document were taken with a scripted headless browser against a demo instance, which exercised sign-in, all nine sections, scanning (simulated camera and typed codes), Stock In and the FIFO Stock Out preview | 16 Dec 2026 |
| Load or performance tests | *Not performed* | – |
| Manual real-device checklist (M10: each role, camera on a real phone, exports) | *Pending owner* (Phase 8 audit) | – |

<div class="note"><b>Fix D1 (database unavailable → 503).</b> Before this fix, a lost database connection produced a generic <code>500</code>, and a failed session refresh signed the user out. The fix is in <code>core/handlers.py</code>, with 22 tests in <code>tests/test_db_unavailable.py</code>. Genuine connection failures and pool timeouts now return <code>503</code> with <code>Retry-After: 5</code> and keep the session cookie. Deadlocks, serialization failures and cancelled statements still return the generic <code>500</code>. This change is in the working tree and not yet committed.</div>

# Chapter 17 – Known Limitations and Open Points

| # | Limitation | Impact | Source |
|---|---|---|---|
| L1 | **69 page components and about 40 source files of the earlier warehouse system are not routed**: goods receipts, quality, putaway, transfers, counts, wastage, sales, picking, dispatch, sync centre, audit viewer, role editor. Their APIs work and are tested | Features exist only in the API; extra code to maintain; owner decision pending (Phase 8 audit R7) | `src/app/router.tsx` |
| L2 | **FIFO, not FEFO**, in the simplified Stock Out: expired batches are issued in received-date order, with a warning | Expired stock can be issued if the user confirms | `inventory.fifo_slots` |
| L3 | **No background scheduler**: alerts are evaluated on writes, on refresh, or by `app.cli evaluate-alerts` | Alerts caused by time passing (e.g. expiry) appear only after a refresh or a scheduled CLI run | `services/low_stock.py`, `cli.py` |
| L4 | Stock In against a purchase order **does not update the PO status**; the report compares ordered and received quantities | A PO stays `APPROVED` after full delivery (`FULLY_RECEIVED` is set only by the earlier GRN workflow) | `services/stock_moves.py` |
| L5 | The simplified system re-uses columns of the earlier perishable-goods schema (`initial_crates` = quantity, `harvest_date` = manufacturing date, `supplier_best_before` = expiry) | Confusing column names for maintainers and for direct SQL reports | `services/stock_moves.py` |
| L6 | No e-mail: no password-reset e-mails, no PO sending, no alert notifications | Administrators reset passwords; POs are sent outside the system | – |
| L7 | No self-registration, no MFA, no SSO | By design for an internal tool | Chapter 5 |
| L8 | Rate limiter in process memory | Weaker with several workers | `core/ratelimit.py` |
| L9 | Offline mode is implemented but switched off (`OFFLINE_FEATURES = false`) | The app needs a connection to the server | `OfflineProvider.tsx` |
| L10 | Scanner: no QR/2D codes, no scanning from uploaded images, no torch control; fixed-focus webcams need about 40 cm distance | See Chapter 8.7 | `src/lib/scanner/` |
| L11 | Single currency, no tax handling, no multi-company support (no currency, tax or company fields exist in the models) | Suitable for a single business | models |
| L12 | Pillow is used directly (`product_images.py`) but is installed only as a dependency of ReportLab | It could disappear if ReportLab changes its dependencies | `pyproject.toml` |
| L13 | No automated browser (E2E) tests, no coverage measurement, no load test | Regressions in the UI flow are caught only manually | Chapter 16 |
| L14 | Build-time npm advisories (1 critical, 7 moderate) and no Python dependency scan | Development machine risk | Phase 8 audit R1, R3 |
| L15 | The repository working tree contains **uncommitted changes**: Supabase storage, migration `0013`, start/stop scripts, the D1 fix and others. This document describes the working tree as inspected on 16 Dec 2026, not only the last commit (`ed92b87`, "Phase 7 implemented") | A fresh clone of the last commit lacks some of the features described | `git status` |
| L16 | Backups of the cloud database and photos (Phase A) and a restore rehearsal are planned but not yet in place | Data-loss risk until done | Phase 8 audit, section 5 |

# Chapter 18 – Complete System Flow Summary

```mermaid
flowchart TD
  subgraph Setup
    S1[Super Admin created by CLI] --> S2[Warehouses, users, roles]
    S2 --> S3[Products + barcodes + photos]
    S3 --> S4[Dealers + prices]
  end
  subgraph Buying
    B1[Low-stock alert / reorder suggestion<br/>or price warning] --> B2[Purchase order DRAFT]
    B2 --> B3[Submit → PENDING_APPROVAL]
    B3 --> B4[Approve by another user → APPROVED]
  end
  subgraph Stock
    K1[Scan barcode / type code] --> K2[Product page]
    K2 --> K3[Stock In → new batch RCV-…]
    K2 --> K4[Stock Out → FIFO plan → ISS-…]
    K3 --> L[(Append-only ledger<br/>+ balances)]
    K4 --> L
  end
  subgraph Insight
    L --> I1[Dashboard]
    L --> I2[Alerts: low stock, reorder]
    L --> I3[12 reports + CSV/PDF export]
  end
  S4 --> B1
  B4 --> K3
  I2 --> B1
  L --> AU[(Audit log)]
```

**InvTrack in short:**
- Users sign in with an e-mail and a password. Their **role** decides what they see and may do, and every request is checked on the server.
- Products are identified by **barcode or product code**, which can be scanned with any camera in the browser or with a USB scanner.
- Goods come in through **Stock In**: every receipt is its own batch, with cost and dates. Goods go out through **Stock Out**, oldest batch first.
- Every change is written once, never edited, to an **append-only ledger**, and recorded in the **audit log**.
- When stock falls to the minimum level, an **alert** suggests a reorder. A **purchase order** is drafted, submitted and approved by a second person.
- Dealer **price increases** are flagged until someone accepts or rejects them.
- The **dashboard and twelve reports** show the result and can be exported as CSV or PDF.

# Glossary

| Term | Meaning |
|---|---|
| Access token | Short-lived (15 min) signed JWT sent as `Authorization: Bearer …` with each request |
| Actor | The signed-in user as seen by the backend: user, role, permissions, warehouse scope (`services/auth.py`) |
| Alembic | The database migration tool; `alembic upgrade head` brings the schema up to date |
| Append-only | A table whose rows can only be added, never changed or deleted (enforced by triggers) |
| Argon2id | Memory-hard password-hashing algorithm used for stored passwords |
| Audit log | The `audit_logs` table: who did what, when, with before/after values |
| Batch | One received lot of a product; in the simplified system one Stock In creates one batch (`RCV-YYYY-NNNNN`) |
| BarcodeDetector | The browser's built-in barcode-reading API (Shape Detection API), available in some browsers |
| Bin | The smallest storage location in a warehouse (`warehouse_locations`, type `BIN`) |
| CORS | Cross-Origin Resource Sharing: which web origins may call the API from a browser |
| CSP | Content-Security-Policy header limiting what a page may load or run |
| Dealer | Supplier of goods (`suppliers` table; called "Dealer" in the UI) |
| EAN-13 / EAN-8 / UPC-A / UPC-E / Code 128 | The barcode formats the scanner reads |
| FEFO | First Expired, First Out: issue the stock that expires first (used by the earlier allocation API) |
| FIFO | First In, First Out: issue the oldest received stock first (used by Stock Out) |
| GRN | Goods Receipt Note (earlier receiving workflow, API only) |
| GS1 | The organisation and numbering system behind EAN/UPC barcodes; check digits and equivalent forms are handled in `core/gs1.py` |
| Idempotency-Key | A UUID header that makes a write request safe to retry: the same key never writes twice |
| Inventory balance | Current quantity of one batch in one bin (`inventory_balances`) |
| Ledger / movement | One row in `inventory_movements` describing a quantity change (`STOCK_IN`, `STOCK_OUT`, …) |
| Low-stock alert | An alert raised when available stock ≤ the product's minimum stock level |
| Permission | A named right such as `stock.issue`; roles are sets of permissions (72 in total) |
| Purchase order (PO) | An order to a dealer, numbered `PO-YYYY-NNNNN`, with an approval step |
| PWA | Progressive Web App: installable web app with a service worker |
| Refresh token | Long-lived (14 days) opaque token in an HttpOnly cookie, used to obtain new access tokens |
| RLS | Row-Level Security in PostgreSQL; enabled without policies so only the owning role can access the tables |
| Role | A named set of permissions assigned to a user (6 built-in roles) |
| SKU / product code | The product's own code (stored in upper case); can be typed instead of a barcode |
| Stock In / Stock Out | Receiving stock into a new batch / issuing stock out of batches (FIFO) |
| Supabase | Hosted PostgreSQL and file-storage service used for the cloud database and product photos |
| Warehouse scope | The warehouses a user may see and work in (`user_warehouses`, or "all warehouses") |
| zxing-wasm | zxing-cpp barcode library compiled to WebAssembly, used to read barcodes from camera frames |

# Appendix – Source Files Referenced

| Topic | Main files |
|---|---|
| Application entry | `backend/app/main.py`, `frontend/src/main.tsx`, `frontend/src/app/router.tsx` |
| Configuration | `backend/app/core/config.py`, `backend/.env.example`, `frontend/.env.example`, `docker-compose*.yml` |
| Security | `backend/app/core/security.py`, `core/middleware.py`, `core/ratelimit.py`, `core/handlers.py`, `services/auth.py`, `frontend/invtrack_headers.conf` |
| Permissions | `backend/app/core/permissions.py`, `backend/app/api/deps.py`, `frontend/src/app/navigation.ts` |
| Database | `backend/app/db/base.py`, `backend/app/models/*.py`, `backend/alembic/versions/*.py` |
| Stock | `backend/app/services/stock_moves.py`, `stock_simple.py`, `inventory.py`, `low_stock.py`, `frontend/src/features/simple/stock.tsx` |
| Scanner | `frontend/src/lib/scanner/*.ts`, `frontend/src/features/simple/scan.tsx`, `camera-scanner.tsx`, `backend/app/core/gs1.py`, `services/product_barcodes.py` |
| Purchasing and prices | `backend/app/services/procurement.py`, `supplier_prices.py`, `price_review.py`, `frontend/src/features/procurement/` |
| Reports | `backend/app/services/reports_simple.py`, `reports.py`, `frontend/src/features/simple/reports.tsx` |
| Storage | `backend/app/services/media_storage.py`, `product_images.py` |
| Tests | `backend/tests/`, `frontend/src/**/*.test.ts` |
| Existing project documentation | `README.md`, `docs/architecture.md`, `docs/database-design.md`, `docs/decisions.md`, `docs/PHASE_8_FINAL_AUDIT.md` |
