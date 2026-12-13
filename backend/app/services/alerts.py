"""Alerts Center and alert-rule configuration (Phase 6).

Lifecycle: ACTIVE → ACKNOWLEDGED → RESOLVED; ACTIVE / ACKNOWLEDGED → DISMISSED (not for
CRITICAL alerts). The engine also resolves alerts automatically when their condition clears.
A manually resolved alert whose condition still holds is raised again on the next
evaluation (the problem still exists). Dismissing suppresses the condition until it clears.
Status changes and rule changes are audit logged; alert history is kept in alert_events.
"""

import uuid
from typing import Any

from sqlalchemy import Select, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.time import utcnow
from app.models.alerts import Alert, AlertEvent, AlertRule
from app.models.master import Product
from app.models.warehouse import Warehouse
from app.schemas.common import Ref
from app.schemas.insight import (
    AlertEventOut,
    AlertOut,
    AlertRuleCreate,
    AlertRuleOut,
    AlertRuleUpdate,
    AlertRuleWrite,
    EvaluationOut,
)
from app.services import alert_engine, audit, crud
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.procurement import user_refs

PATHS = {
    "batch": "/inventory/batches/{id}",
    "product": "/inventory/products/{id}",
    "purchase_order": "/purchase-orders/{id}",
    "goods_receipt": "/receiving/{id}",
    "sales_order": "/sales-orders/{id}",
    "picking_task": "/picking/{id}",
    "dispatch": "/dispatches/{id}",
    "warehouse": "/wastage",
}
SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]


def _scope[S: Select[*tuple[Any, ...]]](stmt: S, actor: Actor) -> S:
    """Warehouse alerts of the user's warehouses, plus product-level alerts without a warehouse
    (the simplified system's low-stock alerts, which apply to the product as a whole)."""
    if actor.all_warehouses:
        return stmt
    return stmt.where(
        or_(
            Alert.warehouse_id.is_(None),
            Alert.warehouse_id.in_(set(actor.warehouse_ids) or {uuid.UUID(int=0)}),
        )
    )


def get_alert(db: Session, actor: Actor, alert_id: uuid.UUID, *, lock: bool = False) -> Alert:
    stmt = _scope(select(Alert).where(Alert.id == alert_id), actor)
    if lock:
        stmt = stmt.with_for_update(of=Alert).execution_options(populate_existing=True)
    a = db.scalar(stmt)
    if a is None:
        raise NotFound("Alert not found.")
    return a


def allowed_actions(actor: Actor, a: Alert) -> list[str]:
    out = []
    if a.status == "ACTIVE" and actor.has(P.ALERTS_MANAGE):
        out.append("acknowledge")
    if a.status in ("ACTIVE", "ACKNOWLEDGED") and actor.has(P.ALERTS_MANAGE):
        out.append("resolve")
    if (
        a.status in ("ACTIVE", "ACKNOWLEDGED")
        and a.severity != "CRITICAL"
        and actor.has(P.ALERTS_DISMISS)
    ):
        out.append("dismiss")
    return out


def alert_out(
    db: Session,
    actor: Actor,
    a: Alert,
    *,
    detail: bool = False,
    refs: dict[str, dict[uuid.UUID, Any]] | None = None,
) -> AlertOut:
    events = (
        list(
            db.scalars(
                select(AlertEvent).where(AlertEvent.alert_id == a.id).order_by(AlertEvent.at)
            )
        )
        if detail
        else []
    )
    users = user_refs(
        db, {a.acknowledged_by, a.resolved_by, a.dismissed_by} | {e.actor_id for e in events}
    )
    refs = refs or {}
    wh = refs.get("wh", {}).get(a.warehouse_id) if a.warehouse_id else None
    if a.warehouse_id and wh is None:
        wh = db.get(Warehouse, a.warehouse_id)
    prod = refs.get("prod", {}).get(a.product_id) if a.product_id else None
    if a.product_id and prod is None:
        prod = db.get(Product, a.product_id)
    path = PATHS.get(a.entity_type)
    return AlertOut(
        id=a.id,
        alert_type=a.alert_type,
        severity=a.severity,
        title=a.title,
        description=a.description,
        entity_type=a.entity_type,
        entity_id=a.entity_id,
        entity_label=a.entity_label,
        entity_path=path.format(id=a.entity_id) if path else None,
        warehouse=Ref.model_validate(wh) if wh else None,
        product=Ref(id=prod.id, code=prod.sku, name=prod.name) if prod else None,
        status=a.status,
        details=a.details or {},
        first_seen_at=a.first_seen_at,
        last_seen_at=a.last_seen_at,
        occurrences=a.occurrences,
        condition_cleared_at=a.condition_cleared_at,
        acknowledged_by=users.get(a.acknowledged_by) if a.acknowledged_by else None,
        acknowledged_at=a.acknowledged_at,
        resolved_by=users.get(a.resolved_by) if a.resolved_by else None,
        resolved_at=a.resolved_at,
        resolution=a.resolution,
        resolution_note=a.resolution_note,
        dismissed_by=users.get(a.dismissed_by) if a.dismissed_by else None,
        dismissed_at=a.dismissed_at,
        dismiss_reason=a.dismiss_reason,
        history=[
            AlertEventOut(
                id=e.id,
                event=e.event,
                actor=users.get(e.actor_id) if e.actor_id else None,
                at=e.at,
                note=e.note,
            )
            for e in events
        ],
        actions=allowed_actions(actor, a),
    )


