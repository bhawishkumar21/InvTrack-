"""Reports of the simplified stock system (Phase 6). Read-only.

They run on the existing report engine (services/reports): every report is ONE SQL query, and
search, sorting, pagination, totals across all pages and the CSV / PDF exports are applied by the
engine to that same query, so an export always matches the screen.

Stock, availability and value use the shared definitions of services/stock_insight (the same as
the dashboard, the analytics and the low-stock alerts). Quantities are whole numbers in each
product's own unit (`unit` column): a total over several products adds different units, as the
dashboard's "stock on hand" does.

Every report needs `reports.read` plus the permissions listed in `requires`, matching the
screens that show the same data (stock: inventory.read; dealer prices: suppliers.read;
valuation: analytics.read; purchase orders: purchase_orders.read).
"""

from typing import Any

from sqlalchemy import Boolean, Numeric, and_, case, cast, func, or_, select
from sqlalchemy.orm import aliased

from app.core.permissions import P
from app.core.time import business_day_bounds_utc, business_today
from app.models.identity import User
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, Supplier, SupplierPrice
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch
from app.models.stock_moves import StockIssue, StockReceipt
from app.models.warehouse import Warehouse
from app.services.context import Actor
from app.services.low_stock import OPEN_PO_STATUSES
from app.services.report_defs import RF, C, ReportDef, _dates, _scope
from app.services.stock_insight import (
    age_band,
    age_days,
    available_sum,
    current_prices,
    not_quarantine,
    on_hand_sum,
    preferred_prices,
    priced_qty_sum,
    unpriced_qty_sum,
    value_sum,
    visible,
)

SIMPLE = "simple"
INV = (P.INVENTORY_READ.value,)
PRODUCT_COLS = [C("sku", "Code"), C("product", "Product"), C("unit", "Unit")]


def _product(stmt: Any, f: RF, col: Any) -> Any:
    return stmt.where(col == f.product_id) if f.product_id else stmt


def _dealer(stmt: Any, f: RF, col: Any) -> Any:
    return stmt.where(col == f.supplier_id) if f.supplier_id else stmt


#: Rounding works on numeric (not float) values: cast first so money stays exact.
NUMERIC = Numeric(18, 4)


def _round(x: Any, n: int = 2) -> Any:
    return func.round(cast(x, NUMERIC), n)


# ----------------------------------------------------------------------------- stock


def _stock_summary(actor: Actor, f: RF) -> Any:
    stmt = (
        select(
            Warehouse.code.label("warehouse"),
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            func.count(func.distinct(case((InventoryBalance.crates > 0, Batch.id)))).label(
                "batches"
            ),
            on_hand_sum().label("on_hand"),
            available_sum().label("available"),
        )
        .select_from(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .join(Warehouse, Warehouse.id == InventoryBalance.warehouse_id)
        .where(not_quarantine())
        .group_by(Warehouse.id, Product.id)
        .having(on_hand_sum() > 0)
    )
    stmt = _scope(stmt, actor, InventoryBalance.warehouse_id, f)
    return _dealer(_product(stmt, f, Batch.product_id), f, Batch.supplier_id)


def _stock_in(actor: Actor, f: RF) -> Any:
    stmt = (
        select(
            StockReceipt.receipt_number.label("number"),
            StockReceipt.received_date.label("received_date"),
            StockReceipt.performed_at.label("recorded_at"),
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            Supplier.name.label("dealer"),
            Warehouse.code.label("warehouse"),
            Batch.batch_code.label("batch"),
            StockReceipt.quantity.label("quantity"),
            StockReceipt.unit_cost.label("unit_cost"),
            (StockReceipt.unit_cost * StockReceipt.quantity).label("total_cost"),
            PurchaseOrder.po_number.label("po_number"),
            StockReceipt.lot_number.label("lot_number"),
            StockReceipt.reference.label("reference"),
            User.full_name.label("performed_by"),
        )
        .select_from(StockReceipt)
        .join(Product, Product.id == StockReceipt.product_id)
        .join(Supplier, Supplier.id == StockReceipt.supplier_id)
        .join(Warehouse, Warehouse.id == StockReceipt.warehouse_id)
        .join(Batch, Batch.id == StockReceipt.batch_id)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == StockReceipt.po_id)
        .outerjoin(User, User.id == StockReceipt.performed_by)
    )
    stmt = _scope(stmt, actor, StockReceipt.warehouse_id, f)
    stmt = _dates(stmt, StockReceipt.received_date, f, is_date=True)
    return _dealer(_product(stmt, f, StockReceipt.product_id), f, StockReceipt.supplier_id)


