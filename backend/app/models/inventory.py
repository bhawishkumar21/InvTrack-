"""Inventory ledger and current balances (Phase 3).

WRITE RULE: only `app/services/inventory.py` (InventoryService) may create or modify rows in
these tables. A test scans the code base to enforce it.

- inventory_movements: append-only ledger (a DB trigger rejects UPDATE / DELETE / TRUNCATE).
- inventory_balances: current state per (batch, location), updated in the SAME transaction as
  the movement that changes it. Invariant (tested): balance = Σ movements for that pair.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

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
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import DB_SCHEMA
from app.db.base import Base, UUIDPrimaryKeyMixin, fk

if TYPE_CHECKING:
    from app.models.quality import Batch
    from app.models.warehouse import Warehouse, WarehouseLocation

KG = Numeric(12, 3)

#: Movement types (see docs/archive/phase-3.md):
#:   PUTAWAY               accepted batch quantity placed into a saleable BIN (first stock-in)
#:   QUARANTINE_PLACEMENT  rejected (quarantine) batch quantity placed into a QUARANTINE location
#:   TRANSFER_OUT / IN     internal transfer between locations (linked pair)
#:   ADJUSTMENT_INCREASE / DECREASE      approved manual stock adjustment
#:   RECONCILIATION_INCREASE / DECREASE  approved stock-count variance
#:   WASTAGE               approved loss (spoilage, damage, handling loss, ...)
#:   DISPATCH              confirmed customer dispatch (consumes the reservation)
MOVEMENT_TYPES = (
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
    # Simplified stock system (migration 0009): direct receiving and FIFO issuing.
    "STOCK_IN",
    "STOCK_OUT",
)
MOVEMENT_TYPES_SQL = ", ".join(f"'{t}'" for t in MOVEMENT_TYPES)


class InventoryBalance(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "inventory_balances"
    __table_args__ = (
        CheckConstraint("crates >= 0", name="crates_nonneg"),
        CheckConstraint("kg >= 0", name="kg_nonneg"),
        # Reserved for sales orders (Phase 5): never more than is physically there.
        CheckConstraint(
            "reserved_crates >= 0 AND reserved_crates <= crates"
            " AND reserved_kg >= 0 AND reserved_kg <= kg",
            name="reserved_within_on_hand",
        ),
        # Rejected stock can never sit in a saleable location, and accepted stock only in bins.
        CheckConstraint(
            "(is_quarantine AND location_type = 'QUARANTINE')"
            " OR (NOT is_quarantine AND location_type = 'BIN')",
            name="location_matches_quarantine",
        ),
        # Carries the batch's quarantine flag. (Phase 4: no longer pinned to the batch's
        # receiving warehouse, so a batch can be transferred between warehouses.)
        ForeignKeyConstraint(
            ["batch_id", "is_quarantine"],
            [
                f"{DB_SCHEMA}.batches.id",
                f"{DB_SCHEMA}.batches.is_quarantine",
            ],
            name="fk_inventory_balances_batch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["location_id", "warehouse_id", "location_type"],
            [
                f"{DB_SCHEMA}.warehouse_locations.id",
                f"{DB_SCHEMA}.warehouse_locations.warehouse_id",
                f"{DB_SCHEMA}.warehouse_locations.location_type",
            ],
            name="fk_inventory_balances_location",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("batch_id", "location_id", name="uq_inventory_balances_batch_location"),
        Index("ix_inventory_balances_product_warehouse", "product_id", "warehouse_id"),
        Index("ix_inventory_balances_location_id", "location_id"),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    is_quarantine: Mapped[bool] = mapped_column(Boolean, nullable=False)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    location_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    location_type: Mapped[str] = mapped_column(String(10), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    crates: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    kg: Mapped[Decimal] = mapped_column(KG, nullable=False, server_default="0")
    #: Set aside for sales orders; available = on hand - reserved. Physical stock is unchanged.
    reserved_crates: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    reserved_kg: Mapped[Decimal] = mapped_column(KG, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)

    batch: Mapped["Batch"] = relationship(
        lazy="joined", foreign_keys=[batch_id], primaryjoin="InventoryBalance.batch_id == Batch.id"
    )
    location: Mapped["WarehouseLocation"] = relationship(
        lazy="joined",
        foreign_keys=[location_id],
        primaryjoin="InventoryBalance.location_id == WarehouseLocation.id",
    )
    #: Where the stock IS (may differ from the batch's receiving warehouse after a transfer).
    warehouse: Mapped["Warehouse"] = relationship(
        lazy="joined",
        foreign_keys=[warehouse_id],
        primaryjoin="InventoryBalance.warehouse_id == Warehouse.id",
    )


class PutawayOperation(UUIDPrimaryKeyMixin, Base):
    """One confirmed putaway of a batch, possibly split across several locations."""

    __tablename__ = "putaway_operations"
    __table_args__ = (Index("ix_putaway_operations_batch_id", "batch_id"),)

    putaway_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("batches.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    performed_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("users.id"), nullable=False
    )
    performed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), unique=True, nullable=False
    )

    lines: Mapped[list["PutawayLine"]] = relationship(
        lazy="selectin", order_by="PutawayLine.line_no", cascade="all, delete-orphan"
    )


class PutawayLine(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "putaway_lines"
    __table_args__ = (
        CheckConstraint("line_no > 0", name="line_no_positive"),
        CheckConstraint("crates >= 0 AND kg >= 0", name="qty_nonneg"),
        CheckConstraint("crates > 0 OR kg > 0", name="moves_something"),
        UniqueConstraint("putaway_id", "location_id", name="uq_putaway_lines_location"),
        UniqueConstraint("putaway_id", "line_no", name="uq_putaway_lines_line"),
    )

    putaway_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("putaway_operations.id", ondelete="CASCADE"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    location_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id"), nullable=False
    )
    crates: Mapped[int] = mapped_column(Integer, nullable=False)
    kg: Mapped[Decimal] = mapped_column(KG, nullable=False)

    location: Mapped["WarehouseLocation"] = relationship(lazy="joined")


class InventoryMovement(UUIDPrimaryKeyMixin, Base):
    """Append-only stock ledger entry. Signed deltas; balance_after_* = state after the entry."""

    __tablename__ = "inventory_movements"
    __table_args__ = (
        CheckConstraint(f"movement_type IN ({MOVEMENT_TYPES_SQL})", name="movement_type_valid"),
        # Increases are positive, decreases negative (per type).
        CheckConstraint(
            "(movement_type IN ('PUTAWAY', 'QUARANTINE_PLACEMENT', 'TRANSFER_IN',"
            " 'ADJUSTMENT_INCREASE', 'RECONCILIATION_INCREASE', 'STOCK_IN')"
            " AND crates_delta >= 0 AND kg_delta >= 0)"
            " OR (movement_type IN ('TRANSFER_OUT', 'ADJUSTMENT_DECREASE',"
            " 'RECONCILIATION_DECREASE', 'WASTAGE', 'DISPATCH', 'STOCK_OUT')"
            " AND crates_delta <= 0 AND kg_delta <= 0)",
            name="delta_sign_matches_type",
        ),
        CheckConstraint("crates_delta <> 0 OR kg_delta <> 0", name="changes_something"),
        CheckConstraint(
            "balance_after_crates >= 0 AND balance_after_kg >= 0", name="balance_after_nonneg"
        ),
        # Every movement belongs to an existing balance row (batch, location).
        ForeignKeyConstraint(
            ["batch_id", "location_id"],
            [
                f"{DB_SCHEMA}.inventory_balances.batch_id",
                f"{DB_SCHEMA}.inventory_balances.location_id",
            ],
            name="fk_inventory_movements_balance",
            ondelete="RESTRICT",
        ),
        Index("ix_inventory_movements_batch", "batch_id", "occurred_at"),
        Index("ix_inventory_movements_warehouse", "warehouse_id", "occurred_at"),
        Index("ix_inventory_movements_reference", "reference_type", "reference_id"),
    )

    movement_type: Mapped[str] = mapped_column(String(30), nullable=False)
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("products.id"), nullable=False
    )
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), fk("warehouses.id"), nullable=False
    )
    location_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    crates_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    kg_delta: Mapped[Decimal] = mapped_column(KG, nullable=False)
    balance_after_crates: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after_kg: Mapped[Decimal] = mapped_column(KG, nullable=False)
    reference_type: Mapped[str] = mapped_column(String(30), nullable=False)
    reference_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    #: The putaway line that produced this entry (putaway movements only).
    putaway_line_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("putaway_lines.id"), unique=True
    )
    #: UNIQUE per source posting (e.g. "transfer:<id>:out", "wastage:<id>"): the same
    #: document line can never post twice, whatever the request path.
    dedupe_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    #: For transfers: where stock came from / went to (the balance changed is `location_id`).
    from_location_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id")
    )
    to_location_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("warehouse_locations.id")
    )
    #: DISPATCH rows: the customer order they fulfil.
    sales_order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("sales_orders.id")
    )
    #: TRANSFER_IN points at its TRANSFER_OUT.
    related_movement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), fk("inventory_movements.id")
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), fk("users.id"), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    location: Mapped["WarehouseLocation"] = relationship(
        lazy="joined",
        foreign_keys=[location_id],
        primaryjoin="InventoryMovement.location_id == WarehouseLocation.id",
    )
    warehouse: Mapped["Warehouse"] = relationship(lazy="joined", foreign_keys=[warehouse_id])
    from_location: Mapped["WarehouseLocation | None"] = relationship(
        lazy="joined", foreign_keys=[from_location_id]
    )
    to_location: Mapped["WarehouseLocation | None"] = relationship(
        lazy="joined", foreign_keys=[to_location_id]
    )