def list_alerts(
    db: Session,
    actor: Actor,
    *,
    q: str | None,
    status: list[str] | None,
    severity: list[str] | None,
    alert_type: list[str] | None,
    warehouse_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[AlertOut], int]:
    from sqlalchemy import case  # noqa: PLC0415

    rank = case({s: i for i, s in enumerate(SEVERITY_ORDER)}, value=Alert.severity)
    stmt = _scope(select(Alert), actor).order_by(rank, Alert.last_seen_at.desc())
    cond = crud.search_filter(q, Alert.title, Alert.entity_label, Alert.description)
    if cond is not None:
        stmt = stmt.where(cond)
    if status:
        stmt = stmt.where(Alert.status.in_(status))
    if severity:
        stmt = stmt.where(Alert.severity.in_(severity))
    if alert_type:
        stmt = stmt.where(Alert.alert_type.in_(alert_type))
    if warehouse_id:
        stmt = stmt.where(Alert.warehouse_id == warehouse_id)
    rows, total = crud.paginate(db, stmt, page, page_size)
    refs: dict[str, dict[uuid.UUID, Any]] = (
        {
            "wh": {
                w.id: w
                for w in db.scalars(
                    select(Warehouse).where(Warehouse.id.in_({a.warehouse_id for a in rows}))
                )
            },
            "prod": {
                p.id: p
                for p in db.scalars(
                    select(Product).where(Product.id.in_({a.product_id for a in rows}))
                )
            },
        }
        if rows
        else {}
    )
    return [alert_out(db, actor, a, refs=refs) for a in rows], total


# ----------------------------------------------------------------------------- evaluation


def evaluate(w: WriteContext, *, only_if_stale: bool) -> EvaluationOut:
    if not only_if_stale and not w.actor.has(P.ALERTS_MANAGE):
        raise Forbidden("Only alert managers can force a re-evaluation.")
    ran, ev = alert_engine.evaluate(
        w.db,
        actor_id=w.actor.id,
        source="MANUAL" if not only_if_stale else "AUTO",
        only_if_stale=only_if_stale,
    )
    return EvaluationOut(
        ran=ran,
        started_at=ev.started_at if ev else None,
        finished_at=ev.finished_at if ev else None,
        raised=ev.raised if ev else 0,
        updated=ev.updated if ev else 0,
        resolved=ev.resolved if ev else 0,
        last_evaluated_at=alert_engine.last_evaluated(w.db),
    )


# ----------------------------------------------------------------------------- lifecycle


def _record(w: WriteContext, a: Alert, action: AuditAction, before: str, note: str | None) -> None:
    audit.record(
        w.db,
        action=action,
        entity_type="alert",
        entity_id=a.id,
        actor_id=w.actor.id,
        meta=w.meta,
        before={"status": before},
        after={"status": a.status, "note": note, "alert_type": a.alert_type, "title": a.title},
    )


def acknowledge(w: WriteContext, alert_id: uuid.UUID, note: str | None) -> AlertOut:
    a = get_alert(w.db, w.actor, alert_id, lock=True)
    if a.status != "ACTIVE":
        raise Conflict(f"Only active alerts can be acknowledged (this one is {a.status.lower()}).")
    a.status, a.acknowledged_by, a.acknowledged_at = "ACKNOWLEDGED", w.actor.id, utcnow()
    a.version += 1
    w.db.add(AlertEvent(alert_id=a.id, event="ACKNOWLEDGED", actor_id=w.actor.id, note=note))
    w.db.flush()
    _record(w, a, AuditAction.ACKNOWLEDGE, "ACTIVE", note)
    return alert_out(w.db, w.actor, a, detail=True)


