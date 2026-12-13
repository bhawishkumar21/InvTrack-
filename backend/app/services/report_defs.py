"""Report definitions shared by the report engine (services/reports) and the simplified-stock
reports (services/reports_simple): filters, the definition record and scoping helpers."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.core.time import business_day_bounds_utc
from app.schemas.insight import ReportColumn
from app.services.context import Actor


@dataclass(frozen=True)
class RF:
    """Report filters."""

    q: str | None = None
    warehouse_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    grade_id: uuid.UUID | None = None
    date_from: date | None = None
    date_to: date | None = None
    #: Dealer (supplier) filter, used by the simplified-stock reports.
    supplier_id: uuid.UUID | None = None


#: Report suites: the original warehouse workflow, and the simplified stock system (Phase 6).
SUITES = ("warehouse", "simple")


@dataclass(frozen=True)
class ReportDef:
    key: str
    title: str
    description: str
    columns: list[ReportColumn]
    build: Callable[[Actor, RF], Any]
    default_sort: str
    search: list[str]
    totals: list[str]
    filters: list[str]
    date_basis: str | None
    #: Which app the report belongs to; the catalog lists one suite at a time.
    suite: str = "warehouse"
    #: Permissions needed on top of reports.read (e.g. dealer prices, valuation).
    requires: tuple[str, ...] = ()


def C(key: str, label: str, kind: str = "text", sortable: bool = True) -> ReportColumn:  # noqa: N802
    return ReportColumn(key=key, label=label, kind=kind, sortable=sortable)


def _scope(stmt: Any, actor: Actor, col: Any, f: RF) -> Any:
    if not actor.all_warehouses:
        stmt = stmt.where(col.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)}))
    if f.warehouse_id:
        stmt = stmt.where(col == f.warehouse_id)
    return stmt


def _dates(stmt: Any, col: Any, f: RF, *, is_date: bool = False) -> Any:
    if f.date_from:
        stmt = stmt.where(
            col >= (f.date_from if is_date else business_day_bounds_utc(f.date_from)[0])
        )
    if f.date_to:
        stmt = stmt.where(
            col <= f.date_to if is_date else col < business_day_bounds_utc(f.date_to)[1]
        )
    return stmt


def _pg(stmt: Any, f: RF, product_col: Any = None, grade_col: Any = None) -> Any:
    if f.product_id and product_col is not None:
        stmt = stmt.where(product_col == f.product_id)
    if f.grade_id and grade_col is not None:
        stmt = stmt.where(grade_col == f.grade_id)
    return stmt


__all__ = ["RF", "SUITES", "C", "ReportDef", "_dates", "_pg", "_scope"]
