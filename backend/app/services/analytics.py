"""Dashboard KPIs and inventory analytics (Phase 6). Read-only: never writes.

Definitions reuse the existing stock buckets (`stock.stock_summary`, Phases 3–5):
- saleable  = accepted (non-quarantine) stock in bins whose ACTUAL supplier best-before has
              not passed; includes reserved; available = saleable − reserved
- expired   = accepted stock in bins past its actual best-before (never saleable)
- estimate passed = no actual date, calculated shelf-life estimate passed (labelled; still
              allocatable per ADR-047, flagged)
All quantities are aggregated in SQL; crates and kg are always separate sums.
Business dates use Asia/Karachi; stored timestamps are UTC.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Select, and_, case, cast, func, literal, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import business_day_bounds_utc, business_today, utcnow
from app.models.alerts import Alert, AlertEvaluation, AlertRule
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, ProductGrade
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch
from app.models.sales import Dispatch, PickingTask, PickingTaskLine, SalesOrder, StockReservation
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.common import Ref
from app.schemas.insight import (
    Aging,
    AgingBucket,
    BatchKpis,
    DashboardSummary,
    Distribution,
    DistRow,
    DocKpis,
    ExpiryClassTotal,
    ExpiryMonitor,
    ExpiryRow,
    FlowKpis,
    MovementAnalytics,
    MovementPoint,
    Period,
    Qty,
    StockKpis,
    Valuation,
    ValuationRow,
)
from app.schemas.procurement import GradeRef, ProductRef
from app.services import stock
from app.services.context import Actor
from app.services.errors import Forbidden, Unprocessable

ZERO = Decimal("0")
DEFAULT_DAYS = 30


@dataclass(frozen=True)
class Filters:
    warehouse_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    grade_id: uuid.UUID | None = None
    batch_status: str | None = None
    date_from: date | None = None
    date_to: date | None = None

    def period(self) -> Period:
        to = self.date_to or business_today()
        frm = self.date_from or to - timedelta(days=DEFAULT_DAYS - 1)
        if frm > to:
            raise Unprocessable("'From' date must be on or before 'to' date.", field="date_from")
        return Period(date_from=frm, date_to=to)


def q(c: Any, k: Any) -> Qty:
    return Qty(crates=int(c or 0), kg=Decimal(k or 0))


def check_warehouse(actor: Actor, f: Filters) -> None:
    if f.warehouse_id and not actor.can_access_warehouse(f.warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")


def _wh_ids(actor: Actor) -> set[uuid.UUID]:
    return set(actor.warehouse_ids) or {uuid.UUID(int=0)}


def scoped[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor, col: Any, f: Filters) -> S:
    if not actor.all_warehouses:
        stmt = stmt.where(col.in_(_wh_ids(actor)))
    if f.warehouse_id:
        stmt = stmt.where(col == f.warehouse_id)
    return stmt


def batch_filters[S: Select[*tuple[Any, ...]]](stmt: S, f: Filters) -> S:
    """product / grade / batch-status filters on a statement that joins Batch."""
    if f.product_id:
        stmt = stmt.where(Batch.product_id == f.product_id)
    if f.grade_id:
        stmt = stmt.where(Batch.grade_id == f.grade_id)
    if f.batch_status:
        stmt = stmt.where(Batch.status == f.batch_status)
    return stmt


def _in_period(col: Any, p: Period) -> Any:
    return and_(
        col >= business_day_bounds_utc(p.date_from)[0], col < business_day_bounds_utc(p.date_to)[1]
    )


def expiring_window_days(db: Session) -> int:
    """The global EXPIRING rule's window (configurable; 0 if disabled/unset)."""
    days = db.scalar(
        select(AlertRule.threshold_days).where(
            AlertRule.rule_type == "EXPIRING",
            AlertRule.warehouse_id.is_(None),
            AlertRule.product_id.is_(None),
        )
    )
    return int(days or 0)


# ----------------------------------------------------------------------------- dashboard