def _stock_out(actor: Actor, f: RF) -> Any:
    qty = -InventoryMovement.crates_delta
    used = (
        select(
            InventoryMovement.reference_id.label("issue_id"),
            func.count(func.distinct(InventoryMovement.batch_id)).label("batches"),
            func.sum(qty * Batch.unit_price).label("cost"),
            func.sum(case((Batch.unit_price.is_(None), qty), else_=0)).label("unpriced"),
        )
        .join(Batch, Batch.id == InventoryMovement.batch_id)
        .where(
            InventoryMovement.reference_type == "stock_issue",
            InventoryMovement.movement_type == "STOCK_OUT",
        )
        .group_by(InventoryMovement.reference_id)
        .subquery()
    )
    stmt = (
        select(
            StockIssue.issue_number.label("number"),
            StockIssue.performed_at.label("issued_at"),
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            Warehouse.code.label("warehouse"),
            StockIssue.quantity.label("quantity"),
            StockIssue.reason.label("reason"),
            StockIssue.reference.label("reference"),
            func.coalesce(used.c.batches, 0).label("batches_used"),
            _round(func.coalesce(used.c.cost, 0)).label("cost"),
            func.coalesce(used.c.unpriced, 0).label("unpriced_qty"),
            User.full_name.label("performed_by"),
        )
        .select_from(StockIssue)
        .join(Product, Product.id == StockIssue.product_id)
        .join(Warehouse, Warehouse.id == StockIssue.warehouse_id)
        .outerjoin(used, used.c.issue_id == StockIssue.id)
        .outerjoin(User, User.id == StockIssue.performed_by)
    )
    stmt = _scope(stmt, actor, StockIssue.warehouse_id, f)
    stmt = _dates(stmt, StockIssue.performed_at, f)
    return _product(stmt, f, StockIssue.product_id)


def _ledger(actor: Actor, f: RF) -> Any:
    delta = InventoryMovement.crates_delta
    stmt = (
        select(
            InventoryMovement.occurred_at.label("occurred_at"),
            InventoryMovement.movement_type.label("type"),
            func.coalesce(
                StockReceipt.receipt_number,
                StockIssue.issue_number,
                InventoryMovement.reference_type,
            ).label("document"),
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            Batch.batch_code.label("batch"),
            Supplier.name.label("dealer"),
            Warehouse.code.label("warehouse"),
            func.greatest(delta, 0).label("qty_in"),
            func.greatest(-delta, 0).label("qty_out"),
            delta.label("net"),
            InventoryMovement.balance_after_crates.label("batch_balance"),
            StockIssue.reason.label("reason"),
            User.full_name.label("performed_by"),
        )
        .select_from(InventoryMovement)
        .join(Product, Product.id == InventoryMovement.product_id)
        .join(Batch, Batch.id == InventoryMovement.batch_id)
        .outerjoin(Supplier, Supplier.id == Batch.supplier_id)
        .join(Warehouse, Warehouse.id == InventoryMovement.warehouse_id)
        .outerjoin(
            StockReceipt,
            and_(
                InventoryMovement.reference_type == "stock_receipt",
                StockReceipt.id == InventoryMovement.reference_id,
            ),
        )
        .outerjoin(
            StockIssue,
            and_(
                InventoryMovement.reference_type == "stock_issue",
                StockIssue.id == InventoryMovement.reference_id,
            ),
        )
        .outerjoin(User, User.id == InventoryMovement.actor_id)
    )
    stmt = _scope(stmt, actor, InventoryMovement.warehouse_id, f)
    stmt = _dates(stmt, InventoryMovement.occurred_at, f)
    return _dealer(_product(stmt, f, InventoryMovement.product_id), f, Batch.supplier_id)


