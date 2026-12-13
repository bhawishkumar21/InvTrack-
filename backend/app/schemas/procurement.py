import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import OptStr, OptText, ORMModel, Ref

Kg = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=3)]
PositiveKg = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3)]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]

POStatus = Literal[
    "DRAFT", "PENDING_APPROVAL", "APPROVED", "PARTIALLY_RECEIVED", "FULLY_RECEIVED", "CANCELLED"
]
GRNStatus = Literal["DRAFT", "SUBMITTED", "VERIFIED", "CANCELLED"]
WeightMethod = Literal["GROSS_TARE", "NET"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReasonIn(_In):
    reason: Annotated[str, Field(min_length=3, max_length=1000)]


class UserRef(BaseModel):
    id: uuid.UUID
    full_name: str
    email: str


class ProductRef(ORMModel):
    id: uuid.UUID
    sku: str
    name: str
    track_crates: bool
    track_weight: bool
    #: Display unit of counted products ("pcs", "box", ...); a price "per crate" on a counted
    #: product's line means per this unit.
    unit: str = "pcs"


class GradeRef(ORMModel):
    id: uuid.UUID
    code: str
    name: str


class CrateRef(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    tare_weight_kg: Decimal


class QtyTotals(BaseModel):
    ordered_crates: int
    ordered_kg: Decimal
    received_crates: int
    received_kg: Decimal


# ======================================================================== purchase orders


class POLineIn(_In):
    product_id: uuid.UUID
    grade_id: uuid.UUID | None = None
    ordered_crates: Annotated[int, Field(gt=0, le=1_000_000)] | None = None
    ordered_kg: PositiveKg | None = None
    unit_price: Money | None = None
    price_unit: Literal["KG", "CRATE"] | None = None
    notes: OptText = None
    #: Phase 7: the recorded dealer price this line's price is based on (same dealer and
    #: product as the line; counted products only).
    reference_price_id: uuid.UUID | None = None
    #: Explicit confirmation to order above the last accepted price after the increase was
    #: rejected. Audited. Never set automatically.
    confirm_price_override: bool = False

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.ordered_crates is None and self.ordered_kg is None:
            raise ValueError("Enter an ordered quantity in crates and/or kilograms.")
        if (self.unit_price is None) != (self.price_unit is None):
            raise ValueError(
                "Enter both a unit price and its unit (per kg or per crate), or neither."
            )
        if self.price_unit == "KG" and self.ordered_kg is None:
            raise ValueError("A price per kg needs an ordered quantity in kg.")
        if self.price_unit == "CRATE" and self.ordered_crates is None:
            raise ValueError("A price per crate needs an ordered crate quantity.")
        return self


class POWrite(_In):
    supplier_id: uuid.UUID
    warehouse_id: uuid.UUID
    order_date: date | None = Field(
        default=None, description="Business date; defaults to today (Asia/Karachi)"
    )
    expected_date: date | None = None
    notes: OptText = None
    lines: Annotated[list[POLineIn], Field(min_length=1, max_length=200)]

    @model_validator(mode="after")
    def _dates(self) -> Self:
        if self.order_date and self.expected_date and self.expected_date < self.order_date:
            raise ValueError("Expected delivery date cannot be before the order date.")
        return self


class POUpdate(POWrite):
    version: Annotated[int, Field(ge=1)]


class LinePriceRef(BaseModel):
    id: uuid.UUID
    unit_price: Decimal
    recorded_at: datetime


class POLineOut(BaseModel):
    id: uuid.UUID
    line_no: int
    product: ProductRef
    grade: GradeRef | None
    ordered_crates: int | None
    ordered_kg: Decimal | None
    unit_price: Decimal | None
    price_unit: str | None
    line_value: Decimal | None
    received_crates: int
    received_kg: Decimal
    #: None when that unit was not ordered on this line.
    remaining_crates: int | None
    remaining_kg: Decimal | None
    over_received_crates: int | None
    over_received_kg: Decimal | None
    notes: str | None
    #: Phase 7: id of the recorded dealer price this line was based on (kept when editing).
    reference_price_id: uuid.UUID | None = None
    #: Phase 7 (None without dealer-price access). The recorded price the line was based on, the
    #: dealer's latest recorded price for the product, and unit_price minus that latest price.
    reference_price: LinePriceRef | None = None
    latest_dealer_price: LinePriceRef | None = None
    difference_from_latest: Decimal | None = None


class GRNBrief(BaseModel):
    id: uuid.UUID
    grn_number: str
    status: GRNStatus
    received_at: datetime
    delivery_reference: str | None
    received_crates: int
    received_kg: Decimal
    reversed: bool


class POOut(BaseModel):
    id: uuid.UUID
    po_number: str
    status: POStatus
    supplier: Ref
    warehouse: Ref
    order_date: date
    expected_date: date | None
    notes: str | None
    created_by: UserRef | None
    submitted_at: datetime | None
    submitted_by: UserRef | None
    approved_at: datetime | None
    approved_by: UserRef | None
    rejected_at: datetime | None
    rejected_by: UserRef | None
    rejection_reason: str | None
    cancelled_at: datetime | None
    cancelled_by: UserRef | None
    cancel_reason: str | None
    created_at: datetime
    updated_at: datetime
    version: int
    totals: QtyTotals
    total_value: Decimal | None
    lines: list[POLineOut]
    receipts: list[GRNBrief]
    #: Actions the current user may perform now (UI hint; the API enforces the same rules).
    actions: list[str]


class POListItem(BaseModel):
    id: uuid.UUID
    po_number: str
    status: POStatus
    supplier: Ref
    warehouse: Ref
    order_date: date
    expected_date: date | None
    line_count: int
    totals: QtyTotals
    created_by: UserRef | None
    created_at: datetime
    version: int


# ======================================================================== goods receipts


class GRNLineIn(_In):
    po_item_id: uuid.UUID
    received_crates: Annotated[int, Field(ge=0, le=1_000_000)] | None = None
    weight_method: WeightMethod | None = None
    gross_kg: Kg | None = None
    tare_kg: Kg | None = None
    net_kg: Kg | None = None
    crate_type_id: uuid.UUID | None = None
    damaged_crates: Annotated[int, Field(ge=0)] | None = None
    damaged_kg: Kg | None = None
    notes: OptText = None

    @model_validator(mode="after")
    def _weights(self) -> Self:
        m = self.weight_method
        if m is None:
            if any(v is not None for v in (self.gross_kg, self.tare_kg, self.net_kg)):
                raise ValueError("Choose how the weight was measured (gross & tare, or net).")
        elif m == "GROSS_TARE":
            if self.gross_kg is None or self.tare_kg is None:
                raise ValueError("Enter both the measured gross and tare weight.")
            if self.tare_kg > self.gross_kg:
                raise ValueError("Tare weight cannot exceed gross weight (net would be negative).")
            computed = self.gross_kg - self.tare_kg
            if self.net_kg is not None and self.net_kg != computed:
                raise ValueError("Net weight must equal gross minus tare.")
            self.net_kg = computed
        else:  # NET: an explicitly recorded net weight; gross/tare are not invented
            if self.net_kg is None:
                raise ValueError("Enter the net weight.")
            if self.gross_kg is not None or self.tare_kg is not None:
                raise ValueError("For a directly recorded net weight, leave gross and tare empty.")
        if not ((self.received_crates or 0) > 0 or (self.net_kg or 0) > 0):
            raise ValueError("Enter a received crate count and/or weight greater than zero.")
        if self.damaged_crates is not None and self.damaged_crates > (self.received_crates or 0):
            raise ValueError("Damaged crates cannot exceed received crates.")
        if self.damaged_kg is not None and self.damaged_kg > (self.net_kg or 0):
            raise ValueError("Damaged weight cannot exceed the received net weight.")
        return self


class GRNWrite(_In):
    received_at: datetime | None = Field(
        default=None, description="Actual arrival time (UTC); defaults to now"
    )
    delivery_reference: OptStr = Field(default=None, max_length=80)
    vehicle_no: OptStr = Field(default=None, max_length=30)
    driver_name: OptStr = Field(default=None, max_length=80)
    notes: OptText = None
    lines: Annotated[list[GRNLineIn], Field(min_length=1, max_length=200)]


class GRNCreate(GRNWrite):
    po_id: uuid.UUID
    corrects_grn_id: uuid.UUID | None = None


class GRNUpdate(GRNWrite):
    version: Annotated[int, Field(ge=1)]


class VerifyIn(_In):
    over_receipt_reason: Annotated[str, Field(min_length=3, max_length=1000)] | None = None


class GRNLineOut(BaseModel):
    id: uuid.UUID
    line_no: int
    po_item_id: uuid.UUID
    product: ProductRef
    grade: GradeRef | None
    crate_type: CrateRef | None
    received_crates: int | None
    weight_method: WeightMethod | None
    gross_kg: Decimal | None
    tare_kg: Decimal | None
    net_kg: Decimal | None
    damaged_crates: int | None
    damaged_kg: Decimal | None
    notes: str | None
    # Comparison against the PO line (frozen at verification, live before it).
    ordered_crates: int | None
    ordered_kg: Decimal | None
    previously_received_crates: int
    previously_received_kg: Decimal
    remaining_before_crates: int | None
    remaining_before_kg: Decimal | None
    #: received − remaining (negative = short, positive = over). None if unit not ordered.
    variance_crates: int | None
    variance_kg: Decimal | None
    over_crates: int | None
    over_kg: Decimal | None
    values_frozen: bool


class GRNOut(BaseModel):
    id: uuid.UUID
    grn_number: str
    status: GRNStatus
    purchase_order: "POBrief"
    supplier: Ref
    warehouse: Ref
    received_at: datetime
    received_by: UserRef | None
    delivery_reference: str | None
    vehicle_no: str | None
    driver_name: str | None
    notes: str | None
    created_by: UserRef | None
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime | None
    submitted_by: UserRef | None
    returned_at: datetime | None
    return_reason: str | None
    verified_at: datetime | None
    verified_by: UserRef | None
    over_receipt_reason: str | None
    over_receipt_approved_by: UserRef | None
    over_receipt_approved_at: datetime | None
    cancelled_at: datetime | None
    cancelled_by: UserRef | None
    cancel_reason: str | None
    reversed_at: datetime | None
    corrects_grn_id: uuid.UUID | None
    version: int
    lines: list[GRNLineOut]
    totals: "GRNTotals"
    has_over_receipt: bool
    actions: list[str]


class POBrief(BaseModel):
    id: uuid.UUID
    po_number: str
    status: POStatus
    order_date: date


class GRNTotals(BaseModel):
    received_crates: int
    net_kg: Decimal
    damaged_crates: int
    damaged_kg: Decimal


class GRNListItem(BaseModel):
    id: uuid.UUID
    grn_number: str
    status: GRNStatus
    purchase_order: POBrief
    supplier: Ref
    warehouse: Ref
    received_at: datetime
    delivery_reference: str | None
    received_by: UserRef | None
    totals: GRNTotals
    has_over_receipt: bool
    reversed: bool
    version: int


GRNOut.model_rebuild()
