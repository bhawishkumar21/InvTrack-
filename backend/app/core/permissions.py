"""Permission catalog and default role definitions.

Permissions are defined in code because endpoints check them. The catalog is mirrored into
the `permissions` table by migrations so roles can be configured in the UI. A test asserts
the database and this module stay in sync: adding a permission requires a migration.
"""

from enum import StrEnum


class P(StrEnum):
    USERS_READ = "users.read"
    USERS_MANAGE = "users.manage"
    ROLES_READ = "roles.read"
    ROLES_MANAGE = "roles.manage"
    AUDIT_READ = "audit.read"
    PRODUCTS_READ = "products.read"
    PRODUCTS_MANAGE = "products.manage"
    GRADES_READ = "grades.read"
    GRADES_MANAGE = "grades.manage"
    SHELF_LIFE_READ = "shelf_life.read"
    SHELF_LIFE_MANAGE = "shelf_life.manage"
    CRATE_TYPES_READ = "crate_types.read"
    CRATE_TYPES_MANAGE = "crate_types.manage"
    SUPPLIERS_READ = "suppliers.read"
    SUPPLIERS_MANAGE = "suppliers.manage"
    CUSTOMERS_READ = "customers.read"
    CUSTOMERS_MANAGE = "customers.manage"
    WAREHOUSES_READ = "warehouses.read"
    WAREHOUSES_MANAGE = "warehouses.manage"
    LOCATIONS_READ = "locations.read"
    LOCATIONS_MANAGE = "locations.manage"
    # Phase 2: procurement & receiving
    PO_READ = "purchase_orders.read"
    PO_MANAGE = "purchase_orders.manage"
    PO_APPROVE = "purchase_orders.approve"
    GRN_READ = "goods_receipts.read"
    GRN_MANAGE = "goods_receipts.manage"
    GRN_VERIFY = "goods_receipts.verify"
    GRN_APPROVE_OVER = "goods_receipts.approve_over_receipt"
    # Phase 3: quality, batches, putaway, inventory
    QC_READ = "quality.read"
    QC_INSPECT = "quality.inspect"
    BATCHES_READ = "batches.read"
    PUTAWAY = "putaway.manage"
    INVENTORY_READ = "inventory.read"
    # Phase 4: inventory operations
    TR_REQUEST = "transfers.request"
    TR_APPROVE = "transfers.approve"
    TR_COMPLETE = "transfers.complete"
    ADJ_REQUEST = "adjustments.request"
    ADJ_APPROVE = "adjustments.approve"
    ADJ_APPLY = "adjustments.apply"
    COUNT_CREATE = "stock_counts.create"
    COUNT_REVIEW = "stock_counts.review"
    WASTE_RECORD = "wastage.record"
    WASTE_APPROVE = "wastage.approve"
    WASTE_APPLY = "wastage.apply"
    # Phase 5: sales orders, reservations, picking, dispatch
    SO_READ = "sales_orders.read"
    SO_CREATE = "sales_orders.create"
    SO_EDIT = "sales_orders.edit"
    SO_SUBMIT = "sales_orders.submit"
    SO_CONFIRM = "sales_orders.confirm"
    AVAILABILITY = "stock.availability"
    ALLOCATE = "stock.allocate"
    RES_RELEASE = "reservations.release"
    PICK_READ = "picking.read"
    PICK_ASSIGN = "picking.assign"
    PICK_COMPLETE = "picking.complete"
    PICK_EXCEPTIONS = "picking.exceptions"
    DISPATCH_CREATE = "dispatch.create"
    DISPATCH_CONFIRM = "dispatch.confirm"
    TRACE_READ = "traceability.read"
    # Phase 6: dashboard, analytics, alerts, reports
    DASHBOARD = "dashboard.read"
    ANALYTICS = "analytics.read"
    REPORTS = "reports.read"
    REPORTS_EXPORT = "reports.export"
    ALERTS_READ = "alerts.read"
    ALERTS_MANAGE = "alerts.manage"
    ALERTS_DISMISS = "alerts.dismiss"
    ALERTS_CONFIGURE = "alerts.configure"
    OFFLINE_USE = "offline.use"
    SYNC_REVIEW = "sync.review"
    DEVICES_MANAGE = "devices.manage"
    # Simplified stock system, Phase 5 (migration 0011): Stock In / Stock Out
    STOCK_RECEIVE = "stock.receive"
    STOCK_ISSUE = "stock.issue"


