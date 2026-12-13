"""Alert rule evaluation (Phase 6). Writes alerts only; never stock or documents.

Each evaluator turns current data into conditions identified by
(alert_type, entity_type, entity_id, condition_key). Applying them is idempotent:
- a condition with an open alert (ACTIVE / ACKNOWLEDGED, or DISMISSED and not yet cleared)
  refreshes that alert (last_seen_at, text, severity) — a partial UNIQUE index makes a
  second open alert for the same condition impossible;
- a new condition raises an ACTIVE alert (history: RAISED);
- an open alert whose condition is gone is auto-resolved (AUTO_RESOLVED), or, if it was
  dismissed, marked cleared (CLEARED) so the condition can alert again in future.
Runs are serialized with a transaction-scoped PostgreSQL advisory lock. Thresholds come
from `alert_rules`; the most specific enabled rule wins (warehouse+product > product >
warehouse > global). A disabled specific rule switches the alert off for that scope.
"""

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import business_day_bounds_utc, business_today, utcnow
from app.models.alerts import Alert, AlertEvaluation, AlertEvent, AlertRule
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product
from app.models.procurement import GoodsReceipt, GoodsReceiptItem, PurchaseOrder
from app.models.quality import Batch, QualityInspection
from app.models.sales import Dispatch, PickingException, PickingTask, PickingTaskLine, SalesOrder
from app.models.warehouse import Warehouse

ZERO = Decimal("0")
LOCK_KEY = 6_000_601  # pg_advisory_xact_lock key reserved for alert evaluation
SEVERITY_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}

#: Threshold fields each rule type uses (for validation and the configuration UI).
RULE_FIELDS: dict[str, list[str]] = {
    "EXPIRING": ["threshold_days"],
    "EXPIRED": [],
    "LOW_STOCK": ["threshold_kg", "threshold_crates"],
    "OVERSTOCK": ["threshold_kg", "threshold_crates"],
    "HIGH_WASTAGE": ["threshold_pct", "threshold_days"],
    "PENDING_QC": ["threshold_hours"],
    "PENDING_PUTAWAY": ["threshold_hours"],
    "DELAYED_PO": ["threshold_days"],
    "PENDING_GRN_VERIFICATION": ["threshold_hours"],
    "SO_DELAYED": ["threshold_days"],
    "PICKING_EXCEPTION": ["threshold_hours"],
    "PENDING_DISPATCH": ["threshold_hours"],
}


@dataclass
class Condition:
    alert_type: str
    severity: str
    title: str
    description: str
    entity_type: str
    entity_id: uuid.UUID
    entity_label: str | None
    warehouse_id: uuid.UUID | None
    product_id: uuid.UUID | None = None
    condition_key: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str, uuid.UUID, str]:
        return (self.alert_type, self.entity_type, self.entity_id, self.condition_key)


class Rules:
    def __init__(self, db: Session) -> None:
        self.by_scope = {
            (r.rule_type, r.warehouse_id, r.product_id): r for r in db.scalars(select(AlertRule))
        }

    def get(
        self, rule_type: str, warehouse_id: uuid.UUID | None, product_id: uuid.UUID | None = None
    ) -> AlertRule | None:
        """Most specific rule for the scope, or None if it is disabled / missing."""
        for scope in (
            (warehouse_id, product_id),
            (None, product_id),
            (warehouse_id, None),
            (None, None),
        ):
            r = self.by_scope.get((rule_type, *scope))
            if r is not None:
                return r if r.is_enabled else None
        return None

    def enabled_any(self, rule_type: str) -> bool:
        return any(r.is_enabled for (t, _, _), r in self.by_scope.items() if t == rule_type)

    def max_days(self, rule_type: str) -> int:
        return max(
            (
                r.threshold_days or 0
                for (t, _, _), r in self.by_scope.items()
                if t == rule_type and r.is_enabled
            ),
            default=0,
        )


