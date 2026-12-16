"""row level security on the tables added by migrations 0009-0012

Migrations 0002-0008 enable ROW LEVEL SECURITY on every table they create (ADR-013: data is
reachable only through FastAPI, never through Supabase's auto-generated Data API). The tables
added later (0009-0012) did not, so this brings them in line before the database moves to
Supabase Cloud. No policies are created: with RLS on and no policy, Supabase's `anon` and
`authenticated` roles can read or change nothing (the schema is also closed to them since 0001).

The API is not affected: it connects as the role that owns these tables, and a table's owner is
not subject to its RLS unless FORCE ROW LEVEL SECURITY is set (it is not, as for every other
table).

Schema/permission-only change: no rows are read, changed or deleted. Downgrade switches RLS off
again on exactly these tables.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-15 12:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "supplier_prices",  # 0009
    "product_barcodes",  # 0010
    "stock_receipts",  # 0011
    "stock_issues",  # 0011
    "price_decisions",  # 0012
)


def upgrade() -> None:
    for t in TABLES:
        op.execute(f"ALTER TABLE invtrack.{t} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for t in TABLES:
        op.execute(f"ALTER TABLE invtrack.{t} DISABLE ROW LEVEL SECURITY")
