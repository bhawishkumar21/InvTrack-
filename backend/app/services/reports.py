"""Operational reports (Phase 6). Read-only.

Every report is ONE SQL query (aggregated in the database). Filters, search, sorting,
totals and pagination are applied generically on top of it, and CSV / PDF exports run the
very same query, so an export always contains exactly the filtered data shown on screen
(up to `report_export_max_rows`). Every query is warehouse-scoped to the user.
"""

import csv
import io
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, case, cast, func, literal, select, true
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import business_today, utcnow
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Customer, Product, ProductGrade, Supplier
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch, InspectionResult, QualityInspection
from app.models.sales import Dispatch, DispatchLine, SalesOrder, SalesOrderLine
from app.models.stock_ops import WastageRecord
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.insight import ReportInfo, ReportResult
from app.services import reports_simple
from app.services.analytics import EXPIRY_CLASSES, _expiry_class
from app.services.context import Actor
from app.services.errors import Forbidden, NotFound, Unprocessable
from app.services.report_defs import RF, C, ReportDef, _dates, _pg, _scope

QTY = [C("crates", "Crates", "int"), C("kg", "Kg", "kg")]

# ----------------------------------------------------------------------------- definitions


def _inventory(actor: Actor, f: RF) -> Any:
    today = business_today()
    exp = func.coalesce(Batch.supplier_best_before < today, False)
    sale = and_(InventoryBalance.is_quarantine.is_(False), exp.is_(False))
    expd = and_(InventoryBalance.is_quarantine.is_(False), exp)
    quar = InventoryBalance.is_quarantine

    def s(cond: Any, col: Any) -> Any:
        return func.sum(case((cond, col), else_=0))

    stmt = (
        select(
            Warehouse.code.label("warehouse"),
            Product.name.label("product"),
            ProductGrade.name.label("grade"),
            s(sale, InventoryBalance.crates).label("saleable_crates"),
            s(sale, InventoryBalance.kg).label("saleable_kg"),
            s(sale, InventoryBalance.reserved_crates).label("reserved_crates"),
            s(sale, InventoryBalance.reserved_kg).label("reserved_kg"),
            (s(sale, InventoryBalance.crates) - s(sale, InventoryBalance.reserved_crates)).label(
                "available_crates"
            ),
            (s(sale, InventoryBalance.kg) - s(sale, InventoryBalance.reserved_kg)).label(
                "available_kg"
            ),
            s(expd, InventoryBalance.crates).label("expired_crates"),
            s(expd, InventoryBalance.kg).label("expired_kg"),
            s(quar, InventoryBalance.crates).label("quarantine_crates"),
            s(quar, InventoryBalance.kg).label("quarantine_kg"),
            func.count(func.distinct(Batch.id)).label("batches"),
        )
        .select_from(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .outerjoin(ProductGrade, ProductGrade.id == Batch.grade_id)
        .join(Warehouse, Warehouse.id == InventoryBalance.warehouse_id)
        .where((InventoryBalance.crates > 0) | (InventoryBalance.kg > 0))
        .group_by(Warehouse.code, Product.name, ProductGrade.name)
    )
    return _pg(
        _scope(stmt, actor, InventoryBalance.warehouse_id, f), f, Batch.product_id, Batch.grade_id
    )


def _movements(actor: Actor, f: RF) -> Any:
    stmt = (
        select(
            InventoryMovement.occurred_at.label("occurred_at"),
            InventoryMovement.movement_type.label("type"),
            Batch.batch_code.label("batch"),
            Product.name.label("product"),
            ProductGrade.name.label("grade"),
            Warehouse.code.label("warehouse"),
            WarehouseLocation.full_code.label("location"),
            InventoryMovement.crates_delta.label("crates"),
            InventoryMovement.kg_delta.label("kg"),
            InventoryMovement.balance_after_crates.label("after_crates"),
            InventoryMovement.balance_after_kg.label("after_kg"),
            InventoryMovement.reference_type.label("reference"),
        )
        .select_from(InventoryMovement)
        .join(Batch, Batch.id == InventoryMovement.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .outerjoin(ProductGrade, ProductGrade.id == Batch.grade_id)
        .join(Warehouse, Warehouse.id == InventoryMovement.warehouse_id)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryMovement.location_id)
    )
    stmt = _dates(
        _scope(stmt, actor, InventoryMovement.warehouse_id, f), InventoryMovement.occurred_at, f
    )
    return _pg(stmt, f, Batch.product_id, Batch.grade_id)


def _per_batch(actor: Actor, f: RF, *extra: Any, quarantine: bool | None = None) -> Any:
    stmt = (
        select(
            Batch.batch_code.label("batch"),
            Product.name.label("product"),
            ProductGrade.name.label("grade"),
            Warehouse.code.label("warehouse"),
            *extra,
            func.sum(InventoryBalance.crates).label("crates"),
            func.sum(InventoryBalance.kg).label("kg"),
        )
        .select_from(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .outerjoin(ProductGrade, ProductGrade.id == Batch.grade_id)
        .join(Warehouse, Warehouse.id == InventoryBalance.warehouse_id)
        .where((InventoryBalance.crates > 0) | (InventoryBalance.kg > 0))
    )
    if quarantine is not None:
        stmt = stmt.where(InventoryBalance.is_quarantine.is_(quarantine))
    return _pg(
        _scope(stmt, actor, InventoryBalance.warehouse_id, f), f, Batch.product_id, Batch.grade_id
    )


def _aging(actor: Actor, f: RF) -> Any:
    age = literal(business_today()) - Batch.received_date
    bucket = case(
        (age <= 3, "0-3"), (age <= 7, "4-7"), (age <= 14, "8-14"), (age <= 30, "15-30"), else_="30+"
    )
    stmt = _per_batch(
        actor,
        f,
        Batch.received_date.label("received_date"),
        age.label("age_days"),
        bucket.label("age_bucket"),
        Batch.is_quarantine.label("quarantine"),
    )
    stmt = stmt.group_by(Batch.id, Product.name, ProductGrade.name, Warehouse.code)
    return _dates(stmt, Batch.received_date, f, is_date=True)


def _expiry(actor: Actor, f: RF) -> Any:
    today = business_today()
    eff = func.coalesce(Batch.supplier_best_before, Batch.estimated_expiry_date)
    basis = case(
        (Batch.supplier_best_before.is_not(None), "Best-before (actual)"),
        (Batch.estimated_expiry_date.is_not(None), "Estimated"),
        else_="None",
    )
    stmt = _per_batch(
        actor,
        f,
        _expiry_class(today).label("expiry_class"),
        basis.label("basis"),
        eff.label("expiry_date"),
        (eff - literal(today)).label("days_left"),
        quarantine=False,
    )
    stmt = stmt.group_by(Batch.id, Product.name, ProductGrade.name, Warehouse.code)
    return _dates(stmt, eff, f, is_date=True)


def _wastage(actor: Actor, f: RF) -> Any:
    stmt = (
        select(
            WastageRecord.wastage_number.label("number"),
            WastageRecord.applied_at.label("applied_at"),
            WastageRecord.reason.label("reason"),
            Batch.batch_code.label("batch"),
            Product.name.label("product"),
            ProductGrade.name.label("grade"),
            Warehouse.code.label("warehouse"),
            WarehouseLocation.full_code.label("location"),
            WastageRecord.crates.label("crates"),
            WastageRecord.kg.label("kg"),
            WastageRecord.description.label("description"),
        )
        .select_from(WastageRecord)
        .join(Batch, Batch.id == WastageRecord.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .outerjoin(ProductGrade, ProductGrade.id == Batch.grade_id)
        .join(Warehouse, Warehouse.id == WastageRecord.warehouse_id)
        .join(WarehouseLocation, WarehouseLocation.id == WastageRecord.location_id)
        .where(WastageRecord.status == "APPLIED")
    )
    stmt = _dates(_scope(stmt, actor, WastageRecord.warehouse_id, f), WastageRecord.applied_at, f)
    return _pg(stmt, f, Batch.product_id, Batch.grade_id)


def _procurement(actor: Actor, f: RF) -> Any:
    stmt = (
        select(
            PurchaseOrder.po_number.label("number"),
            PurchaseOrder.order_date.label("order_date"),
            PurchaseOrder.expected_date.label("expected_date"),
            Supplier.name.label("supplier"),
            Warehouse.code.label("warehouse"),
            PurchaseOrder.status.label("status"),
            func.count(PurchaseOrderItem.id).label("lines"),
            func.sum(func.coalesce(PurchaseOrderItem.ordered_crates, 0)).label("ordered_crates"),
            func.sum(func.coalesce(PurchaseOrderItem.ordered_kg, 0)).label("ordered_kg"),
            func.sum(PurchaseOrderItem.received_crates).label("received_crates"),
            func.sum(PurchaseOrderItem.received_kg).label("received_kg"),
        )
        .select_from(PurchaseOrder)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(Warehouse, Warehouse.id == PurchaseOrder.warehouse_id)
        .join(PurchaseOrderItem, PurchaseOrderItem.po_id == PurchaseOrder.id)
        .group_by(PurchaseOrder.id, Supplier.name, Warehouse.code)
    )
    if f.product_id:
        stmt = stmt.where(PurchaseOrderItem.product_id == f.product_id)
    return _dates(
        _scope(stmt, actor, PurchaseOrder.warehouse_id, f),
        PurchaseOrder.order_date,
        f,
        is_date=True,
    )


def _receiving(actor: Actor, f: RF) -> Any:
    stmt = (
        select(
            GoodsReceipt.grn_number.label("number"),
            GoodsReceipt.received_at.label("received_at"),
            Supplier.name.label("supplier"),
            PurchaseOrder.po_number.label("po_number"),
            Warehouse.code.label("warehouse"),
            GoodsReceipt.status.label("status"),
            func.count(GoodsReceiptItem.id).label("lines"),
            func.sum(func.coalesce(GoodsReceiptItem.received_crates, 0)).label("crates"),
            func.sum(func.coalesce(GoodsReceiptItem.net_kg, 0)).label("kg"),
            GoodsReceipt.verified_at.label("verified_at"),
        )
        .select_from(GoodsReceipt)
        .join(Supplier, Supplier.id == GoodsReceipt.supplier_id)
        .join(PurchaseOrder, PurchaseOrder.id == GoodsReceipt.po_id)
        .join(Warehouse, Warehouse.id == GoodsReceipt.warehouse_id)
        .join(GoodsReceiptItem, GoodsReceiptItem.grn_id == GoodsReceipt.id)
        .group_by(GoodsReceipt.id, Supplier.name, PurchaseOrder.po_number, Warehouse.code)
    )
    if f.product_id:
        stmt = stmt.where(GoodsReceiptItem.product_id == f.product_id)
    return _dates(_scope(stmt, actor, GoodsReceipt.warehouse_id, f), GoodsReceipt.received_at, f)


def _quality(actor: Actor, f: RF) -> Any:
    acc, rej = InspectionResult.is_rejection.is_(False), InspectionResult.is_rejection.is_(True)
    stmt = (
        select(
            QualityInspection.inspection_number.label("number"),
            QualityInspection.inspected_at.label("inspected_at"),
            GoodsReceipt.grn_number.label("grn"),
            Product.name.label("product"),
            Supplier.name.label("supplier"),
            Warehouse.code.label("warehouse"),
            QualityInspection.is_final.label("final"),
            func.sum(case((acc, func.coalesce(InspectionResult.crates, 0)), else_=0)).label(
                "accepted_crates"
            ),
            func.sum(case((acc, func.coalesce(InspectionResult.kg, 0)), else_=0)).label(
                "accepted_kg"
            ),
            func.sum(case((rej, func.coalesce(InspectionResult.crates, 0)), else_=0)).label(
                "rejected_crates"
            ),
            func.sum(case((rej, func.coalesce(InspectionResult.kg, 0)), else_=0)).label(
                "rejected_kg"
            ),
        )
        .select_from(QualityInspection)
        .join(GoodsReceipt, GoodsReceipt.id == QualityInspection.grn_id)
        .join(Product, Product.id == QualityInspection.product_id)
        .join(Supplier, Supplier.id == QualityInspection.supplier_id)
        .join(Warehouse, Warehouse.id == QualityInspection.warehouse_id)
        .join(InspectionResult, InspectionResult.inspection_id == QualityInspection.id)
        .where(QualityInspection.status == "COMPLETED")
        .group_by(
            QualityInspection.id,
            GoodsReceipt.grn_number,
            Product.name,
            Supplier.name,
            Warehouse.code,
        )
    )
    if f.grade_id:
        stmt = stmt.where(InspectionResult.grade_id == f.grade_id)
    stmt = _pg(stmt, f, QualityInspection.product_id)
    return _dates(
        _scope(stmt, actor, QualityInspection.warehouse_id, f), QualityInspection.inspected_at, f
    )


def _sales(actor: Actor, f: RF) -> Any:
    shipped = (
        select(
            DispatchLine.order_line_id,
            func.sum(DispatchLine.crates).label("c"),
            func.sum(DispatchLine.kg).label("k"),
        )
        .join(Dispatch, Dispatch.id == DispatchLine.dispatch_id)
        .where(Dispatch.status == "DISPATCHED")
        .group_by(DispatchLine.order_line_id)
        .subquery()
    )
    stmt = (
        select(
            SalesOrder.order_number.label("number"),
            SalesOrder.order_date.label("order_date"),
            SalesOrder.requested_delivery_date.label("delivery_date"),
            Customer.name.label("customer"),
            Warehouse.code.label("warehouse"),
            SalesOrder.status.label("status"),
            func.count(SalesOrderLine.id).label("lines"),
            func.sum(func.coalesce(SalesOrderLine.ordered_crates, 0)).label("ordered_crates"),
            func.sum(func.coalesce(SalesOrderLine.ordered_kg, 0)).label("ordered_kg"),
            func.sum(func.coalesce(shipped.c.c, 0)).label("dispatched_crates"),
            func.sum(func.coalesce(shipped.c.k, 0)).label("dispatched_kg"),
        )
        .select_from(SalesOrder)
        .join(Customer, Customer.id == SalesOrder.customer_id)
        .join(Warehouse, Warehouse.id == SalesOrder.warehouse_id)
        .join(SalesOrderLine, SalesOrderLine.order_id == SalesOrder.id)
        .outerjoin(shipped, shipped.c.order_line_id == SalesOrderLine.id)
        .group_by(SalesOrder.id, Customer.name, Warehouse.code)
    )
    stmt = _pg(stmt, f, SalesOrderLine.product_id, SalesOrderLine.grade_id)
    return _dates(
        _scope(stmt, actor, SalesOrder.warehouse_id, f), SalesOrder.order_date, f, is_date=True
    )


def _dispatch(actor: Actor, f: RF) -> Any:
    stmt = (
        select(
            Dispatch.dispatch_number.label("number"),
            Dispatch.dispatched_at.label("dispatched_at"),
            Customer.name.label("customer"),
            SalesOrder.order_number.label("order"),
            Batch.batch_code.label("batch"),
            Product.name.label("product"),
            ProductGrade.name.label("grade"),
            Warehouse.code.label("warehouse"),
            WarehouseLocation.full_code.label("location"),
            DispatchLine.crates.label("crates"),
            DispatchLine.kg.label("kg"),
            Dispatch.vehicle_no.label("vehicle"),
        )
        .select_from(DispatchLine)
        .join(Dispatch, Dispatch.id == DispatchLine.dispatch_id)
        .join(SalesOrder, SalesOrder.id == Dispatch.order_id)
        .join(Customer, Customer.id == Dispatch.customer_id)
        .join(Batch, Batch.id == DispatchLine.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .outerjoin(ProductGrade, ProductGrade.id == Batch.grade_id)
        .join(Warehouse, Warehouse.id == Dispatch.warehouse_id)
        .join(WarehouseLocation, WarehouseLocation.id == DispatchLine.location_id)
        .where(Dispatch.status == "DISPATCHED")
    )
    stmt = _pg(stmt, f, Batch.product_id, Batch.grade_id)
    return _dates(_scope(stmt, actor, Dispatch.warehouse_id, f), Dispatch.dispatched_at, f)


def _warehouse_stock(actor: Actor, f: RF) -> Any:
    stmt = (
        select(
            Warehouse.code.label("warehouse"),
            WarehouseLocation.full_code.label("location"),
            WarehouseLocation.location_type.label("location_type"),
            Batch.batch_code.label("batch"),
            Product.name.label("product"),
            ProductGrade.name.label("grade"),
            InventoryBalance.is_quarantine.label("quarantine"),
            InventoryBalance.crates.label("crates"),
            InventoryBalance.kg.label("kg"),
            InventoryBalance.reserved_crates.label("reserved_crates"),
            InventoryBalance.reserved_kg.label("reserved_kg"),
        )
        .select_from(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .outerjoin(ProductGrade, ProductGrade.id == Batch.grade_id)
        .join(Warehouse, Warehouse.id == InventoryBalance.warehouse_id)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryBalance.location_id)
        .where((InventoryBalance.crates > 0) | (InventoryBalance.kg > 0))
    )
    return _pg(
        _scope(stmt, actor, InventoryBalance.warehouse_id, f), f, Batch.product_id, Batch.grade_id
    )


BATCH_COLS = [
    C("batch", "Batch"),
    C("product", "Product"),
    C("grade", "Grade"),
    C("warehouse", "Warehouse"),
]
WPG = ["warehouse", "product", "grade"]

REPORTS: dict[str, ReportDef] = {
    r.key: r
    for r in [
        ReportDef(
            "inventory",
            "Inventory summary",
            "Stock buckets per warehouse, product and grade (snapshot now).",
            [
                C("warehouse", "Warehouse"),
                C("product", "Product"),
                C("grade", "Grade"),
                C("saleable_crates", "Saleable crates", "int"),
                C("saleable_kg", "Saleable kg", "kg"),
                C("reserved_crates", "Reserved crates", "int"),
                C("reserved_kg", "Reserved kg", "kg"),
                C("available_crates", "Available crates", "int"),
                C("available_kg", "Available kg", "kg"),
                C("expired_crates", "Expired crates", "int"),
                C("expired_kg", "Expired kg", "kg"),
                C("quarantine_crates", "Quarantine crates", "int"),
                C("quarantine_kg", "Quarantine kg", "kg"),
                C("batches", "Batches", "int"),
            ],
            _inventory,
            "warehouse",
            ["warehouse", "product", "grade"],
            [
                "saleable_crates",
                "saleable_kg",
                "reserved_crates",
                "reserved_kg",
                "available_crates",
                "available_kg",
                "expired_crates",
                "expired_kg",
                "quarantine_crates",
                "quarantine_kg",
            ],
            WPG,
            None,
        ),
        ReportDef(
            "movements",
            "Stock movements",
            "The append-only stock ledger.",
            [
                C("occurred_at", "When", "datetime"),
                C("type", "Type"),
                *BATCH_COLS,
                C("location", "Location"),
                C("crates", "Crates Δ", "int"),
                C("kg", "Kg Δ", "kg"),
                C("after_crates", "Crates after", "int"),
                C("after_kg", "Kg after", "kg"),
                C("reference", "Document"),
            ],
            _movements,
            "-occurred_at",
            ["batch", "type", "location", "product"],
            ["crates", "kg"],
            [*WPG, "date"],
            "Movement time",
        ),
        ReportDef(
            "aging",
            "Batch aging",
            "Stock age since the batch was received (independent of expiry).",
            [
                *BATCH_COLS,
                C("received_date", "Received", "date"),
                C("age_days", "Age (days)", "int"),
                C("age_bucket", "Age band"),
                C("quarantine", "Quarantine"),
                *QTY,
            ],
            _aging,
            "-age_days",
            ["batch", "product", "age_bucket"],
            ["crates", "kg"],
            [*WPG, "date"],
            "Received date",
        ),
        ReportDef(
            "expiry",
            "Expiry",
            "Accepted batches with stock by expiry class. Estimated dates are labelled.",
            [
                *BATCH_COLS,
                C("expiry_class", "Class"),
                C("basis", "Date basis"),
                C("expiry_date", "Expiry", "date"),
                C("days_left", "Days left", "int"),
                *QTY,
            ],
            _expiry,
            "expiry_date",
            ["batch", "product", "expiry_class"],
            ["crates", "kg"],
            [*WPG, "date"],
            "Expiry date",
        ),
        ReportDef(
            "wastage",
            "Wastage",
            "Applied wastage records.",
            [
                C("number", "Record"),
                C("applied_at", "Applied", "datetime"),
                C("reason", "Reason"),
                *BATCH_COLS,
                C("location", "Location"),
                *QTY,
                C("description", "Description", sortable=False),
            ],
            _wastage,
            "-applied_at",
            ["number", "batch", "reason", "product"],
            ["crates", "kg"],
            [*WPG, "date"],
            "Applied date",
        ),
        ReportDef(
            "procurement",
            "Purchase orders",
            "Ordered vs received per purchase order.",
            [
                C("number", "PO"),
                C("order_date", "Order date", "date"),
                C("expected_date", "Expected", "date"),
                C("supplier", "Supplier"),
                C("warehouse", "Warehouse"),
                C("status", "Status"),
                C("lines", "Lines", "int"),
                C("ordered_crates", "Ordered crates", "int"),
                C("ordered_kg", "Ordered kg", "kg"),
                C("received_crates", "Received crates", "int"),
                C("received_kg", "Received kg", "kg"),
            ],
            _procurement,
            "-order_date",
            ["number", "supplier", "status"],
            ["ordered_crates", "ordered_kg", "received_crates", "received_kg"],
            ["warehouse", "product", "date"],
            "Order date",
        ),
        ReportDef(
            "receiving",
            "Goods receiving",
            "Receiving notes with received crates and net kg.",
            [
                C("number", "GRN"),
                C("received_at", "Received", "datetime"),
                C("supplier", "Supplier"),
                C("po_number", "PO"),
                C("warehouse", "Warehouse"),
                C("status", "Status"),
                C("lines", "Lines", "int"),
                *QTY,
                C("verified_at", "Verified", "datetime"),
            ],
            _receiving,
            "-received_at",
            ["number", "supplier", "po_number", "status"],
            ["crates", "kg"],
            ["warehouse", "product", "date"],
            "Received time",
        ),
        ReportDef(
            "quality",
            "Quality inspections",
            "Completed inspections: accepted vs rejected.",
            [
                C("number", "Inspection"),
                C("inspected_at", "Inspected", "datetime"),
                C("grn", "GRN"),
                C("product", "Product"),
                C("supplier", "Supplier"),
                C("warehouse", "Warehouse"),
                C("final", "Final"),
                C("accepted_crates", "Accepted crates", "int"),
                C("accepted_kg", "Accepted kg", "kg"),
                C("rejected_crates", "Rejected crates", "int"),
                C("rejected_kg", "Rejected kg", "kg"),
            ],
            _quality,
            "-inspected_at",
            ["number", "grn", "supplier", "product"],
            ["accepted_crates", "accepted_kg", "rejected_crates", "rejected_kg"],
            [*WPG, "date"],
            "Inspection time",
        ),
        ReportDef(
            "sales",
            "Sales orders",
            "Ordered vs dispatched per sales order.",
            [
                C("number", "Order"),
                C("order_date", "Order date", "date"),
                C("delivery_date", "Delivery", "date"),
                C("customer", "Customer"),
                C("warehouse", "Warehouse"),
                C("status", "Status"),
                C("lines", "Lines", "int"),
                C("ordered_crates", "Ordered crates", "int"),
                C("ordered_kg", "Ordered kg", "kg"),
                C("dispatched_crates", "Dispatched crates", "int"),
                C("dispatched_kg", "Dispatched kg", "kg"),
            ],
            _sales,
            "-order_date",
            ["number", "customer", "status"],
            ["ordered_crates", "ordered_kg", "dispatched_crates", "dispatched_kg"],
            [*WPG, "date"],
            "Order date",
        ),
        ReportDef(
            "dispatch",
            "Dispatches",
            "Confirmed dispatch lines (batch-level).",
            [
                C("number", "Dispatch"),
                C("dispatched_at", "Dispatched", "datetime"),
                C("customer", "Customer"),
                C("order", "Order"),
                *BATCH_COLS,
                C("location", "Location"),
                *QTY,
                C("vehicle", "Vehicle"),
            ],
            _dispatch,
            "-dispatched_at",
            ["number", "customer", "order", "batch", "product"],
            ["crates", "kg"],
            [*WPG, "date"],
            "Dispatch time",
        ),
        ReportDef(
            "warehouse-stock",
            "Warehouse stock",
            "Every non-zero balance by location (snapshot now).",
            [
                C("warehouse", "Warehouse"),
                C("location", "Location"),
                C("location_type", "Type"),
                C("batch", "Batch"),
                C("product", "Product"),
                C("grade", "Grade"),
                C("quarantine", "Quarantine"),
                *QTY,
                C("reserved_crates", "Reserved crates", "int"),
                C("reserved_kg", "Reserved kg", "kg"),
            ],
            _warehouse_stock,
            "location",
            ["location", "batch", "product"],
            ["crates", "kg", "reserved_crates", "reserved_kg"],
            WPG,
            None,
        ),
    ]
}


def _allowed(r: ReportDef, actor: Actor) -> bool:
    return all(actor.has(p) for p in r.requires)


def catalog(actor: Actor, suite: str = "warehouse") -> list[ReportInfo]:
    """Reports of one suite that the user may open."""
    return [
        ReportInfo(
            key=r.key,
            title=r.title,
            description=r.description,
            filters=r.filters,
            date_basis=r.date_basis,
        )
        for r in REPORTS.values()
        if r.suite == suite and _allowed(r, actor)
    ]


def get_def(key: str, actor: Actor) -> ReportDef:
    r = REPORTS.get(key)
    if r is None:
        raise NotFound("Report not found.")
    if not _allowed(r, actor):
        raise Forbidden("You do not have permission to view this report.")
    return r


# ----------------------------------------------------------------------------- execution


def _query(r: ReportDef, actor: Actor, f: RF, sort: str | None) -> Any:
    if f.warehouse_id and not actor.can_access_warehouse(f.warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")
    if f.date_from and f.date_to and f.date_from > f.date_to:
        raise Unprocessable("'From' date must be on or before 'to' date.", field="date_from")
    sub = r.build(actor, f).subquery()
    stmt = select(*sub.c)
    if f.q and f.q.strip():
        term = f"%{f.q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        from sqlalchemy import String, or_  # noqa: PLC0415

        stmt = stmt.where(or_(*[cast(sub.c[k], String).ilike(term) for k in r.search]))
    sort = sort or r.default_sort
    key = sort.lstrip("-")
    sortable = {c.key for c in r.columns if c.sortable}
    if key not in sortable:
        raise Unprocessable(f"Cannot sort by {key}.", field="sort")
    col = sub.c[key]
    stmt = stmt.order_by(
        col.desc().nulls_last() if sort.startswith("-") else col.asc().nulls_last(),
        *[sub.c[c.key] for c in r.columns[:2]],
    )
    return stmt


def _norm(r: ReportDef, row: dict[str, Any]) -> dict[str, Any]:
    """SQL SUMs come back as Decimal: crate (int) columns are returned as integers."""
    kinds = {c.key: c.kind for c in r.columns}
    return {k: int(v) if kinds.get(k) == "int" and v is not None else v for k, v in row.items()}


def _filters_dict(f: RF) -> dict[str, Any]:
    return {k: v for k, v in f.__dict__.items() if v is not None}


def run(
    db: Session, actor: Actor, key: str, f: RF, *, sort: str | None, page: int, page_size: int
) -> ReportResult:
    r = get_def(key, actor)
    stmt = _query(r, actor, f, sort)
    total = int(db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    totals_sub = stmt.order_by(None).subquery()
    totals_row = (
        db.execute(select(*[func.sum(totals_sub.c[k]) for k in r.totals]).where(true())).one()
        if r.totals
        else ()
    )
    rows = [
        _norm(r, dict(m))
        for m in db.execute(stmt.limit(page_size).offset((page - 1) * page_size)).mappings()
    ]
    return ReportResult(
        key=r.key,
        title=r.title,
        generated_at=utcnow(),
        columns=r.columns,
        rows=rows,
        totals=_norm(
            r, {k: v if v is not None else 0 for k, v in zip(r.totals, totals_row, strict=True)}
        ),
        total=total,
        page=page,
        page_size=page_size,
        filters=_filters_dict(f),
    )


def export_rows(
    db: Session, actor: Actor, key: str, f: RF, sort: str | None
) -> tuple[ReportDef, list[dict[str, Any]], bool]:
    r = get_def(key, actor)
    cap = get_settings().report_export_max_rows
    rows = [
        _norm(r, dict(m)) for m in db.execute(_query(r, actor, f, sort).limit(cap + 1)).mappings()
    ]
    return r, rows[:cap], len(rows) > cap


def _cell(v: Any, kind: str) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, datetime):
        return v.astimezone(get_settings().tz).strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, Decimal) and kind == "kg":
        return f"{v:.3f}"
    if isinstance(v, Decimal) and kind == "money":
        return f"{v:.2f}"
    if isinstance(v, Decimal) and kind == "pct":
        return f"{v:.1f}"
    return str(v)


def to_csv(r: ReportDef, rows: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c.label for c in r.columns])
    for row in rows:
        w.writerow([_cell(row.get(c.key), c.kind) for c in r.columns])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM so spreadsheet apps detect UTF-8


def to_pdf(r: ReportDef, rows: list[dict[str, Any]], f: RF, truncated: bool) -> bytes:
    from reportlab.lib import colors  # noqa: PLC0415
    from reportlab.lib.pagesizes import A4, landscape  # noqa: PLC0415
    from reportlab.lib.styles import getSampleStyleSheet  # noqa: PLC0415
    from reportlab.lib.units import mm  # noqa: PLC0415
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle  # noqa: PLC0415

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title=r.title,
    )
    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small", fontSize=7, leading=8.5)
    generated = utcnow().astimezone(get_settings().tz).strftime("%Y-%m-%d %H:%M")
    filt = ", ".join(f"{k}: {v}" for k, v in _filters_dict(f).items()) or "none"
    story: list[Any] = [
        Paragraph(f"InvTrack Industrial - {r.title}", styles["Title"]),
        Paragraph(
            f"Generated {generated} (Asia/Karachi). Filters: {filt}. Rows: {len(rows)}"
            + (" (truncated)" if truncated else ""),
            small,
        ),
        Spacer(1, 4 * mm),
    ]
    data = [[Paragraph(f"<b>{c.label}</b>", small) for c in r.columns]]
    data += [
        [
            Paragraph(
                _cell(row.get(c.key), c.kind).replace("&", "&amp;").replace("<", "&lt;"), small
            )
            for c in r.columns
        ]
        for row in rows
    ]
    if not rows:
        data.append(
            [Paragraph("No rows match these filters.", small)] + [""] * (len(r.columns) - 1)
        )
    table = LongTable(data, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#9ca3af")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(table)
    doc.build(story)
    return buf.getvalue()


# The simplified-stock reports (Phase 6) share the engine, the filters and the exports.
REPORTS.update(reports_simple.DEFS)

__all__ = ["EXPIRY_CLASSES", "REPORTS", "RF", "catalog", "export_rows", "run", "to_csv", "to_pdf"]
