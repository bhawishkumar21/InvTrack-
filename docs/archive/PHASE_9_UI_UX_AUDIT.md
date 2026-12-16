# Phase 9: UI/UX Audit and Information Architecture Redesign

**Status:** audit and proposal only. Nothing has been implemented. Implementation waits for approval.
**Version audited:** 0.9.0 (release candidate), production build of 27 Nov 2026.
**Audit date:** 4 Dec 2026.
**Revision 2 (5 Dec 2026):**
- Decisions D1–D5 are resolved (sections 4.3 and 5.5).
- Settings is split into *Master data* and *Alert configuration* (section 4.2).
- The dashboard no longer has a "Total inventory" tile (section 5).
- New section 5.6 lists every label and metric that could misrepresent the business logic. It is based on the backend's actual calculations in `app/services/analytics.py` and `app/schemas/insight.py`.

## Summary

InvTrack's UI is functionally complete and technically sound: it uses one component library (shadcn/ui), shows loading, empty and error states, has visible keyboard focus, and works at tablet width without horizontal scrolling. The overload comes from four habits repeated on almost every page, not from any single bad screen:

1. **Everything is shown at once.** The dashboard has 25 cards and 15 KPI tiles. The Inventory Dashboard has 13 cards and 5 tables. The sidebar has 51 links in 9 groups and is 2.6 screens tall.
2. **Colour is spent on values that need no attention.** Zero quantities are printed in red, document numbers are orange, and two different movement types share the same chart colour.
3. **The same element is styled several ways.** KPI tiles, table headers and the order of kg and crates differ from page to page.
4. **Sub-views are separate sidebar links.** "PO Approvals", "Pending Inspections", "Picking Exceptions" and similar entries are filtered views of a list, not separate places.

A fifth issue came out of checking the backend: **some labels say more than the number means.** For example:
- "Put away" also counts rejected stock placed in quarantine.
- "Active batches" includes quarantined batches.
- "Not expired" ignores batches whose *estimated* expiry has passed.

Section 5.6 lists 17 such cases with corrected wording. None of them needs a calculation change.

The proposal regroups the 51 links into the 8 requested groups. Sub-views become tabs inside their page, which brings the sidebar down to 21–36 rows depending on role. **Every route stays at its current URL**, and every permission check stays as it is. Section 9 splits the work into 7 stages, each small enough to review and test on its own.

> **Blocker before implementation: the frontend source code is missing.** `frontend/src/` and `frontend/public/` do not exist on this machine, and they are not in the Recycle Bin. Only the built output (`frontend/dist/`), `node_modules` and the config files remain, so `npm run dev`, `npm run check` and the Vitest suite cannot run. This audit was done against the built bundle and the running app (see Method). **Stage 0 of the plan is to restore the source** from git, a backup or another machine. Nothing in Stages 1–7 can start without it.

## Method and limits

| Evidence | How it was gathered |
|---|---|
| Routes and navigation | Extracted from the production bundle (`dist/assets/index-*.js`): the router tree, the sidebar config with each item's permission, and the generated routes |
| Screens | The production build was served with `vite preview` against the live API and the development database. Every route was opened as a Super Admin and screenshotted at 1440×900 (desktop), 820×1180 (tablet) and 390×844 (phone) |
| DOM metrics | For each page: counts of cards, tables, buttons, badges and words, font-size combinations, border radii, horizontal overflow, unlabelled inputs, heading structure and landmarks |
| Accessibility | WCAG contrast computed from the theme's colour values. Keyboard tab order and focus rings sampled. Landmarks and headings inspected |
| Role-based navigation | Each role's permissions were read from the database and matched against the sidebar config to count the links each role sees |
| Data available to a new dashboard | The backend's OpenAPI schema (159 paths), read only |
| Chart colours | The dataviz palette validator, run against the current and the proposed series colours, in light and dark mode |

**Limits:**
- Component and file names come from the bundle and from [architecture.md](../architecture.md) section 4. They are not checked against the source, because the source is missing.
- Screens were checked with the development database (tens of documents). Pages with hundreds of rows were not seen.
- Screen-reader behaviour was inspected in the DOM only. No screen reader was run.
- Some detail pages, dialogs and form error states were sampled, not opened exhaustively.

Screenshots referenced below are in [phase-9-audit/](phase-9-audit/).

---

## 1. Current UI architecture

### 1.1 Stack and structure

React 19, Vite 8, Tailwind CSS v4, shadcn/ui on Radix, TanStack Query, React Router, Recharts (loaded only on chart pages), Dexie for offline storage, and Sonner for toasts. The Geist Variable font is bundled.

Expected source layout, from [architecture.md](../architecture.md) section 4 and the bundle's chunk names:

| Area | Location (expected) | Notes |
|---|---|---|
| Routes | `src/app/router.tsx` | Explicit route trees per module, plus routes generated from the sidebar config for master data, administration and offline pages |
| Sidebar config | `src/app/navigation.ts` | 9 groups and 51 items. Each item has `title`, `path`, `icon`, `phase`, `description` and an optional `permission` |
| Shell | `src/app/layout/` (`AppLayout`, `AppSidebar`) | shadcn `Sidebar`: collapsible on desktop, a `Sheet` drawer below 768 px |
| Shared components | `src/components/` | `PageHeader`, `BackendStatus`, `ModulePlaceholder`, `NotFoundPage`, `components/offline/*`, `components/insight/common.tsx` |
| UI primitives | `src/components/ui/` | Generated shadcn components: button, card, table, tabs, select, sheet, dialog, badge, skeleton, switch, tooltip, sidebar |
| Feature pages | `src/features/*` | Lazy-loaded chunks such as `po-list`, `grn-form`, `inspection`, `batches`, `putaway`, `stock`, `transfers`, `orders`, `picking`, `dispatch`, `analytics`, `alerts`, `sync-center`, `work` (offline) |
| Theme tokens | `src/styles/globals.css` | Light and dark tokens: navy sidebar, orange primary, five chart colours |

### 1.2 Shell

- **Sidebar.** Navy, 256 px wide, with group labels in uppercase. The footer reads "v0.9.0 · Phase 8".
- **Top bar.** It holds, in order:
  - the sidebar toggle;
  - a breadcrumb showing *group / page*;
  - a "Connected" pill;
  - a sync icon button;
  - a theme toggle;
  - the account menu (Change password, Sign out).
- **Page pattern.** A header with a title, a description sentence and actions, then cards containing filters, KPI tiles, tables or charts.
- **Notifications.** Sonner toasts appear at the top right. A "Ready to work offline" success toast appears on every app load.
- **Access control in the UI.**
  - Sidebar items are hidden when the user lacks the item's permission.
  - Pages show "No access." or a read-only notice when the user lacks permission.
  - The API enforces every permission regardless of the UI.

### 1.3 What already works well (keep it)

- **One component library**, used throughout. There are no stray custom widgets.
- **Clear states.** Loading, empty states ("Nothing here", with an explanation) and errors with a Retry button.
- **Visible focus rings** on almost every control that was sampled.
- **Labelled forms.** Most form fields are properly labelled, including the Phase 8 offline-form fixes.
- **No sideways scrolling** at 820 px (tablet) on any page.
- **Dark theme** is complete, and the charts respond to it.
- **Honest business copy.** For example, "Creating a PO does not change inventory" and "These are separate buckets and are never added together". It is correct and important, just too visible (see 3.1, P3).

---

## 2. Complete route inventory

There are **90 routes**: 51 have a sidebar link, 36 are detail, form or sub-view routes reached from a page, and 3 are system routes. The "Proposed home" column refers to the structure in section 4. **No route is removed or renamed.**

### 2.1 Routes with a sidebar link (51)

