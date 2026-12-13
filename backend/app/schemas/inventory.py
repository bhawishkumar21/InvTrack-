import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import OptText, Ref
from app.schemas.procurement import GradeRef, ProductRef, UserRef

Kg = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=3)]
BatchStatus = Literal["PENDING_PUTAWAY", "PARTIALLY_PUT_AWAY", "PUT_AWAY"]


class LocationRef(BaseModel):
    id: uuid.UUID
    full_code: str
    name: str | None
    location_type: str


# ======================================================================== batches


class BatchDates(BaseModel):
    received_date: date
    harvest_date: date | None
    #: ACTUAL best-before supplied by the supplier (not an estimate).
    supplier_best_before: date | None
    #: CALCULATED from configured shelf-life rules. An estimate, not a spoilage prediction.
    estimated_expiry_date: date | None
    shelf_life_value: int | None
    shelf_life_unit: str | None


class BatchQty(BaseModel):
    initial_crates: int | None
    initial_kg: Decimal | None
    #: Accepted but not yet put away (NOT stock).
    unassigned_crates: int
    unassigned_kg: Decimal
    #: Placed in locations (stock). Saleable only if the batch is not quarantine.
    located_crates: int
    located_kg: Decimal
    #: Dispatched on an inter-warehouse transfer, not yet received (in no location).
    in_transit_crates: int = 0
    in_transit_kg: Decimal = Decimal("0")


class BatchListItem(BaseModel):
    id: uuid.UUID
    batch_code: str
    status: BatchStatus
    is_quarantine: bool
    product: ProductRef
    #: None for batches received through simplified Stock In (no grading).
    grade: GradeRef | None = None
    supplier: Ref
    warehouse: Ref
    grn_number: str
    dates: BatchDates
    qty: BatchQty
    created_at: datetime


class BalanceRow(BaseModel):
    id: uuid.UUID
    batch_id: uuid.UUID
    batch_code: str
    product: ProductRef
    #: None for batches received through simplified Stock In (no grading).
    grade: GradeRef | None = None
    warehouse: Ref
    location: LocationRef
    is_quarantine: bool
    saleable: bool
    #: Physical on hand.
    crates: int
    kg: Decimal
    #: Set aside for sales orders (Phase 5); available = on hand - reserved.
    reserved_crates: int = 0
    reserved_kg: Decimal = Decimal("0")
    available_crates: int = 0
    available_kg: Decimal = Decimal("0")
    estimated_expiry_date: date | None
    supplier_best_before: date | None
    updated_at: datetime


MovementType = Literal[
    "PUTAWAY",
    "QUARANTINE_PLACEMENT",
    "TRANSFER_OUT",
    "TRANSFER_IN",
    "ADJUSTMENT_INCREASE",
    "ADJUSTMENT_DECREASE",
    "RECONCILIATION_INCREASE",
    "RECONCILIATION_DECREASE",
    "WASTAGE",
    "DISPATCH",
    # Simplified Stock In / Stock Out (migration 0009, written from Phase 5).
    "STOCK_IN",
    "STOCK_OUT",
]


class MovementRow(BaseModel):
    id: uuid.UUID
    movement_type: MovementType
    batch_id: uuid.UUID
    batch_code: str
    product: ProductRef
    warehouse: Ref
    location: LocationRef
    crates_delta: int
    kg_delta: Decimal
    balance_after_crates: int
    balance_after_kg: Decimal
    reference_type: str
    reference_id: uuid.UUID
    #: Human-readable document number of the reference (PA-..., TR-..., ADJ-..., WS-...).
    reference_number: str | None = None
    #: Transfers: where the stock came from / went to.
    from_location: LocationRef | None = None
    to_location: LocationRef | None = None
    related_movement_id: uuid.UUID | None = None
    actor: UserRef | None
    occurred_at: datetime
    notes: str | None


class TraceInspection(BaseModel):
    id: uuid.UUID
    inspection_number: str
    inspected_at: datetime
    inspector: UserRef | None
    observations: str | None
    is_final: bool
    #: This batch's share and the whole inspection's accepted / rejected totals.
    result_crates: int | None
    result_kg: Decimal | None
    accepted_crates: int
    accepted_kg: Decimal
    rejected_crates: int
    rejected_kg: Decimal
    rejection_reason: str | None


class TraceGRN(BaseModel):
    id: uuid.UUID
    grn_number: str
    status: str
    received_at: datetime
    delivery_reference: str | None
    line_no: int
    received_crates: int | None
    received_net_kg: Decimal | None
    weight_method: str | None


class TracePO(BaseModel):
    id: uuid.UUID
    po_number: str
    order_date: date
    line_no: int
    ordered_crates: int | None
    ordered_kg: Decimal | None


class PutawayOut(BaseModel):
    id: uuid.UUID
    putaway_number: str
    batch_id: uuid.UUID
    performed_by: UserRef | None
    performed_at: datetime
    notes: str | None
    lines: list["PutawayLineOut"]


class PutawayLineOut(BaseModel):
    line_no: int
    location: LocationRef
    crates: int
    kg: Decimal


class BatchDetail(BatchListItem):
    inspection: TraceInspection
    grn: TraceGRN
    purchase_order: TracePO
    balances: list[BalanceRow]
    movements: list[MovementRow]
    putaways: list[PutawayOut]
    created_by: UserRef | None
    actions: list[str]


class BatchLookup(BaseModel):
    id: uuid.UUID
    batch_code: str
    product: ProductRef
    #: None for batches received through simplified Stock In (no grading).
    grade: GradeRef | None = None
    warehouse: Ref
    status: BatchStatus
    is_quarantine: bool


# ======================================================================== putaway


class PutawayLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location_id: uuid.UUID
    crates: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    kg: Kg = Decimal("0")


class PutawayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: uuid.UUID
    lines: Annotated[list[PutawayLineIn], Field(min_length=1, max_length=50)]
    notes: OptText = None


# ======================================================================== stock summary


class GradeStock(BaseModel):
    grade: GradeRef
    saleable_crates: int
    saleable_kg: Decimal


class StockSummaryRow(BaseModel):
    """Per warehouse and product. Every figure is a separate bucket; only `saleable_*` is
    available stock. Crates and kg are independent totals."""

    warehouse: Ref
    product: ProductRef
    #: Accepted stock in bins whose actual best-before has not passed (incl. reserved).
    saleable_crates: int
    saleable_kg: Decimal
    #: Part of saleable set aside for sales orders (available = saleable - reserved).
    reserved_crates: int = 0
    reserved_kg: Decimal = Decimal("0")
    #: Accepted stock in bins past its actual supplier best-before: never saleable.
    expired_crates: int = 0
    expired_kg: Decimal = Decimal("0")
    quarantine_crates: int
    quarantine_kg: Decimal
    pending_putaway_crates: int
    pending_putaway_kg: Decimal
    pending_quarantine_crates: int
    pending_quarantine_kg: Decimal
    pending_inspection_crates: int
    pending_inspection_kg: Decimal
    #: Dispatched to this warehouse, not yet received (not in any location, not saleable).
    in_transit_crates: int = 0
    in_transit_kg: Decimal = Decimal("0")
    by_grade: list[GradeStock]


PutawayOut.model_rebuild()
