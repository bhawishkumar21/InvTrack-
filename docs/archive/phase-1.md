# Phase 1: Identity & Master Data

**Status:** Complete, awaiting approval. Version 0.2.0.
**Scope:** authentication, RBAC, warehouse access scoping, audit logging, idempotent writes, and master data (products, categories, grades, shelf-life estimates, crate types, suppliers, customers, warehouses, Zone → Rack → Bin locations).
**Not included (by design):** POs, GRN, receiving, QC, batches, barcodes, putaway, stock ledger or balances, orders, dispatch, offline sync.

---

## 1. Authentication flow

```
Browser                                   FastAPI                                  Postgres
  │ POST /auth/login {email,password}       │                                         │
  │────────────────────────────────────────▶│ verify Argon2id hash (dummy hash if     │
  │                                         │   email unknown: no timing leak)        │
  │                                         │ failures++ → lock after 5 for 15 min    │
  │                                         │ new auth_sessions row (family F)  ─────▶│
  │◀────────────────────────────────────────│ audit LOGIN / LOGIN_FAILED        ─────▶│
  │ 200 {access_token (JWT, 15 min), user}  │                                         │
  │ Set-Cookie: invtrack_refresh=<opaque>; HttpOnly; SameSite=Strict;                 │
  │             Path=/api/v1/auth; Secure (outside dev)                               │
  │                                         │                                         │
  │ GET /api/v1/... Authorization: Bearer   │ decode JWT (sig, exp, iss, aud, typ)    │
  │────────────────────────────────────────▶│ family F still alive? user active? ────▶│
  │                                         │ load role permissions + warehouses      │
  │                                         │                                         │
  │ POST /auth/refresh (cookie only)        │ find token by SHA-256 (FOR UPDATE)      │
  │────────────────────────────────────────▶│ rotate: old row revoked 'rotated',      │
  │◀────────────────────────────────────────│   new row in family F                   │
  │ new access token + new cookie           │ reused rotated token (>20 s later)      │
  │                                         │   → revoke whole family + audit         │
  │ POST /auth/logout                       │ revoke family F → access token dead now │
```

- **Access token:** HS256 JWT. Claims: `sub` (user), `sid` (session family), `typ=access`, `iss`, `aud`, `exp`, `jti`. The browser keeps it **in memory only**, never in localStorage.
- **Refresh token:** 48 random bytes in an HttpOnly cookie that JavaScript cannot read. Only its SHA-256 is stored. It is rotated on every use.
- **Immediate invalidation:** every request checks that the token's session family is still active. Logout, deactivation, password change or reset, and token-reuse detection all take effect on the next request, not when the token expires.
- **Frontend:**
  - On load, the app restores the session by calling `/auth/refresh`.
  - It refreshes 60 s before expiry.
  - If a request gets a 401, it refreshes once and retries.
  - Refreshes are single-flight and serialized across tabs with the Web Locks API, so tabs don't trigger reuse detection against each other.
- **No default credentials.** The first Super Admin is created with a CLI command, which reads the password interactively or from `INVTRACK_BOOTSTRAP_PASSWORD`.
- **Password policy:** 10–128 characters, must contain letters and digits, must not equal the email.

## 2. RBAC

Permissions are defined in `backend/app/core/permissions.py`, seeded by migration, and checked by FastAPI dependencies on **every endpoint**. The UI also hides actions a user lacks permission for, but that is only for convenience: the server enforces access independently.

| Permission | Super Admin | Admin | Warehouse Mgr | Warehouse Staff | Quality Insp. | Sales Staff |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| users.read / users.manage | ✓ / ✓ | ✓ / ✓ | | | | |
| roles.read / roles.manage | ✓ / ✓ | ✓ / – | | | | |
| audit.read | ✓ | ✓ | | | | |
| products.read / .manage | ✓ / ✓ | ✓ / ✓ | ✓ / – | ✓ / – | ✓ / – | ✓ / – |
| grades.read / .manage | ✓ / ✓ | ✓ / ✓ | ✓ / – | ✓ / – | ✓ / – | ✓ / – |
| shelf_life.read / .manage | ✓ / ✓ | ✓ / ✓ | ✓ / – | | ✓ / – | |
| crate_types.read / .manage | ✓ / ✓ | ✓ / ✓ | ✓ / – | ✓ / – | ✓ / – | |
| suppliers.read / .manage | ✓ / ✓ | ✓ / ✓ | ✓ / – | | ✓ / – | |
| customers.read / .manage | ✓ / ✓ | ✓ / ✓ | ✓ / – | | | ✓ / – |
| warehouses.read / .manage | ✓ / ✓ | ✓ / ✓ | ✓ / – | ✓ / – | ✓ / – | ✓ / – |
| locations.read / .manage | ✓ / ✓ | ✓ / ✓ | ✓ / ✓ | ✓ / – | | |

