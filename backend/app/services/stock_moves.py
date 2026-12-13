"""Stock In / Stock Out of the simplified stock system (Phase 5), with history views.

Stock In  -> a StockReceipt document + a NEW batch + one STOCK_IN ledger row.
Stock Out -> a StockIssue document + one STOCK_OUT ledger row per batch used, oldest batch
             first (FIFO by received date, see `inventory.fifo_slots`).

Rules:
- Quantities are whole numbers > 0 in the product's unit; purchase cost > 0 (validated by the
  schemas, re-checked here and by database CHECKs).
- One request = one database transaction (WriteContext.run): documents, batch, ledger rows,
  balances, audit log and alert updates commit together or not at all.
- Duplicate submissions: the Idempotency-Key replays the first response; the documents also
  carry it UNIQUE, and every ledger row has a UNIQUE dedupe key.
- Concurrency: Stock In / Stock Out of the same product are serialized by a transaction-scoped
  advisory lock on the product; each posting also takes the batch -> balance row locks and
  re-checks the quantity under lock, so stock can never go negative or be issued twice.
- History is never edited: corrections are new movements.
- Products measured by weight (earlier warehouse workflow) are not handled here.
"""

import uuid
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, and_, case, func, literal, or_, select, text
from sqlalchemy.orm import Session, aliased

from app.core.time import business_day_bounds_utc, business_today, utcnow
from app.models.identity import User
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, Supplier
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch
from app.models.stock_moves import StockIssue, StockReceipt
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.common import Page
from app.schemas.stock import (
    ActorRef,
    BatchDetail,
    BatchOut,
    BriefRef,
    IssuePreview,
    IssueSlice,
    MovementOut,
    ReceivablePOLine,
    StockIssueCreate,
    StockIssueOut,
    StockProductRef,
    StockReceiptCreate,
    StockReceiptOut,
)
from app.services import audit, inventory, low_stock
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number

#: Advisory-lock namespace for "stock of one product" (second key: hashtext(product id)).
PRODUCT_LOCK_NS = 5_005_001
#: Advisory-lock namespace for setting up a warehouse's default bin.
WAREHOUSE_LOCK_NS = 5_005_002
#: Purchase orders a Stock In may be linked to.
RECEIVABLE_PO_STATUSES = ("APPROVED", "PARTIALLY_RECEIVED")
#: Default storage set up on first Stock In into a warehouse without any bin.
DEFAULT_ZONE, DEFAULT_RACK, DEFAULT_BIN = "STOCK", "R1", "B1"
RECEIPT_PREFIX, ISSUE_PREFIX = "RCV", "ISS"
#: Movement types that put a batch's first stock in (its "received" quantity).
FIRST_STOCK_TYPES = ("STOCK_IN", "PUTAWAY", "QUARANTINE_PLACEMENT")
ISSUE_REASON_LABELS = {
    "GENERAL": "General stock issue",
    "INTERNAL_USE": "Internal use",
    "DAMAGED": "Damaged stock",
    "EXPIRED": "Expired stock",
    "OTHER": "Other",
}


# ----------------------------------------------------------------------------- helpers


def lock_product_stock(db: Session, product_id: uuid.UUID) -> None:
    """Serialize stock movements of one product until the transaction ends."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, hashtext(:pid))"),
        {"ns": PRODUCT_LOCK_NS, "pid": str(product_id)},
    )


def _product_ref(p: Product) -> StockProductRef:
    return StockProductRef(id=p.id, sku=p.sku, name=p.name, unit=p.unit)


def _ref(x: Supplier) -> BriefRef:
    return BriefRef(id=x.id, code=x.code, name=x.name)


def _wh_ref(w: Warehouse) -> BriefRef:
    return BriefRef(id=w.id, code=w.code, name=w.name)


def _po_ref(po: PurchaseOrder) -> BriefRef:
    return BriefRef(id=po.id, code=po.po_number, name=po.supplier.name)


def _usable_product(db: Session, product_id: uuid.UUID) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise Unprocessable("Product not found.", field="product_id")
    if not product.is_active:
        raise Unprocessable(
            f"{product.name} is inactive. Reactivate it before moving stock.", field="product_id"
        )
    if not product.track_crates or product.track_weight:
        raise Unprocessable(
            f"{product.name} is measured by weight (earlier warehouse workflow) and cannot be "
            "used in Stock In / Stock Out.",
            field="product_id",
        )
    return product


def visible_warehouses(db: Session, actor: Actor) -> list[Warehouse]:
    stmt = select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.code)
    if not actor.all_warehouses:
        stmt = stmt.where(Warehouse.id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)}))
    return list(db.scalars(stmt))


def active_dealers(db: Session) -> list[BriefRef]:
    return [
        _ref(s)
        for s in db.scalars(
            select(Supplier).where(Supplier.is_active.is_(True)).order_by(Supplier.name)
        )
    ]


def _resolve_warehouse(db: Session, actor: Actor, warehouse_id: uuid.UUID | None) -> Warehouse:
    if warehouse_id is not None:
        wh = db.get(Warehouse, warehouse_id)
        if wh is None or not actor.can_access_warehouse(wh.id):
            raise Unprocessable("Warehouse not found.", field="warehouse_id")
        if not wh.is_active:
            raise Unprocessable(f"Warehouse {wh.code} is inactive.", field="warehouse_id")
        return wh
    options = visible_warehouses(db, actor)
    if not options:
        raise Unprocessable(
            "No active warehouse is available to you. Ask an administrator to set one up.",
            field="warehouse_id",
        )
    if len(options) > 1:
        raise Unprocessable("Choose a warehouse.", field="warehouse_id")
    return options[0]


def _active_chain(db: Session, loc: WarehouseLocation) -> bool:
    node: WarehouseLocation | None = loc
    while node is not None:
        if not node.is_active:
            return False
        node = db.get(WarehouseLocation, node.parent_id) if node.parent_id else None
    return True


def default_bin(db: Session, warehouse_id: uuid.UUID) -> WarehouseLocation | None:
    """The warehouse's first active bin (by code) whose zone and rack are active too."""
    for loc in db.scalars(
        select(WarehouseLocation)
        .where(
            WarehouseLocation.warehouse_id == warehouse_id,
            WarehouseLocation.location_type == "BIN",
            WarehouseLocation.is_active.is_(True),
        )
        .order_by(WarehouseLocation.full_code)
    ):
        if _active_chain(db, loc):
            return loc
    return None


