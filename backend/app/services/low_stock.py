"""Low-stock alerts and reorder suggestions of the simplified stock system (Phase 5).

Alerts are rows of the existing `alerts` table: alert type LOW_STOCK, entity = the product,
condition_key "min_stock" (warehouse-independent). The condition itself is
`alert_engine.min_stock_conditions`: available quantity <= the product's `min_stock_level`
(only products with a minimum above 0). Because the engine evaluates the same condition, a full
alert evaluation keeps these alerts consistent instead of resolving them.

When alerts change:
- after every Stock In / Stock Out (same transaction, for that product);
- after a product is created or edited (its minimum may have changed, or it was deactivated);
- on `refresh` (the Alerts page): every product, to catch stock changed by other operations.

Applying is idempotent: the partial UNIQUE index on open alerts allows ONE open alert per
product; a re-check refreshes it. When stock is replenished above the minimum, the open alert is
resolved automatically (resolution AUTO, history event AUTO_RESOLVED). If the product runs low
again later, a NEW alert is raised; resolved alerts stay as history.
"""

import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.models.alerts import Alert
from app.models.master import Product, Supplier
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch
from app.schemas.common import Page
from app.schemas.stock import (
    AlertRefreshOut,
    BriefRef,
    LowStockAlertOut,
    ReorderSuggestion,
    StockProductRef,
)
from app.services import alert_engine, price_review, stock_insight
from app.services.alert_engine import MIN_STOCK_KEY, Stats
from app.services.context import Actor
from app.services.idempotency import WriteContext

OPEN = ("ACTIVE", "ACKNOWLEDGED")
CLOSED = ("RESOLVED", "DISMISSED")
#: Purchase orders that may still bring stock (so a reorder may already be under way).
OPEN_PO_STATUSES = ("DRAFT", "PENDING_APPROVAL", "APPROVED", "PARTIALLY_RECEIVED")


def _scope(product_ids: list[uuid.UUID] | None) -> Any:
    cond = and_(Alert.alert_type == "LOW_STOCK", Alert.condition_key == MIN_STOCK_KEY)
    if product_ids is not None:
        cond = and_(cond, Alert.product_id.in_(product_ids))
    return cond


def sync(db: Session, product_ids: Iterable[uuid.UUID] | None = None) -> Stats:
    """Make the low-stock alerts of these products (default: all) match current stock.

    Serialized with full alert evaluations (same advisory lock), so two checks can never both
    raise an alert for the same product."""
    ids = None if product_ids is None else list(dict.fromkeys(product_ids))
    if ids == []:
        return Stats()
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": alert_engine.LOCK_KEY})
    conditions = alert_engine.min_stock_conditions(db, product_ids=ids)
    return alert_engine.apply(db, conditions, scope=_scope(ids))


def active_count(db: Session) -> int:
    return int(
        db.scalar(
            select(func.count()).select_from(Alert).where(_scope(None), Alert.status.in_(OPEN))
        )
        or 0
    )


def refresh(w: WriteContext) -> AlertRefreshOut:
    stats = sync(w.db)
    return AlertRefreshOut(
        raised=stats.raised,
        updated=stats.updated,
        resolved=stats.resolved,
        active=active_count(w.db),
    )