def resolve(w: WriteContext, alert_id: uuid.UUID, note: str | None) -> AlertOut:
    a = get_alert(w.db, w.actor, alert_id, lock=True)
    if a.status not in ("ACTIVE", "ACKNOWLEDGED"):
        raise Conflict(f"This alert is already {a.status.lower()}.")
    before = a.status
    a.status, a.resolution, a.resolved_by, a.resolved_at, a.resolution_note = (
        "RESOLVED",
        "MANUAL",
        w.actor.id,
        utcnow(),
        note,
    )
    a.version += 1
    w.db.add(AlertEvent(alert_id=a.id, event="RESOLVED", actor_id=w.actor.id, note=note))
    w.db.flush()
    _record(w, a, AuditAction.RESOLVE, before, note)
    return alert_out(w.db, w.actor, a, detail=True)


def dismiss(w: WriteContext, alert_id: uuid.UUID, reason: str) -> AlertOut:
    a = get_alert(w.db, w.actor, alert_id, lock=True)
    if a.status not in ("ACTIVE", "ACKNOWLEDGED"):
        raise Conflict(f"This alert is already {a.status.lower()}.")
    if a.severity == "CRITICAL":
        raise Conflict(
            "Critical alerts cannot be dismissed; resolve the underlying problem instead."
        )
    before = a.status
    a.status, a.dismissed_by, a.dismissed_at, a.dismiss_reason = (
        "DISMISSED",
        w.actor.id,
        utcnow(),
        reason,
    )
    a.version += 1
    w.db.add(AlertEvent(alert_id=a.id, event="DISMISSED", actor_id=w.actor.id, note=reason))
    w.db.flush()
    _record(w, a, AuditAction.DISMISS, before, reason)
    return alert_out(w.db, w.actor, a, detail=True)


# ----------------------------------------------------------------------------- rules


def rule_out(
    db: Session, r: AlertRule, refs: dict[str, dict[uuid.UUID, Any]] | None = None
) -> AlertRuleOut:
    refs = refs or {}
    wh = (
        (refs.get("wh", {}).get(r.warehouse_id) or db.get(Warehouse, r.warehouse_id))
        if r.warehouse_id
        else None
    )
    prod = (
        (refs.get("prod", {}).get(r.product_id) or db.get(Product, r.product_id))
        if r.product_id
        else None
    )
    users = user_refs(db, {r.updated_by})
    return AlertRuleOut(
        id=r.id,
        rule_type=r.rule_type,
        warehouse=Ref.model_validate(wh) if wh else None,
        product=Ref(id=prod.id, code=prod.sku, name=prod.name) if prod else None,
        threshold_kg=r.threshold_kg,
        threshold_crates=r.threshold_crates,
        threshold_pct=r.threshold_pct,
        threshold_days=r.threshold_days,
        threshold_hours=r.threshold_hours,
        severity=r.severity,
        is_enabled=r.is_enabled,
        description=r.description,
        updated_by=users.get(r.updated_by) if r.updated_by else None,
        updated_at=r.updated_at,
        version=r.version,
        fields=alert_engine.RULE_FIELDS[r.rule_type],
    )


def list_rules(db: Session, actor: Actor) -> list[AlertRuleOut]:
    rules = list(db.scalars(select(AlertRule)))
    if not actor.all_warehouses:  # warehouse-specific overrides only for accessible warehouses
        rules = [
            r for r in rules if r.warehouse_id is None or actor.can_access_warehouse(r.warehouse_id)
        ]
    order = {t: i for i, t in enumerate(alert_engine.RULE_FIELDS)}
    refs: dict[str, dict[uuid.UUID, Any]] = {
        "wh": {w.id: w for w in db.scalars(select(Warehouse))},
        "prod": {p.id: p for p in db.scalars(select(Product))},
    }
    rules.sort(
        key=lambda r: (order[r.rule_type], r.warehouse_id is not None, r.product_id is not None)
    )
    return [rule_out(db, r, refs) for r in rules]