def _fmt_qty(c: Any, k: Any) -> str:
    return f"{int(c or 0)} crates / {Decimal(k or 0):.3f} kg"


def _hours_ago(now: datetime, hours: int | None) -> datetime:
    return now - timedelta(hours=hours or 0)


# ----------------------------------------------------------------------------- evaluators


def _stock_by_batch(db: Session) -> list[Any]:
    return list(
        db.execute(
            select(
                Batch,
                InventoryBalance.warehouse_id,
                func.sum(InventoryBalance.crates),
                func.sum(InventoryBalance.kg),
            )
            .join(InventoryBalance, InventoryBalance.batch_id == Batch.id)
            .where(
                InventoryBalance.is_quarantine.is_(False),
                (InventoryBalance.crates > 0) | (InventoryBalance.kg > 0),
            )
            .group_by(Batch.id, InventoryBalance.warehouse_id)
        ).unique()
    )


def expiry_conditions(db: Session, rules: Rules, today: date) -> list[Condition]:
    out = []
    for b, wh, c, k in _stock_by_batch(db):
        qty = _fmt_qty(c, k)
        if b.supplier_best_before and b.supplier_best_before < today:
            r = rules.get("EXPIRED", wh, b.product_id)
            if r:
                out.append(
                    Condition(
                        "EXPIRED",
                        r.severity,
                        f"Batch {b.batch_code} is past its best-before",
                        f"Supplier best-before {b.supplier_best_before.isoformat()} has passed;"
                        f" {qty} still on hand."
                        " Expired stock is excluded from saleable stock and allocation.",
                        "batch",
                        b.id,
                        b.batch_code,
                        wh,
                        b.product_id,
                        str(wh),
                        {
                            "best_before": b.supplier_best_before.isoformat(),
                            "crates": int(c or 0),
                            "kg": str(k),
                        },
                    )
                )
            continue
        eff = b.supplier_best_before or b.estimated_expiry_date
        if eff is None or eff < today:
            continue  # no date, or only an estimate that passed (shown in expiry monitoring)
        r = rules.get("EXPIRING", wh, b.product_id)
        if not r or r.threshold_days is None:
            continue
        left = (eff - today).days
        if left <= r.threshold_days:
            basis = "best-before" if b.supplier_best_before else "estimated expiry"
            out.append(
                Condition(
                    "EXPIRING",
                    r.severity,
                    f"Batch {b.batch_code} expires in {left} day(s)",
                    f"{basis.capitalize()} {eff.isoformat()}"
                    f" ({'estimate' if basis != 'best-before' else 'supplier date'});"
                    f" {qty} on hand.",
                    "batch",
                    b.id,
                    b.batch_code,
                    wh,
                    b.product_id,
                    str(wh),
                    {
                        "expiry_date": eff.isoformat(),
                        "basis": basis,
                        "days_left": left,
                        "crates": int(c or 0),
                        "kg": str(k),
                    },
                )
            )
    return out