def _balances(actor: Actor, f: Filters, *cols: Any) -> Select[Any]:
    stmt = (
        select(*cols)
        .select_from(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .where((InventoryBalance.crates > 0) | (InventoryBalance.kg > 0))
    )
    return batch_filters(scoped(stmt, actor, InventoryBalance.warehouse_id, f), f)


def summary(db: Session, actor: Actor, f: Filters) -> DashboardSummary:
    check_warehouse(actor, f)
    today = business_today()
    p = f.period()
    rows = stock.stock_summary(
        db,
        actor,
        warehouse_id=f.warehouse_id,
        product_id=f.product_id,
        grade_id=f.grade_id,
        batch_status=f.batch_status,
    )

    def tot(name: str) -> Qty:
        return Qty(
            crates=sum(getattr(r, f"{name}_crates") for r in rows),
            kg=sum((getattr(r, f"{name}_kg") for r in rows), ZERO),
        )

    saleable, reserved = tot("saleable"), tot("reserved")
    window = expiring_window_days(db)
    eff = func.coalesce(Batch.supplier_best_before, Batch.estimated_expiry_date)
    not_q = InventoryBalance.is_quarantine.is_(False)
    b: Any = db.execute(
        _balances(
            actor,
            f,
            func.count(func.distinct(Batch.id)),
            func.count(
                func.distinct(case((and_(not_q, Batch.supplier_best_before < today), Batch.id)))
            ),
            func.count(
                func.distinct(
                    case(
                        (
                            and_(
                                not_q,
                                Batch.supplier_best_before.is_(None),
                                Batch.estimated_expiry_date < today,
                            ),
                            Batch.id,
                        )
                    )
                )
            ),
            func.count(
                func.distinct(
                    case(
                        (and_(not_q, eff >= today, eff <= today + timedelta(days=window)), Batch.id)
                    )
                )
            ),
        )
    ).one()

    def docs(model: Any, statuses: tuple[str, ...]) -> int:
        stmt = scoped(
            select(func.count()).select_from(model).where(model.status.in_(statuses)),
            actor,
            model.warehouse_id,
            f,
        )
        return int(db.scalar(stmt) or 0)

    res_stmt = scoped(
        select(
            func.count(),
            func.sum(
                StockReservation.reserved_crates
                - StockReservation.consumed_crates
                - StockReservation.released_crates
            ),
            func.sum(
                StockReservation.reserved_kg
                - StockReservation.consumed_kg
                - StockReservation.released_kg
            ),
        )
        .select_from(StockReservation)
        .join(Batch, Batch.id == StockReservation.batch_id)
        .where(StockReservation.status.in_(("ACTIVE", "PARTIALLY_CONSUMED"))),
        actor,
        StockReservation.warehouse_id,
        f,
    )
    rn, rc, rk = db.execute(batch_filters(res_stmt, f)).one()
    picked_stmt = scoped(
        select(
            func.sum(PickingTaskLine.picked_crates - PickingTaskLine.dispatched_crates),
            func.sum(PickingTaskLine.picked_kg - PickingTaskLine.dispatched_kg),
        )
        .select_from(PickingTaskLine)
        .join(PickingTask, PickingTask.id == PickingTaskLine.task_id)
        .join(Batch, Batch.id == PickingTaskLine.batch_id)
        .where(PickingTask.status != "CANCELLED", PickingTaskLine.status != "CANCELLED"),
        actor,
        PickingTask.warehouse_id,
        f,
    )
    pc, pk = db.execute(batch_filters(picked_stmt, f)).one()

    def flow(*types: str) -> Qty:
        stmt = scoped(
            select(func.sum(InventoryMovement.crates_delta), func.sum(InventoryMovement.kg_delta))
            .select_from(InventoryMovement)
            .join(Batch, Batch.id == InventoryMovement.batch_id)
            .where(
                InventoryMovement.movement_type.in_(types),
                _in_period(InventoryMovement.occurred_at, p),
            ),
            actor,
            InventoryMovement.warehouse_id,
            f,
        )
        c, k = db.execute(batch_filters(stmt, f)).one()
        return q(abs(int(c or 0)), abs(Decimal(k or 0)))

    alert_stmt = select(Alert.severity, func.count()).where(
        Alert.status.in_(("ACTIVE", "ACKNOWLEDGED"))
    )
    if not actor.all_warehouses:
        alert_stmt = alert_stmt.where(Alert.warehouse_id.in_(_wh_ids(actor)))
    if f.warehouse_id:
        alert_stmt = alert_stmt.where(Alert.warehouse_id == f.warehouse_id)
    alerts = {s: int(n) for s, n in db.execute(alert_stmt.group_by(Alert.severity))}
    return DashboardSummary(
        generated_at=utcnow(),
        business_date=today,
        stock=StockKpis(
            saleable=saleable,
            reserved=reserved,
            available=Qty(crates=saleable.crates - reserved.crates, kg=saleable.kg - reserved.kg),
            expired=tot("expired"),
            quarantine=tot("quarantine"),
            pending_putaway=tot("pending_putaway"),
            pending_quarantine=tot("pending_quarantine"),
            pending_inspection=tot("pending_inspection"),
            in_transit=tot("in_transit"),
        ),
        batches=BatchKpis(
            active=int(b[0]),
            expired=int(b[1]),
            estimate_passed=int(b[2]),
            expiring_soon=int(b[3]),
            expiring_window_days=window,
        ),
        documents=DocKpis(
            active_purchase_orders=docs(PurchaseOrder, ("APPROVED", "PARTIALLY_RECEIVED")),
            pending_grns=docs(GoodsReceipt, ("DRAFT", "SUBMITTED")),
            active_sales_orders=docs(
                SalesOrder,
                (
                    "SUBMITTED",
                    "CONFIRMED",
                    "PARTIALLY_RESERVED",
                    "RESERVED",
                    "PICKING",
                    "PARTIALLY_DISPATCHED",
                ),
            ),
            pending_reservations=int(rn or 0),
            reserved_qty=q(rc, rk),
            pending_dispatches=docs(Dispatch, ("DRAFT", "READY")),
            picked_not_dispatched=q(pc, pk),
        ),
        flows=FlowKpis(
            period=p,
            put_away=flow("PUTAWAY", "QUARANTINE_PLACEMENT"),
            dispatched=flow("DISPATCH"),
            wastage=flow("WASTAGE"),
        ),
        alerts_open=alerts,
        alerts_last_evaluated_at=db.scalar(select(func.max(AlertEvaluation.finished_at))),
    )


# ----------------------------------------------------------------------------- distribution


def distribution(db: Session, actor: Actor, f: Filters) -> Distribution:
    check_warehouse(actor, f)
    today = business_today()
    expired = func.coalesce(Batch.supplier_best_before < today, False)
    zone = func.split_part(WarehouseLocation.full_code, "-", 1)
    stmt = (
        _balances(
            actor,
            f,
            Batch.product_id,
            Batch.grade_id,
            InventoryBalance.warehouse_id,
            zone,
            InventoryBalance.is_quarantine,
            expired,
            func.sum(InventoryBalance.crates),
            func.sum(InventoryBalance.kg),
            func.sum(InventoryBalance.reserved_crates),
            func.sum(InventoryBalance.reserved_kg),
            func.array_agg(func.distinct(Batch.id)),
        )
        .join(WarehouseLocation, WarehouseLocation.id == InventoryBalance.location_id)
        .group_by(
            Batch.product_id,
            Batch.grade_id,
            InventoryBalance.warehouse_id,
            zone,
            InventoryBalance.is_quarantine,
            expired,
        )
    )
    rows = db.execute(stmt).all()
    products = (
        {p.id: p for p in db.scalars(select(Product).where(Product.id.in_({r[0] for r in rows})))}
        if rows
        else {}
    )
    grades = (
        {
            g.id: g
            for g in db.scalars(
                select(ProductGrade).where(ProductGrade.id.in_({r[1] for r in rows}))
            )
        }
        if rows
        else {}
    )
    whs = (
        {
            w.id: w
            for w in db.scalars(select(Warehouse).where(Warehouse.id.in_({r[2] for r in rows})))
        }
        if rows
        else {}
    )

    def group(keyfn: Any, label: Any) -> list[DistRow]:
        acc: dict[str, dict[str, Any]] = {}
        for r in rows:
            k = keyfn(r)
            a = acc.setdefault(
                k,
                {
                    "s": [0, ZERO],
                    "r": [0, ZERO],
                    "e": [0, ZERO],
                    "q": [0, ZERO],
                    "b": set(),
                    "row": r,
                },
            )
            bucket = "q" if r[4] else "e" if r[5] else "s"
            a[bucket][0] += int(r[6] or 0)
            a[bucket][1] += Decimal(r[7] or 0)
            if bucket == "s":
                a["r"][0] += int(r[8] or 0)
                a["r"][1] += Decimal(r[9] or 0)
            a["b"].update(r[10] or [])
        out = []
        for k, a in acc.items():
            lab, sub = label(a["row"])
            out.append(
                DistRow(
                    key=k,
                    label=lab,
                    sub_label=sub,
                    saleable=q(*a["s"]),
                    reserved=q(*a["r"]),
                    expired=q(*a["e"]),
                    quarantine=q(*a["q"]),
                    batches=len(a["b"]),
                )
            )
        return sorted(
            out, key=lambda d: (-(d.saleable.kg + d.expired.kg + d.quarantine.kg), d.label)
        )

    return Distribution(
        generated_at=utcnow(),
        by_product=group(lambda r: str(r[0]), lambda r: (products[r[0]].name, products[r[0]].sku)),
        # Batches received through simplified Stock In have no grade.
        by_grade=group(
            lambda r: str(r[1]),
            lambda r: (
                (grades[r[1]].name, grades[r[1]].code) if r[1] in grades else ("Ungraded", None)
            ),
        ),
        by_warehouse=group(lambda r: str(r[2]), lambda r: (whs[r[2]].name, whs[r[2]].code)),
        by_location=group(lambda r: f"{r[2]}|{r[3]}", lambda r: (r[3], whs[r[2]].code)),
    )


# ----------------------------------------------------------------------------- movements

_GRANULARITY = {"day", "week", "month"}
_CATEGORY = {
    "PUTAWAY": "put_away",
    "QUARANTINE_PLACEMENT": "put_away",
    "TRANSFER_OUT": "transferred",
    "ADJUSTMENT_INCREASE": "adjusted_in",
    "RECONCILIATION_INCREASE": "adjusted_in",
    "ADJUSTMENT_DECREASE": "adjusted_out",
    "RECONCILIATION_DECREASE": "adjusted_out",
    "WASTAGE": "wastage",
    "DISPATCH": "dispatched",
}
_FIELDS = (
    "received",
    "put_away",
    "transferred",
    "adjusted_in",
    "adjusted_out",
    "wastage",
    "dispatched",
)


def _bucket_start(col: Any, granularity: str) -> Any:
    tz = get_settings().business_timezone
    return cast(func.date_trunc(granularity, func.timezone(tz, col)), Date)


def movements(db: Session, actor: Actor, f: Filters, granularity: str) -> MovementAnalytics:
    """Ledger flows per period. TRANSFER_IN is not counted (its OUT already is): transfers
    are internal and never shown as incoming or outgoing stock."""
    check_warehouse(actor, f)
    if granularity not in _GRANULARITY:
        raise Unprocessable("granularity must be day, week or month.", field="granularity")
    p = f.period()
    acc: dict[date, dict[str, list[Any]]] = defaultdict(lambda: {k: [0, ZERO] for k in _FIELDS})
    start = _bucket_start(InventoryMovement.occurred_at, granularity)
    stmt = scoped(
        select(
            start,
            InventoryMovement.movement_type,
            func.sum(InventoryMovement.crates_delta),
            func.sum(InventoryMovement.kg_delta),
        )
        .select_from(InventoryMovement)
        .join(Batch, Batch.id == InventoryMovement.batch_id)
        .where(
            InventoryMovement.movement_type.in_(list(_CATEGORY)),
            _in_period(InventoryMovement.occurred_at, p),
        )
        .group_by(start, InventoryMovement.movement_type),
        actor,
        InventoryMovement.warehouse_id,
        f,
    )
    for d, mtype, c, k in db.execute(batch_filters(stmt, f)):
        cell = acc[d][_CATEGORY[mtype]]
        cell[0] += abs(int(c or 0))
        cell[1] += abs(Decimal(k or 0))
    if not (f.grade_id or f.batch_status):  # GRN lines have no grade / batch yet
        gstart = _bucket_start(GoodsReceipt.verified_at, granularity)
        g = scoped(
            select(
                gstart,
                func.sum(GoodsReceiptItem.received_crates),
                func.sum(GoodsReceiptItem.net_kg),
            )
            .select_from(GoodsReceiptItem)
            .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptItem.grn_id)
            .where(GoodsReceipt.status == "VERIFIED", _in_period(GoodsReceipt.verified_at, p))
            .group_by(gstart),
            actor,
            GoodsReceipt.warehouse_id,
            f,
        )
        if f.product_id:
            g = g.where(GoodsReceiptItem.product_id == f.product_id)
        for d, c, k in db.execute(g):
            acc[d]["received"][0] += int(c or 0)
            acc[d]["received"][1] += Decimal(k or 0)
    points = [
        MovementPoint(period_start=d, **{k: q(*v[k]) for k in _FIELDS})
        for d, v in sorted(acc.items())
    ]
    totals = MovementPoint(
        period_start=p.date_from,
        **{
            k: Qty(
                crates=sum(getattr(x, k).crates for x in points),
                kg=sum((getattr(x, k).kg for x in points), ZERO),
            )
            for k in _FIELDS
        },
    )
    return MovementAnalytics(
        generated_at=utcnow(), period=p, granularity=granularity, points=points, totals=totals
    )


