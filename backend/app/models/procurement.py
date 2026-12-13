"""Purchase orders and goods receiving (Phase 2).

Inventory boundary: nothing here creates stock. A verified GRN only records what physically
arrived and updates the PO's received totals. Batches, balances and ledger movements are
created by the quality/onboarding workflow in Phase 3.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import DB_SCHEMA
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, fk

if TYPE_CHECKING:
    from app.models.master import CrateType, Product, ProductGrade, Supplier
    from app.models.warehouse import Warehouse

KG = Numeric(12, 3)
PO_STATUSES = (
    "DRAFT",
    "PENDING_APPROVAL",
    "APPROVED",
    "PARTIALLY_RECEIVED",
    "FULLY_RECEIVED",
    "CANCELLED",
)
#: Statuses in which goods may be received against the PO.
RECEIVABLE_PO_STATUSES = ("APPROVED", "PARTIALLY_RECEIVED", "FULLY_RECEIVED")
GRN_STATUSES = ("DRAFT", "SUBMITTED", "VERIFIED", "CANCELLED")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


class DocumentSequence(Base):
    """Per-scope counters for human-readable document numbers (e.g. scope 'PO-2026')."""

    __tablename__ = "document_sequences"

    scope: Mapped[str] = mapped_column(String(40), primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer, nullable=False)


class PurchaseOrder(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint(_in("status", PO_STATUSES), name="status_valid"),
        CheckConstraint(
            "expected_date IS NULL OR expected_date >= order_date", name="expected_after_order"
        ),
        CheckConstraint(
            "status NOT IN ('APPROVED', 'PARTIALLY_RECEIVED', 'FULLY_RECEIVED')"
            " OR (approved_at IS NOT NULL AND approved_by IS NOT NULL)",
            name="approval_recorded",
        ),
        CheckConstraint(
            "status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)",
            name="cancellation_recorded",
        ),
        # Referenced by goods_receipts so a GRN's supplier/warehouse always match its PO.
        UniqueConstraint("id", "supplier_id", "warehouse_id", name="uq_purchase_orders_ref"),
        Index("ix_purchase_orders_status", "status"),
        Index("ix_purchase_orders_supplier_id", "supplier_id"),
        Index("ix_purchase_orders_warehouse_id", "warehouse_id"),
        Index("ix_purchase_orders_order_date", "order_date"),
    )

    po_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("suppliers.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    #: Business dates (Asia/Karachi).
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="DRAFT")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    #: Last rejection (PO returned to draft by an approver).
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)

    supplier: Mapped["Supplier"] = relationship(lazy="joined")
    warehouse: Mapped["Warehouse"] = relationship(lazy="joined")
    items: Mapped[list["PurchaseOrderItem"]] = relationship(
        back_populates="purchase_order",
        lazy="selectin",
        order_by="PurchaseOrderItem.line_no",
        cascade="all, delete-orphan",
    )


class PurchaseOrderItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Ordered quantities are never changed by receiving. `received_*` are running totals of
    VERIFIED GRN lines only, updated in the same transaction as verification/reversal."""

    __tablename__ = "purchase_order_items"
    __table_args__ = (
        CheckConstraint("line_no > 0", name="line_no_positive"),
        CheckConstraint(
            "ordered_crates IS NOT NULL OR ordered_kg IS NOT NULL", name="orders_something"
        ),
        CheckConstraint("ordered_crates IS NULL OR ordered_crates > 0", name="crates_positive"),
        CheckConstraint("ordered_kg IS NULL OR ordered_kg > 0", name="kg_positive"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="price_nonneg"),
        CheckConstraint(
            "(unit_price IS NULL) = (price_unit IS NULL)", name="price_unit_with_price"
        ),
        CheckConstraint("price_unit IS NULL OR price_unit IN ('KG', 'CRATE')", name="price_unit"),
        CheckConstraint("received_crates >= 0 AND received_kg >= 0", name="received_nonneg"),
        UniqueConstraint("po_id", "line_no", name="uq_purchase_order_items_line"),
        # Referenced by goods_receipt_items: (line, its PO, its product) must match.
        UniqueConstraint("id", "po_id", "product_id", name="uq_purchase_order_items_ref"),
        Index("ix_purchase_order_items_reference_price_id", "reference_price_id"),
        Index(
            "uq_purchase_order_items_product_grade",
            "po_id",
            "product_id",
            "grade_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    po_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    grade_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("product_grades.id"))
    ordered_crates: Mapped[int | None] = mapped_column(Integer)
    ordered_kg: Mapped[Decimal | None] = mapped_column(KG)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    price_unit: Mapped[str | None] = mapped_column(String(10))
    received_crates: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    received_kg: Mapped[Decimal] = mapped_column(KG, server_default="0", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    #: The recorded dealer price this line's price was based on (migration 0012), so the
    #: difference from the dealer's latest price stays visible. NULL = typed without one.
    reference_price_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("supplier_prices.id")
    )

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="items")
    product: Mapped["Product"] = relationship(lazy="joined")
    grade: Mapped["ProductGrade | None"] = relationship(lazy="joined")


class GoodsReceipt(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "goods_receipts"
    __table_args__ = (
        CheckConstraint(_in("status", GRN_STATUSES), name="status_valid"),
        CheckConstraint(
            "status <> 'VERIFIED' OR (verified_at IS NOT NULL AND verified_by IS NOT NULL)",
            name="verification_recorded",
        ),
        CheckConstraint(
            "status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)",
            name="cancellation_recorded",
        ),
        CheckConstraint(
            "reversed_at IS NULL OR (status = 'CANCELLED' AND verified_at IS NOT NULL)",
            name="reversal_only_of_verified",
        ),
        CheckConstraint(
            "over_receipt_approved_by IS NULL OR over_receipt_reason IS NOT NULL",
            name="over_receipt_reason_required",
        ),
        ForeignKeyConstraint(
            ["po_id", "supplier_id", "warehouse_id"],
            [
                f"{DB_SCHEMA}.purchase_orders.id",
                f"{DB_SCHEMA}.purchase_orders.supplier_id",
                f"{DB_SCHEMA}.purchase_orders.warehouse_id",
            ],
            name="fk_goods_receipts_po",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "po_id", name="uq_goods_receipts_ref"),
        Index("ix_goods_receipts_po_id", "po_id"),
        Index("ix_goods_receipts_status", "status"),
        Index("ix_goods_receipts_warehouse_id", "warehouse_id"),
        Index("ix_goods_receipts_received_at", "received_at"),
    )

    grn_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    po_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("suppliers.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    delivery_reference: Mapped[str | None] = mapped_column(String(80))
    vehicle_no: Mapped[str | None] = mapped_column(String(30))
    driver_name: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="DRAFT")
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    #: Last time a verifier sent a submitted GRN back to draft, and why.
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    return_reason: Mapped[str | None] = mapped_column(Text)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    over_receipt_reason: Mapped[str | None] = mapped_column(Text)
    over_receipt_approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("users.id")
    )
    over_receipt_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("users.id"))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    #: Set when a VERIFIED GRN is reversed (it then becomes CANCELLED).
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: A corrected GRN points at the reversed GRN it replaces.
    corrects_grn_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("goods_receipts.id")
    )
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)

    purchase_order: Mapped[PurchaseOrder] = relationship(
        lazy="joined", foreign_keys=[po_id], primaryjoin="GoodsReceipt.po_id == PurchaseOrder.id"
    )
    supplier: Mapped["Supplier"] = relationship(lazy="joined", foreign_keys=[supplier_id])
    warehouse: Mapped["Warehouse"] = relationship(lazy="joined", foreign_keys=[warehouse_id])
    items: Mapped[list["GoodsReceiptItem"]] = relationship(
        back_populates="receipt",
        lazy="selectin",
        order_by="GoodsReceiptItem.line_no",
        cascade="all, delete-orphan",
        foreign_keys="GoodsReceiptItem.grn_id",
    )


class GoodsReceiptItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """What arrived for one PO line. Crates and kilograms are independent measurements.

    Weight: `weight_method` = 'GROSS_TARE' (gross and tare both measured; the database
    enforces net = gross - tare) or 'NET' (net weighed/recorded directly; gross and tare stay
    NULL rather than being invented). All weight columns are NULL when the product is not
    tracked by weight. No fixed crate weight is ever assumed.
    """

    __tablename__ = "goods_receipt_items"
    __table_args__ = (
        CheckConstraint("line_no > 0", name="line_no_positive"),
        CheckConstraint("received_crates IS NULL OR received_crates >= 0", name="crates_nonneg"),
        CheckConstraint(
            "(net_kg IS NULL AND weight_method IS NULL AND gross_kg IS NULL AND tare_kg IS NULL)"
            " OR (weight_method = 'NET' AND net_kg IS NOT NULL"
            "     AND gross_kg IS NULL AND tare_kg IS NULL)"
            " OR (weight_method = 'GROSS_TARE' AND gross_kg IS NOT NULL AND tare_kg IS NOT NULL"
            "     AND tare_kg >= 0 AND gross_kg >= tare_kg AND net_kg = gross_kg - tare_kg)",
            name="weight_consistent",
        ),
        CheckConstraint("net_kg IS NULL OR net_kg >= 0", name="net_nonneg"),
        CheckConstraint(
            "COALESCE(received_crates, 0) > 0 OR COALESCE(net_kg, 0) > 0",
            name="receives_something",
        ),
        CheckConstraint(
            "damaged_crates IS NULL OR (damaged_crates >= 0"
            " AND damaged_crates <= COALESCE(received_crates, 0))",
            name="damaged_crates_within_received",
        ),
        CheckConstraint(
            "damaged_kg IS NULL OR (damaged_kg >= 0 AND damaged_kg <= COALESCE(net_kg, 0))",
            name="damaged_kg_within_received",
        ),
        ForeignKeyConstraint(
            ["grn_id", "po_id"],
            [f"{DB_SCHEMA}.goods_receipts.id", f"{DB_SCHEMA}.goods_receipts.po_id"],
            name="fk_goods_receipt_items_grn",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["po_item_id", "po_id", "product_id"],
            [
                f"{DB_SCHEMA}.purchase_order_items.id",
                f"{DB_SCHEMA}.purchase_order_items.po_id",
                f"{DB_SCHEMA}.purchase_order_items.product_id",
            ],
            name="fk_goods_receipt_items_po_item",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("grn_id", "po_item_id", name="uq_goods_receipt_items_po_item"),
        # Referenced by quality_inspections (Phase 3): (line, its GRN, its product) must match.
        UniqueConstraint("id", "grn_id", "product_id", name="uq_goods_receipt_items_ref"),
        UniqueConstraint("grn_id", "line_no", name="uq_goods_receipt_items_line"),
        Index("ix_goods_receipt_items_po_item_id", "po_item_id"),
    )

    grn_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    po_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    po_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    crate_type_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("crate_types.id")
    )
    received_crates: Mapped[int | None] = mapped_column(Integer)
    weight_method: Mapped[str | None] = mapped_column(String(12))
    gross_kg: Mapped[Decimal | None] = mapped_column(KG)
    tare_kg: Mapped[Decimal | None] = mapped_column(KG)
    net_kg: Mapped[Decimal | None] = mapped_column(KG)
    damaged_crates: Mapped[int | None] = mapped_column(Integer)
    damaged_kg: Mapped[Decimal | None] = mapped_column(KG)
    notes: Mapped[str | None] = mapped_column(Text)
    # Frozen at verification, so the GRN keeps showing what was true when it was verified.
    ordered_crates_at_verify: Mapped[int | None] = mapped_column(Integer)
    ordered_kg_at_verify: Mapped[Decimal | None] = mapped_column(KG)
    prev_received_crates_at_verify: Mapped[int | None] = mapped_column(Integer)
    prev_received_kg_at_verify: Mapped[Decimal | None] = mapped_column(KG)
    over_crates: Mapped[int | None] = mapped_column(Integer)
    over_kg: Mapped[Decimal | None] = mapped_column(KG)

    receipt: Mapped[GoodsReceipt] = relationship(
        back_populates="items",
        foreign_keys=[grn_id],
        primaryjoin="GoodsReceiptItem.grn_id == GoodsReceipt.id",
    )
    po_item: Mapped[PurchaseOrderItem] = relationship(
        lazy="joined",
        foreign_keys=[po_item_id],
        primaryjoin="GoodsReceiptItem.po_item_id == PurchaseOrderItem.id",
    )
    product: Mapped["Product"] = relationship(lazy="joined", foreign_keys=[product_id])
    crate_type: Mapped["CrateType | None"] = relationship(lazy="joined")