def stock_level_conditions(db: Session, rules: Rules, today: date) -> list[Condition]:
    if not (rules.enabled_any("LOW_STOCK") or rules.enabled_any("OVERSTOCK")):
        return []
    expired = func.coalesce(Batch.supplier_best_before < today, False)
    levels: dict[tuple[uuid.UUID, uuid.UUID], list[Any]] = {}
    for wh_id, prod, c, k, rc, rk in db.execute(
        select(
            InventoryBalance.warehouse_id,
            InventoryBalance.product_id,
            func.sum(InventoryBalance.crates),
            func.sum(InventoryBalance.kg),
            func.sum(InventoryBalance.reserved_crates),
            func.sum(InventoryBalance.reserved_kg),
        )
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .where(InventoryBalance.is_quarantine.is_(False), expired.is_(False))
        .group_by(InventoryBalance.warehouse_id, InventoryBalance.product_id)
    ):
        levels[(wh_id, prod)] = [int(c or 0), Decimal(k or 0), int(rc or 0), Decimal(rk or 0)]
    out = []
    whs = list(db.scalars(select(Warehouse).where(Warehouse.is_active.is_(True))))
    prods = list(db.scalars(select(Product).where(Product.is_active.is_(True))))
    for wh in whs:
        for p in prods:
            c, k, rc, rk = levels.get((wh.id, p.id), [0, ZERO, 0, ZERO])
            low = rules.get("LOW_STOCK", wh.id, p.id)
            if low and (low.threshold_kg is not None or low.threshold_crates is not None):
                ac, ak = c - rc, k - rk
                short = [
                    x
                    for x in (
                        f"{ak:.3f} kg < {low.threshold_kg} kg"
                        if low.threshold_kg is not None and p.track_weight and ak < low.threshold_kg
                        else None,
                        f"{ac} crates < {low.threshold_crates}"
                        if low.threshold_crates is not None
                        and p.track_crates
                        and ac < low.threshold_crates
                        else None,
                    )
                    if x
                ]
                if short:
                    out.append(
                        Condition(
                            "LOW_STOCK",
                            low.severity,
                            f"Low stock: {p.name} in {wh.code}",
                            f"Available (saleable, not reserved, not expired): {'; '.join(short)}.",
                            "product",
                            p.id,
                            p.name,
                            wh.id,
                            p.id,
                            str(wh.id),
                            {
                                "available_crates": ac,
                                "available_kg": str(ak),
                                "threshold_crates": low.threshold_crates,
                                "threshold_kg": None
                                if low.threshold_kg is None
                                else str(low.threshold_kg),
                            },
                        )
                    )
            over = rules.get("OVERSTOCK", wh.id, p.id)
            if over and (over.threshold_kg is not None or over.threshold_crates is not None):
                above = [
                    x
                    for x in (
                        f"{k:.3f} kg > {over.threshold_kg} kg"
                        if over.threshold_kg is not None and k > over.threshold_kg
                        else None,
                        f"{c} crates > {over.threshold_crates}"
                        if over.threshold_crates is not None and c > over.threshold_crates
                        else None,
                    )
                    if x
                ]
                if above:
                    out.append(
                        Condition(
                            "OVERSTOCK",
                            over.severity,
                            f"Overstock: {p.name} in {wh.code}",
                            f"Saleable on hand: {'; '.join(above)}.",
                            "product",
                            p.id,
                            p.name,
                            wh.id,
                            p.id,
                            str(wh.id),
                            {"on_hand_crates": c, "on_hand_kg": str(k)},
                        )
                    )
    return out


#: condition_key of the simplified stock system's product-level low-stock alerts (Phase 5).
MIN_STOCK_KEY = "min_stock"


