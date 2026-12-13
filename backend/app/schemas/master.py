import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, model_validator

from app.schemas.common import (
    Barcode,
    Code,
    LocationCode,
    Name,
    OptEmail,
    OptStr,
    OptText,
    ORMModel,
    Phone,
    Ref,
    ReorderQty,
    RequiredBarcode,
    StockLevel,
    StrictCreate,
    Unit,
    VersionedUpdate,
)


class AuditedOut(ORMModel):
    id: uuid.UUID
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime


# ------------------------------------------------------------------ categories


class CategoryCreate(StrictCreate):
    code: Code
    name: Name
    description: OptText = None
    is_active: bool = True


class CategoryUpdate(VersionedUpdate):
    name: Name | None = None
    description: OptText = None
    is_active: bool | None = None


class CategoryOut(AuditedOut):
    code: str
    name: str
    description: str | None


# ------------------------------------------------------------------ crate types


class CrateTypeCreate(StrictCreate):
    code: Code
    name: Name
    description: OptText = None
    tare_weight_kg: Decimal = Field(gt=0, lt=1000, max_digits=8, decimal_places=3)
    is_active: bool = True


class CrateTypeUpdate(VersionedUpdate):
    name: Name | None = None
    description: OptText = None
    tare_weight_kg: Decimal | None = Field(
        default=None, gt=0, lt=1000, max_digits=8, decimal_places=3
    )
    is_active: bool | None = None


class CrateTypeOut(AuditedOut):
    code: str
    name: str
    description: str | None
    tare_weight_kg: Decimal


# ------------------------------------------------------------------ products

#: Most barcodes one product may have.
MAX_PRODUCT_BARCODES = 50
BarcodeList = Annotated[list[RequiredBarcode], Field(max_length=MAX_PRODUCT_BARCODES)]


class ProductBarcodeOut(ORMModel):
    id: uuid.UUID
    barcode: str
    created_at: datetime


class ProductCreate(StrictCreate):
    sku: Code
    name: Name
    description: OptText = None
    category_id: uuid.UUID | None = None
    track_crates: bool = True
    track_weight: bool = True
    default_crate_type_id: uuid.UUID | None = None
    is_active: bool = True
    # Simplified stock system (migration 0009). `barcode` is the older single-barcode field and
    # is still accepted: it is registered first, before the codes in `barcodes`.
    barcode: Barcode = None
    #: Every barcode this product is known by (migration 0010). A barcode identifies the product,
    #: not a unit: one entry per distinct barcode, however many packets carry it.
    barcodes: BarcodeList = Field(default_factory=list)
    unit: Unit = "pcs"
    min_stock_level: StockLevel = 0
    reorder_qty: ReorderQty = 1

    @model_validator(mode="after")
    def _units(self) -> "ProductCreate":
        if not (self.track_crates or self.track_weight):
            raise ValueError("Track at least one unit: crates and/or kilograms.")
        return self


class ProductUpdate(VersionedUpdate):
    name: Name | None = None
    description: OptText = None
    category_id: uuid.UUID | None = None
    track_crates: bool | None = None
    track_weight: bool | None = None
    default_crate_type_id: uuid.UUID | None = None
    is_active: bool | None = None
    #: Older single-barcode field: a value replaces the first (primary) barcode, null removes it.
    barcode: Barcode = None
    #: The complete list of the product's barcodes (migration 0010): codes not yet registered are
    #: added, registered codes missing from the list are removed (deactivated, history kept).
    #: Leave it out to keep the barcodes as they are.
    barcodes: BarcodeList | None = None
    unit: Unit | None = None
    min_stock_level: StockLevel | None = None
    reorder_qty: ReorderQty | None = None
    #: Phase 7: the dealer to reorder from (needs products.manage); null clears it. The dealer
    #: must be active and have a recorded price for this product.
    preferred_supplier_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_barcode_field(self) -> "ProductUpdate":
        if "barcode" in self.model_fields_set and self.barcodes is not None:
            raise ValueError("Send either barcode or barcodes, not both.")
        return self


