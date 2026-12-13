"""Simplified stock system endpoints.

- /stock/dashboard                 home page figures (Phase 2)
- /stock/lookup                    find a product by scanned/typed barcode or code (Phase 4)
- /stock/products/{id}             current stock of one product (Phase 4)
- /stock/levels                    current stock of all products (product list)
- /supplier-prices                 dealer prices: record, history, latest + comparison (Phase 3)

Phase 5:
- /stock/receipts                  Stock In (POST) and receiving history
- /stock/receipts/purchase-orders  approved PO lines a Stock In may be linked to
- /stock/issues/preview            which batches a Stock Out would use (FIFO)
- /stock/issues                    Stock Out (POST) and issue history
- /stock/movements                 stock ledger history (filters) and /stock/movements/actors
- /stock/batches                   batches with balances, FIFO order and their ledger
- /stock/warehouses                warehouses the user may move stock in
- /stock/alerts                    low-stock alerts (+ /refresh) and /stock/reorder-suggestions

Phase 6:
- /stock/analytics/movements       Stock In / Stock Out / net per day, week or month
- /stock/analytics/inventory       stock by product, batch aging, valuation, stock status
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DbSession, require, writer
from app.api.v1.routers._common import Listing
from app.core.permissions import P
from app.schemas.common import Page
from app.schemas.stock import (
    ActorRef,
    AlertRefreshOut,
    BatchDetail,
    BatchOut,
    BriefRef,
    CurrentPriceOut,
    IssuePreview,
    IssueReason,
    LowStockAlertOut,
    MovementOut,
    MovementTrends,
    PriceDecisionCreate,
    PriceDecisionOut,
    PriceReviewOut,
    ProductLookup,
    ProductStock,
    ReceivablePOLine,
    ReorderSuggestion,
    StockDashboard,
    StockInventoryAnalytics,
    StockIssueCreate,
    StockIssueOut,
    StockReceiptCreate,
    StockReceiptOut,
    SupplierPriceCreate,
    SupplierPriceOut,
)
from app.services import low_stock, stock_insight, stock_moves, stock_simple, supplier_prices
from app.services import price_review as price_review_svc
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter(prefix="/stock", tags=["stock"])
prices_router = APIRouter(prefix="/supplier-prices", tags=["dealer prices"])

Dash = Annotated[Actor, Depends(require(P.DASHBOARD))]


@router.get("/dashboard", response_model=StockDashboard)
def stock_dashboard(db: DbSession, actor: Dash) -> StockDashboard:
    """Totals and short lists for the home page. Read-only; computed from database records."""
    return stock_simple.dashboard(db, actor)


ProductReader = Annotated[Actor, Depends(require(P.PRODUCTS_READ))]
LookupCode = Annotated[
    str, Query(min_length=1, max_length=200, description="Barcode or product code")
]


@router.get(
    "/lookup",
    response_model=ProductLookup,
    responses={404: {"description": "No product has this barcode or product code"}},
)
def product_lookup(
    db: DbSession,
    actor: ProductReader,
    code: LookupCode,
) -> ProductLookup:
    """Find a product by barcode or product code (camera scan and typed entry). Read-only."""
    return stock_simple.lookup(db, actor, code)


@router.get("/levels", response_model=dict[uuid.UUID, int])
def stock_levels(db: DbSession, actor: ProductReader) -> dict[uuid.UUID, int]:
    """Current stock of every product that has any (product id -> quantity), for the product
    list. Products not listed have none. Read-only."""
    return {uuid.UUID(str(k)): v for k, v in stock_simple.available_by_product(db, actor).items()}


@router.get("/products/{product_id}", response_model=ProductStock)
def product_stock(db: DbSession, actor: ProductReader, product_id: uuid.UUID) -> ProductStock:
    """Current stock of one product. Read-only."""
    return stock_simple.product_stock(db, actor, product_id)


# ------------------------------------------------------------------ dealer prices

PriceReader = Annotated[Actor, Depends(require(P.SUPPLIERS_READ))]
PriceWriter = Annotated[WriteContext, Depends(writer(P.SUPPLIERS_MANAGE))]
ProductFilter = Annotated[uuid.UUID | None, Query(description="Only this product")]
DealerFilter = Annotated[uuid.UUID | None, Query(description="Only this dealer (supplier)")]


@prices_router.get("", response_model=Page[SupplierPriceOut])
def price_history(
    db: DbSession, _: PriceReader, params: Listing,
    product_id: ProductFilter = None, supplier_id: DealerFilter = None,
) -> Page[SupplierPriceOut]:  # fmt: skip
    """Price history, newest first. Every recorded price is kept."""
    items, total = supplier_prices.history(
        db, product_id=product_id, supplier_id=supplier_id,
        page=params.page, page_size=params.page_size,
    )  # fmt: skip
    return Page[SupplierPriceOut](
        items=items, total=total, page=params.page, page_size=params.page_size
    )


@prices_router.get("/current", response_model=list[CurrentPriceOut])
def current_prices(
    db: DbSession,
    _: PriceReader,
    product_id: ProductFilter = None,
    supplier_id: DealerFilter = None,
) -> list[CurrentPriceOut]:
    """Latest price of each dealer for each product, with the previous price and how it compares
    with the cheapest active dealer for the same product."""
    return supplier_prices.current(db, product_id=product_id, supplier_id=supplier_id)


@prices_router.post("", response_model=SupplierPriceOut, status_code=status.HTTP_201_CREATED)
def record_price(body: SupplierPriceCreate, w: PriceWriter) -> Response:
    """Record a dealer's price for a product. Adds a history row; nothing is overwritten."""
    return w.run(201, lambda: supplier_prices.record(w, body))