| # | Path | Current label | Current group | Permission to see the link | Proposed home |
|---|---|---|---|---|---|
| 1 | `/` | Dashboard | Overview | (any signed-in user) | Overview › Dashboard |
| 2 | `/scan` | Scan Batch | Overview | `batches.read` | Operations › Scan batch, plus a scan button in the top bar |
| 3 | `/purchase-orders` | Purchase Orders | Inbound | `purchase_orders.read` | Procurement › Purchase orders |
| 4 | `/purchase-orders/approvals` | PO Approvals | Inbound | `purchase_orders.approve` | Tab "Awaiting approval" in Purchase orders |
| 5 | `/receiving` | Goods Receiving | Inbound | `goods_receipts.read` | Procurement › Goods receiving |
| 6 | `/receiving/verification` | Receiving Verification | Inbound | `goods_receipts.verify` | Tab "Awaiting verification" in Goods receiving |
| 7 | `/quality` | Quality Control | Inbound | `quality.read` | Warehouse › Quality control |
| 8 | `/quality/pending` | Pending Inspections | Inbound | `quality.read` | Tab "Pending" in Quality control |
| 9 | `/batches` | Batches | Inbound | `batches.read` | Warehouse › Batches |
| 10 | `/inventory` | Inventory Dashboard | Inventory | `inventory.read` | Warehouse › Stock (Summary tab) |
| 11 | `/inventory/overview` | Stock Overview | Inventory | `inventory.read` | Tab "Balances" in Stock |
| 12 | `/inventory/locations` | Stock by Location | Inventory | `inventory.read` | Tab "By location" in Stock |
| 13 | `/putaway` | Putaway | Inventory | `batches.read` | Warehouse › Putaway |
| 14 | `/inventory/quarantine` | Quarantine | Inventory | `inventory.read` | Tab "Quarantine" in Stock |
| 15 | `/movements` | Movements | Inventory | `inventory.read` | Warehouse › Movements |
| 16 | `/transfers` | Transfers | Stock Control | `inventory.read` | Warehouse › Stock control › Transfers |
| 17 | `/adjustments` | Adjustments | Stock Control | `inventory.read` | Warehouse › Stock control › Adjustments |
| 18 | `/stock-counts` | Stock Counts | Stock Control | `inventory.read` | Warehouse › Stock control › Stock counts |
| 19 | `/wastage` | Wastage | Stock Control | `inventory.read` | Warehouse › Stock control › Wastage |
| 20 | `/sales` | Sales Dashboard | Outbound | `sales_orders.read` | Sales & Dispatch › Sales overview |
| 21 | `/sales-orders` | Sales Orders | Outbound | `sales_orders.read` | Sales & Dispatch › Sales orders |
| 22 | `/availability` | Stock Availability | Outbound | `stock.availability` | Sales & Dispatch › Stock availability |
| 23 | `/reservations` | Reservations | Outbound | `sales_orders.read` | Sales & Dispatch › Reservations |
| 24 | `/picking` | Picking | Outbound | `picking.read` | Sales & Dispatch › Picking |
| 25 | `/picking/exceptions` | Picking Exceptions | Outbound | `picking.read` | Tab "Exceptions" in Picking |
| 26 | `/dispatches` | Dispatch | Outbound | `sales_orders.read` | Sales & Dispatch › Dispatch |
| 27 | `/traceability` | Traceability | Outbound | `traceability.read` | Insights › Traceability |
| 28 | `/analytics` | Analytics | Insight | `analytics.read` | Insights › Analytics |
| 29 | `/expiry` | Expiry Monitoring | Insight | `analytics.read` | Insights › Expiry monitoring |
| 30 | `/alerts` | Alerts | Insight | `alerts.read` | Overview › Alerts (with an unread count) |
| 31 | `/alerts/rules` | Alert Rules | Insight | `alerts.read` | Settings › Alert configuration › Alert rules, also a link from Alerts |
| 32 | `/reports` | Reports | Insight | `reports.read` | Insights › Reports |
| 33 | `/sync` | Sync Center | Offline Work | `offline.use` | Operations › Sync center |
| 34 | `/offline/data` | Offline Data | Offline Work | `offline.use` | Operations › Offline work › Offline data |
| 35 | `/offline/receiving` | Offline Receiving | Offline Work | `goods_receipts.manage` | Operations › Offline work › Receiving |
| 36 | `/offline/inspection` | Offline Inspection | Offline Work | `quality.inspect` | Operations › Offline work › Inspection |
| 37 | `/offline/putaway` | Offline Putaway | Offline Work | `putaway.manage` | Operations › Offline work › Putaway |
| 38 | `/offline/picking` | Offline Picking | Offline Work | `picking.complete` | Operations › Offline work › Picking |
| 39 | `/offline/dispatch` | Offline Dispatch | Offline Work | `dispatch.confirm` | Operations › Offline work › Dispatch |
| 40 | `/products` | Products | Master Data | `products.read` | Settings › Master data › Products |
| 41 | `/grades` | Product Grades | Master Data | `grades.read` | Settings › Master data › Product grades |
| 42 | `/shelf-life` | Shelf Life | Master Data | `shelf_life.read` | Settings › Master data › Shelf life |
| 43 | `/crate-types` | Crate Types | Master Data | `crate_types.read` | Settings › Master data › Crate types |
| 44 | `/suppliers` | Suppliers | Master Data | `suppliers.read` | Settings › Master data › Suppliers |
| 45 | `/customers` | Customers | Master Data | `customers.read` | Settings › Master data › Customers |
| 46 | `/warehouses` | Warehouses | Master Data | `warehouses.read` | Settings › Master data › Warehouses |
| 47 | `/locations` | Locations | Master Data | `locations.read` | Settings › Master data › Locations |
| 48 | `/users` | Users | Administration | `users.read` | Administration › Users |
| 49 | `/roles` | Roles & Permissions | Administration | `roles.read` | Administration › Roles & permissions |
| 50 | `/audit` | Audit Log | Administration | `audit.read` | Administration › Audit log |
| 51 | `/devices` | Devices | Administration | `devices.manage` | Administration › Devices |

### 2.2 Detail, form and sub-view routes (36)

These have no sidebar link. In the new structure each one belongs to its parent's sidebar item: that item is highlighted, and the breadcrumb shows *Group › Parent › Document*.

| Parent | Routes |
|---|---|
| Purchase orders | `/purchase-orders/new`, `/:id`, `/:id/edit` |
| Goods receiving | `/receiving/new`, `/:id`, `/:id/edit` |
| Quality control | `/quality/inspections` (not in the sidebar today; becomes the "All inspections" tab), `/quality/inspections/new`, `/inspections/:id`, `/inspections/:id/edit` |
| Batches | `/batches/labels` (becomes the "Labels" tab), `/batches/:id`, `/batches/:id/trace` |
| Putaway | `/putaway/:batchId` |
| Stock | `/inventory/products/:productId`, `/inventory/batches/:id` |
| Transfers | `/transfers/new`, `/:id`, `/:id/edit` |
| Adjustments | `/adjustments/new`, `/:id` |
| Stock counts | `/stock-counts/:id`, `/:id/review` |
| Wastage | `/wastage/new`, `/:id` |
| Sales orders | `/sales-orders/new`, `/:id`, `/:id/edit`, `/:id/confirm`, `/:id/allocation` |
| Picking | `/picking/:id`, `/picking/:id/scan` |
| Dispatch | `/dispatches/new`, `/dispatches/:id` |
| Traceability | `/traceability/batches/:id` |
| Alerts | `/alerts/:id` |
| Reports | `/reports/:key` (11 report keys) |

### 2.3 System routes (3)

`/login` (sign-in), the authenticated layout guard (no path of its own), and `*` (Not found).

### 2.4 Sidebar links per role today

These counts come from the roles' permissions in the database matched against the sidebar config:

| Role | Links today | Rows in the proposed sidebar |
|---|---|---|
| Super Admin / Admin | 51 | 36 |
| Warehouse Manager | 45 | 32 |
| Warehouse Staff | 36 | 26 |
| Quality Inspector | 30 | 22 |
| Sales Staff | 28 | 21 |

The reduction comes only from turning sub-views into tabs and nesting the stock-control and offline pages. No role loses access to any page.

---

## 3. Problems identified

### 3.1 Problems that repeat across pages

These patterns account for most of the overload. Fixing them once, in shared components, fixes most pages.

