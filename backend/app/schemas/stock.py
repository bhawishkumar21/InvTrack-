"""Schemas for the simplified stock system (dashboard, stock in/out, dealer prices).

Quantities are whole numbers in the product's own unit (`Product.unit`). In the database they
live in the ledger's integer quantity column (`crates` / `crates_delta`), see services/stock_simple.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from app.schemas.common import OptText, ORMModel, StrictCreate, _blank_to_none, _max_chars
from app.schemas.master import ProductOut


class LowStockProduct(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    unit: str
    available: int
    min_stock_level: int
    reorder_qty: int


class StockActivity(BaseModel):
    id: uuid.UUID
    occurred_at: datetime
    movement_type: str
    product_id: uuid.UUID
    product_name: str
    sku: str
    unit: str
    batch_code: str
    #: Signed: positive = stock added, negative = stock removed.
    quantity: int
    balance_after: int
    actor_name: str | None


class PendingPurchaseOrder(BaseModel):
    id: uuid.UUID
    po_number: str
    supplier_name: str
    status: str
    order_date: date


class RecentStockDoc(BaseModel):
    """A recent Stock In receipt or Stock Out issue (dashboard)."""

    id: uuid.UUID
    number: str
    performed_at: datetime
    product_id: uuid.UUID
    product_name: str
    sku: str
    unit: str
    quantity: int
    #: Dealer name (Stock In) or the issue reason code (Stock Out).
    detail: str | None
    actor_name: str | None


class StockDashboard(BaseModel):
    total_products: int
    total_stock_quantity: int
    low_stock_count: int
    low_stock: list[LowStockProduct]
    pending_po_count: int
    pending_purchase_orders: list[PendingPurchaseOrder]
    recent_activity: list[StockActivity]
    #: Phase 5: open low-stock alerts, and the latest receipts / issues.
    active_alert_count: int = 0
    recent_stock_in: list[RecentStockDoc] = []
    recent_stock_out: list[RecentStockDoc] = []
    #: Phase 6 KPIs (services/stock_insight). Stock figures are a snapshot over ALL products
    #: with stock; `total_stock_quantity` above is kept for compatibility (active products only).
    on_hand_quantity: int = 0
    available_quantity: int = 0
    #: Active products with nothing available.
    out_of_stock_count: int = 0
    #: Batches with stock on hand.
    active_batches: int = 0
    #: Value of priced stock (None without analytics access); see `unpriced_quantity`.
    stock_value: Decimal | None = None
    unpriced_quantity: int = 0
    #: Flows over the last `period_days` business days (today included).
    period_days: int = 30
    period_from: date | None = None
    stock_in_quantity: int = 0
    stock_in_count: int = 0
    stock_out_quantity: int = 0
    stock_out_count: int = 0
    movement_count: int = 0


# ------------------------------------------------------------------ dealer prices (Phase 3)

#: A purchase price per unit: more than 0, at most 2 decimals.
Price = Field(gt=0, le=Decimal("999999999999.99"), max_digits=14, decimal_places=2)


class PriceDealer(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    is_active: bool


class PriceProduct(ORMModel):
    id: uuid.UUID
    sku: str
    name: str
    unit: str
    is_active: bool


class SupplierPriceCreate(StrictCreate):
    supplier_id: uuid.UUID
    product_id: uuid.UUID
    unit_price: Decimal = Price
    notes: OptText = None


class SupplierPriceOut(ORMModel):
    """One recorded price (a row of the price history)."""

    id: uuid.UUID
    supplier: PriceDealer
    product: PriceProduct
    unit_price: Decimal
    recorded_at: datetime
    recorded_by_name: str | None = None
    notes: str | None


class CurrentPriceOut(BaseModel):
    """A dealer's latest recorded price for a product, compared with the other dealers."""

    supplier: PriceDealer
    product: PriceProduct
    unit_price: Decimal
    recorded_at: datetime
    #: The price recorded before the latest one (None if there is only one).
    previous_price: Decimal | None
    #: unit_price - previous_price (None if there is no previous price).
    change: Decimal | None
    #: Cheapest latest price for this product among ACTIVE dealers.
    is_lowest: bool
    #: unit_price - lowest latest price for this product among active dealers.
    above_lowest: Decimal | None
    #: How many prices have been recorded for this dealer and product.
    price_count: int


# ------------------------------------------------------------------ price review (Phase 7)