class PreferredDealerRef(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    is_active: bool


class ProductOut(AuditedOut):
    sku: str
    name: str
    description: str | None
    category: Ref | None
    track_crates: bool
    track_weight: bool
    default_crate_type: Ref | None
    #: The first (primary) barcode; all of them are in `barcodes`.
    barcode: str | None
    barcodes: list[ProductBarcodeOut]
    unit: str
    min_stock_level: int
    reorder_qty: int
    #: Product photo: null when there is none. Fetch it from /products/{id}/image.
    image_key: str | None
    image_width: int | None
    image_height: int | None
    image_size_bytes: int | None
    image_updated_at: datetime | None
    #: Phase 7: the configured preferred dealer (id, code, name, is_active), or None.
    preferred_supplier: PreferredDealerRef | None = None


class BarcodeOwner(ORMModel):
    id: uuid.UUID
    sku: str
    name: str
    is_active: bool


class BarcodeCheck(BaseModel):
    """Is this barcode free to register for a product?"""

    barcode: str
    #: available | this_product (already registered for it) | other_product (assigned elsewhere)
    status: Literal["available", "this_product", "other_product"]
    #: The product it is registered to, and the form it was saved in (e.g. the 12-digit UPC-A
    #: form of a scanned 13-digit EAN), when it is registered.
    product: BarcodeOwner | None = None
    registered_as: str | None = None


# ------------------------------------------------------------------ grades


class GradeCreate(StrictCreate):
    code: Code
    name: Annotated[str, BeforeValidator(str.strip), Field(min_length=1, max_length=80)]
    description: OptText = None
    is_rejection: bool = False
    sort_order: int = Field(default=0, ge=0, le=10000)
    is_active: bool = True


class GradeUpdate(VersionedUpdate):
    name: Annotated[str, BeforeValidator(str.strip), Field(min_length=1, max_length=80)] | None = (
        None
    )
    description: OptText = None
    is_rejection: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=10000)
    is_active: bool | None = None


class GradeOut(AuditedOut):
    code: str
    name: str
    description: str | None
    is_rejection: bool
    sort_order: int


# ------------------------------------------------------------------ shelf life

DurationUnit = Literal["HOURS", "DAYS", "WEEKS"]


class ShelfLifeCreate(StrictCreate):
    product_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    grade_id: uuid.UUID | None = None
    duration_value: int = Field(gt=0, le=3650)
    duration_unit: DurationUnit = "DAYS"
    storage_conditions: OptStr = Field(default=None, max_length=200)
    notes: OptText = None
    is_active: bool = True

    @model_validator(mode="after")
    def _one_target(self) -> "ShelfLifeCreate":
        if (self.product_id is None) == (self.category_id is None):
            raise ValueError("Choose exactly one target: a product or a category.")
        return self


class ShelfLifeUpdate(VersionedUpdate):
    duration_value: int | None = Field(default=None, gt=0, le=3650)
    duration_unit: DurationUnit | None = None
    storage_conditions: OptStr = Field(default=None, max_length=200)
    notes: OptText = None
    is_active: bool | None = None


class SkuRef(ORMModel):
    id: uuid.UUID
    sku: str
    name: str


class ShelfLifeOut(AuditedOut):
    product: SkuRef | None
    category: Ref | None
    grade: Ref | None
    duration_value: int
    duration_unit: str
    storage_conditions: str | None
    notes: str | None
    #: Always true: values are configured estimates, not spoilage predictions.
    is_estimate: bool = True


# ------------------------------------------------------------------ partners


class PartnerCreate(StrictCreate):
    code: Code
    name: Name
    contact_person: OptStr = Field(default=None, max_length=120)
    phone: Phone = None
    email: OptEmail = None
    address: OptText = None
    is_active: bool = True


class PartnerUpdate(VersionedUpdate):
    name: Name | None = None
    contact_person: OptStr = Field(default=None, max_length=120)
    phone: Phone = None
    email: OptEmail = None
    address: OptText = None
    is_active: bool | None = None


class PartnerOut(AuditedOut):
    code: str
    name: str
    contact_person: str | None
    phone: str | None
    email: str | None
    address: str | None


# ------------------------------------------------------------------ warehouses


class WarehouseCreate(StrictCreate):
    code: Code
    name: Name
    address: OptText = None
    description: OptText = None
    is_active: bool = True


class WarehouseUpdate(VersionedUpdate):
    name: Name | None = None
    address: OptText = None
    description: OptText = None
    is_active: bool | None = None


class WarehouseOut(AuditedOut):
    code: str
    name: str
    address: str | None
    description: str | None


LocationType = Literal["ZONE", "RACK", "BIN", "QUARANTINE"]


class LocationCreate(StrictCreate):
    warehouse_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    location_type: LocationType
    code: LocationCode
    name: OptStr = Field(default=None, max_length=120)
    description: OptText = None


class LocationUpdate(VersionedUpdate):
    name: OptStr = Field(default=None, max_length=120)
    description: OptText = None
    is_active: bool | None = None


class LocationOut(AuditedOut):
    warehouse_id: uuid.UUID
    parent_id: uuid.UUID | None
    location_type: str
    code: str
    full_code: str
    name: str | None
    description: str | None
    child_count: int = 0