| ID | Problem | Evidence | Severity |
|---|---|---|---|
| P1 | **The sidebar is too long to scan.** It has 51 links in 9 groups and is 2,064 px tall in an 802 px viewport. On a phone, Picking and the offline pages sit below about 30 other links. | Sidebar scroll height. [mobile-drawer.png](phase-9-audit/mobile-drawer.png) | High |
| P2 | **The startup toast covers the top bar and page actions.** "Ready to work offline" appears on every app load, top right, over the connection pill, theme toggle, account menu and the page's primary button (e.g. "New purchase order", "Back"). In automated testing it intercepted clicks on the theme toggle until it closed. | [desktop-purchase-orders.png](phase-9-audit/desktop-purchase-orders.png), [mobile-dashboard.png](phase-9-audit/mobile-dashboard.png) | High |
| P3 | **Explanations are always on screen.** Every page has a one- or two-line description, and many cards add another rule sentence (e.g. "Internal transfers are shown separately…", "Days since received…", "These are separate buckets…"). The text is correct but competes with the data on every visit. | Dashboard 571 words, Inventory 720, Analytics 969, Movements 1,167 | Medium |
| P4 | **Red is used for zero values.** "Expired 0.000 kg", "Expired batches 0", "Open picking exceptions 0" and "Accepted / rejected today 0.000 kg" are red, so users learn to ignore red. | [desktop-dashboard.png](phase-9-audit/desktop-dashboard.png), [desktop-availability.png](phase-9-audit/desktop-availability.png) | High |
| P5 | **Document links are orange.** PO, SO and batch numbers use the brand orange. It reads as a warning, it is only 3.1:1 contrast on white, and it competes with the primary buttons. | Sales and dashboard tables | Medium |
| P6 | **KPI tiles have three different styles.** The dashboard uses sentence-case labels and a sub-line. Quality uses uppercase labels with an icon. Sync Center uses a value-only tile. The tiles also differ in height and padding. | Dashboard, Quality, Sync screenshots | Medium |
| P7 | **Table headers have three different styles.** UPPERCASE with sort icons (PO list, Batches, Quality); sentence case (dashboard, Inventory); and raw lowercase field names ("product", "grade", "warehouse", "storage zone" in Inventory and Analytics). | Screenshots | Medium |
| P8 | **kg and crates appear in different orders.** The dashboard shows *kg over crates*. The PO list, Inventory and Batches show *crates over kg*. Users compare the wrong line. | Screenshots | Medium |
| P9 | **Too many type sizes.** Up to 12 font-size/weight combinations on one page, including 11, 12, 12.8, 13, 14, 16, 18, 20 and 24 px. | Dashboard and Quality metrics | Low |
| P10 | **Filter bars crowd out the data.** The PO list's date range is clipped at 1440 px. The Batches status filter is truncated ("Accepted & quarantir"). On a phone, 5–6 filter rows push the table below the first screen. The dashboard's first filter has no visible placeholder (an empty box). | [desktop-purchase-orders.png](phase-9-audit/desktop-purchase-orders.png), [desktop-batches.png](phase-9-audit/desktop-batches.png), [mobile-purchase-orders.png](phase-9-audit/mobile-purchase-orders.png) | Medium |
| P11 | **Page titles don't match the sidebar.** The sidebar says "Inventory Dashboard" but the page says "Inventory". "Dashboard" vs "Operations dashboard". "Sales Dashboard" vs "Sales". On detail pages the breadcrumb stops at the list ("Sales Orders"), not the document ("SO-2026-00016"). | Heading metrics | Low |
| P12 | **Internal phase labels are shown to users.** "v0.9.0 · Phase 8" sits in the sidebar footer, and each nav item carries a `phase` field. Phases are project history, not something users need. | Sidebar | Low |
| P13 | **Chart colours repeat and change meaning.** The movement chart has 7 series but the theme has only 5 chart colours, so "Dispatched" and "Put away" are the same orange. "Wastage" uses the error red. "Saleable" is navy in one chart and orange in another. Two of the current light-mode chart colours fail the palette validator: one reads as grey, one is too light. | [desktop-analytics.png](phase-9-audit/desktop-analytics.png), [desktop-dashboard.png](phase-9-audit/desktop-dashboard.png) | Medium |
| P14 | **Status is repeated in the same row.** Batches shows "Quarantine · not saleable" under the code *and* "In quarantine" in the Status column. | [desktop-batches.png](phase-9-audit/desktop-batches.png) | Low |
| P15 | **Two status controls in the top bar.** A "Connected" pill and a separate sync icon both report connectivity and sync. On a phone the pill shrinks to an unlabelled icon. | Top bar | Low |

### 3.2 Page by page

The Load column shows cards / tables / words at 1440 px. The page problems refer to the IDs in 3.1 where they apply.