# ------------------------------------------------------------------ price warning (Phase 7)

DecisionWriter = Annotated[WriteContext, Depends(writer(P.PO_MANAGE))]


@prices_router.get("/review", response_model=PriceReviewOut)
def price_review(
    db: DbSession,
    actor: PriceReader,
    product_id: Annotated[uuid.UUID, Query(description="The product")],
    supplier_id: DealerFilter = None,
) -> PriceReviewOut:
    """The product's preferred dealer (or the dealer asked for): latest price against the last
    accepted price, the decision on the current increase, and the active alternative dealers.
    Read-only."""
    return price_review_svc.review(db, actor, product_id, supplier_id)


@prices_router.get("/decisions", response_model=list[PriceDecisionOut])
def price_decisions(
    db: DbSession,
    actor: PriceReader,
    product_id: Annotated[uuid.UUID, Query(description="The product")],
) -> list[PriceDecisionOut]:
    """Accept / reject decisions on a product's price increases, newest first."""
    return price_review_svc.history(db, actor, product_id)


@prices_router.post(
    "/decisions", response_model=PriceDecisionOut, status_code=status.HTTP_201_CREATED
)
def decide_price(body: PriceDecisionCreate, w: DecisionWriter) -> Response:
    """Accept or reject the preferred dealer's current price increase. Once per increase;
    never creates, submits or sends a purchase order."""
    return w.run(201, lambda: price_review_svc.decide(w, body))


# ------------------------------------------------------------------ Stock In / Out (Phase 5)

StockReader = Annotated[Actor, Depends(require(P.INVENTORY_READ))]
Receiver = Annotated[WriteContext, Depends(writer(P.STOCK_RECEIVE))]
Issuer = Annotated[WriteContext, Depends(writer(P.STOCK_ISSUE))]
IssuePlanner = Annotated[Actor, Depends(require(P.STOCK_ISSUE))]
AnyStockUser = Annotated[Actor, Depends(require(P.PRODUCTS_READ))]
OptDate = Annotated[date | None, Query()]
OptId = Annotated[uuid.UUID | None, Query()]
OptText = Annotated[str | None, Query(max_length=100)]


@router.get("/warehouses", response_model=list[BriefRef])
def stock_warehouses(db: DbSession, actor: AnyStockUser) -> list[BriefRef]:
    """Active warehouses the user may receive into / issue from (one = chosen automatically)."""
    return [
        BriefRef(id=w.id, code=w.code, name=w.name)
        for w in stock_moves.visible_warehouses(db, actor)
    ]


@router.get("/dealers", response_model=list[BriefRef])
def stock_dealers(
    db: DbSession, _: Annotated[Actor, Depends(require(P.STOCK_RECEIVE))]
) -> list[BriefRef]:
    """Active dealers to receive stock from (names only; prices need dealer access)."""
    return stock_moves.active_dealers(db)


