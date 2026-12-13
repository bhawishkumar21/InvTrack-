"""simplified Phase 7: preferred dealer, price-increase decisions, PO line reference price

Additive only: nothing existing is dropped, deleted, rewritten or backfilled. Every new column
is NULLable and starts empty.

- products.preferred_supplier_id (NULL): the dealer chosen by the user for reorders. FK to
  suppliers, ON DELETE RESTRICT (dealers are only ever deactivated, never deleted).
- purchase_order_items.reference_price_id (NULL): the recorded dealer price a line's price was
  based on. FK to supplier_prices, ON DELETE RESTRICT.
- supplier_prices: UNIQUE (id, supplier_id, product_id), the target of the composite foreign
  keys below (id is already unique, so this cannot fail on existing rows).
- price_decisions: one accept / reject decision per price-increase event. Only `note` is NULLable.
  UNIQUE (supplier_price_id) = at most one decision per event. Composite FKs make both price rows
  belong to the decision's own dealer and product.

Downgrade refuses (with a clear message) while decisions, preferred dealers or line references
exist, instead of silently deleting them.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-13 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "invtrack"


def upgrade() -> None:
    op.add_column(
        "products", sa.Column("preferred_supplier_id", sa.UUID(), nullable=True), schema=S
    )
    op.create_foreign_key(
        op.f("fk_products_preferred_supplier_id_suppliers"),
        "products", "suppliers", ["preferred_supplier_id"], ["id"],
        source_schema=S, referent_schema=S, ondelete="RESTRICT",
    )  # fmt: skip
    op.create_index(
        op.f("ix_products_preferred_supplier_id"), "products", ["preferred_supplier_id"], schema=S
    )

    op.add_column(
        "purchase_order_items", sa.Column("reference_price_id", sa.UUID(), nullable=True), schema=S
    )
    op.create_foreign_key(
        op.f("fk_purchase_order_items_reference_price_id_supplier_prices"),
        "purchase_order_items", "supplier_prices", ["reference_price_id"], ["id"],
        source_schema=S, referent_schema=S, ondelete="RESTRICT",
    )  # fmt: skip
    op.create_index(
        op.f("ix_purchase_order_items_reference_price_id"),
        "purchase_order_items",
        ["reference_price_id"],
        schema=S,
    )

    op.create_unique_constraint(
        "uq_supplier_prices_ref", "supplier_prices", ["id", "supplier_id", "product_id"], schema=S
    )

    op.create_table(
        "price_decisions",
        sa.Column("supplier_price_id", sa.UUID(), nullable=False),
        sa.Column("baseline_price_id", sa.UUID(), nullable=False),
        sa.Column("supplier_id", sa.UUID(), nullable=False),
        sa.Column("product_id", sa.UUID(), nullable=False),
        sa.Column("baseline_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("new_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("decision", sa.String(length=10), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.UUID(), nullable=False),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "decision IN ('ACCEPTED', 'REJECTED')", name=op.f("ck_price_decisions_decision_valid")
        ),
        sa.CheckConstraint(
            "new_price > baseline_price", name=op.f("ck_price_decisions_is_increase")
        ),
        sa.CheckConstraint(
            "supplier_price_id <> baseline_price_id",
            name=op.f("ck_price_decisions_distinct_prices"),
        ),
        sa.ForeignKeyConstraint(
            ["supplier_price_id", "supplier_id", "product_id"],
            [
                f"{S}.supplier_prices.id",
                f"{S}.supplier_prices.supplier_id",
                f"{S}.supplier_prices.product_id",
            ],
            name="fk_price_decisions_supplier_price",
            ondelete="RESTRICT",
        ),  # fmt: skip
        sa.ForeignKeyConstraint(
            ["baseline_price_id", "supplier_id", "product_id"],
            [
                f"{S}.supplier_prices.id",
                f"{S}.supplier_prices.supplier_id",
                f"{S}.supplier_prices.product_id",
            ],
            name="fk_price_decisions_baseline_price",
            ondelete="RESTRICT",
        ),  # fmt: skip
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            [f"{S}.suppliers.id"],
            name=op.f("fk_price_decisions_supplier_id_suppliers"),
            ondelete="RESTRICT",
        ),  # fmt: skip
        sa.ForeignKeyConstraint(
            ["product_id"],
            [f"{S}.products.id"],
            name=op.f("fk_price_decisions_product_id_products"),
            ondelete="RESTRICT",
        ),  # fmt: skip
        sa.ForeignKeyConstraint(
            ["decided_by"],
            [f"{S}.users.id"],
            name=op.f("fk_price_decisions_decided_by_users"),
            ondelete="RESTRICT",
        ),  # fmt: skip
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_decisions")),
        sa.UniqueConstraint("supplier_price_id", name="uq_price_decisions_supplier_price_id"),
        schema=S,
    )
    op.create_index(
        "ix_price_decisions_product_supplier",
        "price_decisions",
        ["product_id", "supplier_id"],
        schema=S,
    )
    # Privileges: covered by the schema-wide default privileges set in the baseline migration.


def _refuse_if(sql: str, what: str) -> None:
    n = op.get_bind().execute(sa.text(sql)).scalar_one()
    if n:
        raise RuntimeError(
            f"Cannot downgrade 0012: {n} {what} exist. "
            "Restore the pre-migration backup instead (nothing was deleted)."
        )


def downgrade() -> None:
    _refuse_if(f"SELECT count(*) FROM {S}.price_decisions", "price decisions")
    _refuse_if(
        f"SELECT count(*) FROM {S}.products WHERE preferred_supplier_id IS NOT NULL",
        "products with a preferred dealer",
    )
    _refuse_if(
        f"SELECT count(*) FROM {S}.purchase_order_items WHERE reference_price_id IS NOT NULL",
        "purchase order lines with a reference price",
    )

    op.drop_index("ix_price_decisions_product_supplier", table_name="price_decisions", schema=S)
    op.drop_table("price_decisions", schema=S)
    op.drop_constraint("uq_supplier_prices_ref", "supplier_prices", schema=S, type_="unique")
    op.drop_index(
        op.f("ix_purchase_order_items_reference_price_id"),
        table_name="purchase_order_items",
        schema=S,
    )
    op.drop_constraint(
        op.f("fk_purchase_order_items_reference_price_id_supplier_prices"),
        "purchase_order_items",
        schema=S,
        type_="foreignkey",
    )
    op.drop_column("purchase_order_items", "reference_price_id", schema=S)
    op.drop_index(op.f("ix_products_preferred_supplier_id"), table_name="products", schema=S)
    op.drop_constraint(
        op.f("fk_products_preferred_supplier_id_suppliers"),
        "products",
        schema=S,
        type_="foreignkey",
    )
    op.drop_column("products", "preferred_supplier_id", schema=S)
