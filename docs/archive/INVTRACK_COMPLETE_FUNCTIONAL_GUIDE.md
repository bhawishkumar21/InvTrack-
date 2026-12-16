# InvTrack Industrial: Complete Functional and Technical Guide

**Who this is for:** anyone learning how InvTrack works internally (students, new developers, reviewers) and anyone who has to explain or demonstrate it.
**Version described:** 0.9.0 (release candidate), as of 5 Dec 2026.

## How this guide was written, and how far to trust it

| Part of the system | How it was checked | Confidence |
|---|---|---|
| **Backend** (`backend/app/`, about 23,600 lines of Python) | Read directly: models, services, routers, permissions, configuration, migrations | **Verified from source.** File paths and function names are given throughout. |
| **Database** | The SQLAlchemy models, the Alembic migrations (0001–0008) and their triggers | **Verified from source** |
| **Frontend** (`frontend/src/`) | **The source folder is missing from this machine.** The frontend was checked through the production build (`frontend/dist/`, Nov 27), by running the app and opening every screen, and against [architecture.md](../architecture.md) | **Verified from the build and the running app, not from source.** Component file names are marked **NOT VERIFIED**. |
| **Tests** | The test files were counted (285 test functions in `backend/tests/`) | Pass or fail results come from the Phase 8 report and were **not re-run** for this guide |

Throughout the guide:
- **NOT VERIFIED** marks anything that could not be confirmed from code.
- `code formatting` marks real file paths, functions, tables, API routes and permission codes.
- All API routes start with `/api/v1`, which is left out below to save space.

## Contents

