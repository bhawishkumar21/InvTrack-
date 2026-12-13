"""Purchase orders: lifecycle, validation and read models.

Lifecycle
    DRAFT ──submit──▶ PENDING_APPROVAL ──approve──▶ APPROVED
    APPROVED ──(GRN verified)──▶ PARTIALLY_RECEIVED / FULLY_RECEIVED
      ▲                    │ reject (reason)            │ reopen (reason, only while no GRNs exist)
      └────────────────────┴────────────────────────────┘
    Any status except FULLY_RECEIVED/CANCELLED ──cancel (reason)──▶ CANCELLED
    (Cancelling a partially received PO cancels the REMAINING quantity; received goods stay.)

Rules
- Only DRAFT POs are editable. Approved POs change only through reopen → edit → re-approval.
- An approver cannot approve a PO they created (segregation of duties), except a Super Admin.
- Received totals change only through GRN verification/reversal (services/receiving.py).
- A PO never creates inventory.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import business_today, utcnow
from app.models.identity import User
from app.models.master import Product, ProductGrade, Supplier, SupplierPrice
from app.models.procurement import (
    RECEIVABLE_PO_STATUSES,
    GoodsReceipt,
    PurchaseOrder,
    PurchaseOrderItem,
)
from app.models.warehouse import Warehouse
from app.schemas.common import Ref
from app.schemas.procurement import (
    GradeRef,
    GRNBrief,
    LinePriceRef,
    POLineIn,
    POLineOut,
    POListItem,
    POOut,
    POUpdate,
    POWrite,
    ProductRef,
    QtyTotals,
    UserRef,
)
from app.services import audit, crud, price_review
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number

ZERO = Decimal("0")
ENTITY = "purchase_order"

# ----------------------------------------------------------------------------- loading


def _scope(stmt: Select[Any], actor: Actor) -> Select[Any]:
    if actor.all_warehouses:
        return stmt
    return stmt.where(PurchaseOrder.warehouse_id.in_(actor.warehouse_ids or {uuid.UUID(int=0)}))


def get_po(db: Session, actor: Actor, po_id: uuid.UUID, *, lock: bool = False) -> PurchaseOrder:
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == po_id)
    if lock:
        stmt = stmt.with_for_update(of=PurchaseOrder)
    po = db.scalar(stmt)
    if po is None or not actor.can_access_warehouse(po.warehouse_id):
        raise NotFound("Purchase order not found.")
    if lock:
        db.refresh(po)  # make sure we read the locked, current row (and its lines)
    return po


def lock_items(db: Session, po: PurchaseOrder) -> list[PurchaseOrderItem]:
    """Row-lock all lines of a PO in a stable order (prevents deadlocks)."""
    items = list(
        db.scalars(
            select(PurchaseOrderItem)
            .where(PurchaseOrderItem.po_id == po.id)
            .order_by(PurchaseOrderItem.id)
            .with_for_update(of=PurchaseOrderItem)
            .execution_options(populate_existing=True)
        )
    )
    return items


SORTS = {
    "po_number": PurchaseOrder.po_number,
    "order_date": PurchaseOrder.order_date,
    "expected_date": PurchaseOrder.expected_date,
    "status": PurchaseOrder.status,
    "created_at": PurchaseOrder.created_at,
    "supplier": Supplier.name,
}


def list_pos(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    supplier_id: uuid.UUID | None,
    warehouse_id: uuid.UUID | None,
    date_from: date | None,
    date_to: date | None,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[list[PurchaseOrder], int]:
    desc = sort.startswith("-")
    col = SORTS.get(sort.lstrip("-"), PurchaseOrder.created_at)
    stmt = _scope(
        select(PurchaseOrder).join(Supplier, Supplier.id == PurchaseOrder.supplier_id), actor
    )
    stmt = stmt.order_by(col.desc() if desc else col.asc(), PurchaseOrder.po_number.desc())
    cond = crud.search_filter(q, PurchaseOrder.po_number, Supplier.name, Supplier.code)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(PurchaseOrder.status.in_(status))
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    if warehouse_id:
        stmt = stmt.where(PurchaseOrder.warehouse_id == warehouse_id)
    if date_from:
        stmt = stmt.where(PurchaseOrder.order_date >= date_from)
    if date_to:
        stmt = stmt.where(PurchaseOrder.order_date <= date_to)
    return crud.paginate(db, stmt, page, page_size)


# ----------------------------------------------------------------------------- read models


def user_refs(db: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, UserRef]:
    """Name/email of users, cached for the life of the session (one request): list pages call
    this once per row, and the same few users appear on most rows."""
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    cache: dict[uuid.UUID, UserRef] = db.info.setdefault("user_refs", {})
    missing = wanted - cache.keys()
    if missing:
        for u in db.scalars(select(User).where(User.id.in_(missing))):
            cache[u.id] = UserRef(id=u.id, full_name=u.full_name, email=u.email)
    return {i: cache[i] for i in wanted if i in cache}


def _remaining(ordered: Any, received: Any) -> Any:
    return None if ordered is None else max(ordered - received, 0 * ordered)


def _over(ordered: Any, received: Any) -> Any:
    return None if ordered is None else max(received - ordered, 0 * ordered)


def line_out(
    i: PurchaseOrderItem,
    prices: dict[uuid.UUID, SupplierPrice] | None = None,
    latest: SupplierPrice | None = None,
) -> POLineOut:
    """`prices` (reference rows by id) and `latest` (the dealer's latest price for the line's
    product) are given only to users with dealer-price access."""
    value: Decimal | None = None
    if i.unit_price is not None:
        qty = i.ordered_kg if i.price_unit == "KG" else Decimal(i.ordered_crates or 0)
        value = (i.unit_price * (qty or ZERO)).quantize(Decimal("0.01"))
    return POLineOut(
        id=i.id,
        line_no=i.line_no,
        product=ProductRef.model_validate(i.product),
        grade=GradeRef.model_validate(i.grade) if i.grade else None,
        ordered_crates=i.ordered_crates,
        ordered_kg=i.ordered_kg,
        unit_price=i.unit_price,
        price_unit=i.price_unit,
        line_value=value,
        received_crates=i.received_crates,
        received_kg=i.received_kg,
        remaining_crates=_remaining(i.ordered_crates, i.received_crates),
        remaining_kg=_remaining(i.ordered_kg, i.received_kg),
        over_received_crates=_over(i.ordered_crates, i.received_crates),
        over_received_kg=_over(i.ordered_kg, i.received_kg),
        notes=i.notes,
        reference_price_id=i.reference_price_id,
        reference_price=_price_ref(
            prices.get(i.reference_price_id) if prices and i.reference_price_id else None
        ),
        latest_dealer_price=_price_ref(latest),
        difference_from_latest=(
            i.unit_price - latest.unit_price
            if latest is not None and i.unit_price is not None and i.price_unit == "CRATE"
            else None
        ),
    )


def _price_ref(row: SupplierPrice | None) -> LinePriceRef | None:
    if row is None:
        return None
    return LinePriceRef(id=row.id, unit_price=row.unit_price, recorded_at=row.recorded_at)


def lines_out(db: Session, actor: Actor, po: PurchaseOrder) -> list[POLineOut]:
    if not actor.has(P.SUPPLIERS_READ):
        return [line_out(i) for i in po.items]
    refs = {i.reference_price_id for i in po.items if i.reference_price_id}
    prices = {
        r.id: r for r in db.scalars(select(SupplierPrice).where(SupplierPrice.id.in_(refs)))
    } if refs else {}  # fmt: skip
    # Dealer prices are per product unit, so the comparison applies to counted products only.
    latest = price_review.latest_prices(
        db, [(po.supplier_id, i.product_id) for i in po.items if price_review.counted(i.product)]
    )
    return [line_out(i, prices, latest.get((po.supplier_id, i.product_id))) for i in po.items]


def totals(items: list[PurchaseOrderItem]) -> QtyTotals:
    return QtyTotals(
        ordered_crates=sum(i.ordered_crates or 0 for i in items),
        ordered_kg=sum((i.ordered_kg or ZERO for i in items), ZERO),
        received_crates=sum(i.received_crates for i in items),
        received_kg=sum((i.received_kg for i in items), ZERO),
    )


def _open_grn_count(db: Session, po_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(GoodsReceipt)
            .where(GoodsReceipt.po_id == po_id, GoodsReceipt.status.in_(("DRAFT", "SUBMITTED")))
        )
        or 0
    )


def _active_grn_count(db: Session, po_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(GoodsReceipt)
            .where(GoodsReceipt.po_id == po_id, GoodsReceipt.status != "CANCELLED")
        )
        or 0
    )


def allowed_actions(db: Session, actor: Actor, po: PurchaseOrder) -> list[str]:
    s = po.status
    acts: list[str] = []
    if actor.has(P.PO_MANAGE) and s == "DRAFT":
        acts += ["edit", "submit"]
    if actor.has(P.PO_APPROVE) and s == "PENDING_APPROVAL":
        if po.created_by != actor.id or actor.is_super_admin:
            acts.append("approve")
        acts.append("reject")
    if actor.has(P.PO_APPROVE) and s == "APPROVED" and _active_grn_count(db, po.id) == 0:
        acts.append("reopen")
    can_cancel = (s in ("DRAFT", "PENDING_APPROVAL") and actor.has(P.PO_MANAGE)) or (
        s in ("APPROVED", "PARTIALLY_RECEIVED") and actor.has(P.PO_APPROVE)
    )
    if can_cancel and _open_grn_count(db, po.id) == 0:
        acts.append("cancel")
    receivable = actor.has(P.GRN_MANAGE) and s in RECEIVABLE_PO_STATUSES
    if receivable and (s != "FULLY_RECEIVED" or actor.has(P.GRN_APPROVE_OVER)):
        acts.append("receive")
    return acts


def po_out(db: Session, actor: Actor, po: PurchaseOrder) -> POOut:
    grns = list(
        db.scalars(
            select(GoodsReceipt)
            .where(GoodsReceipt.po_id == po.id)
            .order_by(GoodsReceipt.received_at)
        )
    )
    users = user_refs(
        db, {po.created_by, po.submitted_by, po.approved_by, po.rejected_by, po.cancelled_by}
    )
    lines = lines_out(db, actor, po)
    values = [ln.line_value for ln in lines if ln.line_value is not None]
    return POOut(
        id=po.id,
        po_number=po.po_number,
        status=po.status,
        supplier=Ref.model_validate(po.supplier),
        warehouse=Ref.model_validate(po.warehouse),
        order_date=po.order_date,
        expected_date=po.expected_date,
        notes=po.notes,
        created_by=users.get(po.created_by),
        submitted_at=po.submitted_at,
        submitted_by=users.get(po.submitted_by) if po.submitted_by else None,
        approved_at=po.approved_at,
        approved_by=users.get(po.approved_by) if po.approved_by else None,
        rejected_at=po.rejected_at,
        rejected_by=users.get(po.rejected_by) if po.rejected_by else None,
        rejection_reason=po.rejection_reason,
        cancelled_at=po.cancelled_at,
        cancelled_by=users.get(po.cancelled_by) if po.cancelled_by else None,
        cancel_reason=po.cancel_reason,
        created_at=po.created_at,
        updated_at=po.updated_at,
        version=po.version,
        totals=totals(po.items),
        total_value=sum(values, ZERO) if values else None,
        lines=lines,
        receipts=[
            GRNBrief(
                id=g.id,
                grn_number=g.grn_number,
                status=g.status,
                received_at=g.received_at,
                delivery_reference=g.delivery_reference,
                received_crates=sum(i.received_crates or 0 for i in g.items),
                received_kg=sum((i.net_kg or ZERO for i in g.items), ZERO),
                reversed=g.reversed_at is not None,
            )
            for g in grns
        ],
        actions=allowed_actions(db, actor, po),
    )


def po_list_item(po: PurchaseOrder, users: dict[uuid.UUID, UserRef]) -> POListItem:
    return POListItem(
        id=po.id,
        po_number=po.po_number,
        status=po.status,
        supplier=Ref.model_validate(po.supplier),
        warehouse=Ref.model_validate(po.warehouse),
        order_date=po.order_date,
        expected_date=po.expected_date,
        line_count=len(po.items),
        totals=totals(po.items),
        created_by=users.get(po.created_by),
        created_at=po.created_at,
        version=po.version,
    )


def snapshot(po: PurchaseOrder) -> dict[str, Any]:
    """Audit snapshot: header plus a compact view of lines."""
    head = audit.snapshot(po)
    head["lines"] = [
        {
            "line_no": i.line_no,
            "product_id": str(i.product_id),
            "grade_id": str(i.grade_id) if i.grade_id else None,
            "ordered_crates": i.ordered_crates,
            "ordered_kg": audit.to_jsonable(i.ordered_kg),
            "unit_price": audit.to_jsonable(i.unit_price),
            "price_unit": i.price_unit,
            "reference_price_id": str(i.reference_price_id) if i.reference_price_id else None,
            "received_crates": i.received_crates,
            "received_kg": audit.to_jsonable(i.received_kg),
        }
        for i in po.items
    ]
    return head


# ----------------------------------------------------------------------------- validation


def _check_header(db: Session, actor: Actor, body: POWrite) -> None:
    supplier = db.get(Supplier, body.supplier_id)
    if supplier is None or not supplier.is_active:
        raise Unprocessable("Choose an active supplier.", field="supplier_id")
    wh = db.get(Warehouse, body.warehouse_id)
    if wh is None or not actor.can_access_warehouse(wh.id):
        raise Unprocessable("Warehouse not found.", field="warehouse_id")
    if not wh.is_active:
        raise Unprocessable("The destination warehouse is inactive.", field="warehouse_id")


def _build_lines(
    db: Session, actor: Actor, supplier_id: uuid.UUID, lines: list[POLineIn]
) -> tuple[list[PurchaseOrderItem], list[price_review.Override]]:
    seen: set[tuple[uuid.UUID, uuid.UUID | None]] = set()
    out: list[PurchaseOrderItem] = []
    overrides: list[price_review.Override] = []
    for n, ln in enumerate(lines, start=1):
        field = f"lines.{n - 1}"
        product = db.get(Product, ln.product_id)
        if product is None or not product.is_active:
            raise Unprocessable(f"Line {n}: choose an active product.", field=f"{field}.product_id")
        if ln.ordered_crates is not None and not product.track_crates:
            raise Unprocessable(
                f"Line {n}: {product.name} is not tracked in crates.",
                field=f"{field}.ordered_crates",
            )
        if ln.ordered_kg is not None and not product.track_weight:
            raise Unprocessable(
                f"Line {n}: {product.name} is not tracked by weight.", field=f"{field}.ordered_kg"
            )
        if ln.grade_id is not None:
            grade = db.get(ProductGrade, ln.grade_id)
            if grade is None or not grade.is_active:
                raise Unprocessable(f"Line {n}: choose an active grade.", field=f"{field}.grade_id")
        key = (ln.product_id, ln.grade_id)
        if key in seen:
            raise Unprocessable(
                f"Line {n}: this product and grade already appear on another line. Combine them.",
                field=f"{field}.product_id",
            )
        seen.add(key)
        # Phase 7: reference price and price-warning rules (see services/price_review).
        override = price_review.check_po_line(
            db, actor, n=n, field=field, supplier_id=supplier_id, product=product,
            unit_price=ln.unit_price, price_unit=ln.price_unit,
            reference_price_id=ln.reference_price_id, confirm_override=ln.confirm_price_override,
        )  # fmt: skip
        if override is not None:
            overrides.append(override)
        out.append(
            PurchaseOrderItem(
                line_no=n,
                product_id=ln.product_id,
                grade_id=ln.grade_id,
                ordered_crates=ln.ordered_crates,
                ordered_kg=ln.ordered_kg,
                unit_price=ln.unit_price,
                price_unit=ln.price_unit,
                notes=ln.notes,
                reference_price_id=ln.reference_price_id,
            )
        )
    return out, overrides


def _record_overrides(
    w: WriteContext, po: PurchaseOrder, overrides: list[price_review.Override]
) -> None:
    """One audit entry per explicitly confirmed price override."""
    for o in overrides:
        audit.record(
            w.db, action=AuditAction.PRICE_OVERRIDE, entity_type=ENTITY, entity_id=po.id,
            actor_id=w.actor.id, meta=w.meta,
            after={
                "po_number": po.po_number, "supplier_id": str(po.supplier_id),
                "line_no": o.line_no, "product_id": str(o.product_id),
                "unit_price": str(o.unit_price), "last_accepted_price": str(o.baseline_price),
                "rejected_price": str(o.rejected_price),
                "rejected_supplier_price_id": str(o.supplier_price_id),
            },
        )  # fmt: skip


def _check_status(po: PurchaseOrder, allowed: tuple[str, ...], action: str) -> None:
    if po.status not in allowed:
        raise Conflict(
            f"Cannot {action} a purchase order that is {po.status.replace('_', ' ').lower()}."
        )


def _record(
    w: WriteContext,
    po: PurchaseOrder,
    action: AuditAction,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    audit.record(
        w.db, action=action, entity_type=ENTITY, entity_id=po.id, actor_id=w.actor.id,
        meta=w.meta, before=before, after=after,
    )  # fmt: skip


def _bump(w: WriteContext, po: PurchaseOrder) -> None:
    po.version += 1
    po.updated_by = w.actor.id


# ----------------------------------------------------------------------------- commands


def create_po(w: WriteContext, body: POWrite) -> POOut:
    db = w.db
    _check_header(db, w.actor, body)
    order_date = body.order_date or business_today()
    if body.expected_date and body.expected_date < order_date:
        raise Unprocessable(
            "Expected delivery date cannot be before the order date.", field="expected_date"
        )
    po = PurchaseOrder(
        po_number=next_number(db, "PO"),
        supplier_id=body.supplier_id,
        warehouse_id=body.warehouse_id,
        order_date=order_date,
        expected_date=body.expected_date,
        notes=body.notes,
        status="DRAFT",
        created_by=w.actor.id,
        updated_by=w.actor.id,
    )
    po.items, overrides = _build_lines(db, w.actor, body.supplier_id, body.lines)
    db.add(po)
    db.flush()
    db.refresh(po)
    _record(w, po, AuditAction.CREATE, None, snapshot(po))
    _record_overrides(w, po, overrides)
    return po_out(db, w.actor, po)


def update_po(w: WriteContext, po_id: uuid.UUID, body: POUpdate) -> POOut:
    db = w.db
    po = get_po(db, w.actor, po_id, lock=True)
    _check_status(po, ("DRAFT",), "edit")
    crud.check_version(po, body.version)
    _check_header(db, w.actor, body)
    order_date = body.order_date or po.order_date
    if body.expected_date and body.expected_date < order_date:
        raise Unprocessable(
            "Expected delivery date cannot be before the order date.", field="expected_date"
        )
    before = snapshot(po)
    po.supplier_id = body.supplier_id
    po.warehouse_id = body.warehouse_id
    po.order_date = order_date
    po.expected_date = body.expected_date
    po.notes = body.notes
    po.items.clear()
    db.flush()  # delete old lines first so (po_id, line_no) can be reused
    new_items, overrides = _build_lines(db, w.actor, body.supplier_id, body.lines)
    po.items.extend(new_items)
    _bump(w, po)
    db.flush()
    db.refresh(po)
    after = snapshot(po)
    b, a = audit.diff(before, after)
    if a:
        _record(w, po, AuditAction.UPDATE, b, a)
    _record_overrides(w, po, overrides)
    return po_out(db, w.actor, po)


def submit_po(w: WriteContext, po_id: uuid.UUID) -> POOut:
    po = get_po(w.db, w.actor, po_id, lock=True)
    _check_status(po, ("DRAFT",), "submit")
    if not po.items:
        raise Unprocessable("Add at least one line before submitting.")
    po.status = "PENDING_APPROVAL"
    po.submitted_at, po.submitted_by = utcnow(), w.actor.id
    _bump(w, po)
    w.db.flush()
    _record(w, po, AuditAction.SUBMIT, {"status": "DRAFT"}, {"status": po.status})
    return po_out(w.db, w.actor, po)


def approve_po(w: WriteContext, po_id: uuid.UUID) -> POOut:
    po = get_po(w.db, w.actor, po_id, lock=True)
    _check_status(po, ("PENDING_APPROVAL",), "approve")
    if po.created_by == w.actor.id and not w.actor.is_super_admin:
        raise Forbidden("You cannot approve a purchase order you created. Ask another approver.")
    inactive = [i.product.name for i in po.items if not i.product.is_active]
    if inactive or not po.supplier.is_active:
        raise Unprocessable(
            "The supplier or a product on this order is now inactive. Reject and amend it."
        )
    po.status = "APPROVED"
    po.approved_at, po.approved_by = utcnow(), w.actor.id
    _bump(w, po)
    w.db.flush()
    _record(w, po, AuditAction.APPROVE, {"status": "PENDING_APPROVAL"}, {"status": po.status})
    return po_out(w.db, w.actor, po)


def reject_po(w: WriteContext, po_id: uuid.UUID, reason: str) -> POOut:
    po = get_po(w.db, w.actor, po_id, lock=True)
    _check_status(po, ("PENDING_APPROVAL",), "reject")
    po.status = "DRAFT"
    po.rejected_at, po.rejected_by, po.rejection_reason = utcnow(), w.actor.id, reason
    _bump(w, po)
    w.db.flush()
    _record(
        w,
        po,
        AuditAction.REJECT,
        {"status": "PENDING_APPROVAL"},
        {"status": "DRAFT", "reason": reason},
    )
    return po_out(w.db, w.actor, po)


def reopen_po(w: WriteContext, po_id: uuid.UUID, reason: str) -> POOut:
    """Controlled amendment: an APPROVED PO with no receipts goes back to DRAFT and must be
    re-approved after editing. Once any GRN exists, amendments are not allowed."""
    db = w.db
    po = get_po(db, w.actor, po_id, lock=True)
    _check_status(po, ("APPROVED",), "reopen")
    if _active_grn_count(db, po.id):
        raise Conflict(
            "Goods have already been recorded against this order. It can no longer be amended."
        )
    before = {
        "status": po.status,
        "approved_by": str(po.approved_by),
        "approved_at": audit.to_jsonable(po.approved_at),
    }
    po.status = "DRAFT"
    po.approved_at = po.approved_by = None
    po.submitted_at = po.submitted_by = None
    _bump(w, po)
    db.flush()
    _record(w, po, AuditAction.REOPEN, before, {"status": "DRAFT", "reason": reason})
    return po_out(db, w.actor, po)


def cancel_po(w: WriteContext, po_id: uuid.UUID, reason: str) -> POOut:
    db = w.db
    po = get_po(db, w.actor, po_id, lock=True)
    _check_status(po, ("DRAFT", "PENDING_APPROVAL", "APPROVED", "PARTIALLY_RECEIVED"), "cancel")
    if po.status in ("APPROVED", "PARTIALLY_RECEIVED") and not w.actor.has(P.PO_APPROVE):
        raise Forbidden("Only an approver can cancel an approved purchase order.")
    if po.status in ("DRAFT", "PENDING_APPROVAL") and not (
        w.actor.has(P.PO_MANAGE) or w.actor.has(P.PO_APPROVE)
    ):
        raise Forbidden("You do not have permission to cancel this purchase order.")
    open_grns = _open_grn_count(db, po.id)
    if open_grns:
        raise Conflict(
            f"{open_grns} receiving note(s) are still open for this order. "
            "Verify or cancel them first."
        )
    before_status = po.status
    po.status = "CANCELLED"
    po.cancelled_at, po.cancelled_by, po.cancel_reason = utcnow(), w.actor.id, reason
    _bump(w, po)
    db.flush()
    after: dict[str, Any] = {"status": "CANCELLED", "reason": reason}
    if before_status == "PARTIALLY_RECEIVED":
        after["remaining_cancelled"] = [
            {
                "line_no": ln.line_no,
                "remaining_crates": ln.remaining_crates,
                "remaining_kg": audit.to_jsonable(ln.remaining_kg),
            }
            for ln in (line_out(i) for i in po.items)
        ]
    _record(w, po, AuditAction.CANCEL, {"status": before_status}, after)
    return po_out(db, w.actor, po)


def search_receivable(
    db: Session, actor: Actor, q: str | None, limit: int = 20
) -> list[PurchaseOrder]:
    """POs that goods can be received against (for the GRN form)."""
    stmt = _scope(
        select(PurchaseOrder)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .where(PurchaseOrder.status.in_(("APPROVED", "PARTIALLY_RECEIVED")))
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.po_number.desc()),
        actor,
    )
    if q:
        stmt = stmt.where(
            or_(PurchaseOrder.po_number.ilike(f"%{q}%"), Supplier.name.ilike(f"%{q}%"))
        )
    return list(db.scalars(stmt.limit(limit)).unique())