def min_stock_conditions(
    db: Session, rules: Rules | None = None, today: date | None = None,
    product_ids: Iterable[uuid.UUID] | None = None,
) -> list[Condition]:  # fmt: skip
    """Simplified stock system (Phase 5): a product whose AVAILABLE quantity (on hand minus
    reserved, quarantine excluded, across all warehouses) is at or below its configured
    `min_stock_level`. Products without a minimum (0) and inactive products never alert.
    One condition per product (warehouse-independent), so there is never more than one open
    alert per product. Independent of `alert_rules` (the threshold is on the product)."""
    stmt = select(Product).where(Product.is_active.is_(True), Product.min_stock_level > 0)
    if product_ids is not None:
        stmt = stmt.where(Product.id.in_(list(product_ids)))
    products = list(db.scalars(stmt))
    if not products:
        return []
    free = func.sum(InventoryBalance.crates - InventoryBalance.reserved_crates)
    levels = {
        pid: int(q or 0)
        for pid, q in db.execute(
            select(InventoryBalance.product_id, free)
            .where(
                InventoryBalance.is_quarantine.is_(False),
                InventoryBalance.product_id.in_([p.id for p in products]),
            )
            .group_by(InventoryBalance.product_id)
        )
    }
    out = []
    for p in products:
        available = levels.get(p.id, 0)
        if available > p.min_stock_level:
            continue
        out.append(
            Condition(
                "LOW_STOCK",
                "HIGH" if available <= 0 else "MEDIUM",
                # Out of stock is the same condition (at or below the minimum) at its worst:
                # one alert that escalates MEDIUM -> HIGH, never a second alert.
                f"Out of stock: {p.name}" if available <= 0 else f"Low stock: {p.name}",
                f"{available} {p.unit} available; minimum stock is {p.min_stock_level} {p.unit}. "
                f"Suggested reorder: {p.reorder_qty} {p.unit}.",
                "product",
                p.id,
                p.name,
                None,
                p.id,
                MIN_STOCK_KEY,
                {
                    "available": available,
                    "min_stock_level": p.min_stock_level,
                    "reorder_qty": p.reorder_qty,
                    "unit": p.unit,
                },
            )
        )
    return out


def wastage_conditions(db: Session, rules: Rules, today: date) -> list[Condition]:
    """Applied wastage kg ÷ kg put away (stock-in) over the trailing N days, per warehouse.
    Warehouses with no stock-in in the window are not rated (ratio undefined)."""
    out = []
    for wh in db.scalars(select(Warehouse).where(Warehouse.is_active.is_(True))):
        r = rules.get("HIGH_WASTAGE", wh.id)
        if not r or r.threshold_pct is None or not r.threshold_days:
            continue
        start = business_day_bounds_utc(today - timedelta(days=r.threshold_days - 1))[0]
        sums: dict[str, Any] = {
            t: v
            for t, v in db.execute(
                select(InventoryMovement.movement_type, func.sum(InventoryMovement.kg_delta))
                .where(
                    InventoryMovement.warehouse_id == wh.id,
                    InventoryMovement.occurred_at >= start,
                    InventoryMovement.movement_type.in_(
                        ("WASTAGE", "PUTAWAY", "QUARANTINE_PLACEMENT")
                    ),
                )
                .group_by(InventoryMovement.movement_type)
            )
        }
        wasted = -Decimal(sums.get("WASTAGE") or 0)
        stock_in = Decimal(sums.get("PUTAWAY") or 0) + Decimal(
            sums.get("QUARANTINE_PLACEMENT") or 0
        )
        if stock_in <= 0 or wasted <= 0:
            continue
        pct = (wasted / stock_in * 100).quantize(Decimal("0.01"))
        if pct > r.threshold_pct:
            out.append(
                Condition(
                    "HIGH_WASTAGE",
                    r.severity,
                    f"High wastage in {wh.code}: {pct} %",
                    f"{wasted:.3f} kg wasted vs {stock_in:.3f} kg put away"
                    f" in the last {r.threshold_days} days"
                    f" (threshold {r.threshold_pct} %).",
                    "warehouse",
                    wh.id,
                    wh.code,
                    wh.id,
                    None,
                    f"{r.threshold_days}d",
                    {"wasted_kg": str(wasted), "stock_in_kg": str(stock_in), "pct": str(pct)},
                )
            )
    return out