| Page | Load | Problems | Proposed change |
|---|---|---|---|
| **Dashboard** `/` | 25 / 2 / 571 | 15 KPI tiles in two rows of 7–8, many showing 0. Five filters apply to some widgets but not others. Two charts and the aging chart cover the same stock from three angles. An 8-row warehouse comparison table. A system status card. Alerts, recent POs and recent SOs. P2, P3, P4, P13. | Full redesign (section 5) |
| **Scan batch** `/scan` | 1 / 0 / 40 | Fine. Hard to reach: it is a tool, not a destination. | Add a scan button to the top bar; keep the page |
| **Purchase orders** | 1 / 1 / 224 | The filter bar overflows (date range clipped). The "Received" progress bar is orange even at 100%. P5, P7, P8, P10. | Status tabs (All / Awaiting approval); filters on one row with a "More filters" popover; neutral progress bar; green at 100% |
| **PO approvals** | 1 / 0 / 38 | A separate page for a filter of the PO list. | Becomes a tab, with a count badge |
| **Goods receiving** and **Verification** | 1 / 1 / 252 | Same issues as POs. | Tabs: All / Awaiting verification |
| **PO, GRN and SO forms** | 2 / 0 / 269 | The PO line editor puts 8 fields in two rows per line. The page actions sit at the top, far from where the user finishes. | Sticky footer with the actions; line table with an expandable row for notes and price |
| **Quality control** | 5 / 1 / 283 | Uppercase KPI style (P6). "Pending inspections" appears as a top button *and* a sidebar link *and* a separate page. | Tabs: Overview / Pending / All inspections |
| **Batches** | 1 / 1 / 572 | 9 columns. Status repeated (P14). Truncated filter. "Print labels" button looks disabled until rows are selected, with no explanation. | Drop the duplicate pill; widen the filter; add a "Select batches to print" hint |
| **Inventory dashboard** `/inventory` | 13 / 5 / 720 | 6 tiles, 4 breakdown tables (product, grade, warehouse, zone), work queues and recent movements on one page. The zone table repeats the warehouse table row for row in single-zone warehouses. Raw lowercase headers (P7). | Becomes the "Summary" tab of Stock: 6 tiles, work queues and recent movements; breakdowns move behind a "Group by" switch |
| **Stock overview**, **By location**, **Quarantine** | 2 / 2 / 547 | Three sidebar links for three views of the same balances. | Tabs inside Stock |
| **Putaway** | 1 / 1 / 60 | Fine. | Keep |
| **Movements** | 1 / 1 / 1,167 | Long ledger with 5 filters; dense but legitimate. | Apply the shared table and filter patterns |
| **Transfers, Adjustments, Counts, Wastage** | 1 / 1 / ~70–105 | Each has a list, filters and "New". Consistent with each other but not with the PO list. | Nest under "Stock control" in the sidebar; shared list pattern |
| **Sales overview** `/sales` | 9 / 1 / 160 | 8 tiles, all 0, with "Open picking exceptions 0" in red (P4). The recent-orders table repeats the Sales orders list. | Keep the pipeline tiles, hide zero emphasis, link each tile to its filtered list |
| **Sales orders** and detail | 1 / 1 / 335 | The detail page is good (lines, reservations, history). The breadcrumb stops at the list (P11). The Back button is covered by the toast (P2). | Breadcrumb shows the SO number |
| **Stock availability** | 9 / 0 / 137 | Opens on a product and warehouse with no stock, so the first view is seven zero tiles and an empty table. Expired and Quarantine zeros are red. | Default to the user's warehouse and its first product with stock; neutral zeros |
| **Reservations, Picking, Picking exceptions, Dispatch** | 1 / 0–1 / 35–343 | Fine individually. Exceptions is a separate sidebar link. | Picking gets Tasks / Exceptions tabs |
| **Traceability** | 1 / 1 / 698 | A search-led tool placed under "Outbound". | Move to Insights |
| **Analytics** | 8 / 6 / 969 | Movement chart, totals, 4 breakdown tables (repeats the Inventory page) and valuation, all on one page. The valuation shows "0.00" with a warning because PO lines have no price. P13. | Tabs: Movements / Distribution / Valuation |
| **Expiry monitoring** | 2 / 1 / 508 | 18 buttons; acceptable. | Shared patterns |
| **Alerts**, **Alert rules** | 1 / 1 / 235–359 | Rules is a separate sidebar link next to Alerts. | Alerts moves to Overview with a count; Rules moves to Settings › Alert configuration, with a "Configure rules" link on the Alerts page |
| **Reports** | 11 / 0 / 158 | Clear card grid. Each card repeats "Dates: …". | Keep; make the date basis a small tag |
| **Sync center** | 13 / 0 / 199 | 10 KPI tiles, 6 of them 0. Device registration form. Cache card. Two tab rows (4 tabs above 8 status filters). On a phone, the tiles fill 3 screens and the page scrolls sideways. | 4 tiles (Waiting, Needs review, Failed, Last sync); the rest become filter-chip counts |
| **Offline data / receiving / inspection / putaway / picking / dispatch** | 1 / 0 / ~75 | On an unregistered device all six pages show the same "Register this device" card. That is six sidebar links to one gate. | Nested under Operations › Offline work; registration lives in Sync center, and the other pages link to it |
| **Products, Grades, Shelf life, Crate types, Suppliers, Customers, Warehouses, Locations** | 1 / 1 / ~85–140 | Consistent master-data tables. "Master Data" is the most-scrolled group, yet rarely used day to day. | Settings › Master data, collapsed by default. The PO and SO forms get a "Manage suppliers" / "Manage customers" link next to the picker, for users with the manage permission. |
| **Users** | 1 / 1 / 317 | 34 buttons on one page; the table is the longest master-data list (41 users). | Row action menu (⋯) when a row has more than 2 actions |
| **Roles & permissions** | 2 / 0 / 496 | 70 checkboxes in one 2,900 px column, with the permission code shown under every label. | Collapsible sections per group; codes shown on hover |
| **Audit log, Devices** | 1 / 1 | Fine. | Shared patterns |
| **Login** | – | No `h1` (the product name isn't a heading). A 401 error is logged to the console before sign-in (the expected refresh check). | Add an `h1` |
| **Not found** | – | Fine. | Keep |

---

## 4. Proposed sidebar structure

### 4.1 Principles

1. **Group by the job, not by data type.** The 8 groups follow the business flow: buying, the warehouse floor, selling, analysis, field work, administration, configuration.
2. **One sidebar row per place.** Filtered views of the same list become tabs inside the page. Every tab is still a real URL, so links, bookmarks and the browser Back button keep working.
3. **Access rules are unchanged.** Each row and each tab uses the permission its route uses today. A collapsible parent is shown when any child is visible. A tab is hidden under the same rule its sidebar link uses today.
4. **Rarely used groups start collapsed.** Settings and Administration start closed. Each group remembers whether the user last left it open or closed (in local storage).
5. **Counts, not extra links.** Items with waiting work show a number: Alerts (open), Purchase orders (awaiting approval, for approvers only), Goods receiving (awaiting verification), Quality control (pending lines), Sync center (waiting or failed).

### 4.2 Structure

```
OVERVIEW
  Dashboard                     /
  Alerts                 (12)   /alerts                 tabs: Open · All   → link to Alert rules

PROCUREMENT
  Purchase orders         (2)   /purchase-orders        tabs: All · Awaiting approval (/approvals)
  Goods receiving         (1)   /receiving              tabs: All · Awaiting verification (/verification)

WAREHOUSE
  Quality control         (8)   /quality                tabs: Overview · Pending (/pending) · All inspections (/inspections)
  Putaway                       /putaway
  Batches                       /batches                tabs: Batches · Labels (/labels)
  Stock                         /inventory              tabs: Summary · Balances (/overview) · By location (/locations) · Quarantine (/quarantine)
  Movements                     /movements
  Stock control  ▸              (collapsible)
      Transfers                 /transfers
      Adjustments               /adjustments
      Stock counts              /stock-counts
      Wastage                   /wastage

SALES & DISPATCH
  Sales overview                /sales
  Sales orders                  /sales-orders
  Stock availability            /availability
  Reservations                  /reservations
  Picking                       /picking                tabs: Tasks · Exceptions (/exceptions)
  Dispatch                      /dispatches

INSIGHTS
  Analytics                     /analytics              tabs: Movements · Distribution · Valuation (sections of today's page)
  Expiry monitoring             /expiry
  Reports                       /reports
  Traceability                  /traceability

OPERATIONS
  Scan batch                    /scan                   also a scan button in the top bar
  Sync center            (0)    /sync
  Offline work  ▸               (collapsible)
      Receiving                 /offline/receiving
      Inspection                /offline/inspection
      Putaway                   /offline/putaway
      Picking                   /offline/picking
      Dispatch                  /offline/dispatch
      Offline data              /offline/data

ADMINISTRATION                  (collapsed by default)
  Users                         /users
  Roles & permissions           /roles
  Devices                       /devices
  Audit log                     /audit

SETTINGS                        (collapsed by default)
  ── Master data ──             (section heading, not a link)
  Products                      /products
  Product grades                /grades
  Shelf life                    /shelf-life
  Crate types                   /crate-types
  Suppliers                     /suppliers
  Customers                     /customers
  Warehouses                    /warehouses
  Locations                     /locations
  ── Alert configuration ──     (section heading, not a link)
  Alert rules                   /alerts/rules
```

All 51 current sidebar destinations remain reachable: 36 as sidebar rows (10 of them inside the two collapsible sub-menus), and 15 as tabs or a tab-plus-link. The account menu keeps Change password and Sign out, and gains the theme switch.

**Settings sections.**
- Settings holds two clearly separated sections. **Master data** is the eight reference lists that were the "Master Data" group, unchanged in content. **Alert configuration** holds the alert rules.
- The section headings appear in the sidebar and in the breadcrumb (e.g. "Settings › Master data › Suppliers", "Settings › Alert configuration › Alert rules").
- A section heading is shown only when the user can see at least one item under it. Its visibility uses the items' existing permissions; no new permission is introduced.
- Suppliers and Customers stay in Master data with the other reference lists, rather than moving into Procurement and Sales & Dispatch as revision 1 proposed. That keeps Master data complete under one name. Procurement and sales users reach them through "Manage suppliers" / "Manage customers" links on the PO and SO forms.

### 4.3 Decisions (resolved 5 Dec 2026)

| # | Decision | What it means for implementation |
|---|---|---|
| D1 | **Approved.** Operations = field and offline work. | Operations holds Scan batch, Sync center and the Offline work sub-menu. Stock control stays under Warehouse, next to the stock it changes. |
| D2 | **Approved, revised.** Settings = business configuration, in two clearly named sections: **Master data** and **Alert configuration**. | See "Settings sections" in 4.2. Personal settings (theme, password) stay in the account menu. |
| D3 | **Approved.** PO Approvals and Receiving Verification become tabs with count badges. | Each tab is a link to its existing route (`/purchase-orders/approvals`, `/receiving/verification`). Each tab, and its count on the parent sidebar row, is shown only with the permission the old link needed (`purchase_orders.approve`, `goods_receipts.verify`). The counts come from the existing list endpoints with a status filter; no new endpoint is needed. |
| D4 | **Approved.** Read-only roles keep seeing every page they are authorized to view. Backend permissions stay enforced. | Sidebar and tab visibility use exactly today's permission strings. Pages a user can view but not change keep their read-only presentation: action buttons hidden, or disabled with a reason, plus the existing "Read-only access" notices. The API's checks are untouched. Section 10.2 adds a parity test. |
| D5 | **Approved, revised.** No "Total inventory" label. The headline uses an accurate label for the existing figure, and no buckets are summed. | See 5.5. |

---

## 5. Proposed dashboard

### 5.1 Goals

Answer three questions in one screen at 1440×900, with no scrolling for the first two:

1. **How much saleable stock do I have, how much is free to sell, and is any of it at risk?**
2. **What needs my attention now?**
3. **What happened recently?**

Everything else on today's dashboard moves to the page that owns it (see 5.4).

### 5.2 Layout (desktop, 12 columns)

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Dashboard                                   [Warehouse: All ▾]  [Scan] [+ New ▾]      │
│ Updated 11:46 · Asia/Karachi                                                         │
├────────────────┬────────────────┬────────────────┬───────────────────────────────────┤
│ SALEABLE STOCK │ AVAILABLE TO   │ RESERVED       │ EXPIRING SOON                     │
│ 4,140.5 kg     │ ALLOCATE       │ 0 kg           │ 0 batches                         │
│ 207 crates     │ 4,140.5 kg     │ 0 crates       │ within 3 days (expiry rule)       │
│ incl. reserved │ 207 crates     │ for confirmed  │ 0 past best-before ·              │
│                │ not reserved   │ orders         │ 0 past estimated expiry           │
├────────────────┴────────────────┴────────────────┴───────────────────────────────────┤
│ Not saleable (separate, never added):  Quarantine 1,400 kg · Awaiting putaway 792.5 kg  │
│ · Expired 0 kg                                                                        │
├──────────────────────────────────────────────────┬───────────────────────────────────┤
│ Stock movements                [30 days ▾] [kg|crates]│ Quality control              │
│  ▁▂▅▇▅▂▁▁▂▃▅▇  placed in storage · dispatched ·   │  8  lines awaiting inspection     │
│  wastage (3 ledger series by default;            │  0  draft inspections             │
│  adjustments, transfers switchable in legend)    │  0  completed today               │
│                                                  │  0 kg accepted · 0 kg rejected    │
│                                                  │  [Open pending inspections →]     │
├──────────────────────────────────────────────────┼───────────────────────────────────┤
│ Needs attention                       [All →]    │ Recent activity        [Ledger →] │
│ ● High   Batch E3EEE40-…-0003 awaiting putaway   │ 18:53 Dispatch  −3 cr  E7E0E23…   │
│ ● Medium GRN-2026-00001 line 1 awaiting QC       │ 18:53 Put away  +20 cr E7E0E23…   │
│ ● Medium GRN-2026-00003 line 1 awaiting QC       │ 18:53 Quarantine +10 cr …         │
│ Work queues: 2 POs to approve · 1 GRN to verify  │ (8 rows)                          │
└──────────────────────────────────────────────────┴───────────────────────────────────┘
```

- **Tablet (768–1279 px):** KPI tiles 2×2; the chart and QC card stack; attention and activity side by side.
- **Phone (< 768 px):** the four KPI tiles in a 2×2 grid, then *Needs attention*, then QC, then the chart, then activity. Quick actions sit in a bottom "New" button.

### 5.3 Widgets, data source and permission

All data comes from existing endpoints. **No backend change and no new calculation is needed.**

| Widget | Source (existing GET endpoint) | Shown when the user has | Notes |
|---|---|---|---|
| **Saleable stock** | `/dashboard/summary` → `stock.saleable` | `dashboard.read` | The existing figure: accepted stock in bins whose supplier best-before has not passed, **including reserved**. The caption says "incl. reserved". See 5.5. |
| **Available to allocate** | `stock.available` | `dashboard.read` | The existing figure: saleable minus reserved, computed by the API. Caption: "not reserved". |
| **Reserved** | `stock.reserved` | `dashboard.read` | The existing figure. Caption: "for confirmed orders". |
| **Expiring soon** | `batches.expiring_soon`, `batches.expiring_window_days`, `batches.expired`, `batches.estimate_passed` | `dashboard.read` | The window is **read from the API** (it is the global EXPIRING alert rule's threshold), never hard-coded. If the window is 0, the tile reads "Expiry rule off" instead of "within 0 days". It is a batch count, so the label says "batches". Amber when > 0; red only when expired > 0. |
| **Not saleable** strip | `stock.quarantine`, `stock.pending_putaway`, `stock.expired` | `dashboard.read` | Each bucket is shown separately with its own label, separated by "·", never "+" and never totalled. It is a single line, not tiles, so it doesn't compete with the saleable figures. |
| Stock movements chart | `/dashboard/movements` | `dashboard.read` | The default series are ledger movements only: **Placed in storage** (putaway plus quarantine placement, see 5.6 M4), **Dispatched**, **Wastage**. Adjustments and transfers can be switched on from the legend. "Received (GRN)" is **not** offered on a chart titled *Stock* movements, because GRN quantities are not stock yet (see 5.6 M6). Fixed colours (section 6.9). Its own period control. |
| Quality control | `/quality/summary` | `quality.read` | Replaced by the **Sales pipeline** card (`/sales-orders/summary`) for users with `sales_orders.read` but not `quality.read` |
| Needs attention | `/alerts` filtered to open alerts (top 5 by severity); stock-control queues from `/inventory/dashboard`; approval and verification counts from the PO and GRN list endpoints' totals with a status filter | `alerts.read`; stock queues need `inventory.read`; "POs to approve" needs `purchase_orders.approve`; "GRNs to verify" needs `goods_receipts.verify` | Only non-zero queues are listed. Each queue links to its filtered list. "POs to approve" counts POs awaiting approval; it is **not** the dashboard's `active_purchase_orders` figure, which counts approved POs awaiting delivery (5.6 M10). |
| Recent activity | `/inventory/movements` (latest 8) | `inventory.read` | If missing, the card is not rendered and the grid closes up |
| Warehouse selector | Existing warehouse list | – | One selector for the whole page. Users limited to one warehouse see a label instead. |
| Quick actions ("+ New" menu) | Links to existing `/new` routes | Each item has its own permission: `purchase_orders.manage`, `goods_receipts.manage`, `quality.inspect`, `putaway.manage`, `sales_orders.create`, `transfers.request`, `wastage.record` | Menu hidden if empty. Scan is always shown when the user has `batches.read`. |

**Rule:** a widget the user cannot use is not rendered at all. There are no empty "no access" cards on the dashboard.

### 5.4 Where today's dashboard content goes

| Removed from the dashboard | Still available at |
|---|---|
| Stock by grade chart, inventory aging chart | Analytics › Distribution |
| Expiry overview | Expiry monitoring |
| Warehouse comparison table | Stock › Summary, grouped by warehouse |
| System status card | Top-bar status popover (API, database, version, business date) |
| Recent purchase orders, recent sales orders | Purchase orders and Sales orders lists |
| Second KPI row (active batches, POs, GRNs, SOs, reservations, dispatches) | "Work queues" line in Needs attention (non-zero only); full figures on their pages |
| Product, grade, batch-status and date filters | Analytics (where they matter); the chart has its own period control |

### 5.5 Headline stock label (D5, resolved)

- The headline tile is labelled **"Saleable stock"**, with the caption "incl. reserved". It shows the API's existing `stock.saleable` figure unchanged. "Total inventory" is not used anywhere.
- **"Available stock" cannot be the label for this figure.** The system already has a separate *Available* figure: saleable minus reserved, returned by the API as `stock.available`. Labelling the saleable figure "Available" would mean two tiles called Available showing different numbers whenever anything is reserved. So:

| Tile | Label | API field | Meaning (from `schemas/insight.py`) |
|---|---|---|---|
| 1 | **Saleable stock** | `stock.saleable` | Accepted, in bins, supplier best-before not passed; **includes reserved** |
| 2 | **Available to allocate** | `stock.available` | Saleable minus reserved, computed by the API |
| 3 | **Reserved** | `stock.reserved` | Set aside for confirmed orders |

**Rules:**
- The UI displays the three fields as returned. It never derives one from the others, even though saleable = available + reserved holds in the API.
- Quarantine, awaiting putaway and expired stock appear only in the separate "Not saleable" line, each with its own label. They are never added to the saleable figure or to each other.

### 5.6 Labels and metrics that could misrepresent the business logic

These were checked against the backend calculations (`app/services/analytics.py`, `app/schemas/insight.py`) and the labels in the current build.
- **Every fix is a wording change** in the UI, or a field the API already returns being shown.
- No calculation changes, and no backend change.
- "Current label" is what the 0.9.0 build shows. Items marked *(proposal)* were wrong in revision 1 of this report and are corrected above.

| ID | Where | Current label | What the number actually is | Risk | Proposed label |
|---|---|---|---|---|---|
| M1 | Dashboard, revision-1 proposal *(proposal)* | "Total stock" / "Total inventory" | The saleable figure only | Readers assume it includes quarantine and stock awaiting putaway | **Saleable stock** (5.5) |
| M2 | Dashboard, revision-1 proposal *(proposal)* | "+ 1,400 kg in quarantine" under the headline | A separate bucket | The "+" suggests the buckets add up | No "+"; a separate "Not saleable" line using "·" (5.2) |
| M3 | Dashboard "Saleable (physical)" caption; Inventory "Accepted, in bins" | "…not expired" | Excludes only batches past their **supplier** best-before. Batches with no supplier date whose **estimated** expiry has passed are still counted as saleable (by design: estimates don't block sale). | "Not expired" overstates freshness | Caption: "Supplier best-before not passed · incl. reserved". Show `batches.estimate_passed` ("N past estimated expiry") on the Expiring tile; it is already returned but not displayed today |
| M4 | Dashboard KPI and chart; Analytics chart and totals | "Put away" | `PUTAWAY` **plus `QUARANTINE_PLACEMENT`** movements. Rejected stock placed in quarantine is counted. | Users read it as saleable stock entering bins. In the current data, 9,600 kg "put away" includes 1,400 kg sent to quarantine | **"Placed in storage (incl. quarantine)"**, with a tooltip explaining it |
| M5 | Analytics chart and totals | "Adjustments +" / "Adjustments −" | Also include **stock-count reconciliation** increases and decreases | Count corrections are invisible as a category | **"Adjustments & count corrections (+/−)"** |
| M6 | Analytics chart and totals | "Received (GRN)" next to ledger movements | Net kg on **verified GRNs**. Not stock yet (it becomes stock only at putaway). | Read as stock in. The two series side by side double-count the same goods at two stages | Keep the label, add "(not yet stock)". Use a visibly different mark (outline bar or dashed line) so it doesn't read as a stock movement. Never on a chart titled "Stock movements" (5.3) |
| M7 | Analytics chart, with a grade or batch-status filter | "Received (GRN)" shows 0 | The API **omits** GRN quantities whenever a grade or batch-status filter is set (GRN lines have no grade or batch yet) | Looks like nothing was received | When either filter is active, hide the series and show "Received isn't available with grade or status filters" |
| M8 | Analytics and dashboard charts, "Internal transfers" | "Internal transfers are … never stock in or out" | Counts `TRANSFER_OUT` only. With a **warehouse filter**, transfers to another warehouse do leave that warehouse, and incoming transfers are not shown | The note is true company-wide but misleading per warehouse | Note: "Counted once, at the sending location. Between warehouses, this is stock leaving the filtered warehouse." |
| M9 | Dashboard "Active batches" | "Active batches · With stock on hand" | Distinct batches with any balance, **including quarantined (rejected) batches**. In the current data 17 = 10 accepted + 7 rejected. | Read as 17 sellable batches | **"Batches with stock (incl. quarantine)"** |
| M10 | Dashboard "Active POs" | "Active POs" | POs in **Approved** or **Partially received** only. Drafts and POs awaiting approval are excluded. | Read as all open POs | **"POs awaiting delivery"** |
| M11 | Dashboard "Pending GRNs" | "Pending GRNs · Draft or submitted" | GRNs in Draft or Submitted | Acceptable, but "pending" is vague | **"GRNs not yet verified"** |
| M12 | Dashboard "Open reservations" | "Open reservations · 0.000 kg · 0 crates" | A count of **reservation lines** (one per batch allocation), not orders | Read as the number of orders with reservations | **"Reservation lines open"** |
| M13 | Dashboard "Pending dispatches" | "Pending dispatches" with the caption "Picked, not shipped: 0.000 kg" | The count is dispatch **documents** in Draft or Ready. The caption is a different measure: picked quantity not yet dispatched, from picking lines, whether or not a dispatch document exists. | One tile, two unrelated measures | Split: **"Dispatches in preparation"** (count), and "Picked, not yet dispatched" shown as its own line in Sales overview |
| M14 | Dashboard KPI row | "Wastage (05 Nov – 04 Dec)" placed among snapshot tiles | A **period flow**; the tiles around it are point-in-time balances | Mixing a flow with balances invites adding them up | Move period flows (placed in storage, dispatched, wastage) next to the movement chart, labelled with the period |
| M15 | Dashboard "Expiring soon · Within 3 days" | "Within 3 days" | Batches whose effective expiry (supplier best-before, otherwise estimate) falls within the **EXPIRING alert rule's window**, which is configurable and is 0 when the rule is off. Quarantined batches are excluded. | If the rule changes, a hard-coded "3 days" becomes wrong; at 0 the tile silently shows 0 | Read the window from `expiring_window_days`; "within N days (expiry rule)"; "Expiry rule off" at 0; tooltip: "by best-before, or estimate if none" |
| M16 | Expiry overview card | "Safe (beyond 15 days)" printed in orange | A safe class | Warning colour on a safe value | Neutral or success colour (6.2) |
| M17 | Analytics "Inventory valuation" | "Value of priced stock 0.00" | On-hand accepted stock **including reserved and expired**, × PO unit price; batches without a PO price are excluded (11 here). There is no currency field; prices are entered in the PO currency (the PO form says PKR). | "0.00" with no currency reads as "stock is worthless"; it also includes expired stock | **"Value of priced on-hand stock (PKR)"**. When unpriced batches exist, show "Not available: N batches have no PO price" instead of 0.00 (the existing warning stays). Caption: "incl. reserved and expired" |

**Also checked and accurate as labelled:**
- Reserved;
- Quarantine ("Rejected, never saleable");
- Expired ("Best-before passed": it is supplier best-before only, and the caption says so);
- Awaiting putaway ("Not stock yet");
- Pending inspection ("Received, not graded");
- Inventory aging ("Days since received; independent of expiry");
- the Quality control summary;
- the Sync center counters.

**One label to confirm in the source:** the Stock availability page says "not past its supplier best-before". That matches M3 and should keep its current wording.

---

## 6. Design system proposal

The goal is fewer, more consistent choices on top of the existing tokens and components, **not** a new library. All values map to Tailwind v4 theme variables in `globals.css` and to the existing shadcn components. No new dependencies are needed.

### 6.1 Typography

Font: Geist Variable (already bundled). Codes and IDs use the system monospace stack (as today). Numbers use `tabular-nums`.

| Token | Size / line height | Weight | Use |
|---|---|---|---|
| `display` | 24 / 32 | 600 | KPI values only |
| `title` | 20 / 28 | 600 | Page title (the page's single `h1`) |
| `heading` | 16 / 24 | 600 | Card and section titles (`h2`) |
| `body` | 14 / 20 | 400 | Default text and table cells |
| `body-strong` | 14 / 20 | 500 | Emphasis, primary cell text |
| `caption` | 12 / 16 | 400–500 | Labels, secondary cell lines, helper text, table headers |

That is 6 styles, replacing up to 12 today. No 11 px, 12.8 px or 13 px text. Table headers use 12/500 in sentence case, with no uppercase.

### 6.2 Colour

Keep the identity (navy sidebar, orange brand) but give each colour one job and meet WCAG AA.

| Role | Light | Dark | Job | Change from today |
|---|---|---|---|---|
| `primary` | `#c24700` (oklch 0.56 0.17 42) | oklch 0.72 0.18 47 (unchanged) | Primary buttons, active nav, focus | White on today's orange is 3.0:1 (fails AA). The proposed value is 5.0:1. |
| `foreground` | slate-900 | slate-50 | Text, **document links** | Links stop being orange. They are foreground colour with an underline on hover. |
| `muted-foreground` | `#5b6472` | (unchanged) | Secondary text | Today's value is 5.6:1, which passes; it is kept |
| `sidebar-group-label` | `#9fa5ae` (no transparency) | – | Sidebar group labels | Today's 50%-alpha label is 3.75:1 at 11 px; the proposed value is 6.8:1 at 12 px |
| `success` | text `#137738`, background green-50 | text green-400 | Completed, received, dispatched | The pill text today is 3.3:1; the proposed value is 5.7:1 |
| `warning` | text `#9d6300`, background amber-50 | text amber-300 | Awaiting action, expiring | 5.0:1 |
| `danger` | text `#cc2827`, background red-50 | text red-400 | Rejected, expired, failed, **only when the value is non-zero** | 5.4:1 |
| `info` | text blue-700, background blue-50 | text blue-300 | Submitted, in progress | – |
| `neutral` | text slate-600, background slate-100 | – | Draft, cancelled, zero values | – |

**Rules:**
1. Status colour is applied only to non-zero values that need action. Zeros are always neutral.
2. Orange is for primary actions only: one primary button per view.
3. Meaning never depends on colour alone. Badges carry a dot and text; KPIs carry a label.

### 6.3 Spacing

A 4 px base. The allowed steps are **4, 8, 12, 16, 24, 32, 48**.

| Context | Value |
|---|---|
| Page padding | 24 px desktop, 16 px phone |
| Gap between cards | 16 px |
| Card padding | 16 px (KPI tiles), 20 px (content cards) |
| Form field gap | 16 px vertical, 16 px horizontal |
| Table cell padding | 12 px horizontal; row height 44 px (default) or 36 px (dense, for the ledger and audit log) |

### 6.4 Radius and shadows

| Token | Value | Use |
|---|---|---|
| `radius-sm` | 6 px | Inputs, buttons, badges (square-cornered badges replace pills) |
| `radius-md` | 8 px | Dropdowns, popovers, tooltips |
| `radius-lg` | 12 px | Cards, dialogs, sheets |
| `radius-full` | – | Avatars and status dots only |

Today there are 5 radius values in use (4, 6.4, 8, 11.2 px and pill). Shadows: **none on cards** (1 px border only), `shadow-sm` on popovers and dropdowns, `shadow-lg` on dialogs and sheets.

### 6.5 Buttons

| Variant | Use | Limit |
|---|---|---|
| Primary (filled orange) | The single main action of a view ("New purchase order", "Save", "Confirm dispatch") | One per view |
| Secondary (outline) | Other actions ("Back", "Export", "Print labels") | – |
| Ghost | Toolbar and row actions, icon buttons | Icon-only buttons must have `aria-label` and a tooltip |
| Destructive | Reject, cancel, delete, reverse | Always behind a confirmation dialog |

Sizes: 32 px (dense table rows), 36 px (default), **44 px on touch devices** (the warehouse floor uses tablets and gloves). Disabled buttons explain why in a tooltip, e.g. "Select batches to print".

### 6.6 Cards and KPI tiles

- **Use a card only to group content that belongs together.** Never put a card inside a card. Filters sit directly above the table, not in their own card.
- **One KPI tile pattern** everywhere: label (caption) → value (display) → secondary unit or context (caption) → optional link. No icons, no uppercase.
- **At most 4 tiles in a row**, and 6 per page. Anything more becomes a compact list.

### 6.7 Tables

- Sentence-case headers. Numbers right-aligned with `tabular-nums`. Text left-aligned.
- **Quantities always shown kg first, crates second**, in one cell, e.g. "400.000 kg · 20 crates" or stacked in the same order everywhere.
- The first column is the document identifier, a link in foreground colour, monospace.
- Status is one badge per row, in the last data column. Row actions sit in a `⋯` menu at the far right when there are more than 2.
- Sticky header. Pagination at the bottom ("1–11 of 11", previous / next).
- **Phone (< 640 px):** list pages render each row as a stacked item (identifier, status, two key figures). Wide reference tables keep horizontal scrolling with a sticky first column.

### 6.8 Filters and search

- **One row**: search, then up to 3 key filters, then a "More filters" popover with a count of active filters, then "Clear".
- Active filters show as removable chips below the row.
- **Phone:** search plus a "Filters" button that opens a bottom sheet.
- Every select shows its placeholder (e.g. "All warehouses"). No empty boxes.

### 6.9 Charts

- **Fixed colour per entity**, never cycled. Movement types use the validated 8-slot categorical palette:

| Series (label per 5.6) | Light | Dark |
|---|---|---|
| Received (GRN, not yet stock): outline or dashed mark, Analytics only | `#257de0` | `#338ced` |
| Dispatched | `#f47230` | `#e76624` |
| Placed in storage (incl. quarantine) | `#00b894` | `#00a888` |
| Adjustments & count corrections (+) | `#f2a600` | `#d28e05` |
| Adjustments & count corrections (−) | `#ee7fac` | `#e24d8b` |
| Internal transfers | `#008a17` | `#0aac23` |
| Wastage | `#6a4ce2` | `#9887ef` |

  - The validator passes this set in both modes: worst colour-blind ΔE 11.8 (light) and 10.1 (dark); worst normal-vision ΔE 20.5 and 21.1.
  - In light mode four of these colours are below 3:1 against white, so the legend and tooltip must always be shown. They are today.
  - The current 5-token set fails two checks: chart-2 reads as grey, and chart-5 is too light.
- **Stock buckets** (Saleable, Quarantine, Expired) are *status*, not categories. They use the status colours from 6.2, always with a label.
- Lines are 2 px; bars have 4 px rounded tops. A hover tooltip is on every chart (as today). Every chart has a "View as table" toggle.
- **Never two y-axes.** kg and crates stay as a switch, as today.

### 6.10 Forms

- Labels above fields. A required field is marked with an asterisk, explained once at the top ("* required").
- Two columns at ≥ 1024 px, one column below.
- Validation messages sit inline under the field. On submit, focus moves to an error summary at the top listing the problems.
- Long forms (PO, GRN, SO, inspection) get a **sticky footer** with Cancel and the primary action.
- Line editors use a table: one line per row, with an expandable sub-row for notes and price.

### 6.11 Dialogs and sheets

- Widths: 400 px (confirm), 560 px (short form), 720 px (complex).
- Focus is trapped while open and returns to the trigger on close (Radix already does this).
- Destructive confirmations name the object and its effect, e.g. "Reverse GRN-2026-00005? This creates reversing movements; it cannot be undone." The confirm button repeats the verb.
- Side sheets are for previews (batch, movement) from tables, so the user doesn't lose their place.

### 6.12 Navigation and shell

- **Sidebar:** 256 px, collapsible to a 56 px icon rail at tablet width, and a drawer on phones. The active item has a primary-tint background and `aria-current="page"` (as today). Count badges are right-aligned. The footer shows only the version, in the account menu.
- **Top bar:**
  - breadcrumb ending in the document (e.g. "Sales & Dispatch › Sales orders › SO-2026-00016");
  - a global **Scan** button;
  - **one** status control (a dot with "Online" / "Offline" / "3 waiting") that opens a popover with the API, database, sync queue and last sync;
  - the account menu (theme, change password, sign out).
- **Toasts:** bottom-right on desktop, bottom-centre on phones, so they never cover the top bar or page actions. Success toasts close after 4 s. **The "Ready to work offline" message becomes a one-time notice** shown only after the first install, not on every load.

### 6.13 Status badges

All document statuses map to the 5 tones from 6.2. One badge component is used for all of them, with a dot and text, sentence case, and the 6 px radius.

| Tone | Statuses (examples) |
|---|---|
| Neutral | Draft, Cancelled, Closed |
| Info | Submitted, In progress, In transit, Picking |
| Warning | Awaiting approval, Awaiting verification, Awaiting putaway, Expiring, Needs review |
| Success | Approved, Fully received, Put away, Dispatched, Synchronized, Consumed |
| Danger | Rejected, In quarantine, Expired, Failed, Blocked |

### 6.14 Breakpoints

| Name | Width | Layout |
|---|---|---|
| Phone | < 640 px | Drawer navigation, stacked list rows, bottom-sheet filters, 2-column KPI grid |
| Tablet portrait | 640–1023 px | Drawer below 768 px, icon rail at 768 px and above; tables scroll with a sticky first column |
| Laptop | 1024–1279 px | Full sidebar optional (icon rail by default) |
| Desktop | ≥ 1280 px | Full sidebar; content up to 1440 px wide, centred beyond that |

These match Tailwind's defaults (`sm` 640, `md` 768, `lg` 1024, `xl` 1280), so no configuration changes are needed.

---

## 7. Accessibility and responsiveness findings

### 7.1 Accessibility

| ID | Finding | Evidence | WCAG | Fix |
|---|---|---|---|---|
| A1 | **Primary buttons fail contrast.** White text on orange is 3.0:1 at 12–14 px. | Computed | 1.4.3 | Darker primary (6.2): 5.0:1 |
| A2 | **Orange document links fail contrast** (3.1:1). | Computed | 1.4.3 | Foreground-colour links |
| A3 | **Sidebar group labels** are 3.75:1 at 11 px. The "Connected" pill text is 3.3:1 at 12 px. | Computed | 1.4.3 | Tokens in 6.2 |
| A4 | **The visible page title is not the `h1`.** The `h1` is the breadcrumb's page name and the visible title is an `h2`, and the two differ (e.g. `h1` "Inventory Dashboard", visible "Inventory"). | DOM | 1.3.1, 2.4.6 | One `h1` per page = the visible title |
| A5 | **Card titles aren't headings.** No `h3` exists anywhere, so screen-reader users can't jump between sections. | DOM | 1.3.1 | Card titles become `h2` |
| A6 | **Two `main` landmarks** (one nested inside the other). | DOM | 1.3.1 | Keep one |
| A7 | **No "Skip to content" link**, so keyboard users tab through 51 sidebar links on every page. | DOM | 2.4.1 | Add a skip link |
| A8 | **The login page has no `h1`.** | DOM | 1.3.1 | Add one |
| A9 | **The startup toast covers interactive controls** and appears on every load. | Click blocked in testing | 2.4.11 (focus not obscured, AA), 1.4.13 | Move toasts and show this one once (6.12) |
| A10 | **Red is used for zero values**, so the warning colour stops meaning anything. Status meaning otherwise has text and dot (good). | Screens | 1.4.1 (supporting) | 6.2 rule 1 |
| A11 | Icon-only top-bar buttons have `aria-label`s (good). The phone status pill becomes an icon whose meaning is colour plus icon. | DOM | 1.1.1 | Combined status control with a text label |
| A12 | **To verify in the source.** The 5 `select` elements on the PO form and the 70 checkboxes on Roles were flagged as unlabelled. Radix renders hidden native selects and `button role="checkbox"` elements, which this check can misread, so these are likely false alarms. | DOM heuristic | 4.1.2 | Confirm with axe once the source is restored |
| A13 | Focus rings are visible on nearly all sampled controls (good). One date-input segment showed none. | Keyboard sample | 2.4.7 | Check the date-input styles |

### 7.2 Responsiveness

| Width | Finding |
|---|---|
| **1440 px** | The PO list date filter is clipped by its card. The Batches filter is truncated. The toast covers page actions. Otherwise no overflow. |
| **820 px (tablet)** | **No page overflows horizontally** (good). The sidebar becomes a drawer, so the floor staff lose persistent navigation; the icon rail (6.12) restores it. KPI rows wrap into uneven grids (e.g. 7 tiles become 4 + 3). |
| **390 px (phone)** | Only Sync center overflows horizontally. List tables scroll sideways and hide the Status column (PO list). Filter bars take 5–6 full-width rows before the first data row. The dashboard shows 15 KPI tiles (~7 screens) before the first chart. Sync center shows 10 tiles (~3 screens) before its content. The drawer lists 51 links with field work near the bottom. The top bar keeps 4 icons but drops the breadcrumb, so the page has no visible location apart from its title. |

---

## 8. Risks and affected components

### 8.1 What changes and what doesn't

| Layer | Changes? |
|---|---|
| Backend APIs, database schema, migrations | **No** |
| Inventory calculations, FEFO/FIFO, business rules | **No.** Figures are displayed as returned; no client-side sums are added (see D5). |
| Permissions | **No.** Every sidebar row and tab uses its current permission string; the API keeps enforcing them. |
| Offline engine (`lib/offline/*`: Dexie schema, outbox, sync engine, transport, session) | **No.** Only the pages and indicators that display it change. |
| Service worker and PWA manifest | **No.** It is rebuilt with the same config. |
| Routes and URLs | **No removals or renames.** Tabs link to the existing sub-routes. |

### 8.2 Affected components (expected paths)

| Component | Stage | Change |
|---|---|---|
| `styles/globals.css` | 1 | Token values (colour, radius), typography utilities |
| `components/ui/badge`, `button`, `card`, `table` | 1 | New variants; follow the project's rule of editing generated components only through variants |
| New shared components: `StatusBadge`, `KpiTile`, `FilterBar`, `PageTabs`, `DataTable` row pattern, `Quantity` (kg · crates) | 1–2 | Created once, then adopted page by page |
| `components/PageHeader` | 2 | Renders the single `h1`, a short description (optional and collapsible) and actions |
| `app/layout/AppLayout`, `AppSidebar` | 3 | Groups, collapsible sub-menus, counts, skip link, a single `main`, the status control, the scan button, toast position |
| `app/navigation.ts` | 3 | New groups and items. The `permission` values are copied unchanged, and the `phase` field becomes unused in the UI. |
| `app/router.tsx` | 3 | **Paths unchanged.** Parent layouts are added only to render tabs. |
| `features/dashboard/*` | 4 | Rebuilt per section 5 |
| `components/offline/*`, `features/offline/*` | 5 | Indicators merged into the status control; Sync center layout; the six offline pages keep their logic |
| `features/insight/*` (Analytics, Alerts, Reports) | 6 | Tabs and chart colours |
| All list, detail and form pages | 6 | Adopt shared components |

### 8.3 Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| **The source cannot be restored, or is restored from an older version** than the 27 Nov build | Unknown | Blocks all work, or loses Phase 8 fixes | Stage 0: restore the source, then confirm `npm run build` reproduces the current bundle (same routes, same sidebar config) before any change |
| Hiding a sidebar link breaks a user's habit (e.g. approvers using "PO Approvals") | Medium | Low | Count badges on parent rows; the dashboard work queue; old URLs still work; release notes |
| A permission is mistyped when the sidebar config is rewritten, exposing or hiding a link | Low | Medium (the API still blocks the action) | A unit test asserting the new config's set of path/permission pairs equals today's (section 10) |
| Tabs implemented as client-side state instead of routes, so deep links and Back stop working | Medium | Medium | Tabs must be `NavLink`s to the existing routes |
| Offline pages regress (they must work with no network) | Low | High | No change to `lib/offline`; re-run Phase 7 OFF-01 to OFF-10 after Stage 5 |
| Moving the startup toast hides the "works offline" message users relied on | Low | Low | A one-time notice plus a permanent indicator in the status popover |
| The darker primary orange changes the brand feel | Medium | Low | Preview both in Stage 1, decide before Stage 2 |
| The dashboard no longer shows figures some users relied on | Medium | Medium | Every removed widget has a documented new home (5.4); review with each role before Stage 4 ships |
| Snapshot or text-based tests break on renamed labels | High | Low | Update the assertions in the same stage; behaviour assertions must not change |

---

## 9. Implementation plan

Each stage is a separate change. It can be reviewed, tested and released independently, and it leaves the app working. No stage touches the backend.

| Stage | Scope | Done when |
|---|---|---|
| **0. Restore the source** | Recover `frontend/src` and `frontend/public`. Run `npm ci` and `npm run check`. Confirm the rebuilt bundle has the same 90 routes and 51 sidebar items as this audit. | `npm run check` passes; the route and sidebar diff against this report is empty |
| **1. Tokens and primitives** | Colour, typography, radius and shadow tokens (section 6). Badge, button, card and table variants. `StatusBadge`, `KpiTile`, `Quantity` components. No page layout changes yet. | Contrast checks pass (A1–A3); the existing tests pass; light and dark previews approved |
| **2. Page header and shared patterns** | `PageHeader` with a single `h1`; `FilterBar` (one row, "More filters", chips); `PageTabs`; table conventions (headers, kg · crates order, links, row menu); zero values neutral. Applied first to POs, GRNs, Batches and Stock to prove the patterns. | A4–A6, A10 fixed on those pages; P4–P8 and P10 fixed there |
| **3. Shell and sidebar** | The new sidebar structure (section 4), collapsible groups with remembered state, count badges, skip link, single `main`, combined status control, top-bar scan button, toast position and the one-time offline notice, breadcrumb to the document. | The route and permission parity test passes; A7, A9, A11 fixed; P1, P2, P11, P12, P15 fixed |
| **4. Dashboard** | Section 5, including role-dependent widgets, the "+ New" menu, the D5 labels (5.5) and the dashboard items in 5.6 (M3, M4, M9–M15). | Each role's dashboard reviewed against 5.3; no client-side sums; every tile label matches 5.5 and 5.6 |
| **5. Offline and sync screens** | Sync center layout (4 tiles, chip counts), registration moved into Sync center, the six offline pages link to it, phone layouts. **No changes to `lib/offline`.** | Phase 7 OFF-01 to OFF-10 pass in a real browser |
| **6. Remaining pages** | Insights (Analytics tabs, chart colours, table view, the label fixes M4–M8, M16, M17), Alerts, Reports, Sales, Picking, Dispatch, stock control, master data, Users, Roles (collapsible sections), forms (sticky footer, error summary). | Every page in 3.2 has its proposed change applied; every item in 5.6 is resolved |
| **7. Responsive and accessibility pass** | Phone list rows, bottom-sheet filters, the tablet icon rail, 44 px touch targets; an axe scan of every route; keyboard-only walkthrough; screenshot review at 390, 820 and 1440 px. | Zero serious or critical axe issues; no horizontal overflow at 390 px except deliberate scrolling tables; the section 10 suite passes |

Stages 1–3 are the foundation. Stages 4–6 can proceed in parallel once Stage 3 lands.

---

## 10. Regression tests required after the redesign

### 10.1 Automated: existing suites (must stay green)

| Suite | Command | Expectation |
|---|---|---|
| Backend: lint, types, migrations, tests | `ruff check`, `mypy`, `alembic check`, `pytest -q` | Unchanged and passing (341). The backend is untouched, so these confirm nothing leaked into it. |
| Frontend: types, lint, unit tests, build | `npm run check` | Passing. The 40 Vitest tests, including the offline engine tests, pass **without modification** to their behavioural assertions. |
| End-to-end (Phases 3–7, 102 checks) | The existing E2E run against the live API | 102/102. Selectors may need updating for renamed labels only. |

### 10.2 Automated: new tests to add

| Test | What it proves |
|---|---|
| **Route parity** | The router still declares all 90 paths listed in section 2 |
| **Navigation permission parity** | For every sidebar row, sub-item and tab, the permission is identical to today's (a fixed list taken from this report). For each of the 6 roles, the set of reachable destinations is identical before and after. |
| **Tabs are links** | Each tab renders an `<a href>` to its sub-route; navigating directly to a sub-route selects the right tab |
| **Dashboard widget gating** | For each role's permission set, the dashboard renders exactly the widgets in 5.3, with no empty "no access" cards |
| **No client-side inventory sums** | The dashboard's figures equal the API response fields they display (using mocked responses). With mocked `saleable`, `available` and `reserved` values that deliberately do *not* satisfy saleable = available + reserved, each tile still shows its own field. That proves nothing is derived. |
| **Metric labels** | Each tile and chart series renders the label from 5.5 and 5.6 for its API field: no "Total inventory"; "Placed in storage (incl. quarantine)" for `put_away`; the expiry window taken from `expiring_window_days`, and "Expiry rule off" when it is 0; Received hidden when a grade or status filter is set; no "+" between separate buckets |
| **Read-only presentation (D4)** | For a role with only the read permission on a page (e.g. Sales Staff on Transfers), the page renders, its create, approve and apply actions are absent or disabled with a reason, and the API refuses those actions (existing backend tests) |
| **Settings sections (D2)** | The Master data and Alert configuration headings appear only when at least one item under them is visible, and the breadcrumb shows the section name |
| **Approval tabs (D3)** | The "Awaiting approval" and "Awaiting verification" tabs and their count badges render only with `purchase_orders.approve` and `goods_receipts.verify` respectively |
| **Zero values are neutral** | `KpiTile` and `StatusBadge` render neutral styling for 0 |
| **Accessibility (axe)** | A Playwright + axe scan of every route at 1440 px and 390 px: no serious or critical violations; one `h1`; one `main`; skip link present |
| **Visual snapshots** | Screenshots of key pages at 390, 820 and 1440 px in light and dark mode, compared against approved baselines |
| **No horizontal overflow** | At 390 px, `document.scrollWidth ≤ clientWidth` on every route (scrolling tables excepted) |
| **Toast placement** | No toast overlaps the top bar or the page's primary action |

### 10.3 Manual checks in a real browser

These complete the Phase 8 manual checklist ([INVTRACK_COMPLETE_PROJECT_GUIDE.md](INVTRACK_COMPLETE_PROJECT_GUIDE.md), section 4.12), which is still outstanding:

1. Sign in as **each of the 6 roles**. Check that the sidebar matches section 4 for that role, that every destination opens, and that the actions which were refused before are still refused.
2. Old bookmarks: open each of the 51 current sidebar URLs directly. Each opens the right page and tab.
3. Full flow: PO → approve → GRN → verify → QC → putaway → SO → allocate → pick → dispatch. Stock Overview, dashboard KPIs and the Dispatch report agree, and the figures are identical to the pre-redesign build on the same database.
4. Phase 7 offline tests OFF-01 to OFF-10 (see [phase-roadmap.md](phase-roadmap.md)), including an offline reload of the app shell.
5. Keyboard only: reach every page via the skip link and sidebar, complete a PO form, and open and close a dialog with focus returning to the trigger.
6. Screen reader (NVDA or VoiceOver): page title announced as the `h1`; headings list shows the card sections; status badges read as text.
7. Phone (≈390 px) and tablet (≈820 px): run the receiving, putaway and picking screens with touch.
8. Dark mode: every page, with chart legends readable.
8a. Labels against data: on a database with reserved stock, a quarantine placement, a batch past its estimated expiry and a stock-count correction, check that:
    - every dashboard and Analytics figure carries the label from 5.5 and 5.6;
    - Saleable stock, Available to allocate and Reserved show three different values;
    - "Placed in storage" includes the quarantine placement;
    - the batch past its estimated expiry appears as "past estimated expiry".
9. DevTools console on every page: no errors (the expected pre-login 401 aside).

---

## Appendix: evidence files

Screenshots taken on 4 Dec 2026 from the 0.9.0 production build, in [phase-9-audit/](phase-9-audit/):

| File | Shows |
|---|---|
| `desktop-dashboard.png` | Current dashboard: 15 KPI tiles, the startup toast over the top bar, red zeros |
| `desktop-inventory.png` | Inventory dashboard: 13 cards and 5 tables |
| `desktop-analytics.png` | Repeated chart colours (Dispatched and Put away share one orange) and breakdown tables that repeat the Inventory page |
| `desktop-purchase-orders.png` | Clipped date filter; the toast covering "New purchase order" |
| `desktop-batches.png` | Duplicate quarantine status; truncated filter |
| `desktop-availability.png` | Empty default selection; red zero tiles |
| `desktop-quality.png` | The uppercase KPI tile variant |
| `desktop-sync.png` | 10 status tiles and two rows of tabs |
| `desktop-offline_receiving.png` | The registration gate repeated on all six offline pages |
| `mobile-dashboard.png`, `mobile-purchase-orders.png`, `mobile-sync.png`, `mobile-drawer.png` | Phone layouts: filter stacks, hidden status column, tile stacks, 51-link drawer |
