"""Read-only queries over batches, balances and the ledger. Never writes (see inventory.py).

Stock buckets (crates and kg each, independently):
- saleable            balances of NON-quarantine batches in BIN locations
- quarantine          balances of quarantine (rejected) batches in QUARANTINE locations
- pending_putaway     accepted batch quantity not yet put away (`unassigned_*`) — not stock
- pending_quarantine  rejected batch quantity not yet placed in quarantine — not stock
- pending_inspection  received on VERIFIED GRN lines but not yet classified — not stock
- in_transit          dispatched on an inter-warehouse transfer, not yet received (stock, but
                      in no location and not saleable)

Warehouse attribution: a balance belongs to the warehouse of its LOCATION. A batch keeps its
receiving warehouse (`batches.warehouse_id`) for traceability, but after a transfer its stock
may sit elsewhere; a user sees a batch if they can access its receiving warehouse or any
warehouse that holds (or is receiving) its stock.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import business_day_bounds_utc, business_today
from app.models.inventory import InventoryBalance, InventoryMovement, PutawayOperation
from app.models.master import Product, ProductGrade
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch, InspectionResult, QualityInspection
from app.models.sales import Dispatch
from app.models.stock_moves import StockIssue, StockReceipt
from app.models.stock_ops import StockAdjustment, StockTransfer, WastageRecord
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.common import Ref
from app.schemas.inventory import (
    BalanceRow,
    BatchDates,
    BatchDetail,
    BatchListItem,
    BatchLookup,
    BatchQty,
    GradeStock,
    LocationRef,
    MovementRow,
    PutawayLineOut,
    PutawayOut,
    StockSummaryRow,
    TraceGRN,
    TraceInspection,
    TracePO,
)
from app.schemas.procurement import GradeRef, ProductRef
from app.services import crud
from app.services.context import Actor
from app.services.errors import NotFound, Unprocessable
from app.services.procurement import user_refs
from app.services.quality import classified_totals

ZERO = Decimal("0")


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor, col: Any) -> S:
    if actor.all_warehouses:
        return stmt
    return stmt.where(col.in_(actor.warehouse_ids or {uuid.UUID(int=0)}))


def _ids(actor: Actor) -> set[uuid.UUID]:
    return set(actor.warehouse_ids) or {uuid.UUID(int=0)}


def batch_visible_clause(actor: Actor) -> ColumnElement[bool] | None:
    """SQL condition: the actor may see this batch (None = no restriction)."""
    if actor.all_warehouses:
        return None
    ids = _ids(actor)
    return or_(
        Batch.warehouse_id.in_(ids),
        exists().where(
            InventoryBalance.batch_id == Batch.id, InventoryBalance.warehouse_id.in_(ids)
        ),
        exists().where(
            StockTransfer.batch_id == Batch.id,
            StockTransfer.status.in_(("IN_TRANSIT", "COMPLETED")),
            StockTransfer.dest_warehouse_id.in_(ids),
        ),
    )


def can_see_batch(db: Session, actor: Actor, b: Batch) -> bool:
    cond = batch_visible_clause(actor)
    if cond is None:
        return True
    return bool(db.scalar(select(Batch.id).where(Batch.id == b.id, cond)))


def location_subtree(db: Session, location_id: uuid.UUID) -> ColumnElement[bool]:
    """Condition on WarehouseLocation: the location itself or anything below it."""
    loc = db.get(WarehouseLocation, location_id)
    if loc is None:
        raise Unprocessable("Location not found.", field="location_id")
    prefix = loc.full_code.replace("%", r"\%").replace("_", r"\_") + "-%"
    return and_(
        WarehouseLocation.warehouse_id == loc.warehouse_id,
        or_(WarehouseLocation.id == loc.id, WarehouseLocation.full_code.like(prefix)),
    )


def in_transit(db: Session, batch_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, Decimal]]:
    if not batch_ids:
        return {}
    rows = db.execute(
        select(StockTransfer.batch_id, func.sum(StockTransfer.crates), func.sum(StockTransfer.kg))
        .where(StockTransfer.batch_id.in_(batch_ids), StockTransfer.status == "IN_TRANSIT")
        .group_by(StockTransfer.batch_id)
    ).all()
    return {r[0]: (int(r[1] or 0), Decimal(r[2] or 0)) for r in rows}


def _loc(loc: Any) -> LocationRef:
    return LocationRef(
        id=loc.id, full_code=loc.full_code, name=loc.name, location_type=loc.location_type
    )


def _located(db: Session, batch_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, Decimal]]:
    if not batch_ids:
        return {}
    rows = db.execute(
        select(
            InventoryBalance.batch_id,
            func.sum(InventoryBalance.crates),
            func.sum(InventoryBalance.kg),
        )
        .where(InventoryBalance.batch_id.in_(batch_ids))
        .group_by(InventoryBalance.batch_id)
    ).all()
    return {r[0]: (int(r[1] or 0), Decimal(r[2] or 0)) for r in rows}


def _dates(b: Batch) -> BatchDates:
    return BatchDates(
        received_date=b.received_date,
        harvest_date=b.harvest_date,
        supplier_best_before=b.supplier_best_before,
        estimated_expiry_date=b.estimated_expiry_date,
        shelf_life_value=b.shelf_life_value,
        shelf_life_unit=b.shelf_life_unit,
    )


def batch_list_item(
    b: Batch,
    located: tuple[int, Decimal],
    grn_number: str,
    transit: tuple[int, Decimal] = (0, ZERO),
) -> BatchListItem:
    return BatchListItem(
        id=b.id,
        batch_code=b.batch_code,
        status=b.status,
        is_quarantine=b.is_quarantine,
        product=ProductRef.model_validate(b.product),
        grade=GradeRef.model_validate(b.grade) if b.grade else None,
        supplier=Ref.model_validate(b.supplier),
        warehouse=Ref.model_validate(b.warehouse),
        grn_number=grn_number,
        dates=_dates(b),
        qty=BatchQty(
            initial_crates=b.initial_crates,
            initial_kg=b.initial_kg,
            unassigned_crates=b.unassigned_crates,
            unassigned_kg=b.unassigned_kg,
            located_crates=located[0],
            located_kg=located[1],
            in_transit_crates=transit[0],
            in_transit_kg=transit[1],
        ),
        created_at=b.created_at,
    )


SORTS = {
    "batch_code": Batch.batch_code,
    "created_at": Batch.created_at,
    "received_date": Batch.received_date,
    "estimated_expiry_date": Batch.estimated_expiry_date,
    "status": Batch.status,
}


def list_batches(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    quarantine: bool | None,
    pending_putaway: bool | None,
    product_id: uuid.UUID | None,
    grade_id: uuid.UUID | None,
    supplier_id: uuid.UUID | None,
    warehouse_id: uuid.UUID | None,
    grn_id: uuid.UUID | None,
    sort: str,
    page: int,
    page_size: int,
) -> tuple[list[BatchListItem], int]:
    col = SORTS.get(sort.lstrip("-"), Batch.created_at)
    stmt = select(Batch).join(GoodsReceipt, GoodsReceipt.id == Batch.grn_id)
    visible = batch_visible_clause(actor)
    if visible is not None:
        stmt = stmt.where(visible)
    stmt = stmt.order_by(
        col.desc().nulls_last() if sort.startswith("-") else col.asc().nulls_last(),
        Batch.batch_code,
    )
    cond = crud.search_filter(q, Batch.batch_code, GoodsReceipt.grn_number)
    if cond is not None:
        stmt = stmt.where(cond)
    filters = {
        Batch.product_id: product_id,
        Batch.grade_id: grade_id,
        Batch.supplier_id: supplier_id,
        Batch.warehouse_id: warehouse_id,
        Batch.grn_id: grn_id,
    }
    for column, value in filters.items():
        if value is not None:
            stmt = stmt.where(column == value)
    if status:
        stmt = stmt.where(Batch.status.in_(status))
    if quarantine is not None:
        stmt = stmt.where(Batch.is_quarantine.is_(quarantine))
    if pending_putaway:
        stmt = stmt.where((Batch.unassigned_crates > 0) | (Batch.unassigned_kg > 0))
    rows, total = crud.paginate(db, stmt, page, page_size)
    located = _located(db, [b.id for b in rows])
    transit = in_transit(db, [b.id for b in rows])
    grns = (
        dict(
            db.execute(
                select(GoodsReceipt.id, GoodsReceipt.grn_number).where(
                    GoodsReceipt.id.in_({b.grn_id for b in rows})
                )
            ).all()
        )
        if rows
        else {}
    )
    return [
        batch_list_item(
            b, located.get(b.id, (0, ZERO)), grns[b.grn_id], transit.get(b.id, (0, ZERO))
        )
        for b in rows
    ], total


def get_batch(db: Session, actor: Actor, batch_id: uuid.UUID) -> Batch:
    b = db.get(Batch, batch_id)
    if b is None or not can_see_batch(db, actor, b):
        raise NotFound("Batch not found.")
    return b


def normalize_code(raw: str) -> str:
    """Keyboard-wedge scanners may add whitespace or control characters; codes are upper-case."""
    return "".join(ch for ch in raw if ch.isprintable()).strip().upper()


def lookup(db: Session, actor: Actor, raw: str) -> BatchLookup:
    code = normalize_code(raw)
    b = db.scalar(select(Batch).where(Batch.batch_code == code)) if code else None
    if b is None or not can_see_batch(db, actor, b):
        raise NotFound(f'No batch found for code "{code or raw.strip()}".')
    return BatchLookup(
        id=b.id,
        batch_code=b.batch_code,
        product=ProductRef.model_validate(b.product),
        grade=GradeRef.model_validate(b.grade) if b.grade else None,
        warehouse=Ref.model_validate(b.warehouse),
        status=b.status,
        is_quarantine=b.is_quarantine,
    )


def _balance_row(bal: InventoryBalance) -> BalanceRow:
    b = bal.batch
    return BalanceRow(
        id=bal.id,
        batch_id=b.id,
        batch_code=b.batch_code,
        product=ProductRef.model_validate(b.product),
        grade=GradeRef.model_validate(b.grade) if b.grade else None,
        warehouse=Ref.model_validate(bal.warehouse),
        location=_loc(bal.location),
        is_quarantine=bal.is_quarantine,
        saleable=not bal.is_quarantine and bal.location_type == "BIN",
        crates=bal.crates,
        kg=bal.kg,
        reserved_crates=bal.reserved_crates,
        reserved_kg=bal.reserved_kg,
        available_crates=bal.crates - bal.reserved_crates,
        available_kg=bal.kg - bal.reserved_kg,
        estimated_expiry_date=b.estimated_expiry_date,
        supplier_best_before=b.supplier_best_before,
        updated_at=bal.updated_at,
    )


_REF_NUMBERS: dict[str, tuple[Any, Any]] = {
    "putaway": (PutawayOperation.id, PutawayOperation.putaway_number),
    "transfer": (StockTransfer.id, StockTransfer.transfer_number),
    "stock_adjustment": (StockAdjustment.id, StockAdjustment.adjustment_number),
    "wastage": (WastageRecord.id, WastageRecord.wastage_number),
    "dispatch": (Dispatch.id, Dispatch.dispatch_number),
    "stock_receipt": (StockReceipt.id, StockReceipt.receipt_number),
    "stock_issue": (StockIssue.id, StockIssue.issue_number),
}


def _reference_numbers(db: Session, rows: list[InventoryMovement]) -> dict[uuid.UUID, str]:
    out: dict[uuid.UUID, str] = {}
    for ref_type, (id_col, num_col) in _REF_NUMBERS.items():
        ids = {m.reference_id for m in rows if m.reference_type == ref_type}
        if ids:
            out.update(
                {r[0]: r[1] for r in db.execute(select(id_col, num_col).where(id_col.in_(ids)))}
            )
    return out


def movement_rows(db: Session, rows: list[InventoryMovement]) -> list[MovementRow]:
    users = user_refs(db, {m.actor_id for m in rows})
    numbers = _reference_numbers(db, rows)
    batches = (
        {b.id: b for b in db.scalars(select(Batch).where(Batch.id.in_({m.batch_id for m in rows})))}
        if rows
        else {}
    )
    return [
        MovementRow(
            id=m.id,
            movement_type=m.movement_type,
            batch_id=m.batch_id,
            batch_code=batches[m.batch_id].batch_code,
            product=ProductRef.model_validate(batches[m.batch_id].product),
            warehouse=Ref.model_validate(m.warehouse),
            location=_loc(m.location),
            crates_delta=m.crates_delta,
            kg_delta=m.kg_delta,
            balance_after_crates=m.balance_after_crates,
            balance_after_kg=m.balance_after_kg,
            reference_type=m.reference_type,
            reference_id=m.reference_id,
            reference_number=numbers.get(m.reference_id),
            from_location=_loc(m.from_location) if m.from_location else None,
            to_location=_loc(m.to_location) if m.to_location else None,
            related_movement_id=m.related_movement_id,
            actor=users.get(m.actor_id),
            occurred_at=m.occurred_at,
            notes=m.notes,
        )
        for m in rows
    ]


def batch_detail(db: Session, actor: Actor, b: Batch) -> BatchDetail:
    insp = db.get(QualityInspection, b.inspection_id)
    result = db.get(InspectionResult, b.inspection_result_id)
    grn = db.get(GoodsReceipt, b.grn_id)
    gri = db.get(GoodsReceiptItem, b.grn_item_id)
    po = db.get(PurchaseOrder, b.po_id)
    poi = db.get(PurchaseOrderItem, b.po_item_id)
    assert insp and result and grn and gri and po and poi
    acc = [r for r in insp.results if not r.is_rejection]
    rej = [r for r in insp.results if r.is_rejection]
    balances = list(
        db.scalars(
            select(InventoryBalance)
            .where(InventoryBalance.batch_id == b.id)
            .order_by(InventoryBalance.location_id)
        )
    )
    movements = list(
        db.scalars(
            select(InventoryMovement)
            .where(InventoryMovement.batch_id == b.id)
            .order_by(InventoryMovement.occurred_at, InventoryMovement.id)
        )
    )
    putaways = list(
        db.scalars(
            select(PutawayOperation)
            .where(PutawayOperation.batch_id == b.id)
            .order_by(PutawayOperation.performed_at)
        )
    )
    users = user_refs(db, {insp.inspector_id, b.created_by, *(p.performed_by for p in putaways)})
    located = (sum(x.crates for x in balances), sum((x.kg for x in balances), ZERO))
    base = batch_list_item(b, located, grn.grn_number, in_transit(db, [b.id]).get(b.id, (0, ZERO)))
    actions = (
        ["putaway"]
        if actor.has(P.PUTAWAY) and (b.unassigned_crates > 0 or b.unassigned_kg > 0)
        else []
    )
    return BatchDetail(
        **base.model_dump(),
        inspection=TraceInspection(
            id=insp.id,
            inspection_number=insp.inspection_number,
            inspected_at=insp.inspected_at,
            inspector=users.get(insp.inspector_id),
            observations=insp.observations,
            is_final=insp.is_final,
            result_crates=result.crates,
            result_kg=result.kg,
            accepted_crates=sum(r.crates or 0 for r in acc),
            accepted_kg=sum((r.kg or ZERO for r in acc), ZERO),
            rejected_crates=sum(r.crates or 0 for r in rej),
            rejected_kg=sum((r.kg or ZERO for r in rej), ZERO),
            rejection_reason=result.rejection_reason,
        ),
        grn=TraceGRN(
            id=grn.id,
            grn_number=grn.grn_number,
            status=grn.status,
            received_at=grn.received_at,
            delivery_reference=grn.delivery_reference,
            line_no=gri.line_no,
            received_crates=gri.received_crates,
            received_net_kg=gri.net_kg,
            weight_method=gri.weight_method,
        ),
        purchase_order=TracePO(
            id=po.id,
            po_number=po.po_number,
            order_date=po.order_date,
            line_no=poi.line_no,
            ordered_crates=poi.ordered_crates,
            ordered_kg=poi.ordered_kg,
        ),
        balances=[_balance_row(x) for x in balances],
        movements=movement_rows(db, movements),
        putaways=[
            PutawayOut(
                id=p.id,
                putaway_number=p.putaway_number,
                batch_id=p.batch_id,
                performed_by=users.get(p.performed_by),
                performed_at=p.performed_at,
                notes=p.notes,
                lines=[
                    PutawayLineOut(
                        line_no=ln.line_no, location=_loc(ln.location), crates=ln.crates, kg=ln.kg
                    )
                    for ln in p.lines
                ],
            )
            for p in putaways
        ],
        created_by=users.get(b.created_by),
        actions=actions,
    )


def putaway_out(db: Session, op: PutawayOperation) -> PutawayOut:
    users = user_refs(db, {op.performed_by})
    return PutawayOut(
        id=op.id,
        putaway_number=op.putaway_number,
        batch_id=op.batch_id,
        performed_by=users.get(op.performed_by),
        performed_at=op.performed_at,
        notes=op.notes,
        lines=[
            PutawayLineOut(
                line_no=ln.line_no, location=_loc(ln.location), crates=ln.crates, kg=ln.kg
            )
            for ln in op.lines
        ],
    )


BALANCE_SORTS = {
    "location": WarehouseLocation.full_code,
    "batch_code": Batch.batch_code,
    "crates": InventoryBalance.crates,
    "kg": InventoryBalance.kg,
    "estimated_expiry_date": Batch.estimated_expiry_date,
    "updated_at": InventoryBalance.updated_at,
}


def list_balances(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    warehouse_id: uuid.UUID | None,
    product_id: uuid.UUID | None,
    grade_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None,
    batch_id: uuid.UUID | None,
    quarantine: bool | None,
    expiry_before: date | None = None,
    sort: str = "location",
    page: int,
    page_size: int,
) -> tuple[list[BalanceRow], int]:
    """Non-zero balances. `location_id` may be a zone or rack: everything below it matches."""
    col = BALANCE_SORTS.get(sort.lstrip("-"), WarehouseLocation.full_code)
    stmt = _scope(
        select(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryBalance.location_id)
        .where((InventoryBalance.crates > 0) | (InventoryBalance.kg > 0))
        .order_by(
            col.desc().nulls_last() if sort.startswith("-") else col.asc().nulls_last(),
            WarehouseLocation.full_code,
            Batch.batch_code,
        ),
        actor,
        InventoryBalance.warehouse_id,
    )
    cond = crud.search_filter(q, Batch.batch_code, WarehouseLocation.full_code)
    if cond is not None:
        stmt = stmt.where(cond)
    for column, value in {
        InventoryBalance.warehouse_id: warehouse_id,
        InventoryBalance.product_id: product_id,
        Batch.grade_id: grade_id,
        InventoryBalance.batch_id: batch_id,
    }.items():
        if value is not None:
            stmt = stmt.where(column == value)
    if location_id is not None:
        stmt = stmt.where(location_subtree(db, location_id))
    if quarantine is not None:
        stmt = stmt.where(InventoryBalance.is_quarantine.is_(quarantine))
    if expiry_before is not None:
        stmt = stmt.where(Batch.estimated_expiry_date <= expiry_before)
    rows, total = crud.paginate(db, stmt, page, page_size)
    return [_balance_row(x) for x in rows], total


def list_movements(
    db: Session,
    actor: Actor,
    *,
    q: str | None = None,
    batch_id: uuid.UUID | None,
    warehouse_id: uuid.UUID | None,
    product_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    movement_type: list[str] | str | None,
    reference_type: str | None = None,
    reference_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int,
    page_size: int,
) -> tuple[list[MovementRow], int]:
    """Ledger rows, newest first. Dates are business days (Asia/Karachi), inclusive."""
    stmt = _scope(
        select(InventoryMovement)
        .join(Batch, Batch.id == InventoryMovement.batch_id)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryMovement.location_id)
        .order_by(InventoryMovement.occurred_at.desc(), InventoryMovement.id.desc()),
        actor,
        InventoryMovement.warehouse_id,
    )
    cond = crud.search_filter(q, Batch.batch_code, WarehouseLocation.full_code)
    if cond is not None:
        stmt = stmt.where(cond)
    for column, value in {
        InventoryMovement.batch_id: batch_id,
        InventoryMovement.warehouse_id: warehouse_id,
        InventoryMovement.product_id: product_id,
        InventoryMovement.reference_type: reference_type,
        InventoryMovement.reference_id: reference_id,
    }.items():
        if value is not None:
            stmt = stmt.where(column == value)
    if location_id is not None:
        stmt = stmt.where(location_subtree(db, location_id))
    if movement_type:
        types = [movement_type] if isinstance(movement_type, str) else movement_type
        stmt = stmt.where(InventoryMovement.movement_type.in_(types))
    if date_from and date_to and date_from > date_to:
        raise Unprocessable("'From' date must be on or before 'to' date.", field="date_from")
    if date_from:
        stmt = stmt.where(InventoryMovement.occurred_at >= business_day_bounds_utc(date_from)[0])
    if date_to:
        stmt = stmt.where(InventoryMovement.occurred_at < business_day_bounds_utc(date_to)[1])
    rows, total = crud.paginate(db, stmt, page, page_size)
    return movement_rows(db, rows), total


def stock_summary(
    db: Session,
    actor: Actor,
    *,
    warehouse_id: uuid.UUID | None,
    product_id: uuid.UUID | None,
    grade_id: uuid.UUID | None = None,
    batch_status: str | None = None,
) -> list[StockSummaryRow]:
    """Stock buckets per warehouse and product. `saleable` excludes expired stock (actual
    supplier best-before passed), which is reported in its own `expired` bucket."""
    today = business_today()
    acc: dict[tuple[uuid.UUID, uuid.UUID], dict[str, Any]] = {}

    def row(wh: uuid.UUID, prod: uuid.UUID) -> dict[str, Any]:
        return acc.setdefault(
            (wh, prod),
            {
                k: 0 if k.endswith("crates") else ZERO
                for k in (
                    "saleable_crates",
                    "saleable_kg",
                    "reserved_crates",
                    "reserved_kg",
                    "expired_crates",
                    "expired_kg",
                    "quarantine_crates",
                    "quarantine_kg",
                    "pending_putaway_crates",
                    "pending_putaway_kg",
                    "pending_quarantine_crates",
                    "pending_quarantine_kg",
                    "pending_inspection_crates",
                    "pending_inspection_kg",
                    "in_transit_crates",
                    "in_transit_kg",
                )
            }
            | {"by_grade": {}},
        )

    def flt[S: Select[*tuple[Any, ...]]](stmt: S, wh_col: Any, prod_col: Any) -> S:
        stmt = _scope(stmt, actor, wh_col)
        if warehouse_id:
            stmt = stmt.where(wh_col == warehouse_id)
        if product_id:
            stmt = stmt.where(prod_col == product_id)
        return stmt

    def batch_filters[S: Select[*tuple[Any, ...]]](stmt: S) -> S:
        """grade / batch status filters (statement must already join Batch)."""
        if grade_id:
            stmt = stmt.where(Batch.grade_id == grade_id)
        if batch_status:
            stmt = stmt.where(Batch.status == batch_status)
        return stmt

    expired = func.coalesce(Batch.supplier_best_before < today, False)
    bal = flt(
        select(
            InventoryBalance.warehouse_id,
            InventoryBalance.product_id,
            Batch.grade_id,
            InventoryBalance.is_quarantine,
            expired,
            func.sum(InventoryBalance.crates),
            func.sum(InventoryBalance.kg),
            func.sum(InventoryBalance.reserved_crates),
            func.sum(InventoryBalance.reserved_kg),
        )
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .group_by(
            InventoryBalance.warehouse_id,
            InventoryBalance.product_id,
            Batch.grade_id,
            InventoryBalance.is_quarantine,
            expired,
        ),
        InventoryBalance.warehouse_id,
        InventoryBalance.product_id,
    )
    for wh, prod, grade, quar, exp, c, k, rc, rk in db.execute(batch_filters(bal)):
        r = row(wh, prod)
        key = "quarantine" if quar else "expired" if exp else "saleable"
        r[f"{key}_crates"] += int(c or 0)
        r[f"{key}_kg"] += Decimal(k or 0)
        if key == "saleable":
            r["reserved_crates"] += int(rc or 0)
            r["reserved_kg"] += Decimal(rk or 0)
        if key == "saleable":
            g = r["by_grade"].setdefault(grade, [0, ZERO])
            g[0] += int(c or 0)
            g[1] += Decimal(k or 0)

    pend = flt(
        select(
            Batch.warehouse_id,
            Batch.product_id,
            Batch.is_quarantine,
            func.sum(Batch.unassigned_crates),
            func.sum(Batch.unassigned_kg),
        ).group_by(Batch.warehouse_id, Batch.product_id, Batch.is_quarantine),
        Batch.warehouse_id,
        Batch.product_id,
    )
    for wh, prod, quar, c, k in db.execute(batch_filters(pend)):
        if not (c or k):
            continue
        r = row(wh, prod)
        key = "pending_quarantine" if quar else "pending_putaway"
        r[f"{key}_crates"] += int(c or 0)
        r[f"{key}_kg"] += Decimal(k or 0)

    # In transit: reported against the DESTINATION warehouse (it is in no location yet).
    transit = flt(
        select(
            StockTransfer.dest_warehouse_id,
            Batch.product_id,
            func.sum(StockTransfer.crates),
            func.sum(StockTransfer.kg),
        )
        .join(Batch, Batch.id == StockTransfer.batch_id)
        .where(StockTransfer.status == "IN_TRANSIT")
        .group_by(StockTransfer.dest_warehouse_id, Batch.product_id),
        StockTransfer.dest_warehouse_id,
        Batch.product_id,
    )
    for wh, prod, c, k in db.execute(batch_filters(transit)):
        r = row(wh, prod)
        r["in_transit_crates"] += int(c or 0)
        r["in_transit_kg"] += Decimal(k or 0)

    closed = (
        select(QualityInspection.grn_item_id)
        .where(QualityInspection.status == "COMPLETED", QualityInspection.is_final.is_(True))
        .scalar_subquery()
    )
    lines = flt(
        select(GoodsReceiptItem, GoodsReceipt.warehouse_id)
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptItem.grn_id)
        .where(GoodsReceipt.status == "VERIFIED", GoodsReceiptItem.id.not_in(closed)),
        GoodsReceipt.warehouse_id,
        GoodsReceiptItem.product_id,
    )
    # Not yet graded or batched: excluded when filtering by grade or batch status.
    for item, wh in db.execute(lines).unique() if not (grade_id or batch_status) else []:
        t = classified_totals(db, item.id)
        r = row(wh, item.product_id)
        if item.product.track_crates:
            r["pending_inspection_crates"] += max(
                (item.received_crates or 0) - t["acc_c"] - t["rej_c"], 0
            )
        if item.product.track_weight:
            r["pending_inspection_kg"] += max((item.net_kg or ZERO) - t["acc_k"] - t["rej_k"], ZERO)

    if not acc:
        return []
    whs = {
        w.id: w for w in db.scalars(select(Warehouse).where(Warehouse.id.in_({k[0] for k in acc})))
    }
    prods = {
        p.id: p for p in db.scalars(select(Product).where(Product.id.in_({k[1] for k in acc})))
    }
    grade_ids = {g for v in acc.values() for g in v["by_grade"]}
    grades = (
        {g.id: g for g in db.scalars(select(ProductGrade).where(ProductGrade.id.in_(grade_ids)))}
        if grade_ids
        else {}
    )
    out = []
    for (wh, prod), v in sorted(
        acc.items(), key=lambda kv: (whs[kv[0][0]].code, prods[kv[0][1]].name)
    ):
        by_grade = [
            GradeStock(grade=GradeRef.model_validate(grades[g]), saleable_crates=c, saleable_kg=k)
            for g, (c, k) in sorted(
                # Ungraded batches (simplified Stock In) count in the totals, not per grade.
                ((g, ck) for g, ck in v.pop("by_grade").items() if g in grades),
                key=lambda kv: grades[kv[0]].sort_order,
            )
        ]
        out.append(
            StockSummaryRow(
                warehouse=Ref.model_validate(whs[wh]),
                product=ProductRef.model_validate(prods[prod]),
                by_grade=by_grade,
                **v,
            )
        )
    return out