def _provision_default_bin(w: WriteContext, wh: Warehouse) -> WarehouseLocation:
    """Set up STOCK / R1 / B1 in a warehouse that has no usable bin yet (simplified installs
    have no location screens). Existing locations are reused, never changed."""
    db = w.db
    db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, hashtext(:wid))"),
        {"ns": WAREHOUSE_LOCK_NS, "wid": str(wh.id)},
    )
    found = default_bin(db, wh.id)
    if found is not None:
        return found
    parent: WarehouseLocation | None = None
    for loc_type, code in (("ZONE", DEFAULT_ZONE), ("RACK", DEFAULT_RACK), ("BIN", DEFAULT_BIN)):
        full = f"{parent.full_code}-{code}" if parent else code
        loc = db.scalar(
            select(WarehouseLocation).where(
                WarehouseLocation.warehouse_id == wh.id, WarehouseLocation.full_code == full
            )
        )
        if loc is not None:
            if loc.location_type != loc_type or not loc.is_active:
                raise Unprocessable(
                    f"Warehouse {wh.code} has no active storage bin, and location {full} is "
                    "inactive or of another type. Ask an administrator to activate a bin.",
                    field="warehouse_id",
                )
        else:
            loc = WarehouseLocation(
                warehouse_id=wh.id,
                parent_id=parent.id if parent else None,
                parent_type=parent.location_type if parent else None,
                location_type=loc_type,
                code=code,
                full_code=full,
                name="Default stock location" if loc_type == "BIN" else None,
                created_by=w.actor.id,
                updated_by=w.actor.id,
            )
            db.add(loc)
            db.flush()
            audit.record(
                db, action=AuditAction.CREATE, entity_type="warehouse_location",
                entity_id=loc.id, actor_id=w.actor.id, meta=w.meta,
                after={"warehouse": wh.code, "full_code": full, "location_type": loc_type,
                       "reason": "default storage for Stock In"},
            )  # fmt: skip
        parent = loc
    assert parent is not None
    return parent


def _receiving_bin(
    w: WriteContext, wh: Warehouse, location_id: uuid.UUID | None
) -> WarehouseLocation:
    if location_id is None:
        return default_bin(w.db, wh.id) or _provision_default_bin(w, wh)
    loc = w.db.get(WarehouseLocation, location_id)
    if loc is None or loc.warehouse_id != wh.id:
        raise Unprocessable("Location not found in this warehouse.", field="location_id")
    if loc.location_type != "BIN":
        raise Unprocessable("Stock can only be placed in a bin.", field="location_id")
    if not _active_chain(w.db, loc):
        raise Unprocessable(
            f"Location {loc.full_code} (or its zone/rack) is inactive.", field="location_id"
        )
    return loc


def _receivable_line(
    db: Session, actor: Actor, po_id: uuid.UUID, product: Product
) -> tuple[PurchaseOrder, PurchaseOrderItem]:
    po = db.get(PurchaseOrder, po_id)
    if po is None or not actor.can_access_warehouse(po.warehouse_id):
        raise Unprocessable("Purchase order not found.", field="po_id")
    if po.status not in RECEIVABLE_PO_STATUSES:
        raise Unprocessable(
            f"{po.po_number} is {po.status.replace('_', ' ').lower()}: only approved purchase "
            "orders can be linked to a stock receipt.",
            field="po_id",
        )
    line = next(
        (i for i in sorted(po.items, key=lambda i: i.line_no) if i.product_id == product.id), None
    )
    if line is None:
        raise Unprocessable(f"{po.po_number} does not order {product.name}.", field="po_id")
    return po, line


