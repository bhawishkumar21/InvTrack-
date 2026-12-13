"""Dashboard, analytics, alerts and reports (Phase 6)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.schemas.common import Ref
from app.schemas.procurement import GradeRef, ProductRef, UserRef


def _strip(v: object) -> object:
    return v.strip() if isinstance(v, str) else v


Reason = Annotated[str, BeforeValidator(_strip), Field(min_length=3, max_length=2000)]


class Qty(BaseModel):
    crates: int
    kg: Decimal


class Period(BaseModel):
    date_from: date
    date_to: date


# ======================================================================== dashboard


class StockKpis(BaseModel):
    """Independent buckets; never summed. Physical saleable = available + reserved."""

    saleable: Qty  # accepted, in bins, actual best-before not passed (incl. reserved)
    reserved: Qty
    available: Qty
    expired: Qty  # actual best-before passed: never saleable
    quarantine: Qty
    pending_putaway: Qty
    pending_quarantine: Qty
    pending_inspection: Qty
    in_transit: Qty


class BatchKpis(BaseModel):
    active: int  # batches with stock on hand
    expiring_soon: int  # effective expiry within the EXPIRING rule window
    expiring_window_days: int
    expired: int  # actual best-before passed
    estimate_passed: int  # no actual date; calculated estimate passed (labelled)


class DocKpis(BaseModel):
    active_purchase_orders: int
    pending_grns: int
    active_sales_orders: int
    pending_reservations: int
    reserved_qty: Qty
    pending_dispatches: int
    picked_not_dispatched: Qty


class FlowKpis(BaseModel):
    period: Period
    put_away: Qty
    dispatched: Qty
    wastage: Qty


class DashboardSummary(BaseModel):
    generated_at: datetime
    business_date: date
    stock: StockKpis
    batches: BatchKpis
    documents: DocKpis
    flows: FlowKpis
    alerts_open: dict[str, int]
    alerts_last_evaluated_at: datetime | None


class DistRow(BaseModel):
    key: str
    label: str
    sub_label: str | None = None
    saleable: Qty
    reserved: Qty
    expired: Qty
    quarantine: Qty
    batches: int


class Distribution(BaseModel):
    generated_at: datetime
    by_product: list[DistRow]
    by_grade: list[DistRow]
    by_warehouse: list[DistRow]
    by_location: list[DistRow]


class MovementPoint(BaseModel):
    period_start: date
    received: Qty  # verified on GRNs (goods arrived; may not be stock yet)
    put_away: Qty  # PUTAWAY + QUARANTINE_PLACEMENT ledger rows (stock-in)
    transferred: Qty  # internal: TRANSFER_OUT quantity only (never in/out of the company)
    adjusted_in: Qty  # ADJUSTMENT_INCREASE + RECONCILIATION_INCREASE
    adjusted_out: Qty  # ADJUSTMENT_DECREASE + RECONCILIATION_DECREASE (positive numbers)
    wastage: Qty
    dispatched: Qty


class MovementAnalytics(BaseModel):
    generated_at: datetime
    period: Period
    granularity: Literal["day", "week", "month"]
    points: list[MovementPoint]
    totals: MovementPoint


class AgingBucket(BaseModel):
    bucket: Literal["0-3", "4-7", "8-14", "15-30", "30+"]
    saleable: Qty
    expired: Qty
    quarantine: Qty
    batches: int


class Aging(BaseModel):
    generated_at: datetime
    business_date: date
    basis: str
    buckets: list[AgingBucket]


ExpiryClass = Literal[
    "EXPIRED", "ESTIMATE_PASSED", "WITHIN_1", "WITHIN_3", "WITHIN_7", "WITHIN_15", "SAFE", "NO_DATE"
]


class ExpiryClassTotal(BaseModel):
    expiry_class: ExpiryClass
    batches: int
    on_hand: Qty


class ExpiryRow(BaseModel):
    batch_id: uuid.UUID
    batch_code: str
    product: ProductRef
    #: None for batches received through simplified Stock In (no grading).
    grade: GradeRef | None = None
    warehouse: Ref
    expiry_class: ExpiryClass
    basis: Literal["BEST_BEFORE", "ESTIMATED_EXPIRY", "NONE"]
    expiry_date: date | None
    days_left: int | None
    received_date: date
    on_hand: Qty
    reserved: Qty


class ExpiryMonitor(BaseModel):
    generated_at: datetime
    business_date: date
    classes: list[ExpiryClassTotal]
    rows: list[ExpiryRow]
    total: int
    page: int
    page_size: int


class ValuationRow(BaseModel):
    key: str
    label: str
    value: Decimal
    on_hand: Qty
    priced: Qty


class Valuation(BaseModel):
    generated_at: datetime
    basis: str
    currency_note: str
    value: Decimal
    on_hand: Qty
    priced: Qty
    coverage_kg_pct: Decimal | None
    coverage_crates_pct: Decimal | None
    unpriced_batches: int
    complete: bool
    warning: str | None
    by_product: list[ValuationRow]
    by_warehouse: list[ValuationRow]


# ======================================================================== alerts

AlertType = Literal[
    "EXPIRING",
    "EXPIRED",
    "LOW_STOCK",
    "OVERSTOCK",
    "HIGH_WASTAGE",
    "PENDING_QC",
    "PENDING_PUTAWAY",
    "DELAYED_PO",
    "PENDING_GRN_VERIFICATION",
    "SO_DELAYED",
    "PICKING_EXCEPTION",
    "PENDING_DISPATCH",
]
Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
AlertStatus = Literal["ACTIVE", "ACKNOWLEDGED", "RESOLVED", "DISMISSED"]


class AlertEventOut(BaseModel):
    id: uuid.UUID
    event: str
    actor: UserRef | None
    at: datetime
    note: str | None


class AlertOut(BaseModel):
    id: uuid.UUID
    alert_type: AlertType
    severity: Severity
    title: str
    description: str
    entity_type: str
    entity_id: uuid.UUID
    entity_label: str | None
    #: Frontend route of the related record, when there is one.
    entity_path: str | None
    warehouse: Ref | None
    product: Ref | None
    status: AlertStatus
    details: dict[str, Any]
    first_seen_at: datetime
    last_seen_at: datetime
    occurrences: int
    condition_cleared_at: datetime | None
    acknowledged_by: UserRef | None
    acknowledged_at: datetime | None
    resolved_by: UserRef | None
    resolved_at: datetime | None
    resolution: Literal["MANUAL", "AUTO"] | None
    resolution_note: str | None
    dismissed_by: UserRef | None
    dismissed_at: datetime | None
    dismiss_reason: str | None
    history: list[AlertEventOut] = []
    actions: list[str] = []


class EvaluateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: true: run only if the last evaluation is older than the configured interval.
    only_if_stale: bool = True


class EvaluationOut(BaseModel):
    ran: bool
    started_at: datetime | None
    finished_at: datetime | None
    raised: int
    updated: int
    resolved: int
    last_evaluated_at: datetime | None


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[str | None, Field(max_length=2000)] = None


class AlertRuleOut(BaseModel):
    id: uuid.UUID
    rule_type: AlertType
    warehouse: Ref | None
    product: Ref | None
    threshold_kg: Decimal | None
    threshold_crates: int | None
    threshold_pct: Decimal | None
    threshold_days: int | None
    threshold_hours: int | None
    severity: Severity
    is_enabled: bool
    description: str | None
    updated_by: UserRef | None
    updated_at: datetime
    version: int
    #: Which threshold fields this rule type uses.
    fields: list[str]


class AlertRuleWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    threshold_kg: Annotated[Decimal | None, Field(ge=0, max_digits=14, decimal_places=3)] = None
    threshold_crates: Annotated[int | None, Field(ge=0, le=10_000_000)] = None
    threshold_pct: Annotated[
        Decimal | None, Field(ge=0, le=100, max_digits=5, decimal_places=2)
    ] = None
    threshold_days: Annotated[int | None, Field(ge=0, le=3650)] = None
    threshold_hours: Annotated[int | None, Field(ge=0, le=87600)] = None
    severity: Severity
    is_enabled: bool = True


class AlertRuleCreate(AlertRuleWrite):
    """A warehouse- and/or product-specific override of a rule type."""

    rule_type: AlertType
    warehouse_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None


class AlertRuleUpdate(AlertRuleWrite):
    version: int | None = Field(default=None, ge=1)


# ======================================================================== reports


class ReportColumn(BaseModel):
    key: str
    label: str
    kind: Literal["text", "int", "kg", "money", "date", "datetime", "pct"]
    sortable: bool = False


class ReportInfo(BaseModel):
    key: str
    title: str
    description: str
    filters: list[str]
    date_basis: str | None


class ReportResult(BaseModel):
    key: str
    title: str
    generated_at: datetime
    columns: list[ReportColumn]
    rows: list[dict[str, Any]]
    totals: dict[str, Any]
    total: int
    page: int
    page_size: int
    filters: dict[str, Any]