#: OK: the latest price is at or below the last accepted price. INCREASE_PENDING: an increase
#: nobody has decided on yet. INCREASE_REJECTED: the current increase was rejected.
#: NO_PRICE: no price recorded for this dealer and product.
PriceReviewStatus = Literal["OK", "INCREASE_PENDING", "INCREASE_REJECTED", "NO_PRICE"]


class PriceRef(BaseModel):
    """One recorded dealer price (a supplier_prices row)."""

    id: uuid.UUID
    unit_price: Decimal
    recorded_at: datetime


class PriceDecisionOut(BaseModel):
    id: uuid.UUID
    supplier_price_id: uuid.UUID
    baseline_price_id: uuid.UUID
    supplier: PriceDealer
    product: PriceProduct
    baseline_price: Decimal
    new_price: Decimal
    decision: Literal["ACCEPTED", "REJECTED"]
    note: str | None
    decided_by_name: str | None
    decided_at: datetime


class PriceDecisionCreate(StrictCreate):
    #: The price-change event being decided: `event.id` from the price review.
    supplier_price_id: uuid.UUID
    decision: Literal["ACCEPTED", "REJECTED"]
    note: OptText = None


class PriceAlternative(BaseModel):
    """Another ACTIVE dealer with a recorded price for the same product."""

    supplier: PriceDealer
    latest: PriceRef
    #: latest - the reviewed dealer's latest price (negative = cheaper).
    difference: Decimal | None
    is_lowest: bool
    #: This dealer's own review status (a rejected price is never pre-filled automatically).
    review_status: PriceReviewStatus


class PriceReviewOut(BaseModel):
    """A dealer's latest price for a product compared with its last ACCEPTED price."""

    product: PriceProduct
    #: Whether a recorded dealer price may be pre-filled on a purchase order line: only for
    #: products counted in whole units (Stock In / Stock Out products). Weighed products: never.
    prefill_allowed: bool
    #: The product's configured preferred dealer (may be inactive), or None.
    preferred_dealer: PriceDealer | None
    #: The dealer reviewed: the one asked for, else the active preferred dealer, else the
    #: cheapest active dealer (None when there is none).
    dealer: PriceDealer | None
    dealer_source: Literal["REQUESTED", "PREFERRED", "CHEAPEST"] | None
    status: PriceReviewStatus
    latest: PriceRef | None
    #: The last accepted price (the first price, a price at or below it, or an accepted increase).
    baseline: PriceRef | None
    #: The price-change event to decide on (first row of the current price level).
    event: PriceRef | None
    increase: Decimal | None
    increase_percent: Decimal | None
    #: The decision on the current event, if any.
    decision: PriceDecisionOut | None
    #: Whether this user may accept / reject here (preferred dealer, increase pending, rights).
    can_decide: bool
    alternatives: list[PriceAlternative]


# ------------------------------------------------------------------ product lookup (Phase 4)


class ProductLookup(BaseModel):
    """The product a scanned or typed code belongs to, with its current stock."""

    product: ProductOut
    #: Which field the code matched: the product's barcode or its product code.
    matched_by: Literal["barcode", "code"]
    #: Usable quantity (on hand minus reserved, excluding quarantined stock); same figure as
    #: the dashboard. 0 when the product has never been received.
    current_stock: int
    #: Inactive products are found (so a scan never looks "unknown"), but must not be used
    #: in stock operations.
    available_for_operations: bool


class ProductStock(BaseModel):
    """Current stock of one product (shown on the product details page)."""

    product_id: uuid.UUID
    #: Same figure as ProductLookup.current_stock and the dashboard.
    current_stock: int
    available_for_operations: bool


# ------------------------------------------------------------------ Stock In / Out (Phase 5)

#: Whole quantity in the product's unit: at least 1.
Quantity = Field(gt=0, le=10_000_000)
Ref80 = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(_max_chars(80))]
Lot = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(_max_chars(64))]