def _dates(body: StockReceiptCreate) -> None:
    today = business_today()
    if body.received_date > today:
        raise Unprocessable("The receiving date cannot be in the future.", field="received_date")
    if body.received_date < today - timedelta(days=366):
        raise Unprocessable(
            "The receiving date is more than a year ago. Check the date.", field="received_date"
        )
    mfg, exp = body.manufacturing_date, body.expiry_date
    if mfg is not None and mfg > body.received_date:
        raise Unprocessable(
            "The manufacturing date cannot be after the receiving date.",
            field="manufacturing_date",
        )
    if exp is not None and mfg is not None and exp < mfg:
        raise Unprocessable(
            "The expiry date cannot be before the manufacturing date.", field="expiry_date"
        )
    if exp is not None and exp < body.received_date:
        raise Unprocessable(
            "This stock has already expired (expiry before the receiving date).",
            field="expiry_date",
        )


def _remaining(db: Session, batch_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    """(on hand, unavailable = reserved or quarantined) per batch, over all bins."""
    if not batch_ids:
        return {}
    unavailable = func.sum(
        case(
            (InventoryBalance.is_quarantine, InventoryBalance.crates),
            else_=InventoryBalance.reserved_crates,
        )
    )
    return {
        b: (int(c or 0), int(u or 0))
        for b, c, u in db.execute(
            select(InventoryBalance.batch_id, func.sum(InventoryBalance.crates), unavailable)
            .where(InventoryBalance.batch_id.in_(list(batch_ids)))
            .group_by(InventoryBalance.batch_id)
        )
    }


def _user_names(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all())


def _page_rows(
    db: Session, stmt: Select[*tuple[Any, ...]], page: int, page_size: int
) -> tuple[list[Any], int]:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.execute(stmt.limit(page_size).offset((page - 1) * page_size)).all()
    return list(rows), int(total)


def _day_range(
    stmt: Select[*tuple[Any, ...]], col: Any, date_from: date | None, date_to: date | None
) -> Any:
    if date_from:
        stmt = stmt.where(col >= business_day_bounds_utc(date_from)[0])
    if date_to:
        stmt = stmt.where(col < business_day_bounds_utc(date_to)[1])
    return stmt


def _visible(col: Any, actor: Actor) -> Any:
    if actor.all_warehouses:
        return literal(True)
    return col.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)})


def _like(q: str) -> str:
    return f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"


# ----------------------------------------------------------------------------- Stock In


def receipt_out(db: Session, r: StockReceipt) -> StockReceiptOut:
    batch = db.get(Batch, r.batch_id)
    product = db.get(Product, r.product_id)
    supplier = db.get(Supplier, r.supplier_id)
    wh = db.get(Warehouse, r.warehouse_id)
    loc = db.get(WarehouseLocation, r.location_id)
    po = db.get(PurchaseOrder, r.po_id) if r.po_id else None
    assert batch and product and supplier and wh and loc
    names = _user_names(db, {r.performed_by})
    return StockReceiptOut(
        id=r.id,
        receipt_number=r.receipt_number,
        batch_id=batch.id,
        batch_code=batch.batch_code,
        product=_product_ref(product),
        supplier=_ref(supplier),
        warehouse=_wh_ref(wh),
        location_code=loc.full_code,
        purchase_order=_po_ref(po) if po else None,
        quantity=r.quantity,
        unit_cost=r.unit_cost,
        total_cost=(r.unit_cost * r.quantity).quantize(Decimal("0.01")),
        received_date=r.received_date,
        lot_number=r.lot_number,
        manufacturing_date=batch.harvest_date,
        expiry_date=batch.supplier_best_before,
        reference=r.reference,
        notes=r.notes,
        batch_remaining=_remaining(db, [batch.id]).get(batch.id, (0, 0))[0],
        performed_by_name=names.get(r.performed_by),
        performed_at=r.performed_at,
    )