def _validate(rule_type: str, body: AlertRuleWrite) -> dict[str, Any]:
    allowed = set(alert_engine.RULE_FIELDS[rule_type])
    values = {
        k: getattr(body, k)
        for k in (
            "threshold_kg",
            "threshold_crates",
            "threshold_pct",
            "threshold_days",
            "threshold_hours",
        )
    }
    extra = [k for k, v in values.items() if v is not None and k not in allowed]
    if extra:
        raise Unprocessable(f"{rule_type} does not use {', '.join(extra)}.", field=extra[0])
    if body.is_enabled and allowed and all(values[k] is None for k in allowed):
        raise Unprocessable(
            f"Set at least one of {', '.join(sorted(allowed))} to enable this rule.",
            field=sorted(allowed)[0],
        )
    if (
        rule_type == "HIGH_WASTAGE"
        and body.is_enabled
        and (values["threshold_pct"] is None or not values["threshold_days"])
    ):
        raise Unprocessable(
            "High wastage needs both a percentage and a window in days.", field="threshold_pct"
        )
    return values


def _snap(r: AlertRule) -> dict[str, Any]:
    return {
        k: getattr(r, k)
        for k in (
            "rule_type",
            "warehouse_id",
            "product_id",
            "threshold_kg",
            "threshold_crates",
            "threshold_pct",
            "threshold_days",
            "threshold_hours",
            "severity",
            "is_enabled",
        )
    }


def update_rule(w: WriteContext, rule_id: uuid.UUID, body: AlertRuleUpdate) -> AlertRuleOut:
    r = w.db.scalar(
        select(AlertRule)
        .where(AlertRule.id == rule_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if r is None or (r.warehouse_id and not w.actor.can_access_warehouse(r.warehouse_id)):
        raise NotFound("Alert rule not found.")
    crud.check_version(r, body.version)
    values = _validate(r.rule_type, body)
    before = _snap(r)
    for k, v in values.items():
        setattr(r, k, v)
    r.severity, r.is_enabled, r.updated_by = body.severity, body.is_enabled, w.actor.id
    r.version += 1
    w.db.flush()
    w.db.refresh(r)
    b, a = audit.diff(before, _snap(r))
    if a:
        audit.record(
            w.db,
            action=AuditAction.UPDATE,
            entity_type="alert_rule",
            entity_id=r.id,
            actor_id=w.actor.id,
            meta=w.meta,
            before=b,
            after=a,
        )
    return rule_out(w.db, r)


def create_rule(w: WriteContext, body: AlertRuleCreate) -> AlertRuleOut:
    if body.warehouse_id is None and body.product_id is None:
        raise Unprocessable(
            "A new rule must target a warehouse and/or a product; edit the global rule instead.",
            field="product_id",
        )
    if body.warehouse_id and not w.actor.can_access_warehouse(body.warehouse_id):
        raise Forbidden("You do not have access to this warehouse.")
    if body.warehouse_id and w.db.get(Warehouse, body.warehouse_id) is None:
        raise Unprocessable("Warehouse not found.", field="warehouse_id")
    if body.product_id and w.db.get(Product, body.product_id) is None:
        raise Unprocessable("Product not found.", field="product_id")
    values = _validate(body.rule_type, body)
    r = AlertRule(
        rule_type=body.rule_type,
        warehouse_id=body.warehouse_id,
        product_id=body.product_id,
        severity=body.severity,
        is_enabled=body.is_enabled,
        updated_by=w.actor.id,
        **values,
    )
    w.db.add(r)
    try:
        with w.db.begin_nested():
            w.db.flush()
    except IntegrityError as exc:
        raise Conflict("A rule for this type and scope already exists; edit it instead.") from exc
    w.db.refresh(r)
    audit.record(
        w.db,
        action=AuditAction.CREATE,
        entity_type="alert_rule",
        entity_id=r.id,
        actor_id=w.actor.id,
        meta=w.meta,
        after=_snap(r),
    )
    return rule_out(w.db, r)


def delete_rule(w: WriteContext, rule_id: uuid.UUID) -> None:
    r = w.db.scalar(select(AlertRule).where(AlertRule.id == rule_id).with_for_update())
    if r is None or (r.warehouse_id and not w.actor.can_access_warehouse(r.warehouse_id)):
        raise NotFound("Alert rule not found.")
    if r.warehouse_id is None and r.product_id is None:
        raise Conflict("Global rules cannot be deleted; disable them instead.")
    snap = _snap(r)
    w.db.delete(r)
    w.db.flush()
    audit.record(
        w.db,
        action=AuditAction.DELETE,
        entity_type="alert_rule",
        entity_id=rule_id,
        actor_id=w.actor.id,
        meta=w.meta,
        before=snap,
    )