def _batch_aging(actor: Actor, f: RF) -> Any:
    today = business_today()
    stmt = (
        select(
            Batch.batch_code.label("batch"),
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            Supplier.name.label("dealer"),
            Warehouse.code.label("warehouse"),
            Batch.received_date.label("received_date"),
            age_days(today).label("age_days"),
            age_band(today).label("age_band"),
            Batch.supplier_best_before.label("expiry_date"),
            cast(func.coalesce(Batch.supplier_best_before < today, False), Boolean).label(
                "expired"
            ),
            on_hand_sum().label("remaining"),
            Batch.unit_price.label("unit_cost"),
        )
        .select_from(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .outerjoin(Supplier, Supplier.id == Batch.supplier_id)
        .join(Warehouse, Warehouse.id == InventoryBalance.warehouse_id)
        .where(not_quarantine())
        .group_by(Batch.id, Product.id, Supplier.id, Warehouse.id)
        .having(on_hand_sum() > 0)
    )
    stmt = _scope(stmt, actor, InventoryBalance.warehouse_id, f)
    stmt = _dates(stmt, Batch.received_date, f, is_date=True)
    return _dealer(_product(stmt, f, Batch.product_id), f, Batch.supplier_id)


def _valuation(actor: Actor, f: RF) -> Any:
    priced = priced_qty_sum()
    stmt = (
        select(
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            on_hand_sum().label("on_hand"),
            priced.label("valued_qty"),
            unpriced_qty_sum().label("unpriced_qty"),
            _round(value_sum()).label("value"),
            _round(value_sum() / func.nullif(priced, 0)).label("avg_unit_cost"),
            _round(priced * 100.0 / func.nullif(on_hand_sum(), 0), 1).label("coverage_pct"),
        )
        .select_from(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .where(not_quarantine())
        .group_by(Product.id)
        .having(on_hand_sum() > 0)
    )
    stmt = _scope(stmt, actor, InventoryBalance.warehouse_id, f)
    return _dealer(_product(stmt, f, Batch.product_id), f, Batch.supplier_id)


# ----------------------------------------------------------------------------- low stock


def _available_all() -> Any:
    """Available per product over ALL warehouses: the low-stock rule is product-wide (the same
    figure as the low-stock alerts and the Alerts page)."""
    return (
        select(InventoryBalance.product_id.label("product_id"), available_sum().label("qty"))
        .where(not_quarantine())
        .group_by(InventoryBalance.product_id)
        .subquery()
    )


def _low_stock(actor: Actor, f: RF) -> Any:
    av = _available_all()
    available = func.coalesce(av.c.qty, 0)
    stmt = (
        select(
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            available.label("available"),
            Product.min_stock_level.label("min_stock_level"),
            (Product.min_stock_level - available).label("shortfall"),
            Product.reorder_qty.label("reorder_qty"),
            case((available <= 0, "OUT_OF_STOCK"), else_="LOW").label("status"),
        )
        .select_from(Product)
        .outerjoin(av, av.c.product_id == Product.id)
        .where(
            Product.is_active.is_(True),
            Product.min_stock_level > 0,
            available <= Product.min_stock_level,
        )
    )
    return _product(stmt, f, Product.id)


def _reorder(actor: Actor, f: RF) -> Any:
    av = _available_all()
    available = func.coalesce(av.c.qty, 0)
    pp = preferred_prices()
    # Phase 7: the product's configured preferred dealer (when active) wins over the cheapest.
    pref = aliased(Supplier)
    cp = current_prices()
    use_pref = and_(Product.preferred_supplier_id.is_not(None), pref.is_active.is_(True))
    dealer_id = case((use_pref, pref.id), else_=pp.c.supplier_id)
    dealer_name = case((use_pref, pref.name), else_=pp.c.name)
    price = case((use_pref, cp.c.unit_price), else_=pp.c.unit_price)
    open_po = (
        select(
            PurchaseOrderItem.product_id.label("product_id"),
            func.count(func.distinct(PurchaseOrder.id)).label("n"),
        )
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.po_id)
        .where(PurchaseOrder.status.in_(OPEN_PO_STATUSES))
        .group_by(PurchaseOrderItem.product_id)
        .subquery()
    )
    stmt = (
        select(
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            available.label("available"),
            Product.min_stock_level.label("min_stock_level"),
            Product.reorder_qty.label("suggested_qty"),
            dealer_name.label("preferred_dealer"),
            price.label("dealer_price"),
            _round(price * Product.reorder_qty).label("estimated_amount"),
            case(
                (price.is_(None), "No current dealer price"),
                (use_pref, "Preferred dealer price"),
                else_="Current dealer price",
            ).label("price_status"),
            func.coalesce(open_po.c.n, 0).label("open_orders"),
        )
        .select_from(Product)
        .outerjoin(av, av.c.product_id == Product.id)
        .outerjoin(pp, pp.c.product_id == Product.id)
        .outerjoin(pref, pref.id == Product.preferred_supplier_id)
        .outerjoin(
            cp,
            and_(cp.c.product_id == Product.id, cp.c.supplier_id == Product.preferred_supplier_id),
        )
        .outerjoin(open_po, open_po.c.product_id == Product.id)
        .where(
            Product.is_active.is_(True),
            Product.min_stock_level > 0,
            available <= Product.min_stock_level,
        )
    )
    return _dealer(_product(stmt, f, Product.id), f, dealer_id)


# ----------------------------------------------------------------------------- purchasing


def _purchase_orders(actor: Actor, f: RF) -> Any:
    received = (
        select(
            StockReceipt.po_item_id.label("item_id"),
            func.sum(StockReceipt.quantity).label("qty"),
        )
        .where(StockReceipt.po_item_id.is_not(None))
        .group_by(StockReceipt.po_item_id)
        .subquery()
    )
    ordered = func.coalesce(PurchaseOrderItem.ordered_crates, 0)
    got = func.coalesce(received.c.qty, 0)
    items = (
        select(
            PurchaseOrderItem.po_id.label("po_id"),
            func.count(PurchaseOrderItem.id).label("lines"),
            func.sum(ordered).label("ordered"),
            func.sum(got).label("received"),
            func.sum(func.greatest(ordered - got, 0)).label("outstanding"),
            func.sum(
                case(
                    (
                        PurchaseOrderItem.price_unit == "CRATE",
                        PurchaseOrderItem.ordered_crates * PurchaseOrderItem.unit_price,
                    ),
                    else_=0,
                )
            ).label("value"),
        )
        .outerjoin(received, received.c.item_id == PurchaseOrderItem.id)
        .group_by(PurchaseOrderItem.po_id)
    )
    items_sq = _product(items, f, PurchaseOrderItem.product_id).subquery()
    stmt = (
        select(
            PurchaseOrder.po_number.label("number"),
            PurchaseOrder.order_date.label("order_date"),
            PurchaseOrder.expected_date.label("expected_date"),
            Supplier.name.label("dealer"),
            Warehouse.code.label("warehouse"),
            PurchaseOrder.status.label("status"),
            items_sq.c.lines.label("lines"),
            items_sq.c.ordered.label("ordered_qty"),
            items_sq.c.received.label("received_qty"),
            items_sq.c.outstanding.label("outstanding_qty"),
            _round(items_sq.c.value).label("order_value"),
        )
        .select_from(PurchaseOrder)
        .join(items_sq, items_sq.c.po_id == PurchaseOrder.id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(Warehouse, Warehouse.id == PurchaseOrder.warehouse_id)
    )
    stmt = _scope(stmt, actor, PurchaseOrder.warehouse_id, f)
    stmt = _dates(stmt, PurchaseOrder.order_date, f, is_date=True)
    return _dealer(stmt, f, PurchaseOrder.supplier_id)


def _product_inventory(actor: Actor, f: RF) -> Any:
    stock_q = (
        select(
            InventoryBalance.product_id.label("product_id"),
            on_hand_sum().label("on_hand"),
            available_sum().label("available"),
            func.count(func.distinct(case((InventoryBalance.crates > 0, Batch.id)))).label("n"),
        )
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .where(not_quarantine(), visible(InventoryBalance.warehouse_id, actor))
        .group_by(InventoryBalance.product_id)
    )
    if f.warehouse_id:
        stock_q = stock_q.where(InventoryBalance.warehouse_id == f.warehouse_id)
    stock = stock_q.subquery()
    mtype = InventoryMovement.movement_type
    flows_q = (
        select(
            InventoryMovement.product_id.label("product_id"),
            func.sum(case((mtype == "STOCK_IN", InventoryMovement.crates_delta), else_=0)).label(
                "qty_in"
            ),
            func.sum(case((mtype == "STOCK_OUT", -InventoryMovement.crates_delta), else_=0)).label(
                "qty_out"
            ),
        )
        .where(visible(InventoryMovement.warehouse_id, actor))
        .group_by(InventoryMovement.product_id)
    )
    if f.warehouse_id:
        flows_q = flows_q.where(InventoryMovement.warehouse_id == f.warehouse_id)
    if f.date_from:
        flows_q = flows_q.where(
            InventoryMovement.occurred_at >= business_day_bounds_utc(f.date_from)[0]
        )
    if f.date_to:
        flows_q = flows_q.where(
            InventoryMovement.occurred_at < business_day_bounds_utc(f.date_to)[1]
        )
    flows = flows_q.subquery()
    last_q = (
        select(
            StockReceipt.product_id.label("product_id"),
            func.max(StockReceipt.received_date).label("last"),
        )
        .where(visible(StockReceipt.warehouse_id, actor))
        .group_by(StockReceipt.product_id)
    )
    if f.warehouse_id:
        last_q = last_q.where(StockReceipt.warehouse_id == f.warehouse_id)
    last = last_q.subquery()
    on_hand = func.coalesce(stock.c.on_hand, 0)
    available = func.coalesce(stock.c.available, 0)
    stmt = (
        select(
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            case((Product.is_active, "Active"), else_="Inactive").label("state"),
            on_hand.label("on_hand"),
            available.label("available"),
            Product.min_stock_level.label("min_stock_level"),
            Product.reorder_qty.label("reorder_qty"),
            case(
                (available <= 0, "OUT"),
                (Product.min_stock_level <= 0, "NO_MINIMUM"),
                (available <= Product.min_stock_level, "LOW"),
                else_="OK",
            ).label("status"),
            func.coalesce(stock.c.n, 0).label("batches"),
            func.coalesce(flows.c.qty_in, 0).label("received_in_period"),
            func.coalesce(flows.c.qty_out, 0).label("issued_in_period"),
            last.c.last.label("last_received"),
        )
        .select_from(Product)
        .outerjoin(stock, stock.c.product_id == Product.id)
        .outerjoin(flows, flows.c.product_id == Product.id)
        .outerjoin(last, last.c.product_id == Product.id)
        .where(or_(Product.is_active.is_(True), on_hand > 0))
    )
    return _product(stmt, f, Product.id)


def _dealer_purchases(actor: Actor, f: RF) -> Any:
    cp = current_prices()
    total = StockReceipt.unit_cost * StockReceipt.quantity
    stmt = (
        select(
            Supplier.name.label("dealer"),
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            func.count(StockReceipt.id).label("receipts"),
            func.sum(StockReceipt.quantity).label("quantity"),
            _round(func.sum(total)).label("total_cost"),
            _round(func.sum(total) / func.nullif(func.sum(StockReceipt.quantity), 0)).label(
                "avg_unit_cost"
            ),
            func.min(StockReceipt.unit_cost).label("min_unit_cost"),
            func.max(StockReceipt.unit_cost).label("max_unit_cost"),
            func.max(StockReceipt.received_date).label("last_received"),
            cp.c.unit_price.label("current_price"),
        )
        .select_from(StockReceipt)
        .join(Supplier, Supplier.id == StockReceipt.supplier_id)
        .join(Product, Product.id == StockReceipt.product_id)
        .outerjoin(
            cp,
            and_(
                cp.c.product_id == StockReceipt.product_id,
                cp.c.supplier_id == StockReceipt.supplier_id,
            ),
        )
        .group_by(Supplier.id, Product.id, cp.c.unit_price)
    )
    stmt = _scope(stmt, actor, StockReceipt.warehouse_id, f)
    stmt = _dates(stmt, StockReceipt.received_date, f, is_date=True)
    return _dealer(_product(stmt, f, StockReceipt.product_id), f, StockReceipt.supplier_id)


def _price_history(actor: Actor, f: RF) -> Any:
    ranked = select(
        SupplierPrice.id,
        SupplierPrice.supplier_id,
        SupplierPrice.product_id,
        SupplierPrice.unit_price,
        SupplierPrice.recorded_at,
        SupplierPrice.recorded_by,
        SupplierPrice.notes,
        func.lag(SupplierPrice.unit_price)
        .over(
            partition_by=(SupplierPrice.supplier_id, SupplierPrice.product_id),
            order_by=(SupplierPrice.recorded_at, SupplierPrice.id),
        )
        .label("previous"),
    ).subquery()
    recorder = aliased(User)
    change = ranked.c.unit_price - ranked.c.previous
    stmt = (
        select(
            ranked.c.recorded_at.label("recorded_at"),
            Supplier.name.label("dealer"),
            Product.sku.label("sku"),
            Product.name.label("product"),
            Product.unit.label("unit"),
            ranked.c.unit_price.label("price"),
            ranked.c.previous.label("previous_price"),
            change.label("change"),
            _round(change * 100.0 / func.nullif(ranked.c.previous, 0), 1).label("change_pct"),
            recorder.full_name.label("recorded_by"),
            ranked.c.notes.label("notes"),
        )
        .select_from(ranked)
        .join(Supplier, Supplier.id == ranked.c.supplier_id)
        .join(Product, Product.id == ranked.c.product_id)
        .outerjoin(recorder, recorder.id == ranked.c.recorded_by)
    )
    stmt = _dates(stmt, ranked.c.recorded_at, f)
    return _dealer(_product(stmt, f, ranked.c.product_id), f, ranked.c.supplier_id)


# ----------------------------------------------------------------------------- registry

WPD = ["warehouse", "product", "dealer"]


def _def(
    key: str, title: str, description: str, columns: list[Any], build: Any, default_sort: str,
    search: list[str], totals: list[str], filters: list[str], date_basis: str | None,
    requires: tuple[str, ...],
) -> ReportDef:  # fmt: skip
    return ReportDef(
        key, title, description, columns, build, default_sort, search, totals, filters,
        date_basis, SIMPLE, requires,
    )  # fmt: skip


DEFS: dict[str, ReportDef] = {
    r.key: r
    for r in [
        _def(
            "stock-summary",
            "Inventory summary",
            "Stock on hand and available per warehouse and product (snapshot now). Quarantined "
            "stock of the earlier workflow is excluded.",
            [
                C("warehouse", "Warehouse"),
                *PRODUCT_COLS,
                C("batches", "Batches", "int"),
                C("on_hand", "On hand", "int"),
                C("available", "Available", "int"),
            ],  # fmt: skip
            _stock_summary,
            "product",
            ["warehouse", "sku", "product"],
            ["batches", "on_hand", "available"],
            WPD,
            None,
            INV,
        ),
        _def(
            "product-inventory",
            "Product-wise inventory",
            "Every active product (and inactive products still holding stock): stock, minimum, "
            "status, batches, and Stock In / Stock Out in the date range.",
            [
                *PRODUCT_COLS,
                C("state", "Product"),
                C("on_hand", "On hand", "int"),
                C("available", "Available", "int"),
                C("min_stock_level", "Minimum", "int"),
                C("reorder_qty", "Reorder qty", "int"),
                C("status", "Status"),
                C("batches", "Batches", "int"),
                C("received_in_period", "Stock In (period)", "int"),
                C("issued_in_period", "Stock Out (period)", "int"),
                C("last_received", "Last received", "date"),
            ],  # fmt: skip
            _product_inventory,
            "product",
            ["sku", "product", "status"],
            ["on_hand", "available", "batches", "received_in_period", "issued_in_period"],
            ["warehouse", "product", "date"],
            "Stock In / Stock Out time (stock figures are a snapshot)",
            INV,
        ),
        _def(
            "stock-in",
            "Stock In history",
            "Every confirmed Stock In receipt with its batch, dealer and purchase cost. Dated by "
            "the received date entered; Recorded is when it was entered (the ledger time used by "
            "the trend charts).",
            [
                C("number", "Receipt"),
                C("received_date", "Received", "date"),
                C("recorded_at", "Recorded", "datetime"),
                *PRODUCT_COLS,
                C("dealer", "Dealer"),
                C("warehouse", "Warehouse"),
                C("batch", "Batch"),
                C("quantity", "Quantity", "int"),
                C("unit_cost", "Unit cost", "money"),
                C("total_cost", "Total cost", "money"),
                C("po_number", "Purchase order"),
                C("lot_number", "Dealer lot"),
                C("reference", "Reference"),
                C("performed_by", "Received by"),
            ],  # fmt: skip
            _stock_in,
            "-received_date",
            ["number", "sku", "product", "dealer", "batch", "lot_number", "reference"],
            ["quantity", "total_cost"],
            [*WPD, "date"],
            "Received date",
            INV,
        ),
        _def(
            "stock-out",
            "Stock Out history",
            "Every confirmed Stock Out issue, the number of batches it used (first in, first "
            "out) and the purchase cost of the stock issued.",
            [
                C("number", "Issue"),
                C("issued_at", "Issued", "datetime"),
                *PRODUCT_COLS,
                C("warehouse", "Warehouse"),
                C("quantity", "Quantity", "int"),
                C("reason", "Reason"),
                C("reference", "Issued to / reference"),
                C("batches_used", "Batches used", "int"),
                C("cost", "Cost of stock", "money"),
                C("unpriced_qty", "Unpriced qty", "int"),
                C("performed_by", "Issued by"),
            ],  # fmt: skip
            _stock_out,
            "-issued_at",
            ["number", "sku", "product", "reason", "reference"],
            ["quantity", "cost", "unpriced_qty"],
            ["warehouse", "product", "date"],
            "Issue time",
            INV,
        ),
        _def(
            "stock-ledger",
            "Stock movements",
            "The append-only stock ledger: one row per batch movement (a Stock Out that used "
            "three batches has three rows).",
            [
                C("occurred_at", "When", "datetime"),
                C("type", "Type"),
                C("document", "Document"),
                *PRODUCT_COLS,
                C("batch", "Batch"),
                C("dealer", "Dealer"),
                C("warehouse", "Warehouse"),
                C("qty_in", "In", "int"),
                C("qty_out", "Out", "int"),
                C("net", "Net", "int"),
                C("batch_balance", "Batch balance after", "int"),
                C("reason", "Reason"),
                C("performed_by", "By"),
            ],  # fmt: skip
            _ledger,
            "-occurred_at",
            ["type", "document", "sku", "product", "batch"],
            ["qty_in", "qty_out", "net"],
            [*WPD, "date"],
            "Movement time",
            INV,
        ),
        _def(
            "batch-aging",
            "Batch inventory and aging",
            "Batches with stock, oldest first: days since received (independent of expiry), "
            "expiry date and purchase cost.",
            [
                C("batch", "Batch"),
                *PRODUCT_COLS,
                C("dealer", "Dealer"),
                C("warehouse", "Warehouse"),
                C("received_date", "Received", "date"),
                C("age_days", "Age (days)", "int"),
                C("age_band", "Age band"),
                C("expiry_date", "Expiry", "date"),
                C("expired", "Expired"),
                C("remaining", "Remaining", "int"),
                C("unit_cost", "Unit cost", "money"),
            ],  # fmt: skip
            _batch_aging,
            "-age_days",
            ["batch", "sku", "product", "dealer", "age_band"],
            ["remaining"],
            [*WPD, "date"],
            "Received date",
            INV,
        ),
        _def(
            "valuation",
            "Stock valuation",
            "On-hand stock x the purchase cost stored on each batch. Batches without a cost are "
            "not valued: see Unpriced qty and Coverage.",
            [
                *PRODUCT_COLS,
                C("on_hand", "On hand", "int"),
                C("valued_qty", "Valued qty", "int"),
                C("unpriced_qty", "Unpriced qty", "int"),
                C("value", "Value", "money"),
                C("avg_unit_cost", "Avg unit cost", "money"),
                C("coverage_pct", "Coverage %", "pct"),
            ],  # fmt: skip
            _valuation,
            "-value",
            ["sku", "product"],
            ["on_hand", "valued_qty", "unpriced_qty", "value"],
            WPD,
            None,
            (*INV, P.ANALYTICS.value),
        ),
        _def(
            "low-stock",
            "Low-stock products",
            "Active products whose available stock (all warehouses) is at or below their "
            "minimum stock level: the same rule as the low-stock alerts.",
            [
                *PRODUCT_COLS,
                C("available", "Available", "int"),
                C("min_stock_level", "Minimum", "int"),
                C("shortfall", "Shortfall", "int"),
                C("reorder_qty", "Reorder qty", "int"),
                C("status", "Status"),
            ],  # fmt: skip
            _low_stock,
            "-shortfall",
            ["sku", "product", "status"],
            ["shortfall", "reorder_qty"],
            ["product"],
            None,
            INV,
        ),
        _def(
            "reorder",
            "Reorder suggestions",
            "Low-stock products with the suggested quantity, the dealer to reorder from (the "
            "product's preferred dealer when it is active, otherwise the cheapest active "
            "dealer), its current price and the estimated amount. Rows without a dealer price "
            "have no estimate (the total covers priced rows only).",
            [
                *PRODUCT_COLS,
                C("available", "Available", "int"),
                C("min_stock_level", "Minimum", "int"),
                C("suggested_qty", "Suggested qty", "int"),
                C("preferred_dealer", "Preferred dealer"),
                C("dealer_price", "Dealer price", "money"),
                C("estimated_amount", "Estimated amount", "money"),
                C("price_status", "Price"),
                C("open_orders", "Open orders", "int"),
            ],  # fmt: skip
            _reorder,
            "product",
            ["sku", "product", "preferred_dealer"],
            ["suggested_qty", "estimated_amount"],
            ["product", "dealer"],
            None,
            (*INV, P.SUPPLIERS_READ.value),
        ),
        _def(
            "purchase-orders",
            "Purchase orders",
            "Ordered vs received through Stock In per purchase order. Outstanding is counted "
            "per line; the value covers lines priced per unit.",
            [
                C("number", "PO"),
                C("order_date", "Order date", "date"),
                C("expected_date", "Expected", "date"),
                C("dealer", "Dealer"),
                C("warehouse", "Warehouse"),
                C("status", "Status"),
                C("lines", "Lines", "int"),
                C("ordered_qty", "Ordered", "int"),
                C("received_qty", "Received (Stock In)", "int"),
                C("outstanding_qty", "Outstanding", "int"),
                C("order_value", "Order value", "money"),
            ],  # fmt: skip
            _purchase_orders,
            "-order_date",
            ["number", "dealer", "status"],
            ["ordered_qty", "received_qty", "outstanding_qty", "order_value"],
            [*WPD, "date"],
            "Order date",
            (P.PO_READ.value,),
        ),
        _def(
            "dealer-purchases",
            "Dealer purchasing",
            "Stock received from each dealer per product: receipts, quantity, spend and costs, "
            "with the dealer's current price.",
            [
                C("dealer", "Dealer"),
                *PRODUCT_COLS,
                C("receipts", "Receipts", "int"),
                C("quantity", "Quantity", "int"),
                C("total_cost", "Total cost", "money"),
                C("avg_unit_cost", "Avg unit cost", "money"),
                C("min_unit_cost", "Lowest cost", "money"),
                C("max_unit_cost", "Highest cost", "money"),
                C("last_received", "Last received", "date"),
                C("current_price", "Current price", "money"),
            ],  # fmt: skip
            _dealer_purchases,
            "dealer",
            ["dealer", "sku", "product"],
            ["receipts", "quantity", "total_cost"],
            [*WPD, "date"],
            "Received date",
            (*INV, P.SUPPLIERS_READ.value),
        ),
        _def(
            "price-history",
            "Dealer price history",
            "Every recorded dealer price with the change from that dealer's previous price for "
            "the product. Nothing is ever overwritten.",
            [
                C("recorded_at", "Recorded", "datetime"),
                C("dealer", "Dealer"),
                *PRODUCT_COLS,
                C("price", "Price", "money"),
                C("previous_price", "Previous", "money"),
                C("change", "Change", "money"),
                C("change_pct", "Change %", "pct"),
                C("recorded_by", "Recorded by"),
                C("notes", "Notes", sortable=False),
            ],  # fmt: skip
            _price_history,
            "-recorded_at",
            ["dealer", "sku", "product"],
            [],
            ["product", "dealer", "date"],
            "Recorded time",
            (P.SUPPLIERS_READ.value,),
        ),
    ]
}

__all__ = ["DEFS"]