# ----------------------------------------------------------------------------- aging


def aging(db: Session, actor: Actor, f: Filters) -> Aging:
    """Age = business days since the batch was received (independent of expiry)."""
    check_warehouse(actor, f)
    today = business_today()
    age = literal(today) - Batch.received_date
    bucket = case(
        (age <= 3, "0-3"), (age <= 7, "4-7"), (age <= 14, "8-14"), (age <= 30, "15-30"), else_="30+"
    )
    expired = func.coalesce(Batch.supplier_best_before < today, False)
    stmt = _balances(
        actor,
        f,
        bucket,
        InventoryBalance.is_quarantine,
        expired,
        func.sum(InventoryBalance.crates),
        func.sum(InventoryBalance.kg),
        func.count(func.distinct(Batch.id)),
    ).group_by(bucket, InventoryBalance.is_quarantine, expired)
    acc: dict[str, dict[str, Any]] = {
        b: {"s": [0, ZERO], "e": [0, ZERO], "q": [0, ZERO], "n": 0}
        for b in ("0-3", "4-7", "8-14", "15-30", "30+")
    }
    for b, quar, exp, c, k, n in db.execute(stmt):
        key = "q" if quar else "e" if exp else "s"
        acc[b][key][0] += int(c or 0)
        acc[b][key][1] += Decimal(k or 0)
        acc[b]["n"] += int(n)  # a batch split across buckets' kinds is counted per kind
    return Aging(
        generated_at=utcnow(),
        business_date=today,
        basis="Business days since the batch's received date (Asia/Karachi);"
        " independent of expiry.",
        buckets=[
            AgingBucket(
                bucket=b,
                saleable=q(*a["s"]),
                expired=q(*a["e"]),
                quarantine=q(*a["q"]),
                batches=a["n"],
            )
            for b, a in acc.items()
        ],
    )