def stock_in(w: WriteContext, body: StockReceiptCreate) -> StockReceiptOut:
    """Receive stock into a new batch. All or nothing."""
    db, actor = w.db, w.actor
    if body.quantity <= 0:
        raise Unprocessable("Enter a quantity of at least 1.", field="quantity")
    if body.unit_cost <= 0:
        raise Unprocessable("Enter a purchase cost greater than 0.", field="unit_cost")
    product = _usable_product(db, body.product_id)
    lock_product_stock(db, product.id)
    supplier = db.get(Supplier, body.supplier_id)
    if supplier is None:
        raise Unprocessable("Dealer not found.", field="supplier_id")
    if not supplier.is_active:
        raise Unprocessable(f"Dealer {supplier.name} is inactive.", field="supplier_id")
    _dates(body)

    po: PurchaseOrder | None = None
    po_item: PurchaseOrderItem | None = None
    warehouse_id = body.warehouse_id
    if body.po_id is not None:
        po, po_item = _receivable_line(db, actor, body.po_id, product)
        if po.supplier_id != supplier.id:
            raise Unprocessable(
                f"{po.po_number} was ordered from {po.supplier.name}, not from {supplier.name}.",
                field="supplier_id",
            )
        if warehouse_id is not None and warehouse_id != po.warehouse_id:
            raise Unprocessable(
                f"{po.po_number} is for warehouse {po.warehouse.code}.", field="warehouse_id"
            )
        warehouse_id = po.warehouse_id
    wh = _resolve_warehouse(db, actor, warehouse_id)
    loc = _receiving_bin(w, wh, body.location_id)

    number = next_number(db, RECEIPT_PREFIX)
    today = business_today()
    received_at = (
        utcnow() if body.received_date == today else business_day_bounds_utc(body.received_date)[0]
    )
    batch = Batch(
        batch_code=number,
        product_id=product.id,
        supplier_id=supplier.id,
        warehouse_id=wh.id,
        po_id=po.id if po else None,
        po_item_id=po_item.id if po_item else None,
        unit_price=body.unit_cost,
        is_quarantine=False,
        status="PUT_AWAY",
        initial_crates=body.quantity,
        initial_kg=Decimal("0"),
        received_at=received_at,
        received_date=body.received_date,
        harvest_date=body.manufacturing_date,
        supplier_best_before=body.expiry_date,
        created_by=actor.id,
    )
    db.add(batch)
    db.flush()
    receipt = StockReceipt(
        id=uuid.uuid4(),
        receipt_number=number,
        batch_id=batch.id,
        product_id=product.id,
        supplier_id=supplier.id,
        warehouse_id=wh.id,
        location_id=loc.id,
        po_id=po.id if po else None,
        po_item_id=po_item.id if po_item else None,
        quantity=body.quantity,
        unit_cost=body.unit_cost,
        received_date=body.received_date,
        lot_number=body.lot_number,
        reference=body.reference,
        notes=body.notes,
        performed_by=actor.id,
        idempotency_key=w.idempotency_key,
    )
    db.add(receipt)
    db.flush()
    posted = inventory.stock_in(
        w,
        batch_id=batch.id,
        location_id=loc.id,
        quantity=body.quantity,
        receipt_id=receipt.id,
        notes=body.notes,
    )
    audit.record(
        db, action=AuditAction.RECEIVE, entity_type="stock_receipt", entity_id=receipt.id,
        actor_id=actor.id, meta=w.meta,
        after={
            "receipt_number": number, "batch_code": batch.batch_code, "product": product.sku,
            "dealer": supplier.code, "warehouse": wh.code, "location": loc.full_code,
            "quantity": body.quantity, "unit_cost": str(body.unit_cost),
            "received_date": body.received_date.isoformat(),
            "purchase_order": po.po_number if po else None, "lot_number": body.lot_number,
            "movement_id": str(posted.movement.id), "balance_after": posted.after_crates,
        },
    )  # fmt: skip
    low_stock.sync(db, [product.id])
    db.refresh(receipt)
    return receipt_out(db, receipt)


def get_receipt(db: Session, actor: Actor, receipt_id: uuid.UUID) -> StockReceiptOut:
    r = db.get(StockReceipt, receipt_id)
    if r is None or not actor.can_access_warehouse(r.warehouse_id):
        raise NotFound("Stock receipt not found.")
    return receipt_out(db, r)


def list_receipts(
    db: Session, actor: Actor, *, q: str | None, product_id: uuid.UUID | None,
    supplier_id: uuid.UUID | None, po_id: uuid.UUID | None, date_from: date | None,
    date_to: date | None, page: int, page_size: int,
) -> Page[StockReceiptOut]:  # fmt: skip
    stmt = select(StockReceipt).where(_visible(StockReceipt.warehouse_id, actor))
    if product_id:
        stmt = stmt.where(StockReceipt.product_id == product_id)
    if supplier_id:
        stmt = stmt.where(StockReceipt.supplier_id == supplier_id)
    if po_id:
        stmt = stmt.where(StockReceipt.po_id == po_id)
    if date_from:
        stmt = stmt.where(StockReceipt.received_date >= date_from)
    if date_to:
        stmt = stmt.where(StockReceipt.received_date <= date_to)
    if q and q.strip():
        t = _like(q)
        stmt = stmt.where(
            or_(
                StockReceipt.receipt_number.ilike(t),
                StockReceipt.lot_number.ilike(t),
                StockReceipt.reference.ilike(t),
            )
        )
    stmt = stmt.order_by(StockReceipt.performed_at.desc(), StockReceipt.id.desc())
    rows, total = _page_rows(db, stmt, page, page_size)
    return Page[StockReceiptOut](
        items=[receipt_out(db, r) for (r,) in rows], total=total, page=page, page_size=page_size
    )


