"""Dashboard, analytics, alerts and reports (Phase 6).

Dashboard / analytics / report endpoints are read-only. Alert evaluation writes alert
records only (never stock). Every response is scoped to the user's warehouses.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import DbSession, require, writer
from app.core.permissions import P
from app.core.time import business_today
from app.schemas.common import Page
from app.schemas.insight import (
    Aging,
    AlertOut,
    AlertRuleCreate,
    AlertRuleOut,
    AlertRuleUpdate,
    AlertStatus,
    AlertType,
    DashboardSummary,
    Distribution,
    EvaluateIn,
    EvaluationOut,
    ExpiryClass,
    ExpiryMonitor,
    MovementAnalytics,
    NoteIn,
    ReportInfo,
    ReportResult,
    Severity,
    Valuation,
)
from app.schemas.sales import ReasonIn
from app.services import alerts, analytics, reports
from app.services.context import Actor
from app.services.idempotency import WriteContext

router = APIRouter()

Dash = Annotated[Actor, Depends(require(P.DASHBOARD))]
Analyst = Annotated[Actor, Depends(require(P.ANALYTICS))]
AlertReader = Annotated[Actor, Depends(require(P.ALERTS_READ))]
ReportReader = Annotated[Actor, Depends(require(P.REPORTS))]
Exporter = Annotated[Actor, Depends(require(P.REPORTS_EXPORT))]
Evaluator = Annotated[WriteContext, Depends(writer(P.ALERTS_READ))]
Manager = Annotated[WriteContext, Depends(writer(P.ALERTS_MANAGE))]
Dismisser = Annotated[WriteContext, Depends(writer(P.ALERTS_DISMISS))]
Configurer = Annotated[WriteContext, Depends(writer(P.ALERTS_CONFIGURE))]
PageN = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]
Q = Annotated[str | None, Query(max_length=100)]
BatchStatus = Literal["PENDING_PUTAWAY", "PARTIALLY_PUT_AWAY", "PUT_AWAY"]


def _filters(
    warehouse_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    grade_id: uuid.UUID | None = None,
    batch_status: BatchStatus | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> analytics.Filters:
    return analytics.Filters(warehouse_id, product_id, grade_id, batch_status, date_from, date_to)


F = Annotated[analytics.Filters, Depends(_filters)]
DB, AN, AL, RP = "dashboard", "analytics", "alerts", "reports"

# ============================================================================ dashboard


@router.get("/dashboard/summary", response_model=DashboardSummary, tags=[DB])
def dashboard_summary(db: DbSession, actor: Dash, f: F) -> DashboardSummary:
    """KPI cards. Stock figures are a snapshot now; flows (put away, dispatched, wastage) use
    the date range (default: last 30 days)."""
    return analytics.summary(db, actor, f)


@router.get("/dashboard/inventory", response_model=Distribution, tags=[DB])
def dashboard_inventory(db: DbSession, actor: Dash, f: F) -> Distribution:
    """Stock distribution by product, grade, warehouse and storage zone (crates and kg)."""
    return analytics.distribution(db, actor, f)


@router.get("/dashboard/movements", response_model=MovementAnalytics, tags=[DB])
def dashboard_movements(
    db: DbSession, actor: Dash, f: F, granularity: Literal["day", "week", "month"] = "day"
) -> MovementAnalytics:
    """Flows per period. Internal transfers are reported separately, never as in/out."""
    return analytics.movements(db, actor, f, granularity)


@router.get("/dashboard/aging", response_model=Aging, tags=[DB])
def dashboard_aging(db: DbSession, actor: Dash, f: F) -> Aging:
    return analytics.aging(db, actor, f)


@router.get("/dashboard/expiry", response_model=ExpiryMonitor, tags=[DB])
def dashboard_expiry(db: DbSession, actor: Dash, f: F) -> ExpiryMonitor:
    """Expiry class totals plus the 10 most urgent batches."""
    return analytics.expiry(db, actor, f, expiry_class=None, page=1, page_size=10)


# ============================================================================ analytics


@router.get("/analytics/expiry", response_model=ExpiryMonitor, tags=[AN])
def analytics_expiry(
    db: DbSession,
    actor: Analyst,
    f: F,
    expiry_class: ExpiryClass | None = None,
    page: PageN = 1,
    page_size: PageSize = 50,
) -> ExpiryMonitor:
    return analytics.expiry(db, actor, f, expiry_class=expiry_class, page=page, page_size=page_size)


@router.get("/analytics/valuation", response_model=Valuation, tags=[AN])
def analytics_valuation(db: DbSession, actor: Analyst, f: F) -> Valuation:
    """Only batches whose purchase-order line has a unit price are valued; coverage shown."""
    return analytics.valuation(db, actor, f)


# ============================================================================ alerts


@router.get("/alerts", response_model=Page[AlertOut], tags=[AL])
def list_alerts(
    db: DbSession,
    actor: AlertReader,
    q: Q = None,
    status: Annotated[list[AlertStatus] | None, Query()] = None,
    severity: Annotated[list[Severity] | None, Query()] = None,
    alert_type: Annotated[list[AlertType] | None, Query()] = None,
    warehouse_id: uuid.UUID | None = None,
    page: PageN = 1,
    page_size: PageSize = 25,
) -> Page[AlertOut]:
    rows, total = alerts.list_alerts(
        db,
        actor,
        q=q,
        status=list(status) if status else None,
        severity=list(severity) if severity else None,
        alert_type=list(alert_type) if alert_type else None,
        warehouse_id=warehouse_id,
        page=page,
        page_size=page_size,
    )
    return Page[AlertOut](items=rows, total=total, page=page, page_size=page_size)


@router.post("/alerts/evaluate", response_model=EvaluationOut, tags=[AL])
def evaluate_alerts(body: EvaluateIn, w: Evaluator) -> Response:
    """only_if_stale=true (any alert reader): runs if the last evaluation is older than the
    configured interval. only_if_stale=false forces a run (alerts.manage)."""
    return w.run(200, lambda: alerts.evaluate(w, only_if_stale=body.only_if_stale))


@router.get("/alerts/{alert_id}", response_model=AlertOut, tags=[AL])
def get_alert(alert_id: uuid.UUID, db: DbSession, actor: AlertReader) -> AlertOut:
    return alerts.alert_out(db, actor, alerts.get_alert(db, actor, alert_id), detail=True)


@router.post("/alerts/{alert_id}/acknowledge", response_model=AlertOut, tags=[AL])
def acknowledge_alert(alert_id: uuid.UUID, body: NoteIn, w: Manager) -> Response:
    return w.run(200, lambda: alerts.acknowledge(w, alert_id, body.note))


@router.post("/alerts/{alert_id}/resolve", response_model=AlertOut, tags=[AL])
def resolve_alert(alert_id: uuid.UUID, body: NoteIn, w: Manager) -> Response:
    return w.run(200, lambda: alerts.resolve(w, alert_id, body.note))


@router.post("/alerts/{alert_id}/dismiss", response_model=AlertOut, tags=[AL])
def dismiss_alert(alert_id: uuid.UUID, body: ReasonIn, w: Dismisser) -> Response:
    """Not for CRITICAL alerts. Suppresses the condition until it clears."""
    return w.run(200, lambda: alerts.dismiss(w, alert_id, body.reason))


@router.get("/alert-rules", response_model=list[AlertRuleOut], tags=[AL])
def list_rules(db: DbSession, actor: AlertReader) -> list[AlertRuleOut]:
    return alerts.list_rules(db, actor)


@router.post("/alert-rules", response_model=AlertRuleOut, status_code=201, tags=[AL])
def create_rule(body: AlertRuleCreate, w: Configurer) -> Response:
    """A warehouse- and/or product-specific threshold overriding the global rule."""
    return w.run(201, lambda: alerts.create_rule(w, body))


@router.put("/alert-rules/{rule_id}", response_model=AlertRuleOut, tags=[AL])
def update_rule(rule_id: uuid.UUID, body: AlertRuleUpdate, w: Configurer) -> Response:
    return w.run(200, lambda: alerts.update_rule(w, rule_id, body))


@router.delete("/alert-rules/{rule_id}", status_code=204, tags=[AL])
def delete_rule(rule_id: uuid.UUID, w: Configurer) -> Response:
    """Overrides only; global rules can be disabled but not deleted."""
    return w.run(204, lambda: alerts.delete_rule(w, rule_id))


# ============================================================================ reports


def _rf(
    q: Q = None,
    warehouse_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    grade_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    supplier_id: uuid.UUID | None = None,
) -> reports.RF:
    return reports.RF(q, warehouse_id, product_id, grade_id, date_from, date_to, supplier_id)


RFilter = Annotated[reports.RF, Depends(_rf)]
Sort = Annotated[str | None, Query(max_length=40)]


@router.get("/reports", response_model=list[ReportInfo], tags=[RP])
def report_catalog(
    actor: ReportReader, suite: Literal["warehouse", "simple"] = "warehouse"
) -> list[ReportInfo]:
    """Reports of one suite (the original warehouse workflow by default; `simple` for the
    simplified stock system) that the user may open."""
    return reports.catalog(actor, suite)


@router.get("/reports/{key}", response_model=ReportResult, tags=[RP])
def run_report(
    key: str,
    db: DbSession,
    actor: ReportReader,
    f: RFilter,
    sort: Sort = None,
    page: PageN = 1,
    page_size: PageSize = 50,
) -> ReportResult:
    return reports.run(db, actor, key, f, sort=sort, page=page, page_size=page_size)


@router.get("/reports/{key}/export", tags=[RP], response_class=Response)
def export_report(
    key: str,
    db: DbSession,
    actor: Exporter,
    f: RFilter,
    format: Literal["csv", "pdf"] = "csv",
    sort: Sort = None,
) -> Response:
    """Same query and filters as the report view (up to the configured row cap)."""
    r, rows, truncated = reports.export_rows(db, actor, key, f, sort)
    stamp = business_today().isoformat()
    headers = {
        "Content-Disposition": f'attachment; filename="invtrack-{r.key}-{stamp}.{format}"',
        "X-Report-Rows": str(len(rows)),
        "X-Report-Truncated": "true" if truncated else "false",
    }
    if format == "csv":
        return Response(
            reports.to_csv(r, rows), media_type="text/csv; charset=utf-8", headers=headers
        )
    return Response(
        reports.to_pdf(r, rows, f, truncated), media_type="application/pdf", headers=headers
    )
