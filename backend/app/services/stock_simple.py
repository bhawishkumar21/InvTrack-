"""Simplified stock system (university edition of InvTrack).

How stock is represented (no separate stock tables; the existing ledger is reused):
- A received delivery is a row in `batches` (product, dealer = supplier, purchase price,
  receiving date).
- The quantity on hand of a batch is its row in `inventory_balances`; the product's stock is
  the sum over its batches. Quantities are whole numbers in the product's unit, stored in the
  ledger's integer quantity column (`crates`); the kg column stays 0 for these products.
- Every change is an append-only row in `inventory_movements` (STOCK_IN / STOCK_OUT, plus any
  older workflow movement types).

Phase 2 provides the read-only dashboard and Phase 4 the product lookup used by scanning.
Phase 5 adds Stock In / Stock Out with FIFO issuing (services/stock_moves, posting through
`services.inventory`) and low-stock alerts / reorder suggestions (services/low_stock).
"""

import uuid
from typing import Literal

from sqlalchemy import ColumnElement, func, select, true
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.core.permissions import P
from app.models.identity import User
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, Supplier
from app.models.procurement import PurchaseOrder
from app.models.quality import Batch
from app.schemas.master import ProductOut
from app.schemas.stock import (
    LowStockProduct,
    PendingPurchaseOrder,
    ProductLookup,
    ProductStock,
    RecentStockDoc,
    StockActivity,
    StockDashboard,
)
from app.services import low_stock, product_barcodes, stock_insight, stock_moves
from app.services.context import Actor
from app.services.errors import NotFound, Unprocessable

#: Purchase orders that still need a decision (draft or waiting for approval).
PENDING_PO_STATUSES = ("DRAFT", "PENDING_APPROVAL")
RECENT_ACTIVITY_LIMIT = 10
LIST_LIMIT = 5


def _visible(column: InstrumentedAttribute[uuid.UUID], actor: Actor) -> ColumnElement[bool]:
    """Condition limiting rows to the warehouses the user may see (all, for most users)."""
    if actor.all_warehouses:
        return true()
    return column.in_(actor.warehouse_ids)


def available_by_product(
    db: Session, actor: Actor, product_id: uuid.UUID | None = None
) -> dict[object, int]:
    """Usable quantity per product: on hand minus reserved, excluding quarantined stock."""
    stmt = (
        select(
            InventoryBalance.product_id,
            func.sum(InventoryBalance.crates - InventoryBalance.reserved_crates),
        )
        .where(InventoryBalance.is_quarantine.is_(False))
        .group_by(InventoryBalance.product_id)
        .where(_visible(InventoryBalance.warehouse_id, actor))
    )
    if product_id is not None:
        stmt = stmt.where(InventoryBalance.product_id == product_id)
    return {pid: int(qty or 0) for pid, qty in db.execute(stmt)}


#: Longest code a lookup accepts (barcodes are at most 64 characters, product codes 32).
LOOKUP_MAX_LENGTH = 64


def lookup(db: Session, actor: Actor, code: str) -> ProductLookup:
    """Find the product a scanned or typed code belongs to (Phase 4).

    Camera scans and typed codes both come here. The code is matched exactly against the
    product's barcodes first, then against its product code (product codes are stored in
    upper case, so that match ignores case). Numeric GS1 codes also match their equivalent
    UPC-A / EAN-13 / UPC-E forms (see `barcode_variants`). Nothing is created: an unknown code is
    a 404.
    """
    code = code.strip()
    if not code:
        raise Unprocessable("Enter a barcode or product code.", field="code")
    if len(code) > LOOKUP_MAX_LENGTH or not code.isprintable():
        raise Unprocessable("This is not a valid barcode or product code.", field="code")

    matched_by: Literal["barcode", "code"] = "barcode"
    # Any of the product's registered barcodes (migration 0010). An exact match wins; otherwise
    # the closest equivalent form.
    owner = product_barcodes.find_owner(db, code)
    product = owner[0] if owner else None
    if product is None:
        matched_by = "code"
        product = db.scalar(select(Product).where(Product.sku == code.upper()))
    if product is None:
        raise NotFound(f"No product has the barcode or product code {code}.", field="code")

    stock = available_by_product(db, actor, product.id).get(product.id, 0)
    return ProductLookup(
        product=ProductOut.model_validate(product),
        matched_by=matched_by,
        current_stock=stock,
        available_for_operations=product.is_active,
    )