def receivable_po_lines(
    db: Session, actor: Actor, *, product_id: uuid.UUID, supplier_id: uuid.UUID | None
) -> list[ReceivablePOLine]:
    """Approved purchase order lines for a product, to link a Stock In to."""
    stmt = (
        select(PurchaseOrder, PurchaseOrderItem)
        .join(PurchaseOrderItem, PurchaseOrderItem.po_id == PurchaseOrder.id)
        .where(
            PurchaseOrderItem.product_id == product_id,
            PurchaseOrder.status.in_(RECEIVABLE_PO_STATUSES),
            _visible(PurchaseOrder.warehouse_id, actor),
        )
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.po_number.desc())
        .limit(50)
    )
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    rows = db.execute(stmt).all()
    received = dict(
        db.execute(
            select(StockReceipt.po_item_id, func.sum(StockReceipt.quantity))
            .where(StockReceipt.po_item_id.in_([i.id for _, i in rows]))
            .group_by(StockReceipt.po_item_id)
        ).all()
    ) if rows else {}  # fmt: skip
    seen: set[uuid.UUID] = set()
    out = []
    for po, item in rows:
        if po.id in seen:
            continue  # one line per order (the first line of the product)
        seen.add(po.id)
        out.append(
            ReceivablePOLine(
                po_id=po.id,
                po_number=po.po_number,
                status=po.status,
                order_date=po.order_date,
                supplier=_ref(po.supplier),
                warehouse=_wh_ref(po.warehouse),
                po_item_id=item.id,
                ordered=item.ordered_crates,
                unit_price=item.unit_price if item.price_unit == "CRATE" else None,
                received_by_stock_in=int(received.get(item.id, 0) or 0),
            )
        )
    return out


# ----------------------------------------------------------------------------- Stock Out


def _slices(db: Session, plan: list[tuple[uuid.UUID, uuid.UUID, int, int]]) -> list[IssueSlice]:
    """plan: (batch_id, location_id, available_before, quantity)."""
    if not plan:
        return []
    batches = {b.id: b for b in db.scalars(select(Batch).where(Batch.id.in_({p[0] for p in plan})))}
    locs = {
        loc.id: loc
        for loc in db.scalars(
            select(WarehouseLocation).where(WarehouseLocation.id.in_({p[1] for p in plan}))
        )
    }
    today = business_today()
    out = []
    for batch_id, loc_id, before, qty in plan:
        b = batches[batch_id]
        exp = b.supplier_best_before
        out.append(
            IssueSlice(
                batch_id=b.id,
                batch_code=b.batch_code,
                location_code=locs[loc_id].full_code,
                received_date=b.received_date,
                expiry_date=exp,
                is_expired=exp is not None and exp < today,
                unit_cost=b.unit_price,
                available_before=before,
                quantity=qty,
                remaining_after=before - qty,
            )
        )
    return out


def preview_issue(
    db: Session, actor: Actor, *, product_id: uuid.UUID, warehouse_id: uuid.UUID | None,
    quantity: int,
) -> IssuePreview:  # fmt: skip
    """Which batches a Stock Out of `quantity` would use (read-only; the real issue re-plans
    under lock, so the result can differ if stock changes in between)."""
    if quantity <= 0:
        raise Unprocessable("Enter a quantity of at least 1.", field="quantity")
    product = _usable_product(db, product_id)
    wh = _resolve_warehouse(db, actor, warehouse_id)
    slots = inventory.fifo_slots(db, product_id=product.id, warehouse_id=wh.id)
    available = sum(s.free for s in slots)
    plan, remaining = [], quantity
    for s in slots:
        if remaining == 0:
            break
        take = min(remaining, s.free)
        plan.append((s.batch_id, s.location_id, s.free, take))
        remaining -= take
    slices = _slices(db, plan)
    return IssuePreview(
        product=_product_ref(product),
        warehouse=_wh_ref(wh),
        requested=quantity,
        available=available,
        sufficient=available >= quantity,
        slices=slices,
        uses_expired_stock=any(s.is_expired for s in slices),
    )


def _issue_lines(db: Session, issue_id: uuid.UUID) -> list[IssueSlice]:
    rows = db.execute(
        select(InventoryMovement)
        .where(
            InventoryMovement.reference_type == "stock_issue",
            InventoryMovement.reference_id == issue_id,
        )
        .order_by(InventoryMovement.occurred_at, InventoryMovement.id)
    ).scalars()
    mvs = list(rows)
    # Show the lines in FIFO order (oldest batch first), as they were consumed.
    plan = [
        (m.batch_id, m.location_id, m.balance_after_crates - m.crates_delta, -m.crates_delta)
        for m in mvs
    ]
    slices = _slices(db, plan)
    batch_ids = {m.batch_id for m in mvs}
    batches = (
        {b.id: b for b in db.scalars(select(Batch).where(Batch.id.in_(batch_ids)))} if mvs else {}
    )
    slices.sort(
        key=lambda s: (
            batches[s.batch_id].received_date, batches[s.batch_id].received_at,
            batches[s.batch_id].created_at, batches[s.batch_id].batch_code, str(s.batch_id),
            s.location_code,
        )
    )  # fmt: skip
    return slices