PERMISSION_CATALOG: dict[P, tuple[str, str]] = {
    # code: (category, description)
    P.USERS_READ: ("Administration", "View user accounts"),
    P.USERS_MANAGE: ("Administration", "Create users, edit roles/warehouses, reset passwords"),
    P.ROLES_READ: ("Administration", "View roles and their permissions"),
    P.ROLES_MANAGE: ("Administration", "Create roles and change role permissions"),
    P.AUDIT_READ: ("Administration", "View the audit log"),
    P.PRODUCTS_READ: ("Products", "View products and categories"),
    P.PRODUCTS_MANAGE: ("Products", "Create and edit products and categories"),
    P.GRADES_READ: ("Products", "View product grades"),
    P.GRADES_MANAGE: ("Products", "Create and edit product grades"),
    P.SHELF_LIFE_READ: ("Products", "View estimated shelf-life configuration"),
    P.SHELF_LIFE_MANAGE: ("Products", "Edit estimated shelf-life configuration"),
    P.CRATE_TYPES_READ: ("Products", "View crate types"),
    P.CRATE_TYPES_MANAGE: ("Products", "Create and edit crate types"),
    P.SUPPLIERS_READ: ("Partners", "View suppliers"),
    P.SUPPLIERS_MANAGE: ("Partners", "Create and edit suppliers"),
    P.CUSTOMERS_READ: ("Partners", "View customers"),
    P.CUSTOMERS_MANAGE: ("Partners", "Create and edit customers"),
    P.WAREHOUSES_READ: ("Warehouses", "View assigned warehouses"),
    P.WAREHOUSES_MANAGE: ("Warehouses", "Create and edit warehouses"),
    P.LOCATIONS_READ: ("Warehouses", "View locations in assigned warehouses"),
    P.LOCATIONS_MANAGE: ("Warehouses", "Manage zones, racks and bins in assigned warehouses"),
    P.PO_READ: ("Procurement", "View purchase orders"),
    P.PO_MANAGE: ("Procurement", "Create and edit draft purchase orders, submit for approval"),
    P.PO_APPROVE: ("Procurement", "Approve, reject, reopen and cancel purchase orders"),
    P.GRN_READ: ("Receiving", "View goods receiving notes"),
    P.GRN_MANAGE: ("Receiving", "Record deliveries: create, edit and submit GRNs"),
    P.GRN_VERIFY: ("Receiving", "Verify, return and reverse GRNs (updates PO received totals)"),
    P.GRN_APPROVE_OVER: (
        "Receiving",
        "Authorize receiving more than the remaining ordered quantity",
    ),
    P.QC_READ: ("Quality", "View quality inspections"),
    P.QC_INSPECT: ("Quality", "Record and complete quality inspections (creates batches)"),
    P.BATCHES_READ: ("Inventory", "View batches, traceability and print batch labels"),
    P.PUTAWAY: ("Inventory", "Put away batches into bins and quarantine locations"),
    P.INVENTORY_READ: ("Inventory", "View stock balances, movements and quarantine stock"),
    P.TR_REQUEST: ("Stock control", "Request stock transfers"),
    P.TR_APPROVE: ("Stock control", "Approve or reject stock transfers"),
    P.TR_COMPLETE: ("Stock control", "Dispatch, receive and complete approved transfers"),
    P.ADJ_REQUEST: ("Stock control", "Request stock adjustments"),
    P.ADJ_APPROVE: ("Stock control", "Approve or reject stock adjustments"),
    P.ADJ_APPLY: ("Stock control", "Apply approved stock adjustments to the ledger"),
    P.COUNT_CREATE: ("Stock control", "Create stock counts and record physical quantities"),
    P.COUNT_REVIEW: ("Stock control", "Review stock counts and approve variances"),
    P.WASTE_RECORD: ("Stock control", "Record wastage and spoilage"),
    P.WASTE_APPROVE: ("Stock control", "Approve or reject wastage records"),
    P.WASTE_APPLY: ("Stock control", "Apply approved wastage to the ledger"),
    P.SO_READ: ("Sales", "View sales orders"),
    P.SO_CREATE: ("Sales", "Create sales orders"),
    P.SO_EDIT: ("Sales", "Edit draft sales orders"),
    P.SO_SUBMIT: ("Sales", "Submit sales orders for confirmation"),
    P.SO_CONFIRM: ("Sales", "Confirm, cancel and short-close sales orders"),
    P.AVAILABILITY: ("Sales", "Check saleable stock availability"),
    P.ALLOCATE: ("Sales", "Allocate (reserve) stock to confirmed orders (FEFO/FIFO)"),
    P.RES_RELEASE: ("Sales", "Release stock reservations"),
    P.PICK_READ: ("Picking & dispatch", "View picking tasks"),
    P.PICK_ASSIGN: ("Picking & dispatch", "Generate picking tasks and assign pickers"),
    P.PICK_COMPLETE: ("Picking & dispatch", "Scan, pick, report exceptions and complete picking"),
    P.PICK_EXCEPTIONS: ("Picking & dispatch", "Review and resolve picking exceptions"),
    P.DISPATCH_CREATE: ("Picking & dispatch", "Prepare dispatches from picked stock"),
    P.DISPATCH_CONFIRM: ("Picking & dispatch", "Confirm dispatches (deducts stock)"),
    P.TRACE_READ: ("Sales", "View customer forward traceability"),
    P.DASHBOARD: ("Insight", "View the operational dashboard"),
    P.ANALYTICS: ("Insight", "View inventory analytics, aging, expiry monitoring and valuation"),
    P.REPORTS: ("Insight", "View operational reports"),
    P.REPORTS_EXPORT: ("Insight", "Export reports to CSV and PDF"),
    P.ALERTS_READ: ("Insight", "View alerts"),
    P.ALERTS_MANAGE: ("Insight", "Acknowledge, resolve and re-evaluate alerts"),
    P.ALERTS_DISMISS: ("Insight", "Dismiss alerts"),
    P.ALERTS_CONFIGURE: ("Insight", "Configure alert rules and thresholds"),
    P.OFFLINE_USE: ("Offline", "Register this device, work offline and synchronize queued work"),
    P.SYNC_REVIEW: ("Offline", "Review synchronization history and resolve sync conflicts"),
    P.DEVICES_MANAGE: ("Offline", "Rename and deactivate registered devices"),
    P.STOCK_RECEIVE: ("Stock", "Receive stock into new batches (Stock In)"),
    P.STOCK_ISSUE: ("Stock", "Issue stock first-in, first-out (Stock Out)"),
}