def workflow_conditions(db: Session, rules: Rules, today: date, now: datetime) -> list[Condition]:
    out: list[Condition] = []

    # Pending QC: verified GRN lines without a completed final inspection.
    closed = select(QualityInspection.grn_item_id).where(
        QualityInspection.status == "COMPLETED", QualityInspection.is_final.is_(True)
    )
    for gi, g in db.execute(
        select(GoodsReceiptItem, GoodsReceipt)
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptItem.grn_id)
        .where(GoodsReceipt.status == "VERIFIED", GoodsReceiptItem.id.not_in(closed))
    ).unique():
        r = rules.get("PENDING_QC", g.warehouse_id, gi.product_id)
        if r and g.verified_at and g.verified_at <= _hours_ago(now, r.threshold_hours):
            out.append(
                Condition(
                    "PENDING_QC",
                    r.severity,
                    f"{g.grn_number} line {gi.line_no} awaiting inspection",
                    f"Verified {g.verified_at:%Y-%m-%d %H:%M} UTC;"
                    " no final quality inspection yet.",
                    "goods_receipt",
                    g.id,
                    g.grn_number,
                    g.warehouse_id,
                    gi.product_id,
                    str(gi.id),
                )
            )
    # Pending putaway: inspected batches not fully placed.
    for b in db.scalars(
        select(Batch).where((Batch.unassigned_crates > 0) | (Batch.unassigned_kg > 0))
    ):
        r = rules.get("PENDING_PUTAWAY", b.warehouse_id, b.product_id)
        if r and b.created_at <= _hours_ago(now, r.threshold_hours):
            out.append(
                Condition(
                    "PENDING_PUTAWAY",
                    r.severity,
                    f"Batch {b.batch_code} awaiting putaway",
                    f"{_fmt_qty(b.unassigned_crates, b.unassigned_kg)}"
                    " not yet placed in a location.",
                    "batch",
                    b.id,
                    b.batch_code,
                    b.warehouse_id,
                    b.product_id,
                    "putaway",
                    {"crates": b.unassigned_crates, "kg": str(b.unassigned_kg)},
                )
            )
    # Delayed purchase orders.
    for po in db.scalars(
        select(PurchaseOrder).where(
            PurchaseOrder.status.in_(("APPROVED", "PARTIALLY_RECEIVED")),
            PurchaseOrder.expected_date.is_not(None),
        )
    ):
        r = rules.get("DELAYED_PO", po.warehouse_id)
        if (
            r
            and po.expected_date
            and po.expected_date + timedelta(days=r.threshold_days or 0) < today
        ):
            late = (today - po.expected_date).days
            out.append(
                Condition(
                    "DELAYED_PO",
                    r.severity,
                    f"{po.po_number} is {late} day(s) late",
                    f"Expected {po.expected_date.isoformat()};"
                    f" status {po.status.replace('_', ' ').lower()}.",
                    "purchase_order",
                    po.id,
                    po.po_number,
                    po.warehouse_id,
                    None,
                    "",
                    {"expected_date": po.expected_date.isoformat(), "days_late": late},
                )
            )
    # GRNs awaiting verification.
    for g in db.scalars(select(GoodsReceipt).where(GoodsReceipt.status == "SUBMITTED")):
        r = rules.get("PENDING_GRN_VERIFICATION", g.warehouse_id)
        if r and g.submitted_at and g.submitted_at <= _hours_ago(now, r.threshold_hours):
            out.append(
                Condition(
                    "PENDING_GRN_VERIFICATION",
                    r.severity,
                    f"{g.grn_number} awaiting verification",
                    f"Submitted {g.submitted_at:%Y-%m-%d %H:%M} UTC.",
                    "goods_receipt",
                    g.id,
                    g.grn_number,
                    g.warehouse_id,
                    None,
                    "verify",
                )
            )
    # Sales orders past their requested delivery date.
    for so in db.scalars(
        select(SalesOrder).where(
            SalesOrder.status.in_(
                ("CONFIRMED", "PARTIALLY_RESERVED", "RESERVED", "PICKING", "PARTIALLY_DISPATCHED")
            ),
            SalesOrder.requested_delivery_date.is_not(None),
        )
    ):
        r = rules.get("SO_DELAYED", so.warehouse_id)
        if (
            r
            and so.requested_delivery_date
            and so.requested_delivery_date + timedelta(days=r.threshold_days or 0) < today
        ):
            late = (today - so.requested_delivery_date).days
            out.append(
                Condition(
                    "SO_DELAYED",
                    r.severity,
                    f"{so.order_number} is {late} day(s) past delivery date",
                    f"Requested {so.requested_delivery_date.isoformat()}"
                    f" by {so.customer.name}; status"
                    f" {so.status.replace('_', ' ').lower()}.",
                    "sales_order",
                    so.id,
                    so.order_number,
                    so.warehouse_id,
                    None,
                    "",
                    {"days_late": late},
                )
            )
    # Open picking exceptions.
    for e, t in db.execute(
        select(PickingException, PickingTask)
        .join(PickingTask, PickingTask.id == PickingException.task_id)
        .where(PickingException.status == "OPEN")
    ):
        r = rules.get("PICKING_EXCEPTION", t.warehouse_id)
        if r and e.reported_at <= _hours_ago(now, r.threshold_hours):
            out.append(
                Condition(
                    "PICKING_EXCEPTION",
                    r.severity,
                    f"{t.picking_number}: {e.exception_type.replace('_', ' ').lower()} reported",
                    e.notes,
                    "picking_task",
                    t.id,
                    t.picking_number,
                    t.warehouse_id,
                    None,
                    str(e.id),
                )
            )
    # Picked stock waiting for dispatch (completed tasks with undispatched picks).
    for t, c, k in db.execute(
        select(
            PickingTask,
            func.sum(PickingTaskLine.picked_crates - PickingTaskLine.dispatched_crates),
            func.sum(PickingTaskLine.picked_kg - PickingTaskLine.dispatched_kg),
        )
        .join(PickingTaskLine, PickingTaskLine.task_id == PickingTask.id)
        .where(
            PickingTask.status.in_(("PICKED", "PARTIALLY_PICKED")),
            PickingTaskLine.status != "CANCELLED",
        )
        .group_by(PickingTask.id)
    ):
        r = rules.get("PENDING_DISPATCH", t.warehouse_id)
        order = db.get(SalesOrder, t.order_id)
        if (
            r
            and (int(c or 0) > 0 or Decimal(k or 0) > 0)
            and t.completed_at
            and t.completed_at <= _hours_ago(now, r.threshold_hours)
            and order
            and order.status not in ("CANCELLED", "DISPATCHED")
        ):
            out.append(
                Condition(
                    "PENDING_DISPATCH",
                    r.severity,
                    f"{t.picking_number}: picked stock not dispatched",
                    f"{_fmt_qty(c, k)} picked for {order.order_number}"
                    f" since {t.completed_at:%Y-%m-%d %H:%M} UTC.",
                    "picking_task",
                    t.id,
                    t.picking_number,
                    t.warehouse_id,
                    None,
                    "dispatch",
                    {"crates": int(c or 0), "kg": str(k)},
                )
            )
    # Dispatches marked ready but not confirmed.
    for d in db.scalars(select(Dispatch).where(Dispatch.status == "READY")):
        r = rules.get("PENDING_DISPATCH", d.warehouse_id)
        if r and d.ready_at and d.ready_at <= _hours_ago(now, r.threshold_hours):
            out.append(
                Condition(
                    "PENDING_DISPATCH",
                    r.severity,
                    f"{d.dispatch_number} ready but not confirmed",
                    f"Marked ready {d.ready_at:%Y-%m-%d %H:%M} UTC.",
                    "dispatch",
                    d.id,
                    d.dispatch_number,
                    d.warehouse_id,
                    None,
                    "ready",
                )
            )
    return out