def issue_out(db: Session, i: StockIssue) -> StockIssueOut:
    product = db.get(Product, i.product_id)
    wh = db.get(Warehouse, i.warehouse_id)
    assert product and wh
    return StockIssueOut(
        id=i.id,
        issue_number=i.issue_number,
        product=_product_ref(product),
        warehouse=_wh_ref(wh),
        quantity=i.quantity,
        reason=i.reason,
        reference=i.reference,
        notes=i.notes,
        lines=_issue_lines(db, i.id),
        performed_by_name=_user_names(db, {i.performed_by}).get(i.performed_by),
        performed_at=i.performed_at,
    )


def stock_out(w: WriteContext, body: StockIssueCreate) -> StockIssueOut:
    """Issue stock first in, first out. All or nothing."""
    db, actor = w.db, w.actor
    if body.quantity <= 0:
        raise Unprocessable("Enter a quantity of at least 1.", field="quantity")
    if body.reason == "OTHER" and not body.notes:
        raise Unprocessable("Describe the reason in the remarks.", field="notes")
    product = _usable_product(db, body.product_id)
    lock_product_stock(db, product.id)
    wh = _resolve_warehouse(db, actor, body.warehouse_id)
    available = sum(
        s.free for s in inventory.fifo_slots(db, product_id=product.id, warehouse_id=wh.id)
    )
    if available < body.quantity:
        raise Unprocessable(
            f"Not enough stock of {product.name} in {wh.code}: {available} {product.unit} "
            f"available, {body.quantity} requested. Nothing was issued.",
            field="quantity",
        )
    issue = StockIssue(
        id=uuid.uuid4(),
        issue_number=next_number(db, ISSUE_PREFIX),
        product_id=product.id,
        warehouse_id=wh.id,
        quantity=body.quantity,
        reason=body.reason,
        reference=body.reference,
        notes=body.notes,
        performed_by=actor.id,
        idempotency_key=w.idempotency_key,
    )
    db.add(issue)
    db.flush()
    posted = inventory.issue_fifo(
        w,
        product_id=product.id,
        warehouse_id=wh.id,
        quantity=body.quantity,
        issue_id=issue.id,
        notes=body.notes,
    )
    audit.record(
        db, action=AuditAction.ISSUE, entity_type="stock_issue", entity_id=issue.id,
        actor_id=actor.id, meta=w.meta,
        after={
            "issue_number": issue.issue_number, "product": product.sku, "warehouse": wh.code,
            "quantity": body.quantity, "reason": body.reason, "reference": body.reference,
            "batches": [
                {"batch_id": str(p.movement.batch_id), "location": p.location.full_code,
                 "quantity": -p.movement.crates_delta, "balance_after": p.after_crates,
                 "movement_id": str(p.movement.id)}
                for p in posted
            ],
        },
    )  # fmt: skip
    low_stock.sync(db, [product.id])
    db.refresh(issue)
    return issue_out(db, issue)


def get_issue(db: Session, actor: Actor, issue_id: uuid.UUID) -> StockIssueOut:
    i = db.get(StockIssue, issue_id)
    if i is None or not actor.can_access_warehouse(i.warehouse_id):
        raise NotFound("Stock issue not found.")
    return issue_out(db, i)


def list_issues(
    db: Session, actor: Actor, *, q: str | None, product_id: uuid.UUID | None,
    reason: str | None, date_from: date | None, date_to: date | None, page: int, page_size: int,
) -> Page[StockIssueOut]:  # fmt: skip
    stmt = select(StockIssue).where(_visible(StockIssue.warehouse_id, actor))
    if product_id:
        stmt = stmt.where(StockIssue.product_id == product_id)
    if reason:
        stmt = stmt.where(StockIssue.reason == reason)
    stmt = _day_range(stmt, StockIssue.performed_at, date_from, date_to)
    if q and q.strip():
        t = _like(q)
        stmt = stmt.where(or_(StockIssue.issue_number.ilike(t), StockIssue.reference.ilike(t)))
    stmt = stmt.order_by(StockIssue.performed_at.desc(), StockIssue.id.desc())
    rows, total = _page_rows(db, stmt, page, page_size)
    return Page[StockIssueOut](
        items=[issue_out(db, i) for (i,) in rows], total=total, page=page, page_size=page_size
    )


# ----------------------------------------------------------------------------- ledger history


def _movement_stmt(actor: Actor) -> Select[*tuple[Any, ...]]:
    loc = aliased(WarehouseLocation)
    return (
        select(
            InventoryMovement,
            Product,
            Batch.batch_code,
            Batch.unit_price,
            Warehouse.code,
            loc.full_code,
            User.full_name,
            StockReceipt.receipt_number,
            StockReceipt.reference,
            StockIssue.issue_number,
            StockIssue.reason,
            StockIssue.reference,
        )  # fmt: skip
        .join(Product, Product.id == InventoryMovement.product_id)
        .join(Batch, Batch.id == InventoryMovement.batch_id)
        .join(Warehouse, Warehouse.id == InventoryMovement.warehouse_id)
        .join(loc, loc.id == InventoryMovement.location_id)
        .outerjoin(User, User.id == InventoryMovement.actor_id)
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
        .where(_visible(InventoryMovement.warehouse_id, actor))
    )


