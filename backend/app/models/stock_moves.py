"""Stock In receipts and Stock Out issues of the simplified stock system (Phase 5, migration 0011).

These are the DOCUMENTS of a stock movement. The stock itself changes only through
InventoryService (services/inventory.py), which writes the STOCK_IN / STOCK_OUT ledger rows that
reference these documents in the same transaction.

- stock_receipts: one confirmed Stock In = one NEW batch (UNIQUE batch_id), so every receipt is
  traceable to exactly one batch and every Stock In batch to exactly one receipt.
- stock_issues: one confirmed Stock Out. The batches it consumed (first in, first out) are its
  STOCK_OUT ledger rows (reference_type 'stock_issue', reference_id = the issue's id), one per
  (batch, location), with the exact quantity taken from each.

Both carry the request's UNIQUE idempotency key, so a retried submission can never create a
second document (and therefore never moves stock twice).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, Index, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin, fk

#: Why stock was issued (Stock Out).
ISSUE_REASONS = ("GENERAL", "INTERNAL_USE", "DAMAGED", "EXPIRED", "OTHER")


def _in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


class StockReceipt(UUIDPrimaryKeyMixin, Base):
    """A confirmed Stock In: received quantity, purchase cost and where it came from.

    Manufacturing and expiry dates are kept on the batch (`harvest_date` /
    `supplier_best_before`), where the expiry alerts already read them.
    """

    __tablename__ = "stock_receipts"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_cost > 0", name="unit_cost_positive"),
        CheckConstraint("po_item_id IS NULL OR po_id IS NOT NULL", name="po_item_needs_po"),
        Index("ix_stock_receipts_product", "product_id", "received_date"),
        Index("ix_stock_receipts_supplier_id", "supplier_id"),
        Index("ix_stock_receipts_po_id", "po_id"),
    )

    receipt_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), unique=True, nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    #: The dealer the stock came from (a batch always has a supplier).
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("suppliers.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    #: The bin the stock was placed in.
    location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    #: Optional link to the purchase order this delivery belongs to (the order is not changed).
    po_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), fk("purchase_orders.id"))
    po_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("purchase_order_items.id")
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Purchase cost per unit.
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    #: Business date (Asia/Karachi) the stock was received; the FIFO priority of its batch.
    received_date: Mapped[date] = mapped_column(Date, nullable=False)
    #: The dealer's own batch / lot number, as printed on the goods (free text).
    lot_number: Mapped[str | None] = mapped_column(String(64))
    #: Delivery note / invoice number.
    reference: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str | None] = mapped_column(Text)
    performed_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    performed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    idempotency_key: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), unique=True, nullable=False
    )


class StockIssue(UUIDPrimaryKeyMixin, Base):
    """A confirmed Stock Out. Its per-batch quantities are its STOCK_OUT ledger rows."""

    __tablename__ = "stock_issues"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(f"reason IN {_in(ISSUE_REASONS)}", name="reason_valid"),
        CheckConstraint("reason <> 'OTHER' OR notes IS NOT NULL", name="other_needs_notes"),
        Index("ix_stock_issues_product", "product_id", "performed_at"),
        Index("ix_stock_issues_warehouse_id", "warehouse_id"),
    )

    issue_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(20), nullable=False)
    #: Who / what the stock was issued to (requisition, department, job number ...).
    reference: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str | None] = mapped_column(Text)
    performed_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    performed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    idempotency_key: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), unique=True, nullable=False
    )
