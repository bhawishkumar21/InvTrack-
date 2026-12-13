"""Product and partner master data."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from app.core.config import DB_SCHEMA
from app.db.base import AuditedMixin, Base, UUIDPrimaryKeyMixin, fk

CODE_CHECK = "code ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'"


class ProductCategory(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    __tablename__ = "product_categories"
    __table_args__ = (CheckConstraint(CODE_CHECK, name="code_format"),)

    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class CrateType(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    """Tare = empty-crate weight for THIS crate type. Actual tare is still weighed at GRN."""

    __tablename__ = "crate_types"
    __table_args__ = (
        CheckConstraint(CODE_CHECK, name="code_format"),
        CheckConstraint("tare_weight_kg > 0 AND tare_weight_kg < 1000", name="tare_weight_range"),
    )

    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    tare_weight_kg: Mapped[Decimal] = mapped_column(Numeric(8, 3), nullable=False)


class Product(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("sku ~ '^[A-Z0-9][A-Z0-9_-]{0,31}$'", name="sku_format"),
        CheckConstraint("track_crates OR track_weight", name="tracks_at_least_one_unit"),
        # Simplified stock system (migration 0009). A barcode identifies a PRODUCT (not a unit).
        CheckConstraint("barcode IS NULL OR barcode ~ '^[!-~]{1,64}$'", name="barcode_format"),
        CheckConstraint("min_stock_level >= 0", name="min_stock_level_nonneg"),
        CheckConstraint("reorder_qty > 0", name="reorder_qty_positive"),
        # Product photo file key (migration 0010): hex only, so it can never form another path.
        CheckConstraint(
            "image_key IS NULL OR image_key ~ '^[0-9a-f]{32}$'", name="image_key_format"
        ),
        Index("ix_products_preferred_supplier_id", "preferred_supplier_id"),
        Index(
            "uq_products_barcode",
            "barcode",
            unique=True,
            postgresql_where=text("barcode IS NOT NULL"),
        ),
    )

    sku: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("product_categories.id"), index=True
    )
    #: Default tracking units. Crates and kg are always independent measured quantities.
    track_crates: Mapped[bool] = mapped_column(Boolean, server_default=true(), nullable=False)
    track_weight: Mapped[bool] = mapped_column(Boolean, server_default=true(), nullable=False)
    default_crate_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("crate_types.id")
    )
    #: Simplified stock system: product-level barcode (EAN-13 / EAN-8 / UPC-A / Code 128).
    barcode: Mapped[str | None] = mapped_column(String(64))
    #: Display unit for whole-number quantities ("pcs", "box", "pack", ...).
    unit: Mapped[str] = mapped_column(String(20), server_default="pcs", nullable=False)
    #: Low-stock alert when available quantity <= this level (0 = no alert).
    min_stock_level: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    #: Quantity suggested on a reorder / draft purchase order.
    reorder_qty: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    #: Product photo (migration 0010). The image itself is a file in the media folder
    #: (services/product_images); the database keeps only its random file key and metadata.
    image_key: Mapped[str | None] = mapped_column(String(32))
    image_size_bytes: Mapped[int | None] = mapped_column(Integer)
    image_width: Mapped[int | None] = mapped_column(Integer)
    image_height: Mapped[int | None] = mapped_column(Integer)
    image_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Dealer chosen by the user for reorders (migration 0012). Never changed automatically: a
    #: cheaper dealer is only shown as an alternative. NULL = none chosen (the cheapest active
    #: dealer is suggested instead).
    preferred_supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("suppliers.id")
    )

    category: Mapped[ProductCategory | None] = relationship(lazy="joined")
    preferred_supplier: Mapped["Supplier | None"] = relationship(lazy="joined")
    default_crate_type: Mapped[CrateType | None] = relationship(lazy="joined")
    #: The product's active barcodes, oldest first (the first is also kept in `barcode`).
    barcodes: Mapped[list["ProductBarcode"]] = relationship(
        primaryjoin=lambda: (
            (Product.id == foreign(ProductBarcode.product_id)) & ProductBarcode.is_active
        ),
        order_by=lambda: (ProductBarcode.created_at, ProductBarcode.id),
        lazy="selectin",
        viewonly=True,
    )


class ProductBarcode(UUIDPrimaryKeyMixin, Base):
    """One barcode registered for a product (migration 0010). A product may have several (for
    example the same item from different manufacturers or pack designs). A barcode identifies the
    PRODUCT, not a unit: ten packets with the same barcode are one row here.

    An active barcode belongs to exactly one product. Removing a barcode deactivates its row
    (history is kept); only then may another product register it.
    """

    __tablename__ = "product_barcodes"
    __table_args__ = (
        CheckConstraint("barcode ~ '^[!-~]{1,64}$'", name="barcode_format"),
        CheckConstraint(
            "is_active OR deactivated_at IS NOT NULL", name="deactivated_when_inactive"
        ),
        Index(
            "uq_product_barcodes_active_barcode",
            "barcode",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        Index("ix_product_barcodes_product_id", "product_id"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    barcode: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))


class ProductGrade(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    """Configurable quality classification (A / B / C / Rejected ...).

    `is_rejection` marks a classification meaning "failed quality". How rejected goods are
    stored (quarantine) is decided in Phase 3, not here.
    """

    __tablename__ = "product_grades"
    __table_args__ = (CheckConstraint(CODE_CHECK, name="code_format"),)

    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_rejection: Mapped[bool] = mapped_column(Boolean, server_default="false", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)


SHELF_LIFE_UNITS = ("HOURS", "DAYS", "WEEKS")


class ShelfLifeRule(UUIDPrimaryKeyMixin, AuditedMixin, Base):
    """ESTIMATED shelf life used to compute an estimated best-before date. Not a prediction.

    Targets exactly one of product or category, optionally narrowed to a grade. Resolution
    order (Phase 3): product+grade > product > category+grade > category.
    """

    __tablename__ = "shelf_life_rules"
    __table_args__ = (
        CheckConstraint("num_nonnulls(product_id, category_id) = 1", name="exactly_one_target"),
        CheckConstraint("duration_value > 0 AND duration_value <= 3650", name="duration_range"),
        CheckConstraint("duration_unit IN ('HOURS', 'DAYS', 'WEEKS')", name="duration_unit_valid"),
        # One ACTIVE rule per (target, grade); NULL grade counts as a value ("any grade").
        Index(
            "uq_shelf_life_rules_active_target",
            "product_id",
            "category_id",
            "grade_id",
            unique=True,
            postgresql_where=text("is_active"),
            postgresql_nulls_not_distinct=True,
        ),
    )

    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), index=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("product_categories.id"), index=True
    )
    grade_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("product_grades.id"))
    duration_value: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_unit: Mapped[str] = mapped_column(String(10), server_default="DAYS", nullable=False)
    storage_conditions: Mapped[str | None] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)

    product: Mapped[Product | None] = relationship(lazy="joined")
    category: Mapped[ProductCategory | None] = relationship(lazy="joined")
    grade: Mapped[ProductGrade | None] = relationship(lazy="joined")


class _PartnerColumns:
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    contact_person: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(254))
    address: Mapped[str | None] = mapped_column(Text)


class Supplier(UUIDPrimaryKeyMixin, _PartnerColumns, AuditedMixin, Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        CheckConstraint(CODE_CHECK, name="code_format"),
        Index("ix_suppliers_name", "name"),
    )


class SupplierPrice(UUIDPrimaryKeyMixin, Base):
    """A dealer's (supplier's) price for a product, recorded at a point in time.

    Rows are never updated: a new price is a new row, so the table is also the price history.
    The dealers that supply a product are those with at least one price row for it; the
    latest row per (supplier, product) is that dealer's current price.
    """

    __tablename__ = "supplier_prices"
    __table_args__ = (
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
        Index("ix_supplier_prices_product_supplier", "product_id", "supplier_id", "recorded_at"),
        Index("ix_supplier_prices_supplier_id", "supplier_id"),
        # Target of the composite foreign keys of price_decisions (migration 0012): a decision's
        # price rows must belong to the decision's own dealer and product.
        UniqueConstraint("id", "supplier_id", "product_id", name="uq_supplier_prices_ref"),
    )

    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("suppliers.id"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    recorded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    notes: Mapped[str | None] = mapped_column(Text)

    supplier: Mapped[Supplier] = relationship(lazy="joined")
    product: Mapped[Product] = relationship(lazy="joined")


PRICE_DECISIONS = ("ACCEPTED", "REJECTED")


class PriceDecision(UUIDPrimaryKeyMixin, Base):
    """A user's accept / reject decision on one dealer price INCREASE (migration 0012).

    The decision belongs to the price-change event: `supplier_price_id` is the first price row of
    the new price level (re-recording the same price adds rows to the same level, never a new
    event). One decision per event (UNIQUE), so duplicate or concurrent decisions cannot both be
    saved. `baseline_price_id` is the last accepted price the increase was compared with. Rows
    are never updated or deleted; a later increase is a new event with its own decision.
    """

    __tablename__ = "price_decisions"
    __table_args__ = (
        CheckConstraint("decision IN ('ACCEPTED', 'REJECTED')", name="decision_valid"),
        CheckConstraint("new_price > baseline_price", name="is_increase"),
        CheckConstraint("supplier_price_id <> baseline_price_id", name="distinct_prices"),
        UniqueConstraint("supplier_price_id", name="uq_price_decisions_supplier_price_id"),
        ForeignKeyConstraint(
            ["supplier_price_id", "supplier_id", "product_id"],
            [
                f"{DB_SCHEMA}.supplier_prices.id",
                f"{DB_SCHEMA}.supplier_prices.supplier_id",
                f"{DB_SCHEMA}.supplier_prices.product_id",
            ],
            name="fk_price_decisions_supplier_price",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["baseline_price_id", "supplier_id", "product_id"],
            [
                f"{DB_SCHEMA}.supplier_prices.id",
                f"{DB_SCHEMA}.supplier_prices.supplier_id",
                f"{DB_SCHEMA}.supplier_prices.product_id",
            ],
            name="fk_price_decisions_baseline_price",
            ondelete="RESTRICT",
        ),
        Index("ix_price_decisions_product_supplier", "product_id", "supplier_id"),
    )

    supplier_price_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    baseline_price_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("suppliers.id"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    #: Copies of the two prices at decision time (the rows themselves are never edited).
    baseline_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    new_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    decision: Mapped[str] = mapped_column(String(10), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Customer(UUIDPrimaryKeyMixin, _PartnerColumns, AuditedMixin, Base):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint(CODE_CHECK, name="code_format"),
        Index("ix_customers_name", "name"),
    )