def dashboard(db: Session, actor: Actor) -> StockDashboard:
    available = available_by_product(db, actor)
    products = db.scalars(
        select(Product).where(Product.is_active.is_(True)).order_by(Product.name)
    ).all()

    low = [
        LowStockProduct(
            product_id=p.id,
            sku=p.sku,
            name=p.name,
            unit=p.unit,
            available=available.get(p.id, 0),
            min_stock_level=p.min_stock_level,
            reorder_qty=p.reorder_qty,
        )
        for p in products
        if p.min_stock_level > 0 and available.get(p.id, 0) <= p.min_stock_level
    ]
    low.sort(key=lambda x: (x.available - x.min_stock_level, x.name))

    po_stmt = (
        select(PurchaseOrder, Supplier.name)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .where(PurchaseOrder.status.in_(PENDING_PO_STATUSES))
        .where(_visible(PurchaseOrder.warehouse_id, actor))
    )
    pending_count = db.scalar(select(func.count()).select_from(po_stmt.subquery())) or 0
    pending = [
        PendingPurchaseOrder(
            id=po.id,
            po_number=po.po_number,
            supplier_name=supplier_name,
            status=po.status,
            order_date=po.order_date,
        )
        for po, supplier_name in db.execute(
            po_stmt.order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.po_number.desc()).limit(
                LIST_LIMIT
            )
        )
    ]

    mv_stmt = (
        select(InventoryMovement, Product, Batch.batch_code, User.full_name)
        .join(Product, Product.id == InventoryMovement.product_id)
        .join(Batch, Batch.id == InventoryMovement.batch_id)
        .outerjoin(User, User.id == InventoryMovement.actor_id)
        .where(_visible(InventoryMovement.warehouse_id, actor))
    ).order_by(InventoryMovement.occurred_at.desc(), InventoryMovement.id.desc())
    activity = [
        StockActivity(
            id=mv.id,
            occurred_at=mv.occurred_at,
            movement_type=mv.movement_type,
            product_id=p.id,
            product_name=p.name,
            sku=p.sku,
            unit=p.unit,
            batch_code=batch_code,
            quantity=mv.crates_delta,
            balance_after=mv.balance_after_crates,
            actor_name=actor_name,
        )
        for mv, p, batch_code, actor_name in db.execute(mv_stmt.limit(RECENT_ACTIVITY_LIMIT))
    ]

    # Phase 5: open low-stock alerts and the latest Stock In / Stock Out documents.
    recent_in = [
        RecentStockDoc(
            id=r.id, number=r.receipt_number, performed_at=r.performed_at, product_id=p.id,
            product_name=p.name, sku=p.sku, unit=p.unit, quantity=r.quantity,
            detail=dealer_name, actor_name=actor_name,
        )
        for r, p, dealer_name, actor_name in stock_moves.recent_receipts(db, actor, LIST_LIMIT)
    ]  # fmt: skip
    recent_out = [
        RecentStockDoc(
            id=i.id, number=i.issue_number, performed_at=i.performed_at, product_id=p.id,
            product_name=p.name, sku=p.sku, unit=p.unit, quantity=i.quantity,
            detail=i.reason, actor_name=actor_name,
        )
        for i, p, actor_name in stock_moves.recent_issues(db, actor, LIST_LIMIT)
    ]  # fmt: skip

    # Phase 6 KPIs: one stock definition shared with analytics, reports and alerts.
    totals = stock_insight.stock_totals(db, actor)
    period = stock_insight.window(None, None)
    flows = stock_insight.flow_totals(db, actor, period)
    show_value = actor.has(P.ANALYTICS)

    return StockDashboard(
        on_hand_quantity=totals.on_hand,
        available_quantity=totals.available,
        out_of_stock_count=sum(1 for p in products if available.get(p.id, 0) <= 0),
        active_batches=totals.active_batches,
        stock_value=totals.value if show_value else None,
        unpriced_quantity=totals.unpriced_quantity,
        period_days=stock_insight.DEFAULT_DAYS,
        period_from=period.date_from,
        stock_in_quantity=flows.stock_in_quantity,
        stock_in_count=flows.stock_in_count,
        stock_out_quantity=flows.stock_out_quantity,
        stock_out_count=flows.stock_out_count,
        movement_count=flows.movement_count,
        total_products=len(products),
        total_stock_quantity=sum(available.get(p.id, 0) for p in products),
        low_stock_count=len(low),
        low_stock=low[:LIST_LIMIT],
        pending_po_count=pending_count,
        pending_purchase_orders=pending,
        recent_activity=activity,
        active_alert_count=low_stock.active_count(db),
        recent_stock_in=recent_in,
        recent_stock_out=recent_out,
    )


def product_stock(db: Session, actor: Actor, product_id: uuid.UUID) -> ProductStock:
    """Current stock of one product, for the warehouses the user may see."""
    product = db.get(Product, product_id)
    if product is None:
        raise NotFound("Product not found.")
    return ProductStock(
        product_id=product.id,
        current_stock=available_by_product(db, actor, product.id).get(product.id, 0),
        available_for_operations=product.is_active,
    )