SUPER_ADMIN = "SUPER_ADMIN"

_MASTER_READ = {
    P.PRODUCTS_READ,
    P.GRADES_READ,
    P.SHELF_LIFE_READ,
    P.CRATE_TYPES_READ,
    P.WAREHOUSES_READ,
    P.LOCATIONS_READ,
}

#: code -> (name, description, permissions). SUPER_ADMIN implicitly holds every permission.
DEFAULT_ROLES: dict[str, tuple[str, str, set[P]]] = {
    SUPER_ADMIN: ("Super Admin", "Full system access. Cannot be modified.", set(P)),
    "ADMIN": (
        "Admin",
        "Manages users and operational master data.",
        set(P) - {P.ROLES_MANAGE},
    ),
    "WAREHOUSE_MANAGER": (
        "Warehouse Manager",
        "Manages locations and views master data for assigned warehouses.",
        _MASTER_READ
        | {P.SUPPLIERS_READ, P.CUSTOMERS_READ, P.LOCATIONS_MANAGE}
        | {P.PO_READ, P.PO_MANAGE, P.GRN_READ, P.GRN_MANAGE, P.GRN_VERIFY, P.GRN_APPROVE_OVER}
        | {P.QC_READ, P.BATCHES_READ, P.PUTAWAY, P.INVENTORY_READ}
        | {P.TR_REQUEST, P.TR_APPROVE, P.TR_COMPLETE, P.ADJ_REQUEST, P.ADJ_APPROVE, P.ADJ_APPLY}
        | {P.COUNT_CREATE, P.COUNT_REVIEW, P.WASTE_RECORD, P.WASTE_APPROVE, P.WASTE_APPLY}
        | {P.SO_READ, P.SO_CREATE, P.SO_EDIT, P.SO_SUBMIT, P.SO_CONFIRM, P.AVAILABILITY}
        | {P.ALLOCATE, P.RES_RELEASE, P.PICK_READ, P.PICK_ASSIGN, P.PICK_COMPLETE}
        | {P.PICK_EXCEPTIONS, P.DISPATCH_CREATE, P.DISPATCH_CONFIRM, P.TRACE_READ}
        | {P.DASHBOARD, P.ANALYTICS, P.REPORTS, P.REPORTS_EXPORT, P.ALERTS_READ}
        | {P.ALERTS_MANAGE, P.ALERTS_DISMISS, P.OFFLINE_USE, P.SYNC_REVIEW}
        | {P.STOCK_RECEIVE, P.STOCK_ISSUE},
    ),
    "WAREHOUSE_STAFF": (
        "Warehouse Staff",
        "Operational access to assigned warehouses. No administration.",
        {
            P.PRODUCTS_READ,
            P.GRADES_READ,
            P.CRATE_TYPES_READ,
            P.WAREHOUSES_READ,
            P.LOCATIONS_READ,
            P.PO_READ,
            P.GRN_READ,
            P.GRN_MANAGE,
            P.BATCHES_READ,
            P.PUTAWAY,
            P.INVENTORY_READ,
            P.TR_REQUEST,
            P.TR_COMPLETE,
            P.ADJ_REQUEST,
            P.COUNT_CREATE,
            P.WASTE_RECORD,
            P.SO_READ,
            P.AVAILABILITY,
            P.PICK_READ,
            P.PICK_COMPLETE,
            P.DISPATCH_CREATE,
            P.TRACE_READ,
            P.DASHBOARD,
            P.REPORTS,
            P.ALERTS_READ,
            P.OFFLINE_USE,
            P.STOCK_RECEIVE,
            P.STOCK_ISSUE,
        },
    ),
    "QUALITY_INSPECTOR": (
        "Quality Inspector",
        "Quality workflows (later phases). Read access to product master data.",
        {
            P.PRODUCTS_READ,
            P.GRADES_READ,
            P.SHELF_LIFE_READ,
            P.CRATE_TYPES_READ,
            P.SUPPLIERS_READ,
            P.WAREHOUSES_READ,
            P.PO_READ,
            P.GRN_READ,
            P.QC_READ,
            P.QC_INSPECT,
            P.BATCHES_READ,
            P.INVENTORY_READ,
            P.WASTE_RECORD,
            P.TRACE_READ,
            P.DASHBOARD,
            P.REPORTS,
            P.ALERTS_READ,
            P.OFFLINE_USE,
        },
    ),
    "SALES_STAFF": (
        "Sales Staff",
        "Sales orders: create, edit and submit; check availability; customer traceability.",
        {
            P.PRODUCTS_READ,
            P.GRADES_READ,
            P.CUSTOMERS_READ,
            P.WAREHOUSES_READ,
            P.BATCHES_READ,
            P.INVENTORY_READ,
            P.SO_READ,
            P.SO_CREATE,
            P.SO_EDIT,
            P.SO_SUBMIT,
            P.AVAILABILITY,
            P.PICK_READ,
            P.TRACE_READ,
            P.DASHBOARD,
            P.REPORTS,
            P.ALERTS_READ,
            P.REPORTS_EXPORT,
        },
    ),
}
