"""Analytics of the simplified stock system (Phase 6). Read-only: never writes.

ONE definition of stock, shared by the dashboard, the analytics, the simplified reports and the
low-stock alerts (see `services/stock_simple.available_by_product` and
`alert_engine.min_stock_conditions`, which use the same expressions):

- on hand   = sum of `inventory_balances.crates` outside quarantine (whole units of the product's
              own unit; the kg column is not used by the simplified system);
- available = on hand - reserved (the simplified system never reserves, so normally equal);
- value     = on hand x the batch's stored purchase cost (`batches.unit_price`, set by every
              Stock In). Batches without a cost are NOT valued: they are counted as unpriced and
              coverage is reported. No price is ever assumed.

Flows come from the append-only ledger (`inventory_movements`), dated by when they were
recorded (`occurred_at`; a Stock In entered with an earlier received date is still dated by its
recording time here, while the Stock In report filters on the received date):
- Stock In  = STOCK_IN rows (one per receipt);
- Stock Out = STOCK_OUT rows (one per batch an issue consumed; quantities are summed, documents
              are counted by distinct issue, so an issue spanning several batches is counted once);
- any other movement type (earlier warehouse workflow) is reported separately as "other", never
  folded into Stock In / Stock Out.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Select, and_, case, cast, func, literal, select, true
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.permissions import P
from app.core.time import business_day_bounds_utc, business_today, utcnow
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, Supplier, SupplierPrice
from app.models.quality import Batch
from app.schemas.stock import (
    AgingBand,
    MovementTrendPoint,
    MovementTrends,
    ProductMovement,
    ProductStockRow,
    StockInventoryAnalytics,
    StockStatusCounts,
    StockValuation,
)
from app.services.context import Actor
from app.services.errors import Forbidden, Unprocessable

ZERO = Decimal("0")
CENT = Decimal("0.01")
#: Default analytics window: the last 30 business days, today included.
DEFAULT_DAYS = 30
#: Most points a trend may return (e.g. 3 years by month, ~1 year by day).
MAX_POINTS = 400
AGE_BANDS = ("0-3", "4-7", "8-14", "15-30", "30+")
VALUATION_BASIS = (
    "On-hand stock (quarantine excluded) x the purchase cost stored on each batch by Stock In."
    " Batches without a cost are not valued."
)

# ----------------------------------------------------------------------------- definitions


def not_quarantine() -> Any:
    return InventoryBalance.is_quarantine.is_(False)


def on_hand_sum() -> Any:
    return func.coalesce(func.sum(InventoryBalance.crates), 0)


def available_sum() -> Any:
    return func.coalesce(func.sum(InventoryBalance.crates - InventoryBalance.reserved_crates), 0)


def value_sum() -> Any:
    """Value of the summed balances (unpriced batches contribute 0)."""
    return func.coalesce(func.sum(InventoryBalance.crates * Batch.unit_price), 0)


def priced_qty_sum() -> Any:
    return func.coalesce(
        func.sum(case((Batch.unit_price.is_not(None), InventoryBalance.crates), else_=0)), 0
    )


def unpriced_qty_sum() -> Any:
    return func.coalesce(
        func.sum(case((Batch.unit_price.is_(None), InventoryBalance.crates), else_=0)), 0
    )


def age_days(today: date) -> Any:
    return literal(today) - Batch.received_date


def age_band(today: date) -> Any:
    age = age_days(today)
    return case(
        (age <= 3, "0-3"), (age <= 7, "4-7"), (age <= 14, "8-14"), (age <= 30, "15-30"), else_="30+"
    )


def visible(col: Any, actor: Actor) -> Any:
    if actor.all_warehouses:
        return true()
    return col.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)})


def stock_status(available: int, min_stock_level: int) -> str:
    """OUT (nothing available), LOW (at or below the minimum), OK, or NO_MINIMUM."""
    if available <= 0:
        return "OUT"
    if min_stock_level <= 0:
        return "NO_MINIMUM"
    return "LOW" if available <= min_stock_level else "OK"


def preferred_prices() -> Any:
    """Subquery: per product, the cheapest CURRENT price among active dealers (a dealer's current
    price is its latest recorded price). Ties go to the dealer name, A-Z: the same choice as the
    dealer-price comparison (`supplier_prices.current`, `is_lowest`). Columns: product_id,
    supplier_id, code, name, unit_price, recorded_at."""
    latest = select(
        SupplierPrice.product_id,
        SupplierPrice.supplier_id,
        SupplierPrice.unit_price,
        SupplierPrice.recorded_at,
        func.row_number()
        .over(
            partition_by=(SupplierPrice.supplier_id, SupplierPrice.product_id),
            order_by=(SupplierPrice.recorded_at.desc(), SupplierPrice.id.desc()),
        )
        .label("rn"),
    ).subquery()
    ranked = (
        select(
            latest.c.product_id,
            latest.c.supplier_id,
            Supplier.code,
            Supplier.name,
            latest.c.unit_price,
            latest.c.recorded_at,
            func.row_number()
            .over(
                partition_by=latest.c.product_id,
                order_by=(latest.c.unit_price.asc(), func.lower(Supplier.name), Supplier.id),
            )
            .label("pick"),
        )
        .join(Supplier, Supplier.id == latest.c.supplier_id)
        .where(latest.c.rn == 1, Supplier.is_active.is_(True))
        .subquery()
    )
    return (
        select(
            ranked.c.product_id,
            ranked.c.supplier_id,
            ranked.c.code,
            ranked.c.name,
            ranked.c.unit_price,
            ranked.c.recorded_at,
        )
        .where(ranked.c.pick == 1)
        .subquery()
    )


def current_prices() -> Any:
    """Subquery: every dealer's current (latest) price per product. Columns: product_id,
    supplier_id, unit_price, recorded_at."""
    latest = select(
        SupplierPrice.product_id,
        SupplierPrice.supplier_id,
        SupplierPrice.unit_price,
        SupplierPrice.recorded_at,
        func.row_number()
        .over(
            partition_by=(SupplierPrice.supplier_id, SupplierPrice.product_id),
            order_by=(SupplierPrice.recorded_at.desc(), SupplierPrice.id.desc()),
        )
        .label("rn"),
    ).subquery()
    return (
        select(latest.c.product_id, latest.c.supplier_id, latest.c.unit_price, latest.c.recorded_at)
        .where(latest.c.rn == 1)
        .subquery()
    )


# ----------------------------------------------------------------------------- filters


@dataclass(frozen=True)
class Window:
    date_from: date
    date_to: date

    @property
    def start(self) -> Any:
        return business_day_bounds_utc(self.date_from)[0]

    @property
    def end(self) -> Any:
        return business_day_bounds_utc(self.date_to)[1]


def window(date_from: date | None, date_to: date | None) -> Window:
    today = business_today()
    to = date_to or today
    frm = date_from or (to - timedelta(days=DEFAULT_DAYS - 1))
    if frm > to:
        raise Unprocessable("'From' date must be on or before 'to' date.", field="date_from")
    return Window(frm, to)


def check_warehouse(actor: Actor, warehouse_id: uuid.UUID | None) -> None:
    if warehouse_id and not actor.can_access_warehouse(warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")


def _scope_balances[S: Select[Any]](stmt: S, actor: Actor, warehouse_id: uuid.UUID | None) -> S:
    stmt = stmt.where(visible(InventoryBalance.warehouse_id, actor), not_quarantine())
    if warehouse_id:
        stmt = stmt.where(InventoryBalance.warehouse_id == warehouse_id)
    return stmt


def _money(v: Any) -> Decimal:
    return Decimal(v or 0).quantize(CENT)


# ----------------------------------------------------------------------------- KPIs


@dataclass
class StockTotals:
    on_hand: int
    available: int
    active_batches: int
    value: Decimal
    priced_quantity: int
    unpriced_quantity: int
    unpriced_batches: int


def stock_totals(db: Session, actor: Actor, warehouse_id: uuid.UUID | None = None) -> StockTotals:
    """Totals over ALL products with stock (inactive products' remaining stock is still stock)."""
    stmt = _scope_balances(
        select(
            on_hand_sum(),
            available_sum(),
            func.count(func.distinct(case((InventoryBalance.crates > 0, Batch.id)))),
            value_sum(),
            priced_qty_sum(),
            unpriced_qty_sum(),
            func.count(
                func.distinct(
                    case((and_(InventoryBalance.crates > 0, Batch.unit_price.is_(None)), Batch.id))
                )
            ),
        )
        .select_from(InventoryBalance)
        .join(Batch, Batch.id == InventoryBalance.batch_id),
        actor,
        warehouse_id,
    )
    oh, av, nb, val, pq, uq, ub = db.execute(stmt).one()
    return StockTotals(int(oh), int(av), int(nb), _money(val), int(pq), int(uq), int(ub))


@dataclass
class FlowTotals:
    stock_in_quantity: int = 0
    stock_in_count: int = 0
    stock_out_quantity: int = 0
    stock_out_count: int = 0
    movement_count: int = 0


def flow_totals(
    db: Session, actor: Actor, w: Window, *, product_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
) -> FlowTotals:  # fmt: skip
    mtype = InventoryMovement.movement_type
    stmt = select(
        func.coalesce(func.sum(case((mtype == "STOCK_IN", InventoryMovement.crates_delta))), 0),
        func.count(func.distinct(case((mtype == "STOCK_IN", InventoryMovement.reference_id)))),
        func.coalesce(func.sum(case((mtype == "STOCK_OUT", -InventoryMovement.crates_delta))), 0),
        func.count(func.distinct(case((mtype == "STOCK_OUT", InventoryMovement.reference_id)))),
        func.count(),
    ).where(
        visible(InventoryMovement.warehouse_id, actor),
        InventoryMovement.occurred_at >= w.start,
        InventoryMovement.occurred_at < w.end,
    )
    if product_id:
        stmt = stmt.where(InventoryMovement.product_id == product_id)
    if warehouse_id:
        stmt = stmt.where(InventoryMovement.warehouse_id == warehouse_id)
    si, sic, so, soc, n = db.execute(stmt).one()
    return FlowTotals(int(si), int(sic), int(so), int(soc), int(n))


# ----------------------------------------------------------------------------- trends

_TREND_KEYS = ("stock_in", "stock_out", "other_in", "other_out", "receipts", "issues")


def _period_starts(w: Window, granularity: str) -> list[date]:
    if granularity == "day":
        first, step = w.date_from, None
    elif granularity == "week":
        first, step = w.date_from - timedelta(days=w.date_from.weekday()), None
    else:
        first, step = w.date_from.replace(day=1), "month"
    out: list[date] = []
    d = first
    while d <= w.date_to:
        out.append(d)
        if len(out) > MAX_POINTS:
            raise Unprocessable(
                "This date range has too many periods. Choose a shorter range or group by week "
                "or month.",
                field="granularity",
            )
        if step == "month":
            d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
        else:
            d += timedelta(days=1 if granularity == "day" else 7)
    return out


def movement_trends(
    db: Session, actor: Actor, *, granularity: str, date_from: date | None, date_to: date | None,
    product_id: uuid.UUID | None, warehouse_id: uuid.UUID | None, top: int = 10,
) -> MovementTrends:  # fmt: skip
    """Stock In / Stock Out / net per day, week or month (business time zone), and the products
    that moved most in the window."""
    if granularity not in ("day", "week", "month"):
        raise Unprocessable("granularity must be day, week or month.", field="granularity")
    check_warehouse(actor, warehouse_id)
    w = window(date_from, date_to)
    starts = _period_starts(w, granularity)
    tz = get_settings().business_timezone
    bucket = cast(
        func.date_trunc(granularity, func.timezone(tz, InventoryMovement.occurred_at)), Date
    )
    mtype = InventoryMovement.movement_type
    base = [
        visible(InventoryMovement.warehouse_id, actor),
        InventoryMovement.occurred_at >= w.start,
        InventoryMovement.occurred_at < w.end,
    ]
    if product_id:
        base.append(InventoryMovement.product_id == product_id)
    if warehouse_id:
        base.append(InventoryMovement.warehouse_id == warehouse_id)

    acc: dict[date, dict[str, int]] = defaultdict(lambda: dict.fromkeys(_TREND_KEYS, 0))
    for d, t, qty, docs in db.execute(
        select(
            bucket,
            mtype,
            func.coalesce(func.sum(InventoryMovement.crates_delta), 0),
            func.count(func.distinct(InventoryMovement.reference_id)),
        )
        .where(*base)
        .group_by(bucket, mtype)
    ):
        cell, qty = acc[d], int(qty)
        if t == "STOCK_IN":
            cell["stock_in"] += qty
            cell["receipts"] += int(docs)
        elif t == "STOCK_OUT":
            cell["stock_out"] += -qty
            cell["issues"] += int(docs)
        elif qty >= 0:
            cell["other_in"] += qty
        else:
            cell["other_out"] += -qty

    def point(d: date, c: dict[str, int]) -> MovementTrendPoint:
        return MovementTrendPoint(
            period_start=d,
            stock_in=c["stock_in"],
            stock_out=c["stock_out"],
            other_in=c["other_in"],
            other_out=c["other_out"],
            net=c["stock_in"] - c["stock_out"] + c["other_in"] - c["other_out"],
            receipts=c["receipts"],
            issues=c["issues"],
        )

    points = [point(d, acc.get(d) or dict.fromkeys(_TREND_KEYS, 0)) for d in starts]
    totals_cell = dict.fromkeys(_TREND_KEYS, 0)
    for c in acc.values():
        for k in totals_cell:
            totals_cell[k] += c[k]
    totals = point(w.date_from, totals_cell)

    # Products that moved most (by Stock In + Stock Out quantity).
    s_in = func.coalesce(func.sum(case((mtype == "STOCK_IN", InventoryMovement.crates_delta))), 0)
    s_out = func.coalesce(
        func.sum(case((mtype == "STOCK_OUT", -InventoryMovement.crates_delta))), 0
    )
    net = func.coalesce(func.sum(InventoryMovement.crates_delta), 0)
    rows = db.execute(
        select(Product.id, Product.sku, Product.name, Product.unit, s_in, s_out, net)
        .join(Product, Product.id == InventoryMovement.product_id)
        .where(*base)
        .group_by(Product.id, Product.sku, Product.name, Product.unit)
        .order_by((s_in + s_out).desc(), Product.name)
        .limit(top)
    ).all()
    by_product = [
        ProductMovement(
            product_id=pid, sku=sku, name=name, unit=unit, stock_in=int(i), stock_out=int(o),
            net=int(n),
        )
        for pid, sku, name, unit, i, o, n in rows
    ]  # fmt: skip
    return MovementTrends(
        generated_at=utcnow(),
        date_from=w.date_from,
        date_to=w.date_to,
        granularity=granularity,
        points=points,
        totals=totals,
        by_product=by_product,
        has_other_movements=bool(totals_cell["other_in"] or totals_cell["other_out"]),
    )


# ----------------------------------------------------------------------------- inventory


def inventory_analytics(
    db: Session, actor: Actor, *, warehouse_id: uuid.UUID | None, top: int = 10
) -> StockInventoryAnalytics:
    """Snapshot: stock by product, batch aging, valuation and stock-status counts."""
    check_warehouse(actor, warehouse_id)
    show_value = actor.has(P.ANALYTICS)
    today = business_today()
    totals = stock_totals(db, actor, warehouse_id)

    # Stock by product (every product with stock, plus active products' status counts).
    per_product = {
        pid: (int(oh), int(av), int(nb), _money(v))
        for pid, oh, av, nb, v in db.execute(
            _scope_balances(
                select(
                    InventoryBalance.product_id,
                    on_hand_sum(),
                    available_sum(),
                    func.count(func.distinct(case((InventoryBalance.crates > 0, Batch.id)))),
                    value_sum(),
                )
                .select_from(InventoryBalance)
                .join(Batch, Batch.id == InventoryBalance.batch_id)
                .group_by(InventoryBalance.product_id),
                actor,
                warehouse_id,
            )
        )
    }
    products = {p.id: p for p in db.scalars(select(Product))}
    counts = StockStatusCounts(ok=0, low=0, out=0, no_minimum=0)
    for p in products.values():
        if not p.is_active:
            continue
        status = stock_status(per_product.get(p.id, (0, 0, 0, ZERO))[1], p.min_stock_level)
        if status == "OK":
            counts.ok += 1
        elif status == "LOW":
            counts.low += 1
        elif status == "OUT":
            counts.out += 1
        else:
            counts.no_minimum += 1
    ranked = sorted(
        ((pid, v) for pid, v in per_product.items() if v[0] > 0),
        key=lambda x: (-x[1][0], products[x[0]].name.lower()),
    )
    by_product = [
        ProductStockRow(
            product_id=pid, sku=products[pid].sku, name=products[pid].name,
            unit=products[pid].unit, on_hand=oh, available=av, batches=nb,
            value=v if show_value else None, min_stock_level=products[pid].min_stock_level,
            status=stock_status(av, products[pid].min_stock_level),
            is_active=products[pid].is_active,
        )
        for pid, (oh, av, nb, v) in ranked[:top]
    ]  # fmt: skip

    # Aging bands (days since received), stock on hand only.
    band = age_band(today)
    aging_rows = {
        b: (int(q), int(n), _money(v))
        for b, q, n, v in db.execute(
            _scope_balances(
                select(
                    band,
                    on_hand_sum(),
                    func.count(func.distinct(Batch.id)),
                    value_sum(),
                )
                .select_from(InventoryBalance)
                .join(Batch, Batch.id == InventoryBalance.batch_id)
                .where(InventoryBalance.crates > 0)
                .group_by(band),
                actor,
                warehouse_id,
            )
        )
    }
    aging = [
        AgingBand(
            band=b,
            quantity=aging_rows.get(b, (0, 0, ZERO))[0],
            batches=aging_rows.get(b, (0, 0, ZERO))[1],
            value=aging_rows.get(b, (0, 0, ZERO))[2] if show_value else None,
        )
        for b in AGE_BANDS
    ]

    coverage = (
        (Decimal(totals.priced_quantity) / totals.on_hand * 100).quantize(Decimal("0.1"))
        if totals.on_hand
        else None
    )
    warning = None
    if totals.unpriced_quantity:
        warning = (
            f"{totals.unpriced_quantity} unit(s) in {totals.unpriced_batches} batch(es) have no "
            "stored purchase cost and are not valued. The value covers priced stock only."
        )
    valuation = StockValuation(
        visible=show_value,
        basis=VALUATION_BASIS,
        value=totals.value if show_value else None,
        on_hand=totals.on_hand,
        priced_quantity=totals.priced_quantity,
        unpriced_quantity=totals.unpriced_quantity,
        unpriced_batches=totals.unpriced_batches,
        coverage_pct=coverage,
        complete=totals.on_hand > 0 and totals.unpriced_quantity == 0,
        warning=warning if show_value else None,
    )
    return StockInventoryAnalytics(
        generated_at=utcnow(),
        business_date=today,
        on_hand=totals.on_hand,
        available=totals.available,
        active_batches=totals.active_batches,
        products_in_stock=sum(1 for v in per_product.values() if v[0] > 0),
        by_product=by_product,
        aging=aging,
        valuation=valuation,
        status_counts=counts,
    )