Role permissions can be changed on the *Roles & Permissions* page, except for Super Admin. Custom roles can also be created there.

### Warehouse access
- A user has either **all warehouses** (`users.all_warehouses`, always on for Super Admin) or an explicit list (`user_warehouses`).
- Warehouse and location lists are filtered to that scope.
- A warehouse or location outside the scope returns **404**, so its existence isn't revealed.
- Only users with all-warehouse access can create warehouses or grant all-warehouse access.

### Privilege-escalation guards (server-side)
- Nobody can grant a role, or a permission, that they do not hold themselves.
- Only a Super Admin can create, edit or reset a Super Admin.
- Users cannot change their own role or warehouse access, and cannot deactivate themselves.
- Warehouse assignments are limited to the actor's own scope. Assignments outside that scope are preserved.
- Built-in roles cannot be deleted. A custom role still assigned to users cannot be deleted.

## 3. Audit logging

`app/services/audit.py` → `audit.record(db, action=…, entity_type=…, entity_id=…, actor_id=…, meta=…, before=…, after=…)`

- Audit rows are written **inside the same transaction** as the change, so an audit row exists if and only if the change committed.
- **Captured:** actor, action, entity type and ID, UTC timestamp, before/after values (updates store **only the changed fields**), request ID (`X-Request-ID`), IP and user agent.
- **Never captured:** any key containing `password`, `token`, `secret` or `hash` is stripped, and decimals are stored as exact strings.
- **Actions:** CREATE, UPDATE, ACTIVATE, DEACTIVATE, DELETE, LOGIN, LOGIN_FAILED, LOGOUT, PASSWORD_CHANGED, PASSWORD_RESET, TOKEN_REUSE_DETECTED.
- **Immutability:** there is no write endpoint, and a DB trigger rejects UPDATE, DELETE and TRUNCATE on `audit_logs`.
- **Reuse:** later phases call the same `audit.record` from their services. The `crud.create_entity` and `crud.update_entity` helpers do this automatically.

## 4. Idempotent writes

Every POST, PUT, PATCH and DELETE requires `Idempotency-Key: <uuid>`. The server stores the response in `idempotency_records` **in the same transaction** as the change.

| Retry case | Result |
|---|---|
| Same key, same body | Original response is replayed (header `Idempotent-Replay: true`); no duplicate is created |
| Same key, different body | 422 |
| Same key, different user | 409 |

The frontend keeps one key per user action, reuses it on retry, and replaces it after success. Updates also accept `version` for optimistic concurrency: a stale version returns **409**.

## 5. API endpoints (`/api/v1`)

| Method & path | Permission | Notes |
|---|---|---|
| `POST /auth/login` | none | Sets refresh cookie |
| `POST /auth/refresh` | cookie | Rotates the token |
| `POST /auth/logout` | none | Revokes the session, clears the cookie |
| `GET /auth/me` | signed in | Profile, permissions, warehouses |
| `POST /auth/change-password` | signed in | Signs out the user's other sessions |
| `GET /users` · `GET /users/{id}` | users.read | Filters: q, is_active, role_id, warehouse_id |
| `POST /users` · `PATCH /users/{id}` | users.manage | Registration is admin-only |
| `PUT /users/{id}/password` | users.manage | Signs that user out everywhere |
| `GET /permissions` · `GET /roles` · `GET /roles/{id}` | roles.read | |
| `POST /roles` · `PATCH /roles/{id}` · `DELETE /roles/{id}` | roles.manage | |
| `GET /audit-logs` | audit.read | Filters: entity_type, entity_id, actor_user_id, action, date_from/date_to (Karachi business dates) |
| `GET/POST /product-categories`, `GET/PATCH /product-categories/{id}` | products.read / .manage | |
| `GET/POST /products`, `GET/PATCH /products/{id}` | products.read / .manage | Filter: category_id |
| `GET/POST /product-grades`, `GET/PATCH …/{id}` | grades.read / .manage | |
| `GET/POST /shelf-life-rules`, `GET/PATCH …/{id}` | shelf_life.read / .manage | Filters: product_id, category_id, grade_id |
| `GET/POST /crate-types`, `GET/PATCH …/{id}` | crate_types.read / .manage | |
| `GET/POST /suppliers`, `GET/PATCH …/{id}` | suppliers.read / .manage | |
| `GET/POST /customers`, `GET/PATCH …/{id}` | customers.read / .manage | |
| `GET/POST /warehouses`, `GET/PATCH …/{id}` | warehouses.read / .manage | Scoped |
| `GET/POST /locations`, `GET/PATCH /locations/{id}` | locations.read / .manage | Scoped. Filters: warehouse_id, parent_id, location_type |