@router.post("/receipts", response_model=StockReceiptOut, status_code=status.HTTP_201_CREATED)
def create_receipt(body: StockReceiptCreate, w: Receiver) -> Response:
    """Stock In: receive stock into a NEW batch. One transaction; retrying with the same
    Idempotency-Key returns the original receipt instead of receiving twice."""
    return w.run(201, lambda: stock_moves.stock_in(w, body))


@router.get("/receipts", response_model=Page[StockReceiptOut])
def list_receipts(
    db: DbSession, actor: StockReader, params: Listing, product_id: OptId = None,
    supplier_id: OptId = None, po_id: OptId = None, date_from: OptDate = None,
    date_to: OptDate = None,
) -> Page[StockReceiptOut]:  # fmt: skip
    """Receiving history, newest first."""
    return stock_moves.list_receipts(
        db, actor, q=params.q, product_id=product_id, supplier_id=supplier_id, po_id=po_id,
        date_from=date_from, date_to=date_to, page=params.page, page_size=params.page_size,
    )  # fmt: skip


@router.get("/receipts/purchase-orders", response_model=list[ReceivablePOLine])
def receivable_purchase_orders(
    db: DbSession, actor: Annotated[Actor, Depends(require(P.STOCK_RECEIVE, P.PO_READ))],
    product_id: Annotated[uuid.UUID, Query()], supplier_id: OptId = None,
) -> list[ReceivablePOLine]:  # fmt: skip
    """Approved purchase orders that order this product (to link a Stock In to)."""
    return stock_moves.receivable_po_lines(
        db, actor, product_id=product_id, supplier_id=supplier_id
    )


@router.get("/receipts/{receipt_id}", response_model=StockReceiptOut)
def get_receipt(receipt_id: uuid.UUID, db: DbSession, actor: StockReader) -> StockReceiptOut:
    return stock_moves.get_receipt(db, actor, receipt_id)


@router.get("/issues/preview", response_model=IssuePreview)
def preview_issue(
    db: DbSession, actor: IssuePlanner, product_id: Annotated[uuid.UUID, Query()],
    quantity: Annotated[int, Query(ge=1, le=10_000_000)], warehouse_id: OptId = None,
) -> IssuePreview:  # fmt: skip
    """Which batches a Stock Out would use, oldest first (FIFO). Read-only."""
    return stock_moves.preview_issue(
        db, actor, product_id=product_id, warehouse_id=warehouse_id, quantity=quantity
    )


@router.post("/issues", response_model=StockIssueOut, status_code=status.HTTP_201_CREATED)
def create_issue(body: StockIssueCreate, w: Issuer) -> Response:
    """Stock Out: issue first in, first out. All or nothing; never more than is available.
    Retrying with the same Idempotency-Key returns the original issue."""
    return w.run(201, lambda: stock_moves.stock_out(w, body))


@router.get("/issues", response_model=Page[StockIssueOut])
def list_issues(
    db: DbSession, actor: StockReader, params: Listing, product_id: OptId = None,
    reason: Annotated[IssueReason | None, Query()] = None, date_from: OptDate = None,
    date_to: OptDate = None,
) -> Page[StockIssueOut]:  # fmt: skip
    """Issue history, newest first, with the batches each issue used."""
    return stock_moves.list_issues(
        db, actor, q=params.q, product_id=product_id, reason=reason, date_from=date_from,
        date_to=date_to, page=params.page, page_size=params.page_size,
    )  # fmt: skip


@router.get("/issues/{issue_id}", response_model=StockIssueOut)
def get_issue(issue_id: uuid.UUID, db: DbSession, actor: StockReader) -> StockIssueOut:
    return stock_moves.get_issue(db, actor, issue_id)


@router.get("/movements", response_model=Page[MovementOut])
def list_movements(
    db: DbSession, actor: StockReader, params: Listing, product_id: OptId = None,
    movement_type: Annotated[str | None, Query(max_length=30, pattern=r"^[A-Z_]+$")] = None,
    batch_id: OptId = None, batch: OptText = None, reference: OptText = None,
    actor_id: OptId = None, date_from: OptDate = None, date_to: OptDate = None,
) -> Page[MovementOut]:  # fmt: skip
    """The stock ledger, newest first. Every row is permanent (append-only)."""
    return stock_moves.list_movements(
        db, actor, product_id=product_id, movement_type=movement_type, batch_id=batch_id,
        batch=batch, reference=reference, actor_id=actor_id, date_from=date_from,
        date_to=date_to, page=params.page, page_size=params.page_size,
    )  # fmt: skip