def _movement_out(row: Any) -> MovementOut:
    (mv, p, batch_code, unit_cost, wh_code, loc_code, actor_name,
     rcv_no, rcv_ref, iss_no, iss_reason, iss_ref) = row  # fmt: skip
    return MovementOut(
        id=mv.id,
        occurred_at=mv.occurred_at,
        movement_type=mv.movement_type,
        product=_product_ref(p),
        batch_id=mv.batch_id,
        batch_code=batch_code,
        warehouse_code=wh_code,
        location_code=loc_code,
        quantity=mv.crates_delta,
        balance_after=mv.balance_after_crates,
        unit_cost=unit_cost,
        reference_type=mv.reference_type,
        reference_id=mv.reference_id,
        document_number=rcv_no or iss_no,
        reason=iss_reason,
        document_reference=rcv_ref or iss_ref,
        notes=mv.notes,
        actor_id=mv.actor_id,
        actor_name=actor_name,
    )


def list_movements(
    db: Session, actor: Actor, *, product_id: uuid.UUID | None, movement_type: str | None,
    batch_id: uuid.UUID | None, batch: str | None, reference: str | None,
    actor_id: uuid.UUID | None, date_from: date | None, date_to: date | None,
    page: int, page_size: int,
) -> Page[MovementOut]:  # fmt: skip
    stmt = _movement_stmt(actor)
    if product_id:
        stmt = stmt.where(InventoryMovement.product_id == product_id)
    if movement_type:
        stmt = stmt.where(InventoryMovement.movement_type == movement_type)
    if batch_id:
        stmt = stmt.where(InventoryMovement.batch_id == batch_id)
    if batch and batch.strip():
        stmt = stmt.where(Batch.batch_code.ilike(_like(batch)))
    if reference and reference.strip():
        t = _like(reference)
        stmt = stmt.where(
            or_(
                StockReceipt.receipt_number.ilike(t), StockReceipt.reference.ilike(t),
                StockReceipt.lot_number.ilike(t), StockIssue.issue_number.ilike(t),
                StockIssue.reference.ilike(t),
            )
        )  # fmt: skip
    if actor_id:
        stmt = stmt.where(InventoryMovement.actor_id == actor_id)
    stmt = _day_range(stmt, InventoryMovement.occurred_at, date_from, date_to)
    stmt = stmt.order_by(InventoryMovement.occurred_at.desc(), InventoryMovement.id.desc())
    rows, total = _page_rows(db, stmt, page, page_size)
    return Page[MovementOut](
        items=[_movement_out(r) for r in rows], total=total, page=page, page_size=page_size
    )


def movement_actors(db: Session, actor: Actor) -> list[ActorRef]:
    """People who have moved stock (for the history filter)."""
    rows = db.execute(
        select(User.id, User.full_name)
        .where(
            User.id.in_(
                select(InventoryMovement.actor_id)
                .where(_visible(InventoryMovement.warehouse_id, actor))
                .distinct()
            )
        )
        .order_by(User.full_name)
    ).all()
    return [ActorRef(id=i, name=n) for i, n in rows]


# ----------------------------------------------------------------------------- batches


def _fifo_ranks(db: Session, product_ids: set[uuid.UUID]) -> dict[uuid.UUID, int]:
    """FIFO position (per product and warehouse) of every batch that still has issuable stock."""
    if not product_ids:
        return {}
    free = func.sum(InventoryBalance.crates - InventoryBalance.reserved_crates)
    rows = db.execute(
        select(Batch.id, Batch.product_id, InventoryBalance.warehouse_id)
        .join(InventoryBalance, InventoryBalance.batch_id == Batch.id)
        .where(Batch.product_id.in_(product_ids), InventoryBalance.is_quarantine.is_(False))
        .group_by(Batch.id, Batch.product_id, InventoryBalance.warehouse_id)
        .having(free > 0)
        .order_by(
            Batch.received_date, Batch.received_at, Batch.created_at, Batch.batch_code, Batch.id
        )
    ).all()
    ranks: dict[uuid.UUID, int] = {}
    counter: dict[tuple[uuid.UUID, uuid.UUID], int] = {}
    for bid, pid, wid in rows:
        counter[(pid, wid)] = counter.get((pid, wid), 0) + 1
        ranks.setdefault(bid, counter[(pid, wid)])
    return ranks