- **List parameters:** `q`, `is_active`, `page`, `page_size` (≤ 500). Lists return `{items, total, page, page_size}`.
- **Errors:** `{detail, code, field?}`. 401 includes `WWW-Authenticate: Bearer`. No SQL or stack traces are ever returned.
- **Full schema:** http://localhost:8000/api/docs.

## 6. Frontend pages

| Page | Route | Functionality |
|---|---|---|
| Login | `/login` | Email and password, lockout messages, returns to the requested page |
| Users | `/users` | List/search/filter by role and status, create, view, edit, warehouse assignment, reset password, deactivate/reactivate |
| Roles & Permissions | `/roles` | Permission matrix per role, create custom role, delete unused custom role. Super Admin shown as locked |
| Products (+ Categories tab) | `/products` | CRUD, category filter, tracking units, default crate type |
| Product Grades | `/grades` | CRUD for the configurable grade catalog |
| Shelf Life | `/shelf-life` | Product or category estimates, optional grade, units, "estimate" banner |
| Crate Types | `/crate-types` | CRUD with tare weight (3-decimal kg) |
| Suppliers / Customers | `/suppliers`, `/customers` | CRUD with contact details |
| Warehouses | `/warehouses` | CRUD, scoped to the user |
| Locations | `/locations` | Expandable Zone → Rack → Bin tree per warehouse, add child, edit, deactivate |
| Audit Log | `/audit` | Filter by action, record type and date. Detail view with before/after |
| Account menu | header | Change password, sign out |

Every list page has search, a status filter, pagination, loading skeletons, empty and error states (with retry), and an access-denied state. Every deactivation or deletion asks for confirmation. Actions the user isn't allowed to perform are not shown; read-only users see a "Read-only access" badge and a View action.

## 7. Tests: actual results

**Backend:** `python -m uv run pytest`, run against PostgreSQL 17 in Docker, **104 passed**.

| File | Tests | Covers |
|---|---:|---|
| `test_auth.py` | 13 | Login success/failure (identical messages for known and unknown email), lockout, inactive user, protected endpoints, refresh rotation, reuse detection revoking the session, logout invalidating immediately, password change signing out other sessions, audit without secrets |
| `test_security.py` | 7 | Argon2id hashing and verification, JWT round trip, tampered, foreign-key and expired tokens, refresh-token hashing |
| `test_users_roles.py` | 17 | Registration permissions per role, duplicate email, weak password, escalation guards, self-change limits, warehouse scope on assignment, deactivation and reset signing users out, role change taking effect immediately, stale version, role CRUD and locks |
| `test_master_data.py` | 30 | CRUD lifecycle for 6 resources, case-insensitive unique codes, read-only roles denied writes, unauthenticated denied, code immutability, non-null fields, stale version, idempotent replay / key reuse / missing key, product unit rules, crate tare precision, shelf-life targets and uniqueness, configurable grades |
| `test_warehouses.py` | 16 | Assigned-only visibility, 404 for other warehouses, cross-warehouse location writes blocked, warehouse creation rules, hierarchy building and full codes, 6 parent/child combinations, same-warehouse parent, per-parent code uniqueness, **DB-level hierarchy enforcement with direct inserts**, deactivation rules |
| `test_audit.py` | 6 | CREATE/UPDATE/DEACTIVATE rows with diffs, actor, request ID and UTC; no-op writes nothing; no passwords or hashes; read permission; no write routes; **DB trigger rejects UPDATE, DELETE and TRUNCATE** |
| `test_catalog.py` | 4 | Seeded permissions, roles and grades match code; **models match migrations** (autogenerate shows no diff) |
| `test_health.py`, `test_idempotency.py` | 11 | Phase 0 behaviour unchanged |

Every test session also runs the migration chain **upgrade → downgrade → upgrade** on a fresh schema.

**Static checks:** ruff (lint and format) and mypy `--strict` on app and tests are clean. On the frontend, `tsc`, oxlint (warnings only in generated shadcn files) and the Vite production build are clean.

**End-to-end smoke test** (scripted HTTP calls through the Vite proxy against the running API and the dev database): **26/26 checks passed**. It covered:
- login and wrong-password handling;
- cookie flags, refresh and logout;
- creating a warehouse and its zone, rack and bin;
- rejecting an invalid hierarchy;
- creating products, categories, crate types, shelf-life rules, suppliers and customers;
- duplicate-code rejection;
- registering a manager and checking their warehouse scoping and 403s;
- deactivation forcing sign-out;
- audit entries.

**Not verified:** the pages were not inspected visually in a browser.