class BriefRef(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class StockProductRef(BaseModel):
    id: uuid.UUID
    sku: str
    name: str
    unit: str


class StockReceiptCreate(StrictCreate):
    product_id: uuid.UUID
    supplier_id: uuid.UUID
    #: Omit when the user can see only one active warehouse.
    warehouse_id: uuid.UUID | None = None
    #: Omit to use the warehouse's default storage bin.
    location_id: uuid.UUID | None = None
    quantity: int = Quantity
    unit_cost: Decimal = Price
    received_date: date
    po_id: uuid.UUID | None = None
    lot_number: Lot = None
    manufacturing_date: date | None = None
    expiry_date: date | None = None
    reference: Ref80 = None
    notes: OptText = None


class StockReceiptOut(BaseModel):
    id: uuid.UUID
    receipt_number: str
    batch_id: uuid.UUID
    batch_code: str
    product: StockProductRef
    supplier: BriefRef
    warehouse: BriefRef
    location_code: str
    purchase_order: BriefRef | None
    quantity: int
    unit_cost: Decimal
    total_cost: Decimal
    received_date: date
    lot_number: str | None
    manufacturing_date: date | None
    expiry_date: date | None
    reference: str | None
    notes: str | None
    #: What is still left of this receipt's batch (all bins).
    batch_remaining: int
    performed_by_name: str | None
    performed_at: datetime


IssueReason = Literal["GENERAL", "INTERNAL_USE", "DAMAGED", "EXPIRED", "OTHER"]


class StockIssueCreate(StrictCreate):
    product_id: uuid.UUID
    warehouse_id: uuid.UUID | None = None
    quantity: int = Quantity
    reason: IssueReason
    reference: Ref80 = None
    notes: OptText = None


class IssueSlice(BaseModel):
    """Quantity taken (or to be taken) from one batch at one bin."""

    batch_id: uuid.UUID
    batch_code: str
    location_code: str
    received_date: date
    expiry_date: date | None
    is_expired: bool
    unit_cost: Decimal | None
    #: Issuable before this issue.
    available_before: int
    quantity: int
    #: Left in this batch and bin afterwards.
    remaining_after: int


class IssuePreview(BaseModel):
    product: StockProductRef
    warehouse: BriefRef
    requested: int
    available: int
    sufficient: bool
    #: The batches FIFO would use, oldest first (as far as stock goes).
    slices: list[IssueSlice]
    #: Some of the stock that would be issued has passed its expiry date.
    uses_expired_stock: bool


class StockIssueOut(BaseModel):
    id: uuid.UUID
    issue_number: str
    product: StockProductRef
    warehouse: BriefRef
    quantity: int
    reason: str
    reference: str | None
    notes: str | None
    lines: list[IssueSlice]
    performed_by_name: str | None
    performed_at: datetime


class MovementOut(BaseModel):
    """A row of the stock ledger, with its document."""

    id: uuid.UUID
    occurred_at: datetime
    movement_type: str
    product: StockProductRef
    batch_id: uuid.UUID
    batch_code: str
    warehouse_code: str
    location_code: str
    #: Signed: positive = stock added, negative = stock removed.
    quantity: int
    #: Balance of this batch at this bin after the movement.
    balance_after: int
    unit_cost: Decimal | None
    reference_type: str
    reference_id: uuid.UUID
    #: Receipt / issue number for Stock In / Out (None for other movement types).
    document_number: str | None
    reason: str | None
    #: The receipt's delivery reference or the issue's reference.
    document_reference: str | None
    notes: str | None
    actor_id: uuid.UUID
    actor_name: str | None


class BatchOut(BaseModel):
    id: uuid.UUID
    batch_code: str
    product: StockProductRef
    supplier: BriefRef
    warehouse: BriefRef
    received_date: date
    received_at: datetime
    unit_cost: Decimal | None
    lot_number: str | None
    manufacturing_date: date | None
    expiry_date: date | None
    is_expired: bool
    received_quantity: int
    issued_quantity: int
    #: On hand now (all bins).
    remaining: int
    #: Of which reserved for sales orders (earlier workflow) or quarantined.
    unavailable: int
    receipt_id: uuid.UUID | None
    receipt_number: str | None
    purchase_order: BriefRef | None
    #: FIFO position among this product's batches that still have stock (1 = issued next).
    fifo_rank: int | None


class BatchDetail(BatchOut):
    movements: list[MovementOut]


class ActorRef(BaseModel):
    id: uuid.UUID
    name: str


class ReceivablePOLine(BaseModel):
    """An approved purchase order line for the product (Stock In may link to it)."""

    po_id: uuid.UUID
    po_number: str
    status: str
    order_date: date
    supplier: BriefRef
    warehouse: BriefRef
    po_item_id: uuid.UUID
    ordered: int | None
    unit_price: Decimal | None
    #: Already received against this line through Stock In.
    received_by_stock_in: int


# ------------------------------------------------------------------ low-stock alerts (Phase 5)


class LowStockAlertOut(BaseModel):
    id: uuid.UUID
    #: ACTIVE / ACKNOWLEDGED (open) or RESOLVED / DISMISSED.
    status: str
    severity: str
    title: str
    description: str
    product: StockProductRef
    product_active: bool
    #: Current figures (live), not the ones at the time of the alert.
    current_stock: int
    min_stock_level: int
    reorder_qty: int
    #: Figures when the alert was last confirmed by a check.
    available_at_alert: int | None
    generated_at: datetime
    last_checked_at: datetime
    resolved_at: datetime | None
    resolution: str | None
    resolution_note: str | None


class AlertRefreshOut(BaseModel):
    raised: int
    updated: int
    resolved: int
    active: int


class ReorderSuggestion(BaseModel):
    product: StockProductRef
    current_stock: int
    min_stock_level: int
    suggested_qty: int
    #: How far below (or at) the minimum: min_stock_level - current_stock.
    shortfall: int
    #: Cheapest latest price among active dealers (None without price access or prices).
    preferred_dealer: BriefRef | None
    preferred_price: Decimal | None
    last_purchase_cost: Decimal | None
    last_purchase_date: date | None
    last_dealer: BriefRef | None
    #: Purchase orders for this product not yet received or closed (avoid ordering twice).
    open_po_count: int
    alert_id: uuid.UUID | None
    #: suggested_qty x preferred_price; None when there is no current dealer price.
    estimated_amount: Decimal | None = None
    #: PRICED (a current dealer price exists), NO_PRICE, or HIDDEN (no dealer-price access).
    price_status: Literal["PRICED", "NO_PRICE", "HIDDEN"] = "NO_PRICE"
    #: Phase 7. Where `preferred_dealer` comes from: the product's configured dealer (PREFERRED)
    #: or, when none is configured or it is inactive, the cheapest active dealer (CHEAPEST).
    dealer_source: Literal["PREFERRED", "CHEAPEST"] | None = None
    #: The configured preferred dealer, even when inactive (then a cheaper fallback is shown).
    configured_dealer: BriefRef | None = None
    configured_dealer_active: bool | None = None
    #: The recorded price row behind `preferred_price` (the PO line's reference price).
    price_id: uuid.UUID | None = None
    #: Review of the configured preferred dealer's latest price (None for a CHEAPEST fallback).
    review_status: PriceReviewStatus | None = None
    baseline_price: Decimal | None = None
    price_increase: Decimal | None = None
    #: False for weighed products: their dealer price is never pre-filled on an order.
    prefill_price_allowed: bool = False


# ------------------------------------------------------------------ analytics (Phase 6)


class MovementTrendPoint(BaseModel):
    period_start: date
    #: Quantities (product units) received by Stock In / issued by Stock Out.
    stock_in: int
    stock_out: int
    #: Movements of the earlier warehouse workflow (never counted as Stock In / Out).
    other_in: int
    other_out: int
    net: int
    #: Documents: Stock In receipts and Stock Out issues (an issue using 3 batches counts once).
    receipts: int
    issues: int


class ProductMovement(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    unit: str
    stock_in: int
    stock_out: int
    #: All ledger movements of the product in the window.
    net: int


class MovementTrends(BaseModel):
    generated_at: datetime
    date_from: date
    date_to: date
    granularity: str
    points: list[MovementTrendPoint]
    totals: MovementTrendPoint
    by_product: list[ProductMovement]
    has_other_movements: bool


class ProductStockRow(BaseModel):
    product_id: uuid.UUID
    sku: str
    name: str
    unit: str
    on_hand: int
    available: int
    batches: int
    value: Decimal | None
    min_stock_level: int
    #: OK / LOW / OUT / NO_MINIMUM (see stock_insight.stock_status).
    status: str
    is_active: bool


class AgingBand(BaseModel):
    band: str
    quantity: int
    batches: int
    value: Decimal | None


class StockValuation(BaseModel):
    #: False without analytics access: value fields are then None.
    visible: bool
    basis: str
    value: Decimal | None
    on_hand: int
    priced_quantity: int
    unpriced_quantity: int
    unpriced_batches: int
    coverage_pct: Decimal | None
    complete: bool
    warning: str | None


class StockStatusCounts(BaseModel):
    """Active products by stock status."""

    ok: int
    low: int
    out: int
    no_minimum: int


class StockInventoryAnalytics(BaseModel):
    generated_at: datetime
    business_date: date
    on_hand: int
    available: int
    active_batches: int
    products_in_stock: int
    by_product: list[ProductStockRow]
    aging: list[AgingBand]
    valuation: StockValuation
    status_counts: StockStatusCounts
