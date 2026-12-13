"""Request / response models for stock control (Phase 4)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.schemas.common import OptText, Ref
from app.schemas.inventory import Kg, LocationRef, MovementRow
from app.schemas.procurement import GradeRef, ProductRef, UserRef


def _strip(v: object) -> object:
    return v.strip() if isinstance(v, str) else v


Crates = Annotated[int, Field(ge=0, le=1_000_000)]
SignedCrates = Annotated[int, Field(ge=-1_000_000, le=1_000_000)]
SignedKg = Annotated[
    Decimal, Field(ge=-999_999_999, le=999_999_999, max_digits=12, decimal_places=3)
]
Reason = Annotated[str, BeforeValidator(_strip), Field(min_length=3, max_length=2000)]

TransferStatus = Literal[
    "DRAFT", "PENDING_APPROVAL", "APPROVED", "IN_TRANSIT", "COMPLETED", "REJECTED", "CANCELLED"
]
DocStatus = Literal["DRAFT", "PENDING_APPROVAL", "APPROVED", "REJECTED", "APPLIED", "CANCELLED"]
AdjustmentType = Literal["QUANTITY_CORRECTION", "PHYSICAL_COUNT", "DATA_ENTRY", "OTHER"]
WastageReason = Literal[
    "SPOILAGE", "PHYSICAL_DAMAGE", "HANDLING_LOSS", "QUALITY_DETERIORATION", "OTHER"
]
CountStatus = Literal["OPEN", "SUBMITTED", "APPROVED", "CANCELLED"]


class BatchBrief(BaseModel):
    id: uuid.UUID
    batch_code: str
    product: ProductRef
    #: None for batches received through simplified Stock In (no grading).
    grade: GradeRef | None = None
    is_quarantine: bool
    estimated_expiry_date: date | None
    #: Which units this batch tracks (the other must stay zero).
    tracks_crates: bool
    tracks_kg: bool


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Reason


# ======================================================================== transfers


class TransferWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: uuid.UUID
    source_location_id: uuid.UUID
    dest_location_id: uuid.UUID
    crates: Crates = 0
    kg: Kg = Decimal("0")
    reason: Reason
    notes: OptText = None


class TransferCreate(TransferWrite):
    #: Submit for approval straight away (otherwise saved as DRAFT).
    submit: bool = False


class TransferUpdate(TransferWrite):
    version: int | None = Field(default=None, ge=1)


class TransferOut(BaseModel):
    id: uuid.UUID
    transfer_number: str
    status: TransferStatus
    #: SAME_WAREHOUSE: completes in one step. INTER_WAREHOUSE: dispatch, then receive.
    kind: Literal["SAME_WAREHOUSE", "INTER_WAREHOUSE"]
    batch: BatchBrief
    source_warehouse: Ref
    source_location: LocationRef
    dest_warehouse: Ref
    dest_location: LocationRef
    crates: int
    kg: Decimal
    reason: str
    notes: str | None
    requested_by: UserRef | None
    created_at: datetime
    submitted_at: datetime | None
    approved_by: UserRef | None
    approved_at: datetime | None
    rejected_by: UserRef | None
    rejected_at: datetime | None
    rejection_reason: str | None
    dispatched_by: UserRef | None
    dispatched_at: datetime | None
    completed_by: UserRef | None
    completed_at: datetime | None
    cancelled_by: UserRef | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    out_movement_id: uuid.UUID | None
    in_movement_id: uuid.UUID | None
    version: int
    #: Ledger rows posted by this transfer (detail view only).
    movements: list[MovementRow] = []
    actions: list[str] = []


# ======================================================================== adjustments


class AdjustmentWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: uuid.UUID
    location_id: uuid.UUID
    adjustment_type: AdjustmentType = "QUANTITY_CORRECTION"
    #: Signed: positive adds stock, negative removes it. Crates and kg are independent.
    crates_delta: SignedCrates = 0
    kg_delta: SignedKg = Decimal("0")
    reason: Reason
    notes: OptText = None


class AdjustmentCreate(AdjustmentWrite):
    submit: bool = False


class AdjustmentUpdate(AdjustmentWrite):
    version: int | None = Field(default=None, ge=1)


class BalanceSnapshot(BaseModel):
    crates: int | None
    kg: Decimal | None


class AdjustmentOut(BaseModel):
    id: uuid.UUID
    adjustment_number: str
    status: DocStatus
    adjustment_type: AdjustmentType
    batch: BatchBrief
    warehouse: Ref
    location: LocationRef
    crates_delta: int
    kg_delta: Decimal
    reason: str
    notes: str | None
    #: Count reconciliations: the system quantity the variance was measured against.
    expected: BalanceSnapshot | None
    stock_count_id: uuid.UUID | None
    stock_count_number: str | None
    #: Live balance now (before application) — for the approver.
    current_crates: int
    current_kg: Decimal
    balance_before: BalanceSnapshot | None
    balance_after: BalanceSnapshot | None
    requested_by: UserRef | None
    created_at: datetime
    submitted_at: datetime | None
    approved_by: UserRef | None
    approved_at: datetime | None
    rejected_by: UserRef | None
    rejected_at: datetime | None
    rejection_reason: str | None
    applied_by: UserRef | None
    applied_at: datetime | None
    cancelled_by: UserRef | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    movement_id: uuid.UUID | None
    version: int
    movements: list[MovementRow] = []
    actions: list[str] = []


# ======================================================================== wastage


class WastageWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: uuid.UUID
    location_id: uuid.UUID
    crates: Crates = 0
    kg: Kg = Decimal("0")
    reason: WastageReason
    description: Reason
    #: When the loss was found. Defaults to now; cannot be in the future.
    occurred_at: datetime | None = None


class WastageCreate(WastageWrite):
    submit: bool = False


class WastageUpdate(WastageWrite):
    version: int | None = Field(default=None, ge=1)


class WastageOut(BaseModel):
    id: uuid.UUID
    wastage_number: str
    status: DocStatus
    batch: BatchBrief
    warehouse: Ref
    location: LocationRef
    crates: int
    kg: Decimal
    reason: WastageReason
    description: str
    occurred_at: datetime
    current_crates: int
    current_kg: Decimal
    balance_before: BalanceSnapshot | None
    balance_after: BalanceSnapshot | None
    reported_by: UserRef | None
    created_at: datetime
    submitted_at: datetime | None
    approved_by: UserRef | None
    approved_at: datetime | None
    rejected_by: UserRef | None
    rejected_at: datetime | None
    rejection_reason: str | None
    applied_by: UserRef | None
    applied_at: datetime | None
    cancelled_by: UserRef | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    movement_id: uuid.UUID | None
    version: int
    movements: list[MovementRow] = []
    actions: list[str] = []


# ======================================================================== stock counts


class CountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    warehouse_id: uuid.UUID
    #: Optional scope: a zone, rack, bin or quarantine area (children included).
    location_id: uuid.UUID | None = None
    notes: OptText = None


class CountLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: uuid.UUID
    physical_crates: Crates | None = None
    physical_kg: Kg | None = None
    notes: OptText = None


class CountLinesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lines: Annotated[list[CountLineIn], Field(min_length=1, max_length=500)]


class CountApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_notes: OptText = None
    #: Also apply the generated adjustments now (needs adjustments.apply).
    apply: bool = True


class CountLineOut(BaseModel):
    id: uuid.UUID
    line_no: int
    batch: BatchBrief
    location: LocationRef
    system_crates: int
    system_kg: Decimal
    physical_crates: int | None
    physical_kg: Decimal | None
    #: physical - system (None until counted).
    variance_crates: int | None
    variance_kg: Decimal | None
    counted: bool
    counted_by: UserRef | None
    counted_at: datetime | None
    notes: str | None
    adjustment_id: uuid.UUID | None
    adjustment_number: str | None
    adjustment_status: DocStatus | None


class CountTotals(BaseModel):
    lines: int
    counted: int
    with_variance: int
    system_crates: int
    system_kg: Decimal
    physical_crates: int
    physical_kg: Decimal


class CountOut(BaseModel):
    id: uuid.UUID
    count_number: str
    status: CountStatus
    warehouse: Ref
    scope: LocationRef | None
    notes: str | None
    created_by: UserRef | None
    created_at: datetime
    submitted_by: UserRef | None
    submitted_at: datetime | None
    reviewed_by: UserRef | None
    reviewed_at: datetime | None
    review_notes: str | None
    returned_at: datetime | None
    return_reason: str | None
    cancelled_by: UserRef | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    totals: CountTotals
    version: int
    lines: list[CountLineOut] = []
    actions: list[str] = []


# ======================================================================== dashboard


class Bucket(BaseModel):
    crates: int
    kg: Decimal


class DashboardTotals(BaseModel):
    """Independent buckets — never add them together. Company stock = saleable +
    quarantine + in_transit (stock that exists); pending buckets are not stock yet."""

    saleable: Bucket
    quarantine: Bucket
    in_transit: Bucket
    pending_putaway: Bucket
    pending_quarantine: Bucket
    pending_inspection: Bucket
    batches_in_stock: int
    locations_in_use: int


class GroupRow(BaseModel):
    key: uuid.UUID
    label: str
    sub_label: str | None = None
    saleable_crates: int
    saleable_kg: Decimal
    quarantine_crates: int
    quarantine_kg: Decimal
    batches: int


class PendingCounts(BaseModel):
    transfers_pending_approval: int
    transfers_approved: int
    transfers_in_transit: int
    adjustments_pending_approval: int
    adjustments_approved: int
    wastage_pending_approval: int
    wastage_approved: int
    counts_open: int
    counts_submitted: int


class Dashboard(BaseModel):
    totals: DashboardTotals
    by_product: list[GroupRow]
    by_grade: list[GroupRow]
    by_warehouse: list[GroupRow]
    by_zone: list[GroupRow]
    pending: PendingCounts
    wastage_applied_30d: Bucket
    recent_movements: list[MovementRow]


class LocationStock(BaseModel):
    """One location and the stock directly in it or (for zones/racks) below it."""

    location: LocationRef
    warehouse: Ref
    parent_code: str | None
    is_active: bool
    crates: int
    kg: Decimal
    batches: int
    saleable: bool