def _batch_outs(db: Session, batches: list[Batch]) -> list[BatchOut]:
    ids = [b.id for b in batches]
    remaining = _remaining(db, ids)
    mtype, delta = InventoryMovement.movement_type, InventoryMovement.crates_delta
    received_sum = func.sum(case((mtype.in_(FIRST_STOCK_TYPES), delta), else_=0))
    issued_sum = func.sum(case((mtype == "STOCK_OUT", -delta), else_=0))
    flows = (
        {
            bid: (int(i or 0), int(o or 0))
            for bid, i, o in db.execute(
                select(InventoryMovement.batch_id, received_sum, issued_sum)
                .where(InventoryMovement.batch_id.in_(ids))
                .group_by(InventoryMovement.batch_id)
            )
        }
        if ids
        else {}
    )
    receipt_rows: Any = (
        db.scalars(select(StockReceipt).where(StockReceipt.batch_id.in_(ids))) if ids else []
    )
    receipts = {r.batch_id: r for r in receipt_rows}
    pos = {
        po.id: po
        for po in db.scalars(
            select(PurchaseOrder).where(PurchaseOrder.id.in_({b.po_id for b in batches if b.po_id}))
        )
    } if any(b.po_id for b in batches) else {}  # fmt: skip
    ranks = _fifo_ranks(db, {b.product_id for b in batches})
    today = business_today()
    out = []
    for b in batches:
        r = receipts.get(b.id)
        on_hand, unavailable = remaining.get(b.id, (0, 0))
        received, issued = flows.get(b.id, (0, 0))
        exp = b.supplier_best_before
        po = pos.get(b.po_id) if b.po_id else None
        out.append(
            BatchOut(
                id=b.id,
                batch_code=b.batch_code,
                product=_product_ref(b.product),
                supplier=_ref(b.supplier),
                warehouse=_wh_ref(b.warehouse),
                received_date=b.received_date,
                received_at=b.received_at,
                unit_cost=b.unit_price,
                lot_number=r.lot_number if r else None,
                manufacturing_date=b.harvest_date,
                expiry_date=exp,
                is_expired=exp is not None and exp < today,
                received_quantity=received,
                issued_quantity=issued,
                remaining=on_hand,
                unavailable=unavailable,
                receipt_id=r.id if r else None,
                receipt_number=r.receipt_number if r else None,
                purchase_order=_po_ref(po) if po else None,
                fifo_rank=ranks.get(b.id),
            )
        )
    return out


def list_batches(
    db: Session, actor: Actor, *, q: str | None, product_id: uuid.UUID | None,
    supplier_id: uuid.UUID | None, stock: str, page: int, page_size: int,
) -> Page[BatchOut]:  # fmt: skip
    """Batches (oldest first = FIFO order). stock: 'in_stock' | 'empty' | 'all'."""
    on_hand = (
        select(func.coalesce(func.sum(InventoryBalance.crates), 0))
        .where(InventoryBalance.batch_id == Batch.id)
        .scalar_subquery()
    )
    stmt = select(Batch).where(_visible(Batch.warehouse_id, actor))
    if product_id:
        stmt = stmt.where(Batch.product_id == product_id)
    if supplier_id:
        stmt = stmt.where(Batch.supplier_id == supplier_id)
    if stock == "in_stock":
        stmt = stmt.where(on_hand > 0)
    elif stock == "empty":
        stmt = stmt.where(on_hand == 0)
    if q and q.strip():
        t = _like(q)
        stmt = stmt.where(
            or_(
                Batch.batch_code.ilike(t),
                Batch.id.in_(select(StockReceipt.batch_id).where(StockReceipt.lot_number.ilike(t))),
                Batch.product_id.in_(
                    select(Product.id).where(or_(Product.name.ilike(t), Product.sku.ilike(t)))
                ),
            )
        )
    stmt = stmt.order_by(
        Batch.received_date, Batch.received_at, Batch.created_at, Batch.batch_code, Batch.id
    )
    rows, total = _page_rows(db, stmt, page, page_size)
    return Page[BatchOut](
        items=_batch_outs(db, [b for (b,) in rows]), total=total, page=page, page_size=page_size
    )


def get_batch(db: Session, actor: Actor, batch_id: uuid.UUID) -> BatchDetail:
    b = db.get(Batch, batch_id)
    if b is None or not actor.can_access_warehouse(b.warehouse_id):
        raise NotFound("Batch not found.")
    base = _batch_outs(db, [b])[0]
    rows = db.execute(
        _movement_stmt(actor)
        .where(InventoryMovement.batch_id == b.id)
        .order_by(InventoryMovement.occurred_at, InventoryMovement.id)
    ).all()
    return BatchDetail(**base.model_dump(), movements=[_movement_out(r) for r in rows])


# ----------------------------------------------------------------------------- dashboard


def recent_receipts(db: Session, actor: Actor, limit: int) -> list[Any]:
    return list(
        db.execute(
            select(StockReceipt, Product, Supplier.name, User.full_name)
            .join(Product, Product.id == StockReceipt.product_id)
            .join(Supplier, Supplier.id == StockReceipt.supplier_id)
            .outerjoin(User, User.id == StockReceipt.performed_by)
            .where(_visible(StockReceipt.warehouse_id, actor))
            .order_by(StockReceipt.performed_at.desc(), StockReceipt.id.desc())
            .limit(limit)
        ).all()
    )


def recent_issues(db: Session, actor: Actor, limit: int) -> list[Any]:
    return list(
        db.execute(
            select(StockIssue, Product, User.full_name)
            .join(Product, Product.id == StockIssue.product_id)
            .outerjoin(User, User.id == StockIssue.performed_by)
            .where(_visible(StockIssue.warehouse_id, actor))
            .order_by(StockIssue.performed_at.desc(), StockIssue.id.desc())
            .limit(limit)
        ).all()
    )