def _available(db: Session, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    from app.models.inventory import InventoryBalance

    if not product_ids:
        return {}
    free = func.sum(InventoryBalance.crates - InventoryBalance.reserved_crates)
    return {
        pid: int(q or 0)
        for pid, q in db.execute(
            select(InventoryBalance.product_id, free)
            .where(
                InventoryBalance.is_quarantine.is_(False),
                InventoryBalance.product_id.in_(product_ids),
            )
            .group_by(InventoryBalance.product_id)
        )
    }


def _product_ref(p: Product) -> StockProductRef:
    return StockProductRef(id=p.id, sku=p.sku, name=p.name, unit=p.unit)


def list_alerts(
    db: Session,
    *,
    status: str,
    q: str | None,
    product_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> Page[LowStockAlertOut]:
    """Low-stock alerts: status 'active' (open) or 'resolved' (closed), newest first."""
    stmt = (
        select(Alert, Product)
        .join(Product, Product.id == Alert.product_id)
        .where(_scope(None), Alert.status.in_(OPEN if status == "active" else CLOSED))
    )
    if product_id:
        stmt = stmt.where(Alert.product_id == product_id)
    if q and q.strip():
        term = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(or_(Product.name.ilike(term), Product.sku.ilike(term)))
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    order = (
        (Alert.severity == "HIGH").desc() if status == "active" else Alert.resolved_at.desc(),
        Alert.first_seen_at.desc(),
        Alert.id,
    )
    rows = db.execute(stmt.order_by(*order).limit(page_size).offset((page - 1) * page_size)).all()
    stock = _available(db, [p.id for _, p in rows])
    items = []
    for a, p in rows:
        at_alert = a.details.get("available") if isinstance(a.details, dict) else None
        items.append(
            LowStockAlertOut(
                id=a.id,
                status=a.status,
                severity=a.severity,
                title=a.title,
                description=a.description,
                product=_product_ref(p),
                product_active=p.is_active,
                current_stock=stock.get(p.id, 0),
                min_stock_level=p.min_stock_level,
                reorder_qty=p.reorder_qty,
                available_at_alert=at_alert if isinstance(at_alert, int) else None,
                generated_at=a.first_seen_at,
                last_checked_at=a.last_seen_at,
                resolved_at=a.resolved_at or a.dismissed_at,
                resolution=a.resolution or ("DISMISSED" if a.status == "DISMISSED" else None),
                resolution_note=a.resolution_note or a.dismiss_reason,
            )
        )
    return Page[LowStockAlertOut](items=items, total=int(total), page=page, page_size=page_size)


def reorder_suggestions(db: Session, actor: Actor) -> list[ReorderSuggestion]:
    """Products at or below their minimum stock, most urgent first. Read-only: a purchase order
    is only ever created by the user, through the Purchase Orders module."""
    products = list(
        db.scalars(select(Product).where(Product.is_active.is_(True), Product.min_stock_level > 0))
    )
    stock = _available(db, [p.id for p in products])
    low = [p for p in products if stock.get(p.id, 0) <= p.min_stock_level]
    if not low:
        return []
    ids = [p.id for p in low]
    show_prices = actor.has(P.SUPPLIERS_READ)

    # Phase 7: the product's configured preferred dealer when it is active; otherwise the
    # cheapest current price among active dealers (the dealer-price comparison of Phase 3; the
    # same query feeds the Reorder suggestions report, services/reports_simple).
    preferred: dict[uuid.UUID, tuple[BriefRef, Any]] = {}
    cheapest: dict[uuid.UUID, uuid.UUID] = {}
    reviews: dict[tuple[uuid.UUID, uuid.UUID], price_review.PriceState] = {}
    latest: dict[tuple[uuid.UUID, uuid.UUID], Any] = {}
    if show_prices:
        pp = stock_insight.preferred_prices()
        for r in db.execute(select(pp).where(pp.c.product_id.in_(ids))):
            preferred[r.product_id] = (
                BriefRef(id=r.supplier_id, code=r.code, name=r.name),
                r.unit_price,
            )
            cheapest[r.product_id] = r.supplier_id
        configured = [
            (p.preferred_supplier.id, p.id)
            for p in low
            if p.preferred_supplier is not None and p.preferred_supplier.is_active
        ]
        reviews = price_review.states(db, configured)
        latest = price_review.latest_prices(db, [(s, pid) for pid, s in cheapest.items()])

    # Latest received batch with a purchase cost (Stock In batches always have one).
    ranked = (
        select(
            Batch.product_id,
            Batch.unit_price,
            Batch.received_date,
            Batch.supplier_id,
            func.row_number()
            .over(
                partition_by=Batch.product_id,
                order_by=(Batch.received_date.desc(), Batch.created_at.desc(), Batch.id.desc()),
            )
            .label("rn"),
        )
        .where(Batch.product_id.in_(ids), Batch.unit_price.is_not(None))
        .subquery()
    )
    last = {r.product_id: r for r in db.execute(select(ranked).where(ranked.c.rn == 1))}
    dealers = {
        s.id: s
        for s in db.scalars(
            select(Supplier).where(Supplier.id.in_({r.supplier_id for r in last.values()}))
        )
    } if last else {}  # fmt: skip

    open_pos = dict(
        db.execute(
            select(PurchaseOrderItem.product_id, func.count(func.distinct(PurchaseOrder.id)))
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.po_id)
            .where(
                PurchaseOrderItem.product_id.in_(ids),
                PurchaseOrder.status.in_(OPEN_PO_STATUSES),
            )
            .group_by(PurchaseOrderItem.product_id)
        ).all()
    )
    alerts = dict(
        db.execute(
            select(Alert.product_id, Alert.id).where(_scope(ids), Alert.status.in_(OPEN))
        ).all()
    )

    out = []
    for p in low:
        cur = stock.get(p.id, 0)
        lr = last.get(p.id)
        dealer = dealers.get(lr.supplier_id) if lr else None
        pref = preferred.get(p.id)
        price = pref[1] if pref else None
        conf = p.preferred_supplier if show_prices else None
        st: price_review.PriceState | None = None
        if conf is not None and conf.is_active:
            # The configured dealer is used even when another dealer is cheaper.
            st = reviews.get((conf.id, p.id), price_review.NO_PRICE)
            price = st.latest.unit_price if st.latest else None
            pref = (BriefRef(id=conf.id, code=conf.code, name=conf.name), price)
            source: str | None = "PREFERRED"
            price_id = st.latest.id if st.latest else None
        else:
            source = "CHEAPEST" if pref else None
            row = latest.get((cheapest[p.id], p.id)) if pref else None
            price_id = row.id if row is not None else None
        out.append(
            ReorderSuggestion(
                product=_product_ref(p),
                current_stock=cur,
                min_stock_level=p.min_stock_level,
                suggested_qty=p.reorder_qty,
                shortfall=p.min_stock_level - cur,
                preferred_dealer=pref[0] if pref else None,
                preferred_price=pref[1] if pref else None,
                last_purchase_cost=lr.unit_price if (lr and show_prices) else None,
                last_purchase_date=lr.received_date if lr else None,
                last_dealer=(
                    BriefRef(id=dealer.id, code=dealer.code, name=dealer.name)
                    if (dealer and show_prices)
                    else None
                ),
                open_po_count=int(open_pos.get(p.id, 0)),
                alert_id=alerts.get(p.id),
                estimated_amount=(
                    (price * p.reorder_qty).quantize(Decimal("0.01")) if price is not None else None
                ),
                price_status=(
                    "HIDDEN" if not show_prices else "PRICED" if price is not None else "NO_PRICE"
                ),
                dealer_source=source,
                configured_dealer=(
                    BriefRef(id=conf.id, code=conf.code, name=conf.name) if conf else None
                ),
                configured_dealer_active=conf.is_active if conf else None,
                price_id=price_id,
                review_status=st.status if st else None,
                baseline_price=st.baseline.unit_price if st and st.baseline else None,
                price_increase=st.increase if st else None,
                prefill_price_allowed=price_review.counted(p),
            )
        )
    out.sort(key=lambda s: (s.current_stock > 0, -s.shortfall, s.product.name))
    return out