1. [Application overview](#1-application-overview)
2. [Every module and function](#2-every-module-and-function)
3. [The complete inventory lifecycle](#3-the-complete-inventory-lifecycle)
4. [Inventory management logic](#4-inventory-management-logic)
5. [Dashboard, analytics, alerts and reports](#5-dashboard-analytics-alerts-and-reports)
6. [Offline functionality](#6-offline-functionality)
7. [Security and user roles](#7-security-and-user-roles)
8. [Technology stack](#8-technology-stack)
9. [Limitations and unimplemented features](#9-limitations-and-unimplemented-features)
10. [Suggested demonstration sequence](#10-suggested-demonstration-sequence)

---

## 1. Application overview

### 1.1 What InvTrack is

InvTrack Industrial is a web application that tracks **perishable goods** (starting with oranges) from the moment a company orders them from a farm until they leave the warehouse on a truck to a customer. It records:

- **what** was ordered, received, inspected, stored, reserved, picked and dispatched;
- **how much**, in **crates** and **kilograms** (always counted separately);
- **which batch** (lot) every crate belongs to, with its supplier, grade and expiry date;
- **where** each batch is (warehouse → zone → rack → bin);
- **who** did each step and **when** (audit log);
- **why** stock changed (an append-only ledger of every movement).

It runs in a browser. It can also be installed like an app on a warehouse tablet (a PWA), and it keeps working for the main floor tasks when the internet connection drops.

### 1.2 The real-world problem

A citrus processor in Sargodha buys thousands of crates of Kinnow oranges each week from many farms. Without a system like this:

| Problem | Consequence |
|---|---|
| Paper delivery notes; nobody weighs consistently | Paying for 2,000 kg when only 1,960 kg arrived |
| Good and rotten fruit mixed in one stock figure | Selling fruit that should have been rejected |
| No record of which farm a crate came from | When a customer complains, nobody can trace the batch back |
| Old stock forgotten at the back of the cold store | Fruit expires and is thrown away (wastage) |
| Two salespeople promise the same 50 crates | Orders that can't be delivered |
| Stock figures edited without explanation | Theft or mistakes can't be investigated |
| No internet in the cold store | Work is written on paper and typed in later, with errors |

InvTrack solves each of these with a specific mechanism, explained module by module below.

### 1.3 Who can use it

**Industries:** any business handling perishable, batch-tracked goods measured in units *and* weight. For example fruit and vegetable packhouses, cold stores, citrus and mango exporters, potato and onion storage, dates, and fresh produce wholesale.

**Users (built-in roles, defined in `backend/app/core/permissions.py`, `DEFAULT_ROLES`):**

| Role | Typical person | What they mainly do |
|---|---|---|
| Super Admin | IT or the owner | Everything; the only role that can manage other Super Admins |
| Admin | Operations head | Users, master data, approvals; everything except changing role permissions |
| Warehouse Manager | Cold-store manager | Purchasing, receiving verification, stock control approvals, sales fulfilment, dashboards |
| Warehouse Staff | Forklift driver, receiving clerk, picker | Recording deliveries, putaway, picking, transfer and count requests, offline work |
| Quality Inspector | QC officer | Inspecting and grading deliveries; recording wastage |
| Sales Staff | Sales officer | Creating sales orders, checking availability, traceability |

### 1.4 The orange's journey, in one story

> **Bhalwal Citrus Farms** agrees to supply **100 crates (2,000 kg) of Kinnow** to the **LHR1 Cold Store, Lahore**.

1. **Purchase order.** The buyer creates **PO-2026-00042** for 100 crates / 2,000 kg of Kinnow at PKR 120/kg and submits it. The manager approves it. *Stock: still zero.*
2. **Delivery.** The truck arrives. The clerk records **GRN-2026-00051**: 98 crates, gross weight 2,205 kg, empty-crate (tare) weight 245 kg, so **net 1,960 kg**. *Stock: still zero.*
3. **Verification.** The manager verifies the GRN. The PO now shows 98 crates / 1,960 kg received (2 crates / 40 kg short). *Stock: still zero.*
4. **Quality control.** The inspector sorts the fruit:
   - **Grade A:** 80 crates / 1,610 kg;
   - **Grade B:** 15 crates / 300 kg;
   - **Rejected:** 2 crates / 40 kg;
   - **lost in sorting:** 1 crate / 10 kg.

   Completing the inspection creates **three batches**:
   - `LHR1-SRV-261204-0001` (Grade A);
   - `LHR1-SRV-261204-0002` (Grade B);
   - `LHR1-SRV-261204-0003` (Rejected; a **quarantine** batch).

   *Stock: still zero, because batches are not stock until they are stored.*
5. **Labels.** Barcode/QR labels are printed and stuck on the pallets.
6. **Putaway.** The forklift driver scans each label and puts Grade A into bins `Z1-R1-B1` (50 crates) and `Z1-R1-B2` (30 crates), and the rejected crates into quarantine area `QA1`. **Now stock exists:** 80 crates of Grade A are **saleable**, and 2 crates are in **quarantine**.
7. **Sales order.** **Fresh Mart Karachi** orders 40 crates / 800 kg of Grade A (**SO-2026-00077**). A second person confirms it.
8. **Reservation (FEFO).** The system reserves the 40 crates whose best-before date is **earliest** first, so they can't be promised to anyone else.
9. **Picking.** A picker gets a task, goes to each bin, **scans** the batch label (to prove it's the right fruit) and enters the crates and kg actually picked.
10. **Dispatch.** The dispatcher confirms the truck. Only now is stock **deducted**: 40 crates / 800 kg leave the ledger.
11. **Traceability.** Weeks later Fresh Mart reports soft fruit. A search for SO-2026-00077 shows batch `…-0001` → inspection → GRN-2026-00051 → PO-2026-00042 → Bhalwal Citrus Farms.

The rest of this guide explains how each step works internally.

---

## 2. Every module and function

### 2.0 How the system is built (read this first)

```mermaid
flowchart LR
  subgraph Browser["Browser / tablet (PWA)"]
    UI[React pages] --> API[lib/api fetch client]
    UI --> OFF[lib/offline: Dexie IndexedDB + outbox]
    OFF -->|sync push/pull| API
  end
  API -->|HTTPS JSON, Bearer token| R[FastAPI routers<br/>app/api/v1/routers/*]
  R -->|require / writer| D[deps.py: auth, permission,<br/>Idempotency-Key]
  D --> S[Services<br/>app/services/*]
  S -->|stock changes only via| INV[InventoryService<br/>services/inventory.py]
  S --> DB[(PostgreSQL schema invtrack)]
  INV --> DB
  S --> AUD[audit.record → audit_logs]
```

**The request path is the same for every write** (for example "verify this GRN"):

1. The browser sends `POST /goods-receipts/{id}/verify` with an `Authorization: Bearer <access token>` header and an `Idempotency-Key: <uuid>` header.
2. **Router** (`app/api/v1/routers/procurement.py`, `verify_goods_receipt`) declares the dependency `writer(P.GRN_VERIFY)`.
3. **`writer()`** (`app/api/deps.py`):
   - decodes the token (`get_actor` → `auth.load_actor`);
   - checks the user holds `goods_receipts.verify` (`require`);
   - checks the Idempotency-Key is a UUID;
   - builds a `WriteContext`.
4. **`WriteContext.run()`** (`app/services/idempotency.py`):
   - if the key was already used by the same user for the same request, it returns the **stored response** instead of running again;
   - otherwise it calls the service.
5. **Service** (`receiving.verify_grn`): locks rows, checks the business rules, changes the data, and calls `audit.record()`.
6. `WriteContext.run()` stores the response in `idempotency_records` and **commits everything in one transaction**. If anything fails, nothing is saved.
7. **Errors** raised by services (`Conflict`, `Unprocessable`, `Forbidden`, `NotFound` in `app/services/errors.py`) become clean JSON responses: `{"detail", "code", "field"}` with status 409, 422, 403 or 404.

**Reads** use `require(P.X)` instead of `writer`: no Idempotency-Key, no commit.

**Two golden rules you will see everywhere:**
- **Only `InventoryService` (`app/services/inventory.py`) may change stock.** Every other module (receiving, quality, sales, transfers…) owns *documents*, and calls InventoryService when stock must move.
- **Stock history is never edited.** Every change is a new row in `inventory_movements`, and a database trigger rejects UPDATE and DELETE on that table.

### 2.1 Feature map

| # | Module | Screens (frontend routes) | Main API | Service file | Main tables |
|---|---|---|---|---|---|
| 2.2 | Sign-in and sessions | `/login`, account menu | `/auth/*` | `auth.py` | `users`, `auth_sessions` |
| 2.3 | Users, roles, audit | `/users`, `/roles`, `/audit` | `/users`, `/roles`, `/permissions`, `/audit-logs` | `users.py`, `roles.py`, `audit.py` | `users`, `roles`, `role_permissions`, `user_warehouses`, `audit_logs` |
| 2.4 | Master data | `/products`, `/grades`, `/shelf-life`, `/crate-types`, `/suppliers`, `/customers` | `/products`, `/product-categories`, `/product-grades`, `/shelf-life-rules`, `/crate-types`, `/suppliers`, `/customers` | `master.py`, `crud.py` | same names |
| 2.5 | Warehouses and locations | `/warehouses`, `/locations` | `/warehouses`, `/locations` | `warehouses.py` | `warehouses`, `warehouse_locations` |
| 2.6 | Purchase orders | `/purchase-orders[/approvals/new/:id/edit]` | `/purchase-orders/*` | `procurement.py` | `purchase_orders`, `purchase_order_items` |
| 2.7 | Goods receiving (GRN) | `/receiving[/verification/new/:id/edit]` | `/goods-receipts/*` | `receiving.py` | `goods_receipts`, `goods_receipt_items` |
| 2.8 | Quality control | `/quality[/pending/inspections…]` | `/quality/*` | `quality.py` | `quality_inspections`, `inspection_results`, `batches` |
| 2.9 | Batches and labels | `/batches[/labels/:id/:id/trace]`, `/scan` | `/batches/*` | `stock.py`, `labels.py` | `batches` |
| 2.10 | Putaway | `/putaway[/:batchId]` | `POST /putaways` | `inventory.putaway` | `putaway_operations`, `putaway_lines`, `inventory_balances`, `inventory_movements` |
| 2.11 | Stock views | `/inventory[/overview/locations/quarantine/…]`, `/movements` | `/inventory/*` | `stock.py`, `inventory_views.py` | `inventory_balances`, `inventory_movements` |
| 2.12 | Transfers | `/transfers[...]` | `/transfers/*` | `transfers.py` | `stock_transfers` |
| 2.13 | Adjustments | `/adjustments[...]` | `/adjustments/*` | `adjustments.py` | `stock_adjustments` |
| 2.14 | Stock counts | `/stock-counts[...]` | `/stock-counts/*` | `stock_counts.py` | `stock_counts`, `stock_count_lines` |
| 2.15 | Wastage | `/wastage[...]` | `/wastage/*` | `wastage.py` | `wastage_records` |
| 2.16 | Sales orders | `/sales`, `/sales-orders[...]` | `/sales-orders/*` | `sales_orders.py` | `sales_orders`, `sales_order_lines` |
| 2.17 | Availability and reservations | `/availability`, `/reservations`, `/sales-orders/:id/allocation` | `/stock/availability`, `/sales-orders/{id}/allocate`, `/reservations/*` | `allocation.py` | `stock_reservations`, `inventory_balances.reserved_*` |
| 2.18 | Picking | `/picking[/exceptions/:id/:id/scan]` | `/picking-tasks/*`, `/picking-exceptions/*` | `picking.py` | `picking_tasks`, `picking_task_lines`, `picking_exceptions` |
| 2.19 | Dispatch | `/dispatches[...]` | `/dispatches/*` | `dispatch.py` | `dispatches`, `dispatch_lines` |
| 2.20 | Traceability | `/traceability[...]` | `/traceability/*` | `traceability.py` | (reads all of the above) |
| 2.21 | Dashboard and analytics | `/`, `/analytics`, `/expiry` | `/dashboard/*`, `/analytics/*` | `analytics.py` | (read-only) |
| 2.22 | Alerts | `/alerts[/rules/:id]` | `/alerts/*`, `/alert-rules/*` | `alerts.py`, `alert_engine.py` | `alerts`, `alert_events`, `alert_rules`, `alert_evaluations` |
| 2.23 | Reports | `/reports[/:key]` | `/reports/*` | `reports.py` | (read-only) |
| 2.24 | Offline and sync | `/sync`, `/offline/*`, `/devices` | `/sync/*`, `/devices` | `sync.py`, `sync_pull.py` | `devices`, `sync_operations`, browser IndexedDB |

Each feature below follows the same 12-point template.

### 2.2 Sign-in, sessions and password change

| | |
|---|---|
| **1. Feature** | Authentication: sign in, stay signed in, sign out, change password |
| **2. Purpose** | Know exactly who is using the system before showing or changing anything |
| **3. Problem solved** | Shared logins and stolen passwords make every record untrustworthy |
| **4. How it works** | **(1)** `POST /auth/login` with email and password → `auth.login()`.<br>**(2)** The password is checked against the stored **Argon2id** hash (`core/security.verify_password`). For an unknown email the same hashing work is still done, so response time doesn't reveal which emails exist.<br>**(3)** On success a new **session family** starts: a row in `auth_sessions` stores the **hash** of a random refresh token.<br>**(4)** The response returns a short-lived **access token** (JWT, HS256, 15 min, with issuer, audience and family id). The **refresh token** goes in an HttpOnly cookie `invtrack_refresh` (path `/api/v1/auth`, SameSite=Strict).<br>**(5)** The browser keeps the access token **only in memory**. When it expires, `POST /auth/refresh` exchanges the cookie for a new pair: the old row is marked `rotated` and a new row joins the family.<br>**(6)** If a token that was already rotated is used again, more than 20 s later (`ROTATION_GRACE`), the whole family is revoked (`TOKEN_REUSE_DETECTED`), because it means the token was copied.<br>**(7)** `POST /auth/logout` revokes the family; every request re-checks the family, so logout takes effect immediately. |
| **5. User actions** | Sign in; Change password (account menu → dialog); Sign out |
| **6. Backend** | `routers/auth.py` → `services/auth.py`: `login`, `refresh`, `logout`, `change_password`, `load_actor`, `revoke_family`, `revoke_all_for_user`; `core/security.py`: hashing and JWT; `core/ratelimit.py` |
| **7. Database** | `users` (`password_hash`, `failed_login_count`, `locked_until`, `last_login_at`), `auth_sessions`, `audit_logs` (LOGIN, LOGIN_FAILED, LOGOUT, PASSWORD_CHANGED, TOKEN_REUSE_DETECTED) |
| **8. Rules** | 5 failed attempts lock the account for 15 min (`login_max_failed_attempts`, `login_lockout_minutes`). At most 30 sign-ins and 60 refreshes per client per minute (HTTP 429). Passwords: 10–128 characters, must contain letters and digits, must not equal the email (`validate_password_policy`). Changing the password signs out the user's other sessions. |
| **9. Output** | Signed in, the app shell loads with only the menus the user's permissions allow |
| **10. Benefit** | Every GRN, approval and stock change is tied to a real person |
| **11. Example** | A picker mistypes their password 5 times → "Account temporarily locked…" for 15 min, and the audit log shows LOGIN_FAILED ×5 |
| **12. Permissions** | Anyone with an active account. `/auth/me` and change-password only need to be signed in. |

### 2.3 Users, roles and permissions, audit log

| | |
|---|---|
| **1. Feature** | User administration, role-based access control (RBAC), audit log |
| **2. Purpose** | Decide who may do what, in which warehouses, and record every change |
| **3. Problem solved** | Staff doing tasks beyond their job (e.g. a picker approving their own wastage) |
| **4. How it works** | **Permissions:** 75 permission codes are defined in code (`core/permissions.py`, enum `P`) and mirrored into the `permissions` table.<br>**Roles:** a **role** is a named set of permissions (`role_permissions`).<br>**Users:** each user has **one role**, plus either `all_warehouses = true` or a list of warehouses (`user_warehouses`).<br>**Every request:** `load_actor` builds an `Actor` holding the permission set and warehouse ids. Routers check permissions; services check warehouse scope.<br>**Audit:** every change calls `audit.record()`, which writes the before and after values to `audit_logs`, minus sensitive columns. A trigger makes that table append-only. |
| **5. User actions** | **Users page:** list and search, create a user (email, name, role, warehouses, initial password), edit, deactivate, reset password.<br>**Roles page:** choose a role, tick or untick permissions, Save or Discard; create a role; delete a custom role.<br>**Audit page:** filter by entity, action, user and date. |
| **6. Backend** | `routers/users.py`, `roles.py`, `audit.py` → `services/users.py` (`create_user`, `update_user`, `reset_password`), `services/roles.py` (`create_role`, `update_role`, `delete_role`), `services/audit.py` (`record`, `snapshot`, `diff`) |
| **7. Database** | `users`, `roles`, `permissions`, `role_permissions`, `user_warehouses`, `audit_logs` |
| **8. Rules** (`services/users.py` docstring) | Nobody can grant a role with permissions they don't hold themselves. Only a Super Admin can create, edit or reset a Super Admin. Users can't change their own role, warehouses or active status. "All warehouses" can only be granted by someone who has it. The last active Super Admin can't be deactivated. The Super Admin role can't be edited. Built-in roles can't be deleted, and a custom role can be deleted only if no users have it. |
| **9. Output** | New permissions apply on the user's next request; a password reset signs that user out everywhere |
| **10. Benefit** | Segregation of duties, plus a tamper-proof record for investigations |
| **11. Example** | The admin creates "Bilal (picker)" with the Warehouse Staff role, limited to LHR1. Bilal can't see KHI1 documents: they show as "not found". |
| **12. Permissions** | `users.read` / `users.manage`; `roles.read` / `roles.manage` (Super Admin only by default; Admin lacks `roles.manage`); `audit.read` |

**Default role permissions** (from `DEFAULT_ROLES`; roles are editable, so a live database can differ):

| Area | Super Admin | Admin | Warehouse Manager | Warehouse Staff | Quality Inspector | Sales Staff |
|---|---|---|---|---|---|---|
| Users and roles | all | all except `roles.manage` | – | – | – | – |
| Master data | all | all | read, plus `locations.manage` | read (no shelf life, no partners) | read (incl. suppliers) | products, grades, customers, warehouses |
| PO | all | all | read, manage (**no approve**) | read | read | – |
| GRN | all | all | read, manage, verify, over-receipt | read, manage | read | – |
| QC | all | all | read | – | read, **inspect** | – |
| Putaway and inventory | all | all | yes | yes | inventory read only | inventory read only |
| Transfers / adjustments / counts / wastage | all | all | request, approve, apply | request (no approve or apply) | wastage record only | – |
| Sales and allocation | all | all | everything | read, availability | – | create, edit, submit, availability |
| Picking and dispatch | all | all | everything | pick, create dispatch | – | picking read |
| Dashboard, reports, alerts | all | all | everything except configure rules | dashboard, reports, alerts read | dashboard, reports, alerts read | dashboard, reports, export, alerts read |
| Offline | all | all | use, sync review | use | use | – |

### 2.4 Master data: products, categories, grades, shelf life, crate types, suppliers, customers

| | |
|---|---|
| **1. Feature** | Reference lists every other document points to |
| **2. Purpose** | Use the same names, codes and rules everywhere |
| **3. Problem solved** | "Kinnow", "kinno" and "KINNOW ORANGE" counted as three products |
| **4. How it works** | All seven lists share one generic router (`routers/master.py`, `resource_router`): `GET` list (search `q`, `is_active`, paging), `GET /{id}`, `POST` (create), `PATCH /{id}` (update with `version`). **There is no delete:** records are deactivated with `is_active=false`, so old documents still point to them. `crud.update_entity` bumps the `version` (optimistic locking: if two people edit at once, the second save gets a conflict) and audits only the changed fields. |
| **5. User actions** | Search, filter active/inactive, create, edit, deactivate or reactivate |
| **6. Backend** | `services/master.py` (`Resource` class), `services/crud.py` |
| **7. Database** | `product_categories`, `products` (`sku`, `track_crates`, `track_weight`, `default_crate_type_id`), `product_grades` (`is_rejection`, `sort_order`), `shelf_life_rules`, `crate_types` (`tare_weight_kg`), `suppliers`, `customers` (code, name, contact, phone, email, address) |
| **8. Rules** | SKU is uppercase letters, digits, `-` and `_`. A product must track crates, weight or both. Crate tare must be > 0 and < 1000 kg. A shelf-life rule targets exactly one of product or category, optionally a grade, for 1–3650 HOURS, DAYS or WEEKS. Grades marked `is_rejection` (e.g. "Rejected") create **quarantine** batches and can't be sold. |
| **9. Output** | The lists appear in every form's dropdowns |
| **10. Benefit** | Consistent reports; rules (like shelf life) configured once |
| **11. Example** | Product `KINNOW-A`, "Kinnow Orange", tracks crates and kg, default crate "Plastic 20 kg" (tare 2.5 kg). Shelf-life rule: Kinnow + Grade A = 21 DAYS. Grades: A, B, C, Rejected (`is_rejection`). |
| **12. Permissions** | `<list>.read` / `<list>.manage` for products, grades, shelf_life, crate_types, suppliers, customers |

**Shelf-life lookup** (`quality.resolve_shelf_life`): the most specific active rule wins, in this order: product+grade → product → category+grade → category. The **estimated expiry** is the receiving time plus the duration (`quality.estimated_expiry`). It is clearly an **estimate**, never a supplier fact.

### 2.5 Warehouses and the location hierarchy

| | |
|---|---|
| **1. Feature** | Warehouses and their Zone → Rack → Bin tree, plus quarantine areas |
| **2. Purpose** | Know exactly where every crate is |
| **3. Problem solved** | "It's somewhere in cold room 2" |
| **4. How it works** | `warehouse_locations` holds ZONE, RACK, BIN and QUARANTINE rows. **The database itself enforces the tree** (`hierarchy_valid` CHECK plus a composite foreign key): a ZONE or QUARANTINE has no parent, a RACK's parent must be a ZONE, and a BIN's parent must be a RACK, **in the same warehouse**. `full_code` (e.g. `Z1-R1-B1`) is unique per warehouse. |
| **5. User actions** | Create or edit warehouses; create zones, racks, bins and quarantine areas; deactivate |
| **6. Backend** | `routers/warehouses.py` → `services/warehouses.py`: `create_location`, `update_location`, `list_locations` |
| **7. Database** | `warehouses`, `warehouse_locations` |
| **8. Rules** | Location codes are 1–12 uppercase letters or digits. Users only see warehouses they are assigned to; anything else is reported as **404 "not found"** so its existence isn't revealed. Accepted stock may only sit in **BIN**s, and rejected stock only in **QUARANTINE** areas (CHECK on `inventory_balances`). |
| **9. Output** | Locations appear in the putaway, transfer, count and stock screens |
| **10. Benefit** | Pickers walk straight to the right bin; stock per location is visible |
| **11. Example** | LHR1: zone `Z1` → rack `R1` → bins `B1`, `B2`; quarantine area `QA1` |
| **12. Permissions** | `warehouses.read` / `manage`; `locations.read` / `manage` |

### 2.6 Purchase orders (PO)

| | |
|---|---|
| **1. Feature** | Purchase orders with an approval step |
| **2. Purpose** | Record what was ordered, from whom, at what price, before goods arrive |
| **3. Problem solved** | Unapproved purchases, and no baseline to check deliveries against |
| **4. How it works** | **(1) Create:** `POST /purchase-orders` → `procurement.create_po()` saves a **DRAFT** with lines (product, optional grade, ordered crates and/or kg, optional unit price per KG or CRATE). `numbering.next_number` gives `PO-2026-00042`.<br>**(2) Submit** → PENDING_APPROVAL.<br>**(3) Approve** (`approve_po`) → APPROVED, or **Reject** with a reason → back to DRAFT.<br>**(4) Reopen:** an APPROVED PO with no receipts can go back to DRAFT for amendment, and needs approving again.<br>**(5) Receiving:** GRN verification moves the PO to PARTIALLY_RECEIVED or FULLY_RECEIVED (see 2.7).<br>**(6) Cancel** with a reason. On a partially received PO this cancels only the **remaining** quantity.<br>**(7) Concurrency:** editing uses the `version` field (optimistic locking). |
| **5. User actions** | **List:** search, filter by status, supplier, warehouse and dates, sort, page through.<br>**Order:** New, Edit (drafts only), Add or Remove line, Save draft, Submit, Approve, Reject, Reopen, Cancel.<br>**Approvals tab:** POs waiting for approval. |
| **6. Backend** | `routers/procurement.py` → `services/procurement.py`: `create_po`, `update_po`, `submit_po`, `approve_po`, `reject_po`, `reopen_po`, `cancel_po`, `search_receivable`, `totals` |
| **7. Database** | `purchase_orders`, `purchase_order_items` (`ordered_*`, `received_*`), `document_sequences`, `audit_logs` |
| **8. Rules** | Only DRAFT is editable. **The creator can't approve their own PO** (except a Super Admin). Ordered quantities are never changed by receiving. `received_*` changes only in GRN verification and reversal. Cancelling an approved PO needs `purchase_orders.approve`. **A PO never creates stock.** |
| **9. Output** | An approved PO appears in the GRN form's "receivable" list (`GET /purchase-orders/receivable`) |
| **10. Benefit** | Spending control; the expected quantity to compare deliveries against |
| **11. Example** | PO-2026-00042: Bhalwal Citrus Farms → LHR1, Kinnow Grade A, 100 crates / 2,000 kg @ PKR 120/kg. Created by Asad (buyer), approved by Sana (manager). |
| **12. Permissions** | `purchase_orders.read`; `.manage` (create, edit, submit, cancel drafts); `.approve` (approve, reject, reopen, cancel approved) |

```mermaid
stateDiagram-v2
  [*] --> DRAFT
  DRAFT --> PENDING_APPROVAL: submit
  PENDING_APPROVAL --> APPROVED: approve (not creator)
  PENDING_APPROVAL --> DRAFT: reject (reason)
  APPROVED --> DRAFT: reopen (no GRNs yet)
  APPROVED --> PARTIALLY_RECEIVED: GRN verified
  PARTIALLY_RECEIVED --> FULLY_RECEIVED: GRN verified
  DRAFT --> CANCELLED
  PENDING_APPROVAL --> CANCELLED
  APPROVED --> CANCELLED
  PARTIALLY_RECEIVED --> CANCELLED: cancels remainder
```

### 2.7 Goods receiving notes (GRN) and verification

| | |
|---|---|
| **1. Feature** | Recording deliveries (crates and weights) and verifying them |
| **2. Purpose** | Capture what *actually* arrived, measured, before anyone pays or stores it |
| **3. Problem solved** | Paying for undelivered fruit; estimated weights instead of measured ones |
| **4. How it works** | **(1) Create:** `POST /goods-receipts` → `receiving.create_grn()` creates a DRAFT against an APPROVED or PARTIALLY_RECEIVED PO. Each line records received crates, crate type, and a **weight method**:<br>• `GROSS_TARE`: gross and tare are both weighed; **net = gross − tare** is calculated and enforced by the database;<br>• `NET`: net weighed directly; gross and tare stay empty.<br>Damaged crates and kg can also be recorded, plus vehicle number, driver and delivery reference.<br>**(2) Submit** → SUBMITTED. A verifier can **Return** it to DRAFT with a reason.<br>**(3) Verify** (`verify_grn`): locks GRN → PO → PO lines (in that order, so two verifiers on one PO wait for each other). Then:<br>• computes `compare()` per unit: remaining = max(ordered − previously received, 0); variance = received − remaining; over = max(variance, 0);<br>• if over > 0 for any unit, it requires `goods_receipts.approve_over_receipt` **and** a reason;<br>• adds the received quantities to `purchase_order_items.received_*`, freezes the comparison values on the line, and updates the PO status.<br>**(4) Reverse** a VERIFIED GRN (with a reason): its quantities come off the PO, and it becomes CANCELLED (reversed). The correct delivery is recorded as a new GRN (`corrects_grn_id`).<br>**(5) Cancel** a DRAFT or SUBMITTED GRN. |
| **5. User actions** | List (search, filters), New GRN (pick a receivable PO, then fill the lines), Edit, Submit, Return, Verify (with an over-receipt reason when needed), Reverse, Cancel; Verification tab |
| **6. Backend** | `routers/procurement.py` → `services/receiving.py`: `create_grn`, `update_grn`, `submit_grn`, `return_grn`, `verify_grn`, `reverse_grn`, `cancel_grn`, `compare` |
| **7. Database** | `goods_receipts`, `goods_receipt_items`, `purchase_order_items.received_*`, `purchase_orders.status` |
| **8. Rules** | The receiving time must have a timezone, can't be in the future, and can't be before the order date. Tare can't exceed gross. Each line needs crates > 0 or net kg > 0. Damaged ≤ received. A verified GRN can't be cancelled, only reversed. Verification is the **only** place PO received totals increase. **Nothing here creates batches, balances or ledger rows.** |
| **9. Output** | The verified lines appear in **Quality › Pending inspections** |
| **10. Benefit** | Measured weights and shortages/overages recorded with names and reasons |
| **11. Example** | GRN-2026-00051: 98 crates, GROSS_TARE, gross 2,205 kg, tare 245 kg (98 × 2.5) → net 1,960 kg. Variance: −2 crates, −40 kg (short). With 102 crates delivered instead, over = 2 crates, and verification would ask for a manager with over-receipt permission plus a reason. |
| **12. Permissions** | `goods_receipts.read`; `.manage` (create, edit, submit); `.verify` (verify, return, reverse); `.approve_over_receipt` |

**Why does receiving not create saleable stock?** Because the fruit isn't yet known to be good. A delivery of 1,960 kg may contain rotten fruit, and nobody knows the grade or where it will be stored. InvTrack separates **"arrived"** (GRN), **"classified"** (inspection → batches) and **"stored"** (putaway → stock). Only stored, accepted fruit is saleable. This keeps rejected or unsorted fruit from ever being promised to a customer.

### 2.8 Quality control: inspection and grading

| | |
|---|---|
| **1. Feature** | Inspecting verified deliveries and splitting them into grades |
| **2. Purpose** | Decide what is sellable (and at which grade) and what is rejected |
| **3. Problem solved** | Mixed-quality fruit sold as Grade A; rejected fruit slipping back into stock |
| **4. How it works** | **(1) Pending list:** `GET /quality/pending` lists lines of VERIFIED GRNs not yet closed.<br>**(2) Draft:** `POST /quality/inspections` → `create_inspection()` makes a DRAFT for one GRN line, with result lines (grade, crates, kg, rejection reason), observations, harvest date, **supplier best-before**, and whether it is the **final** inspection.<br>**(3) Complete:** `complete_inspection()` locks the inspection, then the GRN line, then re-checks that Σ classified (all completed inspections, accepted + rejected) ≤ received, for crates and kg separately.<br>**(4) Final inspection:** any unclassified remainder is stored as `unaccounted_*`, and a **variance reason is mandatory**.<br>**(5) Batches:** it creates **one batch per result line** (`_create_batch`):<br>• code `{WAREHOUSE}-SRV-{YYMMDD}-{NNNN}`, numbered per warehouse per day (`numbering.next_value`);<br>• `unassigned_*` = the classified quantity;<br>• estimated expiry from the shelf-life rule;<br>• rejection grades give `is_quarantine = true`.<br>**(6) Partial inspections** are allowed (several inspections per line until one is final). |
| **5. User actions** | Overview (KPIs plus oldest pending), Pending tab, All inspections, New inspection, Edit draft, Complete, Cancel |
| **6. Backend** | `routers/quality.py` → `services/quality.py`: `pending_lines`, `line_detail`, `summary`, `create_inspection`, `update_inspection`, `complete_inspection`, `cancel_inspection`, `resolve_shelf_life`, `estimated_expiry` |
| **7. Database** | `quality_inspections`, `inspection_results`, `batches`, `document_sequences` |
| **8. Rules** | Only lines of VERIFIED GRNs. Classified can never exceed received. Inactive grades are refused at completion. One batch per result (`batches.inspection_result_id` is UNIQUE, so a repeated submission can't duplicate batches). **Batches are not stock until put away.** |
| **9. Output** | New batches with status PENDING_PUTAWAY appear in Putaway |
| **10. Benefit** | Grade-accurate stock, rejections isolated, every batch traceable to its delivery |
| **11. Example** | GRN-2026-00051 line 1, final inspection:<br>• **Grade A:** 80 crates / 1,610 kg;<br>• **Grade B:** 15 crates / 300 kg;<br>• **Rejected:** 2 crates / 40 kg (reason "mould");<br>• **unaccounted:** 1 crate / 10 kg, reason "sorting loss".<br>It creates `LHR1-SRV-261204-0001`, `-0002` and `-0003` (quarantine). Supplier best-before is 28 Dec 2026; the estimated expiry for Grade A is 4 Dec + 21 days = 25 Dec 2026. |
| **12. Permissions** | `quality.read`; `quality.inspect` (create, edit, complete, cancel) |

### 2.9 Batches, barcode/QR labels and Scan Batch

| | |
|---|---|
| **1. Feature** | Batch list and detail, printable labels, scanner lookup |
| **2. Purpose** | Give every lot a scannable identity |
| **3. Problem solved** | Handwritten pallet tags; the wrong batch picked |
| **4. How it works** | `GET /batches` lists batches (status, quarantine, search). `GET /batches/{id}` shows full detail: inspection → GRN → PO → supplier, plus locations and the ledger.<br>**Labels:** `GET /batches/labels.pdf` makes a **100 × 60 mm** PDF label per copy, using **reportlab** with Code 128 and QR symbologies (`services/labels.py`). `GET /batches/{id}/barcode.svg` returns the barcode image.<br>**Label content:** the machine-readable part is **only the batch code** (no prices or user data).<br>**Scanning:** a USB scanner in keyboard mode "types" the code and Enter. `GET /batches/lookup?code=` normalises it (uppercase, strips whitespace and control characters) and finds the batch. |
| **5. User actions** | Search and filter, open detail, view trace, select batches → Print labels, Scan Batch page (type or scan) |
| **6. Backend** | `routers/quality.py` → `services/stock.py` (`list_batches`, `get_batch`, `batch_detail`, `lookup`, `normalize_code`), `services/labels.py` (`label_data`, `labels_pdf`, `barcode_svg`) |
| **7. Database** | `batches` (`status`: PENDING_PUTAWAY / PARTIALLY_PUT_AWAY / PUT_AWAY; `unassigned_*`; dates) |
| **8. Rules** | Batch codes match `^[A-Z0-9][A-Z0-9_-]{3,47}$`. A user sees a batch if they can access its receiving warehouse or any warehouse holding its stock (`stock.batch_visible_clause`). |
| **9. Output** | A PDF opened in the browser for printing; scan → batch detail |
| **10. Benefit** | Fast, error-free identification on the floor |
| **11. Example** | The label for `LHR1-SRV-261204-0001` shows Kinnow, Grade A, Bhalwal Citrus Farms, received 4 Dec, best-before 28 Dec, with a barcode and QR code |
| **12. Permissions** | `batches.read` (view, print, look up) |

### 2.10 Putaway (first stock-in)

| | |
|---|---|
| **1. Feature** | Placing inspected batches into bins (or quarantine areas) |
| **2. Purpose** | The moment fruit becomes stock, at a known location |
| **3. Problem solved** | Stock figures that don't say where the fruit is |
| **4. How it works** | `POST /putaways` → `inventory.putaway()`, in **one transaction**:<br>**(1)** lock the batch row;<br>**(2)** validate each destination: accepted batch → active **BIN**, quarantine batch → **QUARANTINE** area;<br>**(3)** check Σ lines ≤ `unassigned_*`;<br>**(4)** create `putaway_operations` + `putaway_lines`;<br>**(5)** per line, add to `inventory_balances` (upsert per batch+location) and append a ledger row, `PUTAWAY` (or `QUARANTINE_PLACEMENT`), with dedupe key `putaway_line:<id>`;<br>**(6)** reduce `unassigned_*` and set the batch status to PARTIALLY_PUT_AWAY or PUT_AWAY. |
| **5. User actions** | Putaway list (batches awaiting putaway) → open a batch → split across one or more locations → Confirm |
| **6. Backend** | `routers/quality.py` (`POST /putaways`) → `services/inventory.py`: `putaway`, `lock_batch`, `validate_destination`, `check_dimensions` |
| **7. Database** | `putaway_operations`, `putaway_lines`, `inventory_balances`, `inventory_movements`, `batches` |
| **8. Rules** | Can't put away more than was accepted. Quantities must match what the product tracks. Quarantine fruit can never enter a BIN (enforced in the service **and** by a database CHECK). A fully put-away batch can't be put away again. |
| **9. Output** | The balance appears in Stock Overview as **saleable** (BIN) or **quarantine** |
| **10. Benefit** | Exact location stock; rejected fruit physically and logically separated |
| **11. Example** | `…-0001` (80 crates / 1,610 kg): 50 crates / 1,005 kg → `Z1-R1-B1`, 30 crates / 605 kg → `Z1-R1-B2`. `…-0003` (2 crates / 40 kg) → `QA1`. |
| **12. Permissions** | `putaway.manage` (UI list needs `batches.read`) |

### 2.11 Stock views: Inventory dashboard, Stock overview, Stock by location, Quarantine, Movements

| | |
|---|---|
| **1. Feature** | Read-only views of balances, buckets and the ledger |
| **2. Purpose** | Answer "how much, of what, where, and why did it change?" |
| **3. Problem solved** | One unexplained number that mixes good, rejected and unsorted fruit |
| **4. How it works** | **`GET /inventory/dashboard`** (`inventory_views.dashboard`):<br>• one figure per **bucket**: saleable, quarantine, in transit, awaiting putaway, awaiting quarantine, pending inspection. Each comes from its own source and they are **never added together**;<br>• groupings by product, grade, warehouse and zone;<br>• **work queues**: transfers awaiting approval / to execute / in transit, adjustments and wastage awaiting approval / to apply, counts in progress or awaiting review.<br>**`GET /inventory/balances`** (`stock.list_balances`): non-zero balances, filterable by warehouse, product, grade and location. Choosing a zone or rack includes everything below it.<br>**`GET /inventory/locations`** (`inventory_views.location_stock`): every location of a warehouse with its stock (zones and racks roll up their children).<br>**`GET /inventory/movements`** (`stock.list_movements`): the ledger, newest first, with business-day date filters (Asia/Karachi). |
| **5. User actions** | Choose warehouse; filter by product, grade, location and dates; open product or batch drill-downs (`/inventory/products/:id`, `/inventory/batches/:id`); open "Full ledger" |
| **6. Backend** | `routers/inventory.py` → `services/inventory_views.py`, `services/stock.py` |
| **7. Database** | `inventory_balances`, `inventory_movements`, `batches`, `stock_transfers`, `goods_receipt_items` |
| **8. Rules** | Read-only: **there is no API to write the ledger directly.** A balance belongs to the warehouse of its **location** (after a transfer, stock may sit in a different warehouse from where the batch was received). |
| **9. Output** | Tables and KPI cards |
| **10. Benefit** | Managers see true saleable stock separately from problem stock |
| **11. Example** | LHR1 shows saleable 4,140.5 kg / 207 crates; quarantine 1,400 kg / 70 crates; pending inspection 6,800 kg / 340 crates. Three separate figures, never totalled. |
| **12. Permissions** | `inventory.read` |

### 2.12 Stock transfers

| | |
|---|---|
| **1. Feature** | Moving part of a batch between bins, zones, racks or warehouses, with approval |
| **2. Purpose** | Reorganise storage or move stock to another site, without losing traceability |
| **3. Problem solved** | Stock "disappearing" from one store and "appearing" in another without a record |
| **4. How it works** | **Same warehouse:** DRAFT → PENDING_APPROVAL → APPROVED → **Complete** (`transfers.complete` → `inventory.transfer_local`): TRANSFER_OUT and TRANSFER_IN in one transaction.<br>**Between warehouses:** APPROVED → **Dispatch** (`inventory.transfer_out`): stock leaves the source and is **in transit** (in no location, not saleable) → **Receive** (`inventory.transfer_in`) at the destination. The IN row links to the OUT row (`related_movement_id`).<br>**Other paths:** Reject (from pending); Cancel (draft, pending, approved). |
| **5. User actions** | New transfer (batch, source location, destination location, crates/kg, reason), Edit, Submit, Approve, Reject, Cancel, Complete, Dispatch, Receive |
| **6. Backend** | `routers/stock_ops.py` → `services/transfers.py` (`create`, `submit`, `approve`, `reject`, `cancel`, `complete`, `dispatch`, `receive`) → `services/inventory.py` |
| **7. Database** | `stock_transfers`, `inventory_balances`, `inventory_movements` |
| **8. Rules** | Source ≠ destination. **The batch never changes:** no new batch, same grade and dates. **Nobody approves their own request** (`stock_docs.check_not_own`, Super Admin excepted). Only **free** (unreserved) stock can move. Quarantine stock can only go to quarantine areas. An IN_TRANSIT transfer can't be cancelled. Company-wide total is unchanged. Dedupe keys `transfer:<id>:out` and `:in`. |
| **9. Output** | Balances move; the ledger shows the pair |
| **10. Benefit** | Full audit trail for internal movement and stock in transit |
| **11. Example** | Move 10 crates / 200 kg of `…-0001` from LHR1 `Z1-R1-B1` to KHI1 `Z1-R1-B4`. After Dispatch: LHR1 −10/−200, in transit +10/200. After Receive: KHI1 +10/200, in transit 0. |
| **12. Permissions** | `transfers.request`, `transfers.approve`, `transfers.complete`; cancel by the requester or an approver |

### 2.13 Stock adjustments

| | |
|---|---|
| **1. Feature** | Approved, signed corrections to one batch at one location |
| **2. Purpose** | Fix genuine discrepancies, without editing history |
| **3. Problem solved** | Silent stock edits that hide theft or mistakes |
| **4. How it works** | DRAFT → PENDING_APPROVAL → APPROVED → **Apply** (`adjustments.apply` → `apply_locked` → `inventory.apply_correction`). Applying posts ADJUSTMENT_INCREASE and/or ADJUSTMENT_DECREASE. Crates and kg are independent, so one adjustment can raise one and lower the other. The balance before and after is stored on the document. |
| **5. User actions** | New (batch, location, crates Δ, kg Δ, type, reason), Edit, Submit, Approve, Reject, Cancel, Apply |
| **6. Backend** | `services/adjustments.py`: `create`, `validate_target`, `submit`, `approve`, `reject`, `cancel`, `apply`, `create_from_count` |
| **7. Database** | `stock_adjustments`, `inventory_balances`, `inventory_movements` |
| **8. Rules** | Type is one of QUANTITY_CORRECTION, PHYSICAL_COUNT, DATA_ENTRY, OTHER. The reason must be at least 3 characters. The approver can't be the requester. The result can't be negative, and can't take reserved stock. Applied only once (dedupe key per adjustment). |
| **9. Output** | Balance corrected; a ledger row explains why |
| **10. Benefit** | Accountable corrections with two people involved |
| **11. Example** | A data-entry error put 605 kg instead of 600 kg in `Z1-R1-B2`. Adjustment −5 kg, type DATA_ENTRY, reason "putaway typo". The manager approves and applies it, writing an ADJUSTMENT_DECREASE row of −5 kg. |
| **12. Permissions** | `adjustments.request`, `.approve`, `.apply` |

### 2.14 Stock counts and reconciliation

| | |
|---|---|
| **1. Feature** | Physical (cycle) counts compared with system figures |
| **2. Purpose** | Regularly prove the system matches reality |
| **3. Problem solved** | Figures drift from reality and nobody notices |
| **4. How it works** | **(1) Create:** `create` snapshots `system_*` for every non-zero balance in scope (a warehouse, or a zone, rack, bin or quarantine area, including its children).<br>**(2) Count:** counters enter `physical_*`. **Counting never changes stock.**<br>**(3) Refresh:** re-snapshots, if stock moved during the count.<br>**(4) Submit** → a reviewer may **Return** it to OPEN.<br>**(5) Approve:** `approve` creates **one APPROVED adjustment per variance line** (`adjustments.create_from_count`). If the reviewer can apply adjustments (`apply=true`), they are applied immediately as **RECONCILIATION_INCREASE / DECREASE** rows.<br>**(6) Safety check:** each generated adjustment remembers the counted system quantity (`expected`). If the balance changed since, applying is refused with "changed since it was counted… Recount". |
| **5. User actions** | New count (scope), enter physical quantities per line, Refresh, Submit, Return, Approve (optionally apply), Cancel; review screen `/stock-counts/:id/review` |
| **6. Backend** | `services/stock_counts.py`: `create`, `refresh`, `record_lines`, `submit`, `return_count`, `approve`, `variance` |
| **7. Database** | `stock_counts`, `stock_count_lines`, `stock_adjustments` (`stock_count_line_id` UNIQUE), `inventory_movements` |
| **8. Rules** | Variance = physical − system. Approved once. Each line produces at most one adjustment. The approver is different from the counter. All or nothing. |
| **9. Output** | Corrected balances, with RECONCILIATION movements |
| **10. Benefit** | Regular, provable accuracy, without double corrections |
| **11. Example** | Count of bin `Z1-R1-B1`: system 50 crates / 1,005 kg, physical 49 crates / 985 kg, so variance −1 crate / −20 kg. On approval with apply, a RECONCILIATION_DECREASE row of −1 / −20 is posted and the balance becomes 49 / 985. |
| **12. Permissions** | `stock_counts.create`, `stock_counts.review` (plus `adjustments.apply` to apply immediately) |

### 2.15 Wastage

| | |
|---|---|
| **1. Feature** | Recording losses (spoilage, damage, handling loss) |
| **2. Purpose** | Remove lost stock with a reason, and measure loss rates |
| **3. Problem solved** | Rotten fruit stays "in stock"; losses are never analysed |
| **4. How it works** | Same lifecycle as adjustments. **Apply** → `inventory.apply_wastage` posts one **WASTAGE** row (dedupe key `wastage:<id>`) and lowers the balance. |
| **5. User actions** | New (batch, location, crates, kg, reason, description, occurred time), Edit, Submit, Approve, Reject, Cancel, Apply |
| **6. Backend** | `services/wastage.py` → `inventory.apply_wastage` |
| **7. Database** | `wastage_records`, `inventory_balances`, `inventory_movements` |
| **8. Rules** | Reason is one of SPOILAGE, PHYSICAL_DAMAGE, HANDLING_LOSS, QUALITY_DETERIORATION, OTHER. The description must be at least 3 characters. The approver can't be the reporter. Can't go below zero or take reserved stock. Allowed on saleable **or** quarantine stock. |
| **9. Output** | Lower balance; feeds the HIGH_WASTAGE alert and the Wastage report |
| **10. Benefit** | Losses are visible, approved and measurable |
| **11. Example** | 2 crates / 38 kg of `…-0001` in `Z1-R1-B2` found mouldy. The inspector records SPOILAGE, the manager approves and applies it, writing a WASTAGE row of −2 / −38. |
| **12. Permissions** | `wastage.record`, `.approve`, `.apply` |

### 2.16 Sales orders

| | |
|---|---|
| **1. Feature** | Customer orders with a confirmation step |
| **2. Purpose** | Record what each customer wants, separately from what is in stock |
| **3. Problem solved** | Orders silently changed to match availability; unauthorised orders |
| **4. How it works** | **(1) Create:** DRAFT with lines (product, optional grade, crates and/or kg, optional price).<br>**(2) Submit.**<br>**(3) Confirm:** by **someone other than the creator**. *Confirming does not reserve stock.*<br>**(4) Fulfilment status:** after confirmation the status is **derived** by `recompute_status` from reservations, picking and dispatches: CONFIRMED → PARTIALLY_RESERVED / RESERVED → PICKING → PARTIALLY_DISPATCHED → DISPATCHED. `orders.touch()` is called by allocation, picking and dispatch to refresh it.<br>**(5) Reopen:** submitted → draft.<br>**(6) Cancel** (before any dispatch): releases all reservations.<br>**(7) Short-close:** closes a partially dispatched order and releases the remainder. |
| **5. User actions** | Sales dashboard (pipeline counts, recent orders), list, New order, Edit, Submit, Reopen, Confirm, Cancel, Short-close, open Allocation |
| **6. Backend** | `routers/sales.py` → `services/sales_orders.py`: `create`, `update`, `submit`, `reopen`, `confirm`, `cancel`, `short_close`, `recompute_status`, `line_totals`, `summary` |
| **7. Database** | `sales_orders`, `sales_order_lines` |
| **8. Rules** | Customer, warehouse, products and grades must be active. **Rejected grades can't be sold.** Units must match what the product tracks. Requested delivery ≥ order date. Ordered quantities are never changed after submission. Cancelling needs `sales_orders.confirm`, or being the creator with edit rights while the order is DRAFT or SUBMITTED. Once anything is dispatched: short-close instead of cancel. |
| **9. Output** | A confirmed order is ready for allocation |
| **10. Benefit** | Clean separation of demand (orders) from supply (stock) |
| **11. Example** | SO-2026-00077, Fresh Mart Karachi, from LHR1: Kinnow Grade A, 40 crates / 800 kg. Entered by Hina (sales), confirmed by Sana (manager). |
| **12. Permissions** | `sales_orders.read`, `.create`, `.edit`, `.submit`, `.confirm` |

### 2.17 Stock availability, allocation (FEFO/FIFO) and reservations

| | |
|---|---|
| **1. Feature** | Checking sellable stock and reserving it for confirmed orders |
| **2. Purpose** | Promise only stock that exists, and ship the oldest-expiring first |
| **3. Problem solved** | Double-selling the same crates; fresh fruit shipped while older fruit rots |
| **4. How it works** | **Availability:** `GET /stock/availability` (`allocation.availability`) shows, for a product, grade and warehouse, the physical, reserved, available, expired, quarantine, in-transit and awaiting-putaway quantities, plus each balance in FEFO rank order with ineligibility reasons.<br>**Preview:** `GET /sales-orders/{id}/allocation-preview` shows the plan and reserves nothing.<br>**Allocate:** `POST /sales-orders/{id}/allocate` (`allocation.allocate`) walks the ranked candidates once. Per ordered unit (crates and kg independently) it takes min(still wanted, free) from each balance via `inventory.reserve_up_to` (under the batch → balance locks). It creates `stock_reservations` rows, raises `inventory_balances.reserved_*`, and reports any **shortage**.<br>**Release:** `POST /reservations/{id}/release` gives stock back (`inventory.release`).<br>**No ledger row:** reserving and releasing write no ledger row, because physical stock doesn't change. |
| **5. User actions** | Availability page (product, grade, warehouse selectors); order → Allocation details → Preview → Allocate; Reservations list → Release |
| **6. Backend** | `services/allocation.py`: `candidates`, `availability`, `preview`, `allocate`, `release`, `release_part`, `release_all`; `services/inventory.py`: `reserve_up_to`, `release` |
| **7. Database** | `stock_reservations` (`allocation_basis`, `allocation_date`, `allocation_rank`), `inventory_balances.reserved_*` |
| **8. Rules** | Eligible: same product; requested grade (any grade if the line has none); the order's warehouse; non-quarantine; active BIN (with an active zone and rack); free > 0; **supplier best-before not passed**. A passed **estimate** is still allocatable but flagged. Database CHECK: 0 ≤ reserved ≤ on hand. |
| **9. Output** | Order becomes RESERVED or PARTIALLY_RESERVED; the stock shows as reserved, not available |
| **10. Benefit** | No overselling; less expiry loss |
| **11. Example** | See section 4.1 for a worked FEFO example |
| **12. Permissions** | `stock.availability` (view, preview), `stock.allocate`, `reservations.release` |

### 2.18 Picking (scan-verified)

| | |
|---|---|
| **1. Feature** | Picking tasks generated from reservations, with barcode verification and exceptions |
| **2. Purpose** | Make sure the right batch and quantity is physically collected |
| **3. Problem solved** | Wrong batch loaded; shortages discovered at the truck |
| **4. How it works** | **(1) Generate:** `POST /sales-orders/{id}/picking-tasks` (`picking.generate`): one task, one line per reservation not yet on a task, sorted by location.<br>**(2) Assign** a picker (`/pickers` lists eligible users).<br>**(3) Start** the task.<br>**(4) Scan:** per line, `scan` checks the scanned code equals the line's batch. A mismatch is recorded and needs an exception; it is never silently substituted.<br>**(5) Pick:** records picked crates and kg. It requires a matching scan and can't exceed what is reserved.<br>**(6) Exception:** report SHORTAGE, DAMAGED, LOCATION_DISCREPANCY or WRONG_BATCH (notes ≥ 3 characters). A supervisor **resolves** it with RELEASE_SHORTFALL (gives back the unpicked part of the reservation), REPICK (clears the scan) or ACCEPT_AS_IS.<br>**(7) Complete** → PICKED or PARTIALLY_PICKED.<br>**No stock moves:** picking moves no stock. There is no staging location; the stock stays reserved in its bin until dispatch. |
| **5. User actions** | Task list, task detail, Assign, Start, Scan screen (`/picking/:id/scan`), enter picked qty, Report exception, Complete, Cancel; Exceptions tab → Resolve |
| **6. Backend** | `routers/sales.py` → `services/picking.py`: `generate`, `pickers`, `assign`, `start`, `scan`, `pick`, `report_exception`, `resolve`, `complete`, `cancel` |
| **7. Database** | `picking_tasks`, `picking_task_lines` (`scanned_code`, `picked_*`, `dispatched_*`), `picking_exceptions`, `stock_reservations` |
| **8. Rules** | Only the assigned picker or a supervisor works on a task. Start before picking. Scan before picking. Can't pick more than reserved. An open exception blocks the line. |
| **9. Output** | Picked quantities become available to put on a dispatch |
| **10. Benefit** | Barcode proof of the right fruit |
| **11. Example** | Line 1: bin `Z1-R2-B1`, batch `LHR1-SRV-261201-0004`, 20 crates / 400 kg. Bilal scans the label (match) and enters 20 / 400. On line 3 he finds only 8 of 10 crates, reports a SHORTAGE, and the supervisor chooses RELEASE_SHORTFALL. |
| **12. Permissions** | `picking.read`, `.assign`, `.complete`, `.exceptions` |

### 2.19 Dispatch

| | |
|---|---|
| **1. Feature** | Loading picked stock onto a vehicle and deducting it |
| **2. Purpose** | The one moment customer stock leaves the books |
| **3. Problem solved** | Stock deducted before it actually leaves, or never deducted at all |
| **4. How it works** | **(1) Create:** `POST /dispatches` (`dispatch.create`) builds a DRAFT from **picked, not yet dispatched** quantities (`GET /sales-orders/{id}/dispatchable`), with vehicle, driver and reference.<br>**(2) Ready.**<br>**(3) Confirm** (`dispatch.confirm`): per line, `inventory.dispatch` posts a **DISPATCH** row (dedupe key `dispatch_line:<id>`) consuming the order's reservation. It updates `picking_task_lines.dispatched_*` and the reservation status (PARTIALLY_CONSUMED / CONSUMED), then `orders.touch()` re-derives the order status. **All in one transaction.**<br>**(4) Cancel** (draft or ready). |
| **5. User actions** | New dispatch (choose order, quantities, vehicle, driver), Mark ready, Confirm, Cancel |
| **6. Backend** | `services/dispatch.py`: `dispatchable`, `create`, `ready`, `confirm`, `cancel` → `services/inventory.py` `dispatch` → `_post` |
| **7. Database** | `dispatches`, `dispatch_lines` (`movement_id` UNIQUE), `inventory_movements`, `inventory_balances`, `stock_reservations`, `picking_task_lines` |
| **8. Rules** | Only picked quantities. Each line dispatched once. An order can have several dispatches (partial dispatch). A failure leaves no partial deduction. |
| **9. Output** | Stock reduced; order PARTIALLY_DISPATCHED or DISPATCHED; appears in traceability |
| **10. Benefit** | Exact, auditable outbound record |
| **11. Example** | DS-2026-00016 for SO-2026-00077, truck LEB-1234. Confirm writes three DISPATCH rows (−20/−400, −10/−200, −10/−200). |
| **12. Permissions** | `dispatch.create` (create, ready), `dispatch.confirm` |

### 2.20 Customer traceability

| | |
|---|---|
| **1. Feature** | Forward traceability: batch → customers, and back to the supplier |
| **2. Purpose** | Answer "who received fruit from this batch?" and "where did this delivery come from?" |
| **3. Problem solved** | Recalls and complaints that can't be investigated |
| **4. How it works** | `GET /traceability` (`traceability.search`) lists dispatched batch quantities with their full chain. `GET /traceability/batches/{id}` (`batch_trace`) gives one batch's chain. **Every link is a stored foreign key** (dispatch line → batch, reservation and order line; batch → supplier, PO, GRN, inspection). **Nothing is inferred.** Only DISPATCHED dispatches count as deliveries. |
| **5. User actions** | Search by batch, customer, order or supplier; open batch trace |
| **6. Backend** | `services/traceability.py` |
| **7. Database** | `dispatch_lines`, `dispatches`, `sales_orders`, `customers`, `batches`, `quality_inspections`, `goods_receipts`, `purchase_orders`, `suppliers` |
| **8. Rules** | Warehouse-scoped |
| **9. Output** | Chain: Supplier → PO → GRN → inspection → batch → warehouse → SO → dispatch → customer |
| **10. Benefit** | Recall in minutes; supplier accountability |
| **11. Example** | Batch `…-0001` → Fresh Mart Karachi (DS-2026-00016, 10 crates) and Metro Lahore (DS-2026-00019, 30 crates) ← GRN-2026-00051 ← PO-2026-00042 ← Bhalwal Citrus Farms |
| **12. Permissions** | `traceability.read` |

### 2.21 Dashboard, analytics and expiry monitoring

Explained in detail in **section 5**. Backend: `services/analytics.py` (read-only), `GET /dashboard/summary|inventory|movements|aging|expiry` (`dashboard.read`), `GET /analytics/expiry|valuation` (`analytics.read`).

### 2.22 Alerts and alert rules

| | |
|---|---|
| **1. Feature** | Automatic warnings from configurable rules |
| **2. Purpose** | Tell managers about problems before they become losses |
| **3. Problem solved** | Expiring stock or stuck documents noticed too late |
| **4. How it works** | **(1) Evaluate:** `alert_engine.evaluate()` runs every rule type (section 5.4). It is serialised by a PostgreSQL advisory lock. It runs on demand (`POST /alerts/evaluate`), automatically when the last run is older than `alert_auto_evaluate_minutes` (5) and someone asks with `only_if_stale`, or from the CLI `evaluate-alerts`.<br>**(2) Conditions:** each condition is keyed by (type, entity, condition key):<br>• a new condition **raises** an alert;<br>• an existing one **refreshes** it;<br>• a cleared one is **auto-resolved**.<br>**(3) Lifecycle:** ACTIVE → ACKNOWLEDGED → RESOLVED, or DISMISSED (not allowed for CRITICAL). A manually resolved alert whose problem still exists is raised again. |
| **5. User actions** | Alerts list (filters), open alert, Acknowledge, Resolve (note), Dismiss (reason), Re-evaluate; Rules page: edit threshold, severity, enabled; add a warehouse- or product-specific override; delete an override |
| **6. Backend** | `services/alerts.py`, `services/alert_engine.py` (`collect`, `expiry_conditions`, `stock_level_conditions`, `wastage_conditions`, `workflow_conditions`, `apply`, `evaluate`) |
| **7. Database** | `alert_rules`, `alerts`, `alert_events` (append-only history), `alert_evaluations` |
| **8. Rules** | The most specific enabled rule wins: product+warehouse > product > warehouse > global. A disabled specific rule switches the alert off for that scope. Global rules can be disabled but not deleted. |
| **9. Output** | Alerts in the dashboard and the Alerts page (in-app only; no email or SMS) |
| **10. Benefit** | Proactive management |
| **11. Example** | Batch `…-0001` best-before 28 Dec. On 25 Dec the EXPIRING rule (3 days, HIGH) raises "Batch … expires in 3 days". When the batch is fully dispatched, the alert auto-resolves. |
| **12. Permissions** | `alerts.read`, `.manage` (acknowledge, resolve), `.dismiss`, `.configure` |

### 2.23 Reports (CSV and PDF)

| | |
|---|---|
| **1. Feature** | 11 operational reports with filters and exports |
| **2. Purpose** | Standard printable or exportable records for management and audits |
| **3. Problem solved** | Manual spreadsheets copied from screens |
| **4. How it works** | `GET /reports` gives the catalogue; `GET /reports/{key}` runs **one aggregated SQL query** with generic filters, search, sort, totals and paging; `GET /reports/{key}/export?format=csv\|pdf` runs **the same query**, so the export contains exactly what is on screen (up to 10,000 rows, `report_export_max_rows`). PDFs are made with reportlab. Reports are warehouse-scoped. |
| **5. User actions** | Pick a report, filter, sort, search, Export CSV, Export PDF |
| **6. Backend** | `services/reports.py`: `catalog`, `run`, `export_rows`, `to_csv`, `to_pdf` |
| **7. Database** | Read-only over the operational tables |
| **8. Rules** | Viewing needs `reports.read`; exporting needs `reports.export` |
| **9. Output** | Table on screen, or a file download |
| **10. Benefit** | Consistent, reproducible numbers |
| **11. Example** | Wastage report for LHR1, November → PDF for the monthly review |
| **12. Permissions** | `reports.read`, `reports.export` |

The 11 reports (`reports.py`): `inventory` (stock buckets per warehouse, product and grade), `movements` (ledger), `aging`, `expiry`, `wastage` (applied records), `procurement` (ordered vs received per PO), `receiving` (GRNs with crates and net kg), `quality` (accepted vs rejected), `sales` (ordered vs dispatched), `dispatch` (confirmed dispatch lines, batch-level), `warehouse-stock` (every non-zero balance by location).

### 2.24 Offline work, Sync Center and devices

Explained in detail in **section 6**. Backend: `services/sync.py`, `services/sync_pull.py`; routes `/sync/devices`, `/sync/pull`, `/sync/push`, `/sync/status`, `/sync/history`, `/sync/conflicts`, `/devices`. Permissions: `offline.use`, `sync.review`, `devices.manage`.

---

## 3. The complete lifecycle, stage by stage

```mermaid
flowchart LR
  S[Supplier] --> PO[PO draft] --> A{Approval} --> R[Receiving / GRN draft]
  R --> V[GRN verify] --> QC[QC inspection] --> G[Grading]
  G --> B[Batches + labels] --> P[Putaway]
  P -->|accepted| ST[(Saleable stock)]
  P -->|rejected| QZ[(Quarantine)]
  ST --> RES[Reservation FEFO] --> PK[Picking] --> D[Dispatch] --> T[Traceability]
```

Running example: 340 crates of Kinnow from Bhalwal Citrus Farms into LHR1 (see section 1).

| # | Stage | What enters | What is recorded | Validations | Database changes | What happens next |
|---|---|---|---|---|---|---|
| 1 | **Supplier** | Supplier master record | Name, code, contact, active flag | Unique code; only active suppliers can be used | `suppliers` row, audit row | Can appear on a PO |
| 2 | **Purchase order** | Supplier, warehouse, expected date, lines (product, grade, crates, kg, unit price) | PO-2026-00042 in DRAFT | Active supplier, products and grades; units the product tracks; positive quantities | `purchase_orders`, `purchase_order_items` | Submit → PENDING_APPROVAL |
| 3 | **Approval** | Submitted PO | Approver, time | **Approver ≠ creator** (`check_not_own`); optimistic version | Status APPROVED; audit | Goods can be received against it |
| 4 | **Receiving** | Truck arrives; gate details; crate-level weighings | GRN-2026-00051 DRAFT: crates, gross, tare and net kg per line | Approved PO in the same warehouse; no over-receipt beyond tolerance (NOT VERIFIED: exact tolerance rule, see 2.7) | `goods_receipts`, `goods_receipt_items` | Submit → verification |
| 5 | **GRN verification** | Submitted GRN | Verified by, time, comparison against the PO | `receiving.compare` ordered vs received; status checks | GRN VERIFIED; PO PARTIALLY_RECEIVED or RECEIVED; **no stock rows** | Lines wait for QC (they count in the "pending inspection" bucket) |
| 6 | **QC inspection** | Verified GRN line | Inspection: samples, defects, decision | Only verified lines; one completion per line | `quality_inspections` | Grading at completion |
| 7 | **Grading** | Inspection result | Accepted crates/kg per grade, rejected crates/kg | Accepted + rejected must match what was received | Inspection COMPLETED | Batches are created |
| 8 | **Batch** | Each accepted grade portion, plus the rejected portion | `LHR1-SRV-261204-0001/0002/0003`, received date, supplier best-before or estimated expiry (`resolve_shelf_life`) | Unique batch code; dates computed, never edited later | `batches` (accepted, or quarantine for rejected stock) | Labels; awaiting putaway |
| 9 | **Labels** | Batch | Printable label with barcode (`labels.py`) | Batch exists and is visible to the user | Read-only, no stock change | Crates are labelled and scanned at putaway and picking |
| 10 | **Putaway** | Batch quantity not yet placed | Location per portion | Active BIN; accepted stock only to normal bins, rejected only to quarantine areas; cannot place more than is unplaced | **First ledger rows:** PUTAWAY or QUARANTINE_PLACEMENT; `inventory_balances` created or increased | Accepted stock becomes **saleable** |
| 11 | **Stock** | Balances | Bucket figures | Never negative (DB CHECK + service checks) | — | Can be reserved, moved, counted, wasted |
| 12 | **Reservation** | Confirmed SO-2026-00077 | `stock_reservations` per batch, FEFO rank | Eligibility rules (2.17); `reserved ≤ on hand` | `reserved_*` on balances; **no ledger row** | Picking task |
| 13 | **Picking** | Reservations | Scans, picked quantities, exceptions | Scan must match batch; picked ≤ reserved | `picking_task_lines`; **no stock change** | Dispatch |
| 14 | **Dispatch** | Picked quantities | DS-2026-00016, vehicle, driver | Picked and not yet dispatched; once per line | **DISPATCH ledger rows**; balances and reservations reduced | Order status DISPATCHED |
| 15 | **Traceability** | Confirmed dispatch lines | Nothing new: it reads stored links | Warehouse scope | None (read-only) | Recall and complaint answers |

### 3.1 Why receiving does not increase saleable stock

1. **The fruit isn't sellable yet.** At GRN time nobody has checked the quality. Part of the load may be rejected.
2. **There is no grade yet.** Orders ask for a grade (for example Grade A). Received lines have no grade until QC.
3. **There is no location yet.** Stock in InvTrack always belongs to a location. Fruit standing on the dock is in no bin.
4. **So it shows in separate buckets:** *pending inspection* (verified, not inspected), then *awaiting putaway* / *awaiting quarantine* (inspected, not placed). Each bucket is shown on its own and never added to saleable stock.
5. **Stock enters the ledger only at putaway.** The PUTAWAY row is the first moment the stock exists in a bin. This is why the dashboard's "Received (GRN)" series is marked "not yet stock" (section 5).

---

## 4. Inventory logic with numbers

### 4.1 FEFO with FIFO fallback

`allocation.candidates` ranks eligible balances:
1. by **effective expiry**: the supplier best-before, otherwise the estimated expiry, earliest first (FEFO);
2. batches without any date come after dated ones, oldest received date first (FIFO);
3. ties are broken in a fixed order, so the result is repeatable.

**Example.** Kinnow Grade A in LHR1. Order: **40 crates / 800 kg**.

| Batch | Best-before (supplier) | Estimated expiry | On hand | Already reserved | Free | Rank |
|---|---|---|---|---|---|---|
| P | 20 Dec | — | 30 cr / 600 kg | 10 cr / 200 kg | 20 cr / 400 kg | 1 |
| R | — | 24 Dec | 10 cr / 200 kg | 0 | 10 cr / 200 kg | 2 |
| Q | 28 Dec | — | 50 cr / 1,000 kg | 0 | 50 cr / 1,000 kg | 3 |
| S | — | — | 40 cr / 800 kg | 0 | 40 cr / 800 kg | 4 (FIFO) |

Allocation walks the ranking once, and takes min(still wanted, free) from each:
- **P:** 20 cr / 400 kg (still wanted: 20 / 400);
- **R:** 10 cr / 200 kg (still wanted: 10 / 200);
- **Q:** 10 cr / 200 kg (still wanted: 0).
- **S** is not touched.

Three `stock_reservations` rows are written, with ranks 1, 2 and 3. Crates and kg are filled **independently**. If a batch's average crate weight differs, the kg count may run out at a different batch than the crate count.

**Expiry rules.** If P's best-before had passed, P would be **ineligible** (expired). If R's *estimate* had passed, R would still be allocated but flagged "estimate passed".

### 4.2 Batches, crates, gross / tare / net

| Quantity | Meaning | Example |
|---|---|---|
| Crates | Integer count | 340 |
| Gross kg | Weighed with crates | 7,480 kg |
| Tare kg | Empty crate weight | 680 kg (340 × 2 kg) |
| **Net kg** | Gross − tare: the fruit | **6,800 kg** |

Only **net kg** is stored as stock. Kg is **measured, never derived** from the crate count: 340 crates × 20 kg would be "6,800", but if the real net weight is 6,790 kg, the system keeps 6,790. Each batch carries its own crates and kg, and every balance and ledger row has both.

### 4.3 Buckets (never summed)

From `stock.stock_summary` / `analytics.summary`:

| Bucket | Definition | Example |
|---|---|---|
| Saleable | Accepted, non-quarantine, in bins, supplier best-before not passed (**includes reserved**) | 207 cr / 4,140.5 kg |
| Reserved | Part of saleable held for orders | 40 cr / 800 kg |
| **Available** | Saleable − reserved | 167 cr / 3,340.5 kg |
| Expired | Accepted, in bins, past supplier best-before | 0 |
| Quarantine | Rejected stock in quarantine areas | 70 cr / 1,400 kg |
| Pending putaway / pending quarantine | Inspected, not yet placed | — |
| Pending inspection | Verified GRN lines not yet inspected | 340 cr / 6,800 kg |
| In transit | Inter-warehouse transfers dispatched, not received | 10 cr / 200 kg |

The buckets describe different states and some overlap (reserved ⊂ saleable), so adding them up gives a meaningless number.

### 4.4 The ledger

`inventory_movements` is append-only (database triggers block UPDATE and DELETE). Every row stores:
- `crates_delta` and `kg_delta`;
- `balance_after_*`;
- the movement type;
- a source document reference;
- a unique `dedupe_key`.

Example for batch `…-0001` in bin `Z1-R1-B1`:

| # | Type | Δ crates | Δ kg | Balance after | Source |
|---|---|---|---|---|---|
| 1 | PUTAWAY | +50 | +1,005 | 50 / 1,005 | putaway |
| 2 | TRANSFER_OUT | −10 | −200 | 40 / 805 | transfer:…:out |
| 3 | WASTAGE | −2 | −38 | 38 / 767 | wastage:… |
| 4 | DISPATCH | −20 | −400 | 18 / 367 | dispatch_line:… |

The rule: the **current balance = the last row's balance after = the sum of all deltas**. Balances are a cached copy, updated in the same transaction (`inventory._post`).

### 4.5 Adjustment, transfer, count and wastage, numerically

| Operation | Before | Document | Ledger row(s) | After |
|---|---|---|---|---|
| Adjustment (data entry fix) | 30 / 605 | 0 cr, −5 kg, approved by another user | ADJUSTMENT_DECREASE 0 / −5 | 30 / 600 |
| Transfer LHR1 → KHI1 | LHR1 40 / 805; KHI1 0 | 10 / 200, approved | Dispatch: TRANSFER_OUT −10/−200 (in transit 10/200). Receive: TRANSFER_IN +10/+200 at KHI1 | LHR1 30 / 605; KHI1 10 / 200; in transit 0 |
| Count | system 50 / 1,005 | physical 49 / 985 | RECONCILIATION_DECREASE −1 / −20 | 49 / 985 |
| Wastage | 38 / 767 | SPOILAGE 2 / 38 | WASTAGE −2 / −38 | 36 / 729 |

### 4.6 Negative-stock and reserved-stock prevention

Two layers, at the database and in the services:
- **Database CHECK constraints** on `inventory_balances`: on hand ≥ 0 and 0 ≤ reserved ≤ on hand.
- **Service checks in `inventory._post`** and its callers, before writing. Examples:
  - **Wasting 40 crates when 36 are on hand:** refused (422, "insufficient stock"). Nothing is written.
  - **Adjusting −30 crates when 36 are on hand and 10 are reserved:** refused. Only 26 are free, and adjustments and wastage can't take reserved stock.
  - **Dispatch:** consumes **only** its own order's reservation.

### 4.7 Concurrency: two people, the last 10 crates

The setup:
- batch Q has 10 free crates;
- two sales managers allocate two different orders at the same moment.

What happens:
1. **Locking.** Each request locks **the batch row first, then the balance row** (`SELECT … FOR UPDATE`, always in the same order, so no deadlocks).
2. **First request.** It gets the locks, reserves the 10 crates and commits.
3. **Second request.** It waits, then reads 0 free crates and allocates from the next batch, or reports a shortage.

Separately:
- **Optimistic version:** document edits carry a version number. A stale edit gets 409 "changed by someone else".
- **Concurrency tests:** `test_inventory_concurrency.py`, `test_sales_concurrency.py`, `test_stock_ops_concurrency.py`, `test_receiving_concurrency.py` and `test_sync_concurrency.py` cover this. *They were not re-run while writing this guide.*

---

## 5. KPIs, charts, alerts and reports: what each number really means

All figures come from `services/analytics.py`, are read-only and use SQL aggregation. Business dates use Asia/Karachi. Crates and kg are always separate sums.

### 5.1 Dashboard KPIs (`GET /dashboard/summary` → `analytics.summary`)

| KPI (API field) | Real calculation | Data | Decision it supports | Does **NOT** represent |
|---|---|---|---|---|
| `stock.saleable` | Σ accepted non-quarantine balances in bins, supplier best-before not passed | `inventory_balances` + `batches` | How much we can sell | Free stock (it includes reserved); freshness (batches past their *estimate* still count; audit M3) |
| `stock.reserved` | Σ `reserved_*` on those balances | balances | How much is promised | Picked or dispatched quantities |
| `stock.available` | saleable − reserved | derived | What sales can still promise | Stock in transit, awaiting putaway or quarantine |
| `stock.expired` | Accepted stock in bins past supplier best-before | balances + batches | What must be disposed of or reviewed | Batches past their estimated expiry only |
| `stock.quarantine` | Balances in quarantine areas | balances | Rejected stock to return or dispose of | Expired stock |
| `stock.pending_putaway` / `pending_quarantine` / `pending_inspection` / `in_transit` | Separate buckets (4.3) | GRN items, batches, transfers | Work backlog | Stock in bins |
| `batches.active` | Distinct batches with any balance **including quarantine** | balances | Batch count | Sellable batches only (M9) |
| `batches.expired` | Distinct non-quarantine batches past supplier best-before | balances | Disposal workload | — |
| `batches.estimate_passed` | No supplier date, estimate passed | balances | Quality check needed | Expired (they remain allocatable) |
| `batches.expiring_soon` | Effective expiry within today … today + N, where N = the **EXPIRING rule's** `threshold_days` (default 3; 0 if the rule is off) | batches | Sell these first | A fixed "3 days" (M15) |
| `documents.active_purchase_orders` | POs APPROVED or PARTIALLY_RECEIVED | `purchase_orders` | Expected deliveries | Drafts or POs awaiting approval (M10) |
| `documents.pending_grns` | GRNs DRAFT or SUBMITTED | `goods_receipts` | Verification backlog | — |
| `documents.active_sales_orders` | SOs SUBMITTED … PARTIALLY_DISPATCHED | `sales_orders` | Open demand | Delivered or cancelled orders |
| `documents.pending_reservations` / `reserved_qty` | Count of ACTIVE or PARTIALLY_CONSUMED **reservation rows**; quantity = reserved − consumed − released | `stock_reservations` | Outstanding commitments | Number of orders (M12) |
| `documents.pending_dispatches` | Dispatches DRAFT or READY | `dispatches` | Loading backlog | Picked-not-dispatched quantity (M13) |
| `documents.picked_not_dispatched` | Σ (picked − dispatched) on non-cancelled picking lines | `picking_task_lines` | Stock waiting at the dock | Dispatch documents |
| `flows.put_away` | \|Σ deltas\| of PUTAWAY **+ QUARANTINE_PLACEMENT** in the period | ledger | Inbound throughput | Saleable stock-in only (M4) |
| `flows.dispatched` | \|Σ\| DISPATCH in the period | ledger | Outbound throughput | Orders delivered |
| `flows.wastage` | \|Σ\| WASTAGE in the period | ledger | Loss control | A rate (see HIGH_WASTAGE) |
| `alerts_open` | Count of ACTIVE + ACKNOWLEDGED alerts by severity | `alerts` | Triage | Resolved history |

The default period is the last 30 days (`DEFAULT_DAYS = 30`).

### 5.2 Charts and analytics

| Chart / endpoint | Calculation | Does NOT represent |
|---|---|---|
| **Stock distribution** (`/dashboard/inventory` → `distribution`) | Saleable, expired and quarantine per product, grade, warehouse or zone, sorted by total kg | Stock awaiting putaway or in transit |
| **Movement trend** (`/dashboard/movements` → `movements`) | Per day, week or month (Karachi). Categories: put away = PUTAWAY + QUARANTINE_PLACEMENT; transferred = TRANSFER_OUT only; adjusted in/out = ADJUSTMENT_* + RECONCILIATION_*; wastage; dispatched. "Received" = net kg of verified GRNs | "Received" is **not stock** (M6), and it is omitted when a grade or batch-status filter is set (M7). Transfers are counted once, at the source (M8) |
| **Aging** (`/dashboard/aging` → `aging`) | Business days since `received_date`: buckets 0–3, 4–7, 8–14, 15–30, 30+, split into saleable / expired / quarantine | Expiry: age is independent of best-before. The batch count can repeat across kinds (code comment) |
| **Expiry monitor** (`/dashboard/expiry`, `/analytics/expiry` → `expiry`) | Non-quarantine batches with stock, classed EXPIRED (supplier best-before < today), ESTIMATE_PASSED, NO_DATE, WITHIN_1/3/7/15, SAFE (based on the effective date) | It never changes any date. Quarantine is excluded |
| **Valuation** (`/analytics/valuation` → `valuation`) | On-hand accepted stock (including reserved and expired) × PO unit price, rolled up by product, grade and warehouse | Batches with no PO price (excluded and counted). Market value. Currency (there is no currency field; M17) |

### 5.3 Alert rules (defaults seeded by the phase 6 migration)

| Rule | Default severity | On? | Default threshold | Real condition (`alert_engine`) |
|---|---|---|---|---|
| EXPIRING | HIGH | Yes | 3 days | Batch with stock reaches its effective expiry within N days |
| EXPIRED | CRITICAL | Yes | — | Batch with stock past its supplier best-before |
| LOW_STOCK | HIGH | **No** | none (set per product) | Available (non-quarantine, not expired, minus reserved) per warehouse and product below kg or crate threshold |
| OVERSTOCK | LOW | **No** | none | Saleable above threshold |
| HIGH_WASTAGE | HIGH | Yes | 30 days, 5 % | Applied WASTAGE kg ÷ (PUTAWAY + QUARANTINE_PLACEMENT kg) over the trailing N days, per warehouse, > P % |
| PENDING_QC | MEDIUM | Yes | 24 h | Verified GRN line not inspected |
| PENDING_PUTAWAY | MEDIUM | Yes | 12 h | Inspected batch not fully put away |
| DELAYED_PO | MEDIUM | Yes | 0 days | Approved PO past its expected date |
| PENDING_GRN_VERIFICATION | MEDIUM | Yes | 24 h | Submitted GRN not verified |
| SO_DELAYED | HIGH | Yes | 0 days | Confirmed SO not fully dispatched after its requested delivery date |
| PICKING_EXCEPTION | HIGH | Yes | 0 h | Picking exception open |
| PENDING_DISPATCH | MEDIUM | Yes | 24 h | Picked stock or a READY dispatch waiting |

**Worked HIGH_WASTAGE example.** Over 30 days, 9,600 kg was put away and 600 kg wasted, so 6.25 % > 5 %: an alert is raised.

What it does NOT represent:
- **Not an exact loss rate:** the period's wastage may come from stock received before the window.
- **Not delivered by email or SMS:** alerts are in-app only.

### 5.4 Reports

The 11 reports are listed in 2.23. Each is one SQL query, and the screen and export share it. Totals are computed over the filtered rows. The exact columns of each report: see `REPORTS` in `services/reports.py`; they are not repeated here.

---

## 6. Offline work and synchronisation

```mermaid
sequenceDiagram
  participant U as User (offline page)
  participant DB as IndexedDB (Dexie)
  participant E as Sync engine
  participant API as /sync/push
  participant S as Existing services
  U->>DB: enqueue intention (client UUID, seq, depends_on)
  E->>API: when online: batch of PENDING items
  API->>S: per item, ONE transaction: auth → device → permission → warehouse → dependency → service
  S-->>API: ok / DomainError
  API-->>E: ACCEPTED | REJECTED | CONFLICT | BLOCKED
  E->>DB: update outbox status
```

| Aspect | Implementation | Verified from |
|---|---|---|
| **What works offline** | Recording the 7 operation types: `grn.record`, `inspection.record`, `putaway.record`, `picking.scan`, `picking.pick`, `picking.exception`, `dispatch.record` | `sync.HANDLERS` (source) |
| **What is cached** | Products, grades, the user's warehouses and locations, open batches, balances (a snapshot "as of"; stale after 15 minutes), approved POs, verified lines awaiting QC, the user's picking tasks, picked lines awaiting dispatch | `docs/architecture.md` §8 + `sync_pull.py`. The 15-minute figure is from the docs and bundle (**frontend source missing**) |
| **IndexedDB** | `invtrack-user-{id}` (cache, outbox, sync log); `invtrack-device` (device id and code, offline batch counter, last user profile) | Dexie schema in `frontend/dist` bundle |
| **Service worker** | Caches the app shell only, never `/api` responses | `frontend/dist/sw.js`, `sw-sync.js` |
| **Transactions** | Each operation is processed in its own DB transaction, with an idempotency record and an audit row tagged `request_id = sync:{id}` | `sync._process` (source) |
| **Duplicates** | The client UUID is the operation id. Replaying the same id with the same payload returns the stored result (`replayed=true`); a different payload under the same id is refused | `sync._hash`, `push` |
| **Ordering / dependencies** | `depends_on` lists parent operations (e.g. putaway depends on the inspection). If the parent isn't accepted yet → **BLOCKED** | `sync.py` |
| **Conflicts** | `classify` maps errors: permission → REJECTED; batch code collision, stale reference, invalid location, reservation changed, batch unavailable (expired or quarantine), insufficient stock (putaway or pick), invalid state → **CONFLICT**. **Every failed `dispatch.record` becomes a CONFLICT** for supervisor review | `sync.classify` |
| **Supervisor review** | `/sync/conflicts`: the supervisor records a decision; **the review never replays the operation automatically** | `sync.py` |
| **Limits** | Server: max 50 operations per push (`schemas/sync.py`). Client: 25 per call, 30 s timer, backoff, FAILED after 8 tries: from `architecture.md`, **NOT VERIFIED in source** (frontend source missing) | — |
| **Offline batch codes** | Devices issue collision-free codes from their own counter; the server validates them (`check_offline_codes`). A collision becomes a CONFLICT | `quality`, `sync` |
| **Needs internet** | Sign-in, registering a device, all approvals (PO, SO, transfers, adjustments, wastage, counts), allocation, creating picking tasks, reports, alerts, master data, user admin | Not in `HANDLERS`, so online-only |
| **Security** | Every replayed operation re-checks the *current* user permissions, an active registered device and warehouse scope. Signing out deletes the user's cache. IndexedDB is **not encrypted** | `sync.py`, architecture §8 |

---

## 7. Security

| Control | Implementation | Source |
|---|---|---|
| **Passwords** | Argon2id (argon2-cffi, RFC 9106 low-memory parameters). Minimum 10 characters (`password_min_length`) plus a policy check | `core/security.py`, `core/config.py` |
| **Account lockout** | 5 failed attempts (`login_max_failed_attempts`) → locked for 15 minutes | `config.py`, `services/auth.py` |
| **Access token** | JWT HS256, 15 minutes (`access_token_minutes`), carries the session family id; kept in page memory only | `security.py` |
| **Refresh token** | 14 days, HttpOnly cookie, stored **hashed**. Rotated on every refresh. Reusing a rotated token outside a short grace window **revokes the whole family** (theft detection) | `services/auth.py` |
| **RBAC** | Permissions per route (`require(P.X)` dependencies); roles are sets of permissions, editable by admins | `api/deps.py`, `core/permissions.py` |
| **Warehouse access** | Users are assigned warehouses (or "all"). Queries are filtered (`scoped`), and writes check access | `services/context.py` (Actor), analytics `scoped` |
| **Segregation of duties** | `check_not_own`: approvers of POs, SOs, transfers, adjustments, wastage and counts must differ from the requester (the Super Admin exception applies where coded) | `services/stock_docs.py`, procurement, sales |
| **Audit** | `audit.record` in the same transaction as every write: who, what, before and after, request id. Audit rows are read-only through the API | `services/audit.py` |
| **Idempotency** | Every write needs an `Idempotency-Key`. The request is fingerprinted (SHA-256 of method, path and canonical body). Same key and body → the stored response is replayed (`Idempotent-Replay: true`); different body → 422; different user → 409 | `services/idempotency.py` |
| **Rate limiting** | Login 30/min and refresh 60/min per client address, sliding window **in process memory** (per worker; add a proxy limit in production) | `core/ratelimit.py` |
| **Validation** | Pydantic schemas (lengths, ranges, enums) + service-level business rules + DB CHECK / UNIQUE / FK constraints + ledger triggers | `schemas/`, `models/`, migrations |
| **Error hygiene** | Unhandled errors → `{"detail": "Internal server error", "request_id"}`, no stack traces; CORS allow-list | `core/middleware.py`, `main.py` |

---

## 8. Technologies

| Technology | Role in InvTrack | Where |
|---|---|---|
| **React 19** | UI components and pages | `frontend/dist` (source missing) |
| **TypeScript** | Typed frontend code | (source missing; per docs) |
| **Vite 8** | Dev server and production build; proxies `/api` in development | `frontend/vite.config.*`, `dist` |
| **Tailwind CSS v4 + shadcn/ui** | Styling, theme tokens, UI primitives | bundle CSS |
| **TanStack Query** | Server-state caching and refetching | bundle |
| **Recharts** | Dashboard and analytics charts | bundle |
| **Dexie / IndexedDB** | Offline cache, outbox, device identity | bundle Dexie schema |
| **PWA (vite-plugin-pwa / Workbox)** | Installable app; caches the app shell | `dist/sw.js`, `manifest.webmanifest` |
| **Python 3.12 + FastAPI** | HTTP API, dependency injection, OpenAPI | `backend/app` |
| **Pydantic** | Request and response validation, settings | `schemas/`, `core/config.py` |
| **SQLAlchemy 2** | ORM and SQL expression building | `models/`, `services/` |
| **Alembic** | Versioned schema migrations, including the seeded roles and alert rules | `backend/alembic/versions` |
| **PostgreSQL 17** | Single source of truth; constraints, triggers, row locks, advisory locks | Docker Compose service `db` |
| **Docker Compose** | Runs the complete local stack: `db`, `migrate`, `api`, `web` | `docker-compose.yml` |
| **psycopg 3** | PostgreSQL driver | `db/session.py` |
| **Argon2 (argon2-cffi), PyJWT** | Password hashing, tokens | `core/security.py` |
| **ReportLab** | PDF report export | `services/reports.py` `to_pdf` |
| **pytest** | 28 test modules, including concurrency tests | `backend/tests` |

---

## 9. Honest status and limitations

| Category | Items |
|---|---|
| **Implemented and covered by tests in the repo** | Auth and lockout, users and roles, master data, warehouses, PO, GRN, QC, batches and labels, putaway, ledger, transfers, adjustments, wastage, counts, sales, allocation, picking, dispatch, insight, sync, idempotency, concurrency (see the `backend/tests` file names). **The tests were not re-run while this guide was written.** |
| **Needs manual verification** | Every frontend behaviour: screens, buttons and dialogs were confirmed only against the **Nov 27 production build** and the live app, **not against source code**. Barcode scanner hardware (keyboard-wedge). Label printing on a real printer. PWA install and Background Sync on target tablets. |
| **Partial** | Alerts are in-app only. Valuation depends on PO prices and has no currency field. The movement chart omits "Received" with some filters. Several dashboard labels can mislead (audit M1–M17). |
| **Planned (Phase 9, not implemented)** | UI/UX restructure (decisions D1–D5 in `docs/PHASE_9_UI_UX_AUDIT.md`). **Blocked:** the frontend source (`frontend/src`) is missing from the workspace. |
| **Known limitations** | Rate limiting is per process. IndexedDB is not encrypted. Offline mode is for temporary outages, not independent operation; two offline devices can conflict. There is no staging location during picking. A count refused because stock changed must be recounted. There is no supplier or customer portal, and no ERP or accounting integration (NOT VERIFIED that none is intended; none exists in source). |
| **Needs external configuration** | `backend/.env`: `DATABASE_URL`, `JWT_SECRET`, `CORS_ORIGINS`, cookie security. A managed PostgreSQL server for production (locally, Docker Compose provides the database). A reverse proxy with HTTPS and a rate limit. Scheduling `python -m app.cli evaluate-alerts` (cron) if alerts must refresh without users. Printer and scanner setup. |

---

## 10. Suggested client demonstration (about 45 minutes)

Prepare two users with different roles (for example a warehouse operator and a manager), so segregation of duties can be shown live.

| # | Step | What to show | Message for the client |
|---|---|---|---|
| 1 | Sign in as manager; open the Dashboard | Separate buckets, alerts | "Saleable stock is never mixed with quarantine or unchecked fruit" |
| 2 | Create PO-… for 340 crates of Kinnow; try to approve it yourself | The refusal | Segregation of duties |
| 3 | Approve as a second user | Status APPROVED | Two-person control |
| 4 | Receive the truck: GRN with gross, tare and net; verify | The dashboard: pending inspection rises, saleable unchanged | "Receiving is not stock" |
| 5 | QC: 270 Grade A, 70 rejected | Batches created with dates | Quality decides what becomes stock |
| 6 | Print and scan a label | Barcode lookup | Traceable crates |
| 7 | Putaway: accepted to bins, rejected to quarantine | The ledger's first rows; saleable rises | Location-level accuracy |
| 8 | Sales order 40 crates; confirm with the second user; allocate | FEFO picks the earliest-expiring batch | Less spoilage, no overselling |
| 9 | Picking: scan a wrong label, then the right one | Mismatch blocked | Right fruit, every time |
| 10 | Dispatch and confirm | DISPATCH rows, order DISPATCHED | Stock leaves only when the truck leaves |
| 11 | Traceability on the batch | Customer ← … ← supplier chain | Recall in minutes |
| 12 | Wastage 2 crates, approve, apply; open the alerts | The ledger, HIGH_WASTAGE logic | Losses are visible |
| 13 | Cycle count with a variance; approve | RECONCILIATION row | Provable accuracy |
| 14 | Go offline (DevTools → offline); record a putaway; reconnect | Outbox → Synchronized; then a forced conflict | Works through Wi-Fi drops, safely |
| 15 | Reports: export wastage PDF and inventory CSV | The same numbers as on screen | Audit-ready |
| 16 | Audit log | Who did what, when | Accountability |

**Before the demo:** test steps 6 (printer and scanner) and 14 (offline) on the actual demo device. Both are marked "needs manual verification" above.