@router.get("/movements/actors", response_model=list[ActorRef])
def movement_actors(db: DbSession, actor: StockReader) -> list[ActorRef]:
    """People who have moved stock (for the history's user filter)."""
    return stock_moves.movement_actors(db, actor)


@router.get("/batches", response_model=Page[BatchOut])
def list_batches(
    db: DbSession, actor: StockReader, params: Listing, product_id: OptId = None,
    supplier_id: OptId = None,
    stock: Annotated[Literal["in_stock", "empty", "all"], Query()] = "all",
) -> Page[BatchOut]:  # fmt: skip
    """Batches in FIFO order (oldest received first) with received / issued / remaining."""
    return stock_moves.list_batches(
        db, actor, q=params.q, product_id=product_id, supplier_id=supplier_id, stock=stock,
        page=params.page, page_size=params.page_size,
    )  # fmt: skip


@router.get("/batches/{batch_id}", response_model=BatchDetail)
def get_batch(batch_id: uuid.UUID, db: DbSession, actor: StockReader) -> BatchDetail:
    """One batch with its complete ledger history."""
    return stock_moves.get_batch(db, actor, batch_id)


# ------------------------------------------------------------------ alerts (Phase 5)

AlertReader = Annotated[Actor, Depends(require(P.ALERTS_READ))]
AlertRefresher = Annotated[WriteContext, Depends(writer(P.ALERTS_READ))]


@router.get("/alerts", response_model=Page[LowStockAlertOut])
def list_low_stock_alerts(
    db: DbSession, _: AlertReader, params: Listing,
    status_: Annotated[Literal["active", "resolved"], Query(alias="status")] = "active",
    product_id: OptId = None,
) -> Page[LowStockAlertOut]:  # fmt: skip
    """Low-stock alerts: active (open) or resolved."""
    return low_stock.list_alerts(
        db, status=status_, q=params.q, product_id=product_id, page=params.page,
        page_size=params.page_size,
    )  # fmt: skip


@router.post("/alerts/refresh", response_model=AlertRefreshOut)
def refresh_low_stock_alerts(w: AlertRefresher) -> Response:
    """Re-check every product against its minimum stock level: raises missing alerts and
    resolves those whose stock was replenished. Never creates duplicates."""
    return w.run(200, lambda: low_stock.refresh(w))


@router.get("/reorder-suggestions", response_model=list[ReorderSuggestion])
def reorder_suggestions(db: DbSession, actor: AlertReader) -> list[ReorderSuggestion]:
    """Products at or below their minimum stock with a suggested reorder quantity. Read-only:
    purchase orders are created only by the user in the Purchase Orders module."""
    return low_stock.reorder_suggestions(db, actor)


# ------------------------------------------------------------------ analytics (Phase 6)


@router.get("/analytics/movements", response_model=MovementTrends)
def movement_trends(
    db: DbSession, actor: Dash,
    granularity: Annotated[Literal["day", "week", "month"], Query()] = "day",
    date_from: OptDate = None, date_to: OptDate = None, product_id: OptId = None,
    warehouse_id: OptId = None,
) -> MovementTrends:  # fmt: skip
    """Stock In, Stock Out and net movement per period (default: the last 30 days), and the
    products that moved most. From the stock ledger; read-only."""
    return stock_insight.movement_trends(
        db, actor, granularity=granularity, date_from=date_from, date_to=date_to,
        product_id=product_id, warehouse_id=warehouse_id,
    )  # fmt: skip


@router.get("/analytics/inventory", response_model=StockInventoryAnalytics)
def inventory_analytics(
    db: DbSession, actor: Dash, warehouse_id: OptId = None
) -> StockInventoryAnalytics:
    """Snapshot: stock by product, batch aging, valuation (values need analytics access) and
    stock-status counts. Read-only."""
    return stock_insight.inventory_analytics(db, actor, warehouse_id=warehouse_id)