EVALUATORS: list[Callable[..., list[Condition]]] = [
    expiry_conditions,
    stock_level_conditions,
    min_stock_conditions,
    wastage_conditions,
]


def collect(db: Session) -> list[Condition]:
    today, now = business_today(), utcnow()
    rules = Rules(db)
    conds: list[Condition] = []
    for fn in EVALUATORS:
        conds += fn(db, rules, today)
    conds += workflow_conditions(db, rules, today, now)
    return conds


# ----------------------------------------------------------------------------- apply


@dataclass
class Stats:
    raised: int = 0
    updated: int = 0
    resolved: int = 0


def _event(
    db: Session, a: Alert, event: str, actor_id: uuid.UUID | None = None, note: str | None = None
) -> None:
    db.add(AlertEvent(alert_id=a.id, event=event, actor_id=actor_id, note=note))


def open_condition_filter() -> Any:
    return or_(
        Alert.status.in_(("ACTIVE", "ACKNOWLEDGED")),
        and_(Alert.status == "DISMISSED", Alert.condition_cleared_at.is_(None)),
    )


def apply(db: Session, conditions: Iterable[Condition], *, scope: Any = None) -> Stats:
    """Raise / refresh / resolve alerts so they match `conditions`. With `scope` (an extra SQL
    condition on Alert), only open alerts inside that scope are considered for resolution:
    used to re-check a few products without evaluating every rule."""
    now = utcnow()
    stats = Stats()
    current = {c.key: c for c in conditions}
    open_stmt = select(Alert).where(open_condition_filter())
    if scope is not None:
        open_stmt = open_stmt.where(scope)
    existing = {
        (a.alert_type, a.entity_type, a.entity_id, a.condition_key): a
        for a in db.scalars(open_stmt.with_for_update())
    }
    for key, c in current.items():
        a = existing.get(key)
        if a is None:
            a = Alert(
                alert_type=c.alert_type,
                severity=c.severity,
                title=c.title[:200],
                description=c.description,
                entity_type=c.entity_type,
                entity_id=c.entity_id,
                entity_label=c.entity_label,
                condition_key=c.condition_key,
                warehouse_id=c.warehouse_id,
                product_id=c.product_id,
                status="ACTIVE",
                details=c.details,
                first_seen_at=now,
                last_seen_at=now,
            )
            db.add(a)
            db.flush()
            _event(db, a, "RAISED", note=c.title[:200])
            stats.raised += 1
            continue
        if SEVERITY_RANK[c.severity] > SEVERITY_RANK[a.severity]:
            _event(db, a, "ESCALATED", note=f"{a.severity} → {c.severity}")
        a.severity, a.title, a.description, a.details = (
            c.severity,
            c.title[:200],
            c.description,
            c.details,
        )
        a.last_seen_at, a.occurrences = now, a.occurrences + 1
        stats.updated += 1
    for key, a in existing.items():
        if key in current:
            continue
        if a.status == "DISMISSED":
            a.condition_cleared_at = now
            _event(db, a, "CLEARED", note="Condition no longer present")
        else:
            a.status, a.resolution, a.resolved_at = "RESOLVED", "AUTO", now
            a.resolution_note = "Condition no longer present"
            _event(db, a, "AUTO_RESOLVED", note="Condition no longer present")
            stats.resolved += 1
        a.version += 1
    db.flush()
    return stats


def last_evaluated(db: Session) -> datetime | None:
    return db.scalar(select(func.max(AlertEvaluation.finished_at)))


def evaluate(
    db: Session, *, actor_id: uuid.UUID | None, source: str, only_if_stale: bool
) -> tuple[bool, AlertEvaluation | None]:
    """Run all rules (serialized). Returns (ran, evaluation). Caller commits."""
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
    if only_if_stale:
        last = last_evaluated(db)
        if last and last > utcnow() - timedelta(minutes=get_settings().alert_auto_evaluate_minutes):
            return False, None
    ev = AlertEvaluation(triggered_by=actor_id, source=source, started_at=utcnow())
    db.add(ev)
    stats = apply(db, collect(db))
    ev.raised, ev.updated, ev.resolved, ev.finished_at = (
        stats.raised,
        stats.updated,
        stats.resolved,
        utcnow(),
    )
    db.flush()
    return True, ev