# ----------------------------------------------------------------------------- expiry

EXPIRY_CLASSES = (
    "EXPIRED",
    "ESTIMATE_PASSED",
    "WITHIN_1",
    "WITHIN_3",
    "WITHIN_7",
    "WITHIN_15",
    "SAFE",
    "NO_DATE",
)


def _expiry_class(today: date) -> Any:
    bb, est = Batch.supplier_best_before, Batch.estimated_expiry_date
    eff = func.coalesce(bb, est)
    left = eff - literal(today)
    return case(
        (bb < today, "EXPIRED"),
        (and_(bb.is_(None), est < today), "ESTIMATE_PASSED"),
        (eff.is_(None), "NO_DATE"),
        (left <= 1, "WITHIN_1"),
        (left <= 3, "WITHIN_3"),
        (left <= 7, "WITHIN_7"),
        (left <= 15, "WITHIN_15"),
        else_="SAFE",
    )


def expiry(
    db: Session, actor: Actor, f: Filters, *, expiry_class: str | None, page: int, page_size: int
) -> ExpiryMonitor:
    """Accepted (non-quarantine) batches with stock, by expiry class. Never changes dates."""
    check_warehouse(actor, f)
    if expiry_class and expiry_class not in EXPIRY_CLASSES:
        raise Unprocessable("Unknown expiry class.", field="expiry_class")
    today = business_today()
    cls = _expiry_class(today)
    per_batch = (
        _balances(
            actor,
            f,
            Batch.id.label("batch_id"),
            cls.label("cls"),
            func.sum(InventoryBalance.crates).label("c"),
            func.sum(InventoryBalance.kg).label("k"),
            func.sum(InventoryBalance.reserved_crates).label("rc"),
            func.sum(InventoryBalance.reserved_kg).label("rk"),
        )
        .where(InventoryBalance.is_quarantine.is_(False))
        .group_by(Batch.id)
        .subquery()
    )
    totals = {c: (0, 0, ZERO) for c in EXPIRY_CLASSES}
    for c, n, cr, kg in db.execute(
        select(
            per_batch.c.cls, func.count(), func.sum(per_batch.c.c), func.sum(per_batch.c.k)
        ).group_by(per_batch.c.cls)
    ):
        totals[c] = (int(n), int(cr or 0), Decimal(kg or 0))
    rows_q = select(per_batch, Batch).join(Batch, Batch.id == per_batch.c.batch_id)
    if expiry_class:
        rows_q = rows_q.where(per_batch.c.cls == expiry_class)
    total = int(db.scalar(select(func.count()).select_from(rows_q.subquery())) or 0)
    eff = func.coalesce(Batch.supplier_best_before, Batch.estimated_expiry_date)
    rows = db.execute(
        rows_q.order_by(eff.asc().nulls_last(), Batch.batch_code)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    whs = {w.id: w for w in db.scalars(select(Warehouse))}
    out = []
    for r in rows:
        b: Batch = r[-1]
        basis = (
            "BEST_BEFORE"
            if b.supplier_best_before
            else "ESTIMATED_EXPIRY"
            if b.estimated_expiry_date
            else "NONE"
        )
        d = b.supplier_best_before or b.estimated_expiry_date
        out.append(
            ExpiryRow(
                batch_id=b.id,
                batch_code=b.batch_code,
                product=ProductRef.model_validate(b.product),
                grade=GradeRef.model_validate(b.grade) if b.grade else None,
                warehouse=Ref.model_validate(whs[b.warehouse_id]),
                expiry_class=r.cls,
                basis=basis,
                expiry_date=d,
                days_left=(d - today).days if d else None,
                received_date=b.received_date,
                on_hand=q(r.c, r.k),
                reserved=q(r.rc, r.rk),
            )
        )
    return ExpiryMonitor(
        generated_at=utcnow(),
        business_date=today,
        classes=[
            ExpiryClassTotal(expiry_class=c, batches=v[0], on_hand=q(v[1], v[2]))
            for c, v in totals.items()
        ],
        rows=out,
        total=total,
        page=page,
        page_size=page_size,
    )


# ----------------------------------------------------------------------------- valuation


def valuation(db: Session, actor: Actor, f: Filters) -> Valuation:
    """On-hand accepted stock × its PO-line unit price (per kg or per crate, as priced).
    Batches whose PO line has no price are NOT valued; coverage is reported instead."""
    check_warehouse(actor, f)
    price, unit = PurchaseOrderItem.unit_price, PurchaseOrderItem.price_unit
    value = case(
        (unit == "KG", InventoryBalance.kg * price),
        (unit == "CRATE", InventoryBalance.crates * price),
    )
    priced = price.is_not(None)
    stmt = (
        _balances(
            actor,
            f,
            Batch.product_id,
            InventoryBalance.warehouse_id,
            func.sum(func.coalesce(value, 0)),
            func.sum(InventoryBalance.crates),
            func.sum(InventoryBalance.kg),
            func.sum(case((priced, InventoryBalance.crates), else_=0)),
            func.sum(case((priced, InventoryBalance.kg), else_=0)),
            func.count(func.distinct(case((price.is_(None), Batch.id)))),
        )
        .join(PurchaseOrderItem, PurchaseOrderItem.id == Batch.po_item_id)
        .where(InventoryBalance.is_quarantine.is_(False))
        .group_by(Batch.product_id, InventoryBalance.warehouse_id)
    )
    rows = db.execute(stmt).all()
    products = {p.id: p for p in db.scalars(select(Product))} if rows else {}
    whs = {w.id: w for w in db.scalars(select(Warehouse))} if rows else {}

    def roll(idx: int, label: Any) -> list[ValuationRow]:
        acc: dict[uuid.UUID, list[Any]] = {}
        for r in rows:
            a = acc.setdefault(r[idx], [ZERO, 0, ZERO, 0, ZERO])
            a[0] += Decimal(r[2] or 0)
            a[1] += int(r[3] or 0)
            a[2] += Decimal(r[4] or 0)
            a[3] += int(r[5] or 0)
            a[4] += Decimal(r[6] or 0)
        return sorted(
            (
                ValuationRow(
                    key=str(k),
                    label=label(k),
                    value=a[0].quantize(Decimal("0.01")),
                    on_hand=q(a[1], a[2]),
                    priced=q(a[3], a[4]),
                )
                for k, a in acc.items()
            ),
            key=lambda x: -x.value,
        )

    tv = sum((Decimal(r[2] or 0) for r in rows), ZERO)
    tc, tk = sum(int(r[3] or 0) for r in rows), sum((Decimal(r[4] or 0) for r in rows), ZERO)
    pc, pk = sum(int(r[5] or 0) for r in rows), sum((Decimal(r[6] or 0) for r in rows), ZERO)
    unpriced = sum(int(r[7] or 0) for r in rows)
    cov_k = (pk / tk * 100).quantize(Decimal("0.1")) if tk else None
    cov_c = (Decimal(pc) / tc * 100).quantize(Decimal("0.1")) if tc else None
    complete = unpriced == 0 and bool(rows)
    warning = None
    if not rows:
        warning = "No accepted stock on hand in this scope."
    elif unpriced:
        warning = (
            f"{unpriced} batch(es) come from purchase-order lines without a unit price"
            " and are not valued. "
            "The value shown covers priced stock only."
        )
    return Valuation(
        generated_at=utcnow(),
        basis="On-hand accepted stock (incl. reserved and expired) × the unit price on the"
        " batch's purchase-order line.",
        currency_note="Purchase-order currency (as entered on the PO).",
        value=tv.quantize(Decimal("0.01")),
        on_hand=q(tc, tk),
        priced=q(pc, pk),
        coverage_kg_pct=cov_k,
        coverage_crates_pct=cov_c,
        unpriced_batches=unpriced,
        complete=complete,
        warning=warning,
        by_product=roll(0, lambda k: products[k].name),
        by_warehouse=roll(1, lambda k: whs[k].code),
    )
