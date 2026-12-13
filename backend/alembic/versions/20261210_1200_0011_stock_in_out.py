"""simplified Phase 5: Stock In receipts, Stock Out issues, stock permissions

Additive only: nothing existing is dropped, deleted or rewritten.

- stock_receipts: new table. One confirmed Stock In; creates exactly one batch (UNIQUE batch_id).
- stock_issues: new table. One confirmed Stock Out; the batches it consumed (FIFO) are its
  STOCK_OUT rows in inventory_movements (the STOCK_IN / STOCK_OUT movement types already exist
  since migration 0009).
- Two permissions, stock.receive and stock.issue, granted to Super Admin, Admin, Warehouse
  Manager and Warehouse Staff.

Low-stock alerts reuse the existing alerts table (alert type LOW_STOCK); no change is needed.

Downgrade refuses (with a clear message) while receipts or issues exist, instead of silently
deleting them.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-10 12:00:00+00:00
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "invtrack"

PERMISSIONS = [
    ("stock.receive", "Stock", "Receive stock into new batches (Stock In)"),
    ("stock.issue", "Stock", "Issue stock first-in, first-out (Stock Out)"),
]
GRANTS = {
    "SUPER_ADMIN": ["stock.receive", "stock.issue"],
    "ADMIN": ["stock.receive", "stock.issue"],
    "WAREHOUSE_MANAGER": ["stock.receive", "stock.issue"],
    "WAREHOUSE_STAFF": ["stock.receive", "stock.issue"],
}


def _fk(table: str, col: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [col],
        [f"{S}.{target}.id"],
        name=op.f(f"fk_{table}_{col}_{target}"),
        ondelete="RESTRICT",
    )


def upgrade() -> None:
    op.create_table(
        "stock_receipts",
        sa.Column("receipt_number", sa.String(length=20), nullable=False),
        sa.Column("batch_id", sa.UUID(), nullable=False),
        sa.Column("product_id", sa.UUID(), nullable=False),
        sa.Column("supplier_id", sa.UUID(), nullable=False),
        sa.Column("warehouse_id", sa.UUID(), nullable=False),
        sa.Column("location_id", sa.UUID(), nullable=False),
        sa.Column("po_id", sa.UUID(), nullable=True),
        sa.Column("po_item_id", sa.UUID(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_cost", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("received_date", sa.Date(), nullable=False),
        sa.Column("lot_number", sa.String(length=64), nullable=True),
        sa.Column("reference", sa.String(length=80), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("performed_by", sa.UUID(), nullable=False),
        sa.Column(
            "performed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.UUID(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_stock_receipts_quantity_positive")),
        sa.CheckConstraint("unit_cost > 0", name=op.f("ck_stock_receipts_unit_cost_positive")),
        sa.CheckConstraint(
            "po_item_id IS NULL OR po_id IS NOT NULL",
            name=op.f("ck_stock_receipts_po_item_needs_po"),
        ),
        _fk("stock_receipts", "batch_id", "batches"),
        _fk("stock_receipts", "product_id", "products"),
        _fk("stock_receipts", "supplier_id", "suppliers"),
        _fk("stock_receipts", "warehouse_id", "warehouses"),
        _fk("stock_receipts", "location_id", "warehouse_locations"),
        _fk("stock_receipts", "po_id", "purchase_orders"),
        _fk("stock_receipts", "po_item_id", "purchase_order_items"),
        _fk("stock_receipts", "performed_by", "users"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_receipts")),
        sa.UniqueConstraint("batch_id", name=op.f("uq_stock_receipts_batch_id")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_stock_receipts_idempotency_key")),
        sa.UniqueConstraint("receipt_number", name=op.f("uq_stock_receipts_receipt_number")),
        schema=S,
    )
    op.create_index(
        "ix_stock_receipts_product", "stock_receipts", ["product_id", "received_date"], schema=S
    )
    op.create_index("ix_stock_receipts_supplier_id", "stock_receipts", ["supplier_id"], schema=S)
    op.create_index("ix_stock_receipts_po_id", "stock_receipts", ["po_id"], schema=S)

    op.create_table(
        "stock_issues",
        sa.Column("issue_number", sa.String(length=20), nullable=False),
        sa.Column("product_id", sa.UUID(), nullable=False),
        sa.Column("warehouse_id", sa.UUID(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=20), nullable=False),
        sa.Column("reference", sa.String(length=80), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("performed_by", sa.UUID(), nullable=False),
        sa.Column(
            "performed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.UUID(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_stock_issues_quantity_positive")),
        sa.CheckConstraint(
            "reason IN ('GENERAL', 'INTERNAL_USE', 'DAMAGED', 'EXPIRED', 'OTHER')",
            name=op.f("ck_stock_issues_reason_valid"),
        ),
        sa.CheckConstraint(
            "reason <> 'OTHER' OR notes IS NOT NULL",
            name=op.f("ck_stock_issues_other_needs_notes"),
        ),
        _fk("stock_issues", "product_id", "products"),
        _fk("stock_issues", "warehouse_id", "warehouses"),
        _fk("stock_issues", "performed_by", "users"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_issues")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_stock_issues_idempotency_key")),
        sa.UniqueConstraint("issue_number", name=op.f("uq_stock_issues_issue_number")),
        schema=S,
    )
    op.create_index(
        "ix_stock_issues_product", "stock_issues", ["product_id", "performed_at"], schema=S
    )
    op.create_index("ix_stock_issues_warehouse_id", "stock_issues", ["warehouse_id"], schema=S)
    # Privileges: covered by the schema-wide default privileges set in the baseline migration.

    _seed_permissions()


def _seed_permissions() -> None:
    perms = sa.Table(
        "permissions",
        sa.MetaData(schema=S),
        sa.Column("id", sa.UUID),
        sa.Column("code", sa.String),
        sa.Column("category", sa.String),
        sa.Column("description", sa.String),
    )
    ids = {c: uuid.uuid4() for c, _, _ in PERMISSIONS}
    op.bulk_insert(
        perms,
        [{"id": ids[c], "code": c, "category": cat, "description": d} for c, cat, d in PERMISSIONS],
    )
    for role_code, codes in GRANTS.items():
        for code in codes:
            op.execute(
                sa.text(
                    f"INSERT INTO {S}.role_permissions (role_id, permission_id) "
                    f"SELECT r.id, CAST(:pid AS uuid) FROM {S}.roles r WHERE r.code = :role"
                ).bindparams(pid=str(ids[code]), role=role_code)
            )


def _refuse_if(sql: str, what: str) -> None:
    n = op.get_bind().execute(sa.text(sql)).scalar_one()
    if n:
        raise RuntimeError(
            f"Cannot downgrade 0011: {n} {what} exist. "
            "Restore the pre-migration backup instead (nothing was deleted)."
        )


def downgrade() -> None:
    _refuse_if(f"SELECT count(*) FROM {S}.stock_receipts", "stock receipts")
    _refuse_if(f"SELECT count(*) FROM {S}.stock_issues", "stock issues")

    codes = ", ".join(repr(c) for c, _, _ in PERMISSIONS)
    op.execute(
        f"DELETE FROM {S}.role_permissions WHERE permission_id IN "
        f"(SELECT id FROM {S}.permissions WHERE code IN ({codes}))"
    )
    op.execute(f"DELETE FROM {S}.permissions WHERE code IN ({codes})")

    op.drop_index("ix_stock_issues_warehouse_id", table_name="stock_issues", schema=S)
    op.drop_index("ix_stock_issues_product", table_name="stock_issues", schema=S)
    op.drop_table("stock_issues", schema=S)
    op.drop_index("ix_stock_receipts_po_id", table_name="stock_receipts", schema=S)
    op.drop_index("ix_stock_receipts_supplier_id", table_name="stock_receipts", schema=S)
    op.drop_index("ix_stock_receipts_product", table_name="stock_receipts", schema=S)
    op.drop_table("stock_receipts", schema=S)
