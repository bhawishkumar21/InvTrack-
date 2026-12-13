"""Dealer price warning & alternatives (simplified roadmap, Phase 7).

A dealer's latest price for a product is compared with its LAST ACCEPTED price (the baseline):

- The first recorded price is the initial baseline (nothing to compare it with).
- A price at or below the baseline is accepted implicitly (a decrease needs no decision) and
  becomes the new baseline.
- A price above the baseline is an INCREASE. It becomes the baseline only when a user accepts it.
  A rejected increase never becomes the baseline, so a later price that is still above the
  baseline is again an increase (a new warning).

Price-change EVENT: consecutive rows with the same price form one price level; the event is the
first row of the current level. Re-recording the same price therefore never creates a second
warning, and a decision (table price_decisions, UNIQUE per event) always refers to the exact row
that introduced the price. Decisions belong to a dealer's own price rows, so changing a product's
preferred dealer never transfers them to another dealer.

Price history is append-only (services/supplier_prices), so everything here is derived from it on
read; nothing is cached that could go stale.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select, text, tuple_
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.models.identity import User
from app.models.master import PriceDecision, Product, Supplier, SupplierPrice
from app.schemas.stock import (
    PriceAlternative,
    PriceDealer,
    PriceDecisionCreate,
    PriceDecisionOut,
    PriceProduct,
    PriceRef,
    PriceReviewOut,
    PriceReviewStatus,
)
from app.services import audit
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext

ENTITY = "price_decision"
Pair = tuple[uuid.UUID, uuid.UUID]  # (supplier_id, product_id)


@dataclass(frozen=True)
class PriceState:
    status: PriceReviewStatus
    latest: SupplierPrice | None = None
    baseline: SupplierPrice | None = None
    event: SupplierPrice | None = None
    decision: PriceDecision | None = None

    @property
    def increase(self) -> Decimal | None:
        if (
            self.status in ("INCREASE_PENDING", "INCREASE_REJECTED")
            and self.latest
            and self.baseline
        ):
            return self.latest.unit_price - self.baseline.unit_price
        return None


NO_PRICE = PriceState("NO_PRICE")


def counted(product: Product) -> bool:
    """Counted in whole units (the Stock In / Stock Out products). Only for these is a dealer
    price known to mean "per product unit", so only these get a pre-filled order price."""
    return bool(product.track_crates and not product.track_weight)


def evaluate(rows: list[SupplierPrice], decisions: dict[uuid.UUID, PriceDecision]) -> PriceState:
    """State of one (dealer, product) from its price rows in recording order."""
    if not rows:
        return NO_PRICE
    baseline: SupplierPrice | None = None
    event: SupplierPrice | None = None
    prev: SupplierPrice | None = None
    for r in rows:
        if prev is None or r.unit_price != prev.unit_price:
            event = r  # a new price level starts here
        assert event is not None
        d = decisions.get(event.id)
        if baseline is None or r.unit_price <= baseline.unit_price:
            baseline = r  # initial price, or a decrease / same price: accepted implicitly
        elif d is not None and d.decision == "ACCEPTED":
            baseline = r  # an accepted increase (or a re-recording of it)
        prev = r
    latest = rows[-1]
    assert baseline is not None and event is not None
    if latest.unit_price <= baseline.unit_price:
        return PriceState("OK", latest, baseline, event, decisions.get(event.id))
    d = decisions.get(event.id)
    status: PriceReviewStatus = (
        "INCREASE_REJECTED" if d is not None and d.decision == "REJECTED" else "INCREASE_PENDING"
    )
    return PriceState(status, latest, baseline, event, d)


def states(db: Session, pairs: Iterable[Pair]) -> dict[Pair, PriceState]:
    """Price state of each (supplier_id, product_id) pair; NO_PRICE when nothing is recorded."""
    wanted = list(dict.fromkeys(pairs))
    if not wanted:
        return {}
    rows: dict[Pair, list[SupplierPrice]] = defaultdict(list)
    for r in db.scalars(
        select(SupplierPrice)
        .where(tuple_(SupplierPrice.supplier_id, SupplierPrice.product_id).in_(wanted))
        .order_by(SupplierPrice.recorded_at, SupplierPrice.id)
    ):
        rows[(r.supplier_id, r.product_id)].append(r)
    decisions = {
        d.supplier_price_id: d
        for d in db.scalars(
            select(PriceDecision).where(
                tuple_(PriceDecision.supplier_id, PriceDecision.product_id).in_(wanted)
            )
        )
    }
    return {pair: evaluate(rows.get(pair, []), decisions) for pair in wanted}


def state(db: Session, supplier_id: uuid.UUID, product_id: uuid.UUID) -> PriceState:
    return states(db, [(supplier_id, product_id)])[(supplier_id, product_id)]


def cheapest_active(db: Session, product_id: uuid.UUID) -> tuple[Supplier, SupplierPrice] | None:
    """The cheapest latest price among active dealers (ties: dealer name, A-Z), the same choice
    as the dealer-price comparison and `stock_insight.preferred_prices`."""
    best: tuple[Supplier, SupplierPrice] | None = None
    for s, latest in _latest_by_dealer(db, product_id):
        if not s.is_active:
            continue
        key = (latest.unit_price, s.name.lower(), str(s.id))
        if best is None or key < (best[1].unit_price, best[0].name.lower(), str(best[0].id)):
            best = (s, latest)
    return best


def _latest_by_dealer(db: Session, product_id: uuid.UUID) -> list[tuple[Supplier, SupplierPrice]]:
    latest: dict[uuid.UUID, SupplierPrice] = {}
    for r in db.scalars(
        select(SupplierPrice)
        .where(SupplierPrice.product_id == product_id)
        .order_by(SupplierPrice.recorded_at, SupplierPrice.id)
    ):
        latest[r.supplier_id] = r
    if not latest:
        return []
    dealers = {s.id: s for s in db.scalars(select(Supplier).where(Supplier.id.in_(latest)))}
    return [(dealers[sid], row) for sid, row in latest.items()]


def _ref(row: SupplierPrice | None) -> PriceRef | None:
    if row is None:
        return None
    return PriceRef(id=row.id, unit_price=row.unit_price, recorded_at=row.recorded_at)


def decision_out(db: Session, d: PriceDecision) -> PriceDecisionOut:
    user = db.get(User, d.decided_by)
    return PriceDecisionOut(
        id=d.id,
        supplier_price_id=d.supplier_price_id,
        baseline_price_id=d.baseline_price_id,
        supplier=PriceDealer.model_validate(db.get(Supplier, d.supplier_id)),
        product=PriceProduct.model_validate(db.get(Product, d.product_id)),
        baseline_price=d.baseline_price,
        new_price=d.new_price,
        decision=d.decision,
        note=d.note,
        decided_by_name=user.full_name if user else None,
        decided_at=d.decided_at,
    )


def _require_price_access(actor: Actor) -> None:
    if not actor.has(P.SUPPLIERS_READ):
        raise Forbidden("You do not have permission to view dealer prices.")


# ----------------------------------------------------------------------------- review


def review(
    db: Session, actor: Actor, product_id: uuid.UUID, supplier_id: uuid.UUID | None
) -> PriceReviewOut:
    """The price warning for one product: its preferred dealer (or the dealer asked for), the
    latest price against the last accepted one, and the active alternatives."""
    _require_price_access(actor)
    product = db.get(Product, product_id)
    if product is None:
        raise NotFound("Product not found.")
    preferred = product.preferred_supplier

    dealer: Supplier | None
    source: str | None
    if supplier_id is not None:
        dealer = db.get(Supplier, supplier_id)
        if dealer is None:
            raise NotFound("Dealer not found.")
        source = "REQUESTED"
    elif preferred is not None and preferred.is_active:
        dealer, source = preferred, "PREFERRED"
    else:
        best = cheapest_active(db, product_id)
        dealer, source = (best[0], "CHEAPEST") if best else (None, None)

    by_dealer = _latest_by_dealer(db, product_id)
    pairs = [(s.id, product_id) for s, _ in by_dealer]
    if dealer is not None:
        pairs.append((dealer.id, product_id))
    st_all = states(db, pairs)
    st = st_all.get((dealer.id, product_id), NO_PRICE) if dealer else NO_PRICE

    active_prices = [r.unit_price for s, r in by_dealer if s.is_active]
    lowest = min(active_prices) if active_prices else None
    alternatives = [
        PriceAlternative(
            supplier=PriceDealer.model_validate(s),
            latest=PriceRef(id=r.id, unit_price=r.unit_price, recorded_at=r.recorded_at),
            difference=(r.unit_price - st.latest.unit_price) if st.latest else None,
            is_lowest=lowest is not None and r.unit_price == lowest,
            review_status=st_all[(s.id, product_id)].status,
        )
        for s, r in by_dealer
        if s.is_active and (dealer is None or s.id != dealer.id)
    ]
    alternatives.sort(key=lambda a: (a.latest.unit_price, a.supplier.name.lower()))

    increase = st.increase
    percent = None
    if increase is not None and st.baseline is not None and st.baseline.unit_price > 0:
        percent = (increase / st.baseline.unit_price * 100).quantize(Decimal("0.1"))
    is_preferred = dealer is not None and preferred is not None and dealer.id == preferred.id
    return PriceReviewOut(
        product=PriceProduct.model_validate(product),
        prefill_allowed=counted(product) and product.is_active,
        preferred_dealer=PriceDealer.model_validate(preferred) if preferred else None,
        dealer=PriceDealer.model_validate(dealer) if dealer else None,
        dealer_source=source,
        status=st.status,
        latest=_ref(st.latest),
        baseline=_ref(st.baseline),
        event=_ref(st.event),
        increase=increase,
        increase_percent=percent,
        decision=decision_out(db, st.decision) if st.decision else None,
        can_decide=(
            st.status == "INCREASE_PENDING"
            and is_preferred
            and dealer is not None
            and dealer.is_active
            and actor.has(P.PO_MANAGE)
        ),
        alternatives=alternatives,
    )


# ----------------------------------------------------------------------------- decide


def decide(w: WriteContext, body: PriceDecisionCreate) -> PriceDecisionOut:
    """Accept or reject the current price increase of a product's preferred dealer.

    Only the CURRENT event can be decided, once: a decision on an older event (the dealer has
    recorded another price since) or a second decision is refused with 409, and the UNIQUE
    constraint makes concurrent decisions on the same event impossible."""
    db, actor = w.db, w.actor
    _require_price_access(actor)
    row = db.get(SupplierPrice, body.supplier_price_id)
    if row is None:
        raise Unprocessable("This price does not exist.", field="supplier_price_id")
    # One decision at a time per dealer and product (the UNIQUE constraint is the backstop).
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"price-decision:{row.supplier_id}:{row.product_id}"},
    )
    product = db.get(Product, row.product_id)
    dealer = db.get(Supplier, row.supplier_id)
    assert product is not None and dealer is not None
    if product.preferred_supplier_id != dealer.id:
        raise Unprocessable(
            f"{dealer.name} is not the preferred dealer of {product.name}. "
            "Price increases are reviewed for the preferred dealer.",
            field="supplier_price_id",
        )
    if not dealer.is_active:
        raise Unprocessable(f"{dealer.name} is inactive.", field="supplier_price_id")
    existing = db.scalar(select(PriceDecision).where(PriceDecision.supplier_price_id == row.id))
    if existing is not None:
        raise Conflict(
            f"This price change was already {existing.decision.lower()}. Reload to see it.",
            field="supplier_price_id",
        )
    st = state(db, dealer.id, product.id)
    if st.event is None or st.event.id != row.id:
        raise Conflict(
            "The dealer's price has changed since this warning was shown. Review it again.",
            field="supplier_price_id",
        )
    if st.status != "INCREASE_PENDING" or st.baseline is None or st.latest is None:
        raise Conflict("There is no price increase to decide on.", field="supplier_price_id")

    d = PriceDecision(
        supplier_price_id=row.id,
        baseline_price_id=st.baseline.id,
        supplier_id=dealer.id,
        product_id=product.id,
        baseline_price=st.baseline.unit_price,
        new_price=row.unit_price,
        decision=body.decision,
        note=body.note,
        decided_by=actor.id,
    )
    db.add(d)
    db.flush()
    db.refresh(d)
    audit.record(
        db,
        action=AuditAction.APPROVE if body.decision == "ACCEPTED" else AuditAction.REJECT,
        entity_type=ENTITY, entity_id=d.id, actor_id=actor.id, meta=w.meta,
        after=audit.snapshot(d),
    )  # fmt: skip
    return decision_out(db, d)


def history(db: Session, actor: Actor, product_id: uuid.UUID) -> list[PriceDecisionOut]:
    """Every decision for a product, newest first."""
    _require_price_access(actor)
    rows = db.scalars(
        select(PriceDecision)
        .where(PriceDecision.product_id == product_id)
        .order_by(PriceDecision.decided_at.desc(), PriceDecision.id.desc())
    )
    return [decision_out(db, d) for d in rows]


# ----------------------------------------------------------------------------- PO lines


@dataclass(frozen=True)
class Override:
    line_no: int
    product_id: uuid.UUID
    unit_price: Decimal
    baseline_price: Decimal
    rejected_price: Decimal
    supplier_price_id: uuid.UUID


def check_po_line(
    db: Session,
    actor: Actor,
    *,
    n: int,
    field: str,
    supplier_id: uuid.UUID,
    product: Product,
    unit_price: Decimal | None,
    price_unit: str | None,
    reference_price_id: uuid.UUID | None,
    confirm_override: bool,
) -> Override | None:
    """Validate a purchase-order line's reference price and the price-warning rules.

    - A reference price must be a recorded price of the order's dealer for the line's product,
      on a counted product, and the line must carry a price per product unit.
    - Ordering above the last accepted price while the preferred dealer's increase is undecided
      is refused: the increase must be accepted or rejected first.
    - Ordering above the last accepted price after the increase was REJECTED needs the explicit
      `confirm_price_override`; the override is returned so the caller can audit it.
    """
    if reference_price_id is not None:
        ref = db.get(SupplierPrice, reference_price_id)
        if ref is None or ref.product_id != product.id or ref.supplier_id != supplier_id:
            raise Unprocessable(
                f"Line {n}: the reference price must be a recorded price of this order's dealer "
                "for this product.",
                field=f"{field}.reference_price_id",
            )
        if not counted(product):
            raise Unprocessable(
                f"Line {n}: {product.name} is weighed; its dealer prices cannot be used as an "
                "order price (the unit is not established).",
                field=f"{field}.reference_price_id",
            )
        if unit_price is None or price_unit != "CRATE":
            raise Unprocessable(
                f"Line {n}: a line with a reference price needs a price per {product.unit}.",
                field=f"{field}.unit_price",
            )
    if unit_price is None or price_unit != "CRATE" or not counted(product):
        return None
    st = state(db, supplier_id, product.id)
    if st.baseline is None or st.latest is None or unit_price <= st.baseline.unit_price:
        return None
    show = actor.has(P.SUPPLIERS_READ)
    accepted = f" ({st.baseline.unit_price})" if show else ""
    if st.status == "INCREASE_PENDING" and product.preferred_supplier_id == supplier_id:
        raise Unprocessable(
            f"Line {n}: the preferred dealer's price for {product.name} has increased. Accept or "
            f"reject the increase before ordering above the last accepted price{accepted}.",
            field=f"{field}.unit_price",
        )
    if st.status == "INCREASE_REJECTED":
        if not confirm_override:
            raise Unprocessable(
                f"Line {n}: this dealer's price increase for {product.name} was rejected. Confirm "
                f"the override to order above the last accepted price{accepted}.",
                field=f"{field}.confirm_price_override",
            )
        assert st.event is not None
        return Override(
            line_no=n,
            product_id=product.id,
            unit_price=unit_price,
            baseline_price=st.baseline.unit_price,
            rejected_price=st.event.unit_price,
            supplier_price_id=st.event.id,
        )
    return None


def latest_prices(db: Session, pairs: Iterable[Pair]) -> dict[Pair, SupplierPrice]:
    """Latest recorded price of each (supplier_id, product_id) pair that has one."""
    wanted = list(dict.fromkeys(pairs))
    if not wanted:
        return {}
    out: dict[Pair, SupplierPrice] = {}
    for r in db.scalars(
        select(SupplierPrice)
        .where(tuple_(SupplierPrice.supplier_id, SupplierPrice.product_id).in_(wanted))
        .order_by(SupplierPrice.recorded_at, SupplierPrice.id)
    ):
        out[(r.supplier_id, r.product_id)] = r
    return out
