"""Phase 6: dashboard KPIs, analytics, expiry monitoring, valuation, alerts and reports."""

import io
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pypdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import business_today, utcnow
from app.models.alerts import Alert, AlertEvent, AlertRule
from app.models.audit import AuditLog
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch
from tests.conftest import login
from tests.phase5_helpers import Env5, allocated_order, build, line, make_batch, post

D = Decimal
TODAY = business_today()
API = "/api/v1"


@pytest.fixture
def e(client: TestClient, db: Session, make_user: Any, make_warehouse: Any) -> Env5:
    return build(client, db, make_user, make_warehouse)


def get(client: TestClient, h: dict[str, str], path: str, expect: int = 200, **params: Any) -> Any:
    r = client.get(f"{API}{path}", params=params, headers=h)
    assert r.status_code == expect, r.text
    return r.json() if expect == 200 else r


@pytest.fixture
def stocked(client: TestClient, db: Session, e: Env5) -> dict[str, str]:
    """A: fresh 10/200 (best-before +10, B1), expired 4/80 (best-before −1, B2), quarantine
    3/60, 7/140 awaiting putaway; B grade 6/120 with an estimate +2 days (B2)."""
    ids = {
        "fresh": make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200", best_before=TODAY + timedelta(days=10)),
        "expired": make_batch(client, db, e, bin_=e.locs.bin2, crates=4, kg="80", best_before=TODAY - timedelta(days=1)),
        "quar": make_batch(client, db, e, bin_=e.locs.quarantine, crates=3, kg="60", quarantine=True),
        "pending": make_batch(client, db, e, bin_=e.locs.bin2, crates=7, kg="140", put_away=(0, "0")),
        "b": make_batch(client, db, e, bin_=e.locs.bin2, crates=6, kg="120", grade="B", estimated=TODAY + timedelta(days=2)),
    }  # fmt: skip
    allocated_order(client, e, [line(e, 2, "40")])  # reserves 2 / 40 of the fresh batch
    return ids


def evaluate(client: TestClient, h: dict[str, str], force: bool = True) -> Any:
    r = post(client, h, "/alerts/evaluate", {"only_if_stale": not force})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ dashboard


def test_kpis_are_separate_and_exclude_expired_and_quarantine(
    client: TestClient, e: Env5, stocked: dict[str, str]
) -> None:
    s = get(
        client, e.people["manager"], "/dashboard/summary", warehouse_id=str(e.world.warehouse.id)
    )
    st = s["stock"]
    assert st["saleable"] == {
        "crates": 16,
        "kg": "320.000",
    }  # fresh 10 + grade B 6 (expired excluded)
    assert st["reserved"] == {"crates": 2, "kg": "40.000"}
    assert st["available"] == {"crates": 14, "kg": "280.000"}
    assert st["expired"] == {"crates": 4, "kg": "80.000"}
    assert st["quarantine"] == {"crates": 3, "kg": "60.000"}
    assert st["pending_putaway"] == {"crates": 7, "kg": "140.000"}
    b = s["batches"]
    assert (b["active"], b["expired"], b["expiring_soon"], b["expiring_window_days"]) == (
        4,
        1,
        1,
        3,
    )
    d = s["documents"]
    assert (d["active_sales_orders"], d["pending_reservations"], d["reserved_qty"]) == (
        1,
        1,
        {"crates": 2, "kg": "40.000"},
    )


def test_dashboard_filters(client: TestClient, e: Env5, stocked: dict[str, str]) -> None:
    h = e.people["manager"]
    b = get(client, h, "/dashboard/summary", grade_id=str(e.grades["B"].id))["stock"]
    assert b["saleable"] == {"crates": 6, "kg": "120.000"} and b["quarantine"]["crates"] == 0
    put = get(client, h, "/dashboard/summary", batch_status="PENDING_PUTAWAY")["stock"]
    assert put["saleable"]["crates"] == 0 and put["pending_putaway"]["crates"] == 7
    other = get(client, h, "/dashboard/summary", product_id=str(e.world.lemon.id))["stock"]
    assert other["saleable"]["crates"] == 0
    assert get(client, e.people["staff2"], "/dashboard/summary")["stock"]["saleable"]["crates"] == 0
    get(
        client,
        e.people["staff2"],
        "/dashboard/summary",
        403,
        warehouse_id=str(e.world.warehouse.id),
    )
    bad = client.get(
        f"{API}/dashboard/summary",
        params={"date_from": str(TODAY), "date_to": str(TODAY - timedelta(days=1))},
        headers=h,
    )
    assert bad.status_code == 422


def test_distribution_by_grade_and_location(
    client: TestClient, e: Env5, stocked: dict[str, str]
) -> None:
    d = get(client, e.people["manager"], "/dashboard/inventory")
    grades = {r["sub_label"]: r for r in d["by_grade"]}
    assert (
        grades["A"]["saleable"] == {"crates": 10, "kg": "200.000"}
        and grades["A"]["expired"]["crates"] == 4
    )
    assert (
        grades["B"]["saleable"]["crates"] == 6 and grades["REJECTED"]["quarantine"]["crates"] == 3
    )
    zones = {r["label"]: r for r in d["by_location"]}
    assert zones["Z1"]["saleable"]["crates"] == 16 and zones["QA1"]["quarantine"]["crates"] == 3
    total = sum(r["saleable"]["crates"] for r in d["by_warehouse"])
    assert total == 16  # no double counting across groupings


def test_dashboard_is_read_only(
    client: TestClient, db: Session, e: Env5, stocked: dict[str, str]
) -> None:
    def snapshot() -> tuple[Any, ...]:
        db.expire_all()
        return (
            db.scalar(select(func.count()).select_from(InventoryMovement)),
            tuple(db.execute(select(func.sum(InventoryBalance.crates), func.sum(InventoryBalance.kg),
                                    func.sum(InventoryBalance.reserved_crates))).one()),
            tuple(db.execute(select(func.sum(Batch.unassigned_crates))).one()),
        )  # fmt: skip

    before = snapshot()
    h = e.people["admin"]
    for path in ("/dashboard/summary", "/dashboard/inventory", "/dashboard/movements", "/dashboard/aging",
                 "/dashboard/expiry", "/analytics/expiry", "/analytics/valuation", "/reports/inventory"):  # fmt: skip
        get(client, h, path)
    evaluate(client, h)
    assert snapshot() == before


# ------------------------------------------------------------------ analytics


def test_movements_count_transfers_once_as_internal(
    client: TestClient, e: Env5, stocked: dict[str, str]
) -> None:
    h = e.people["manager"]
    tr = {"batch_id": stocked["b"], "source_location_id": str(e.locs.bin2.id), "dest_location_id": str(e.locs.bin1.id),
          "crates": 2, "kg": "40", "reason": "Consolidate", "submit": True}  # fmt: skip
    t = post(client, e.people["staff"], "/transfers", tr).json()
    post(client, h, f"/transfers/{t['id']}/approve")
    assert post(client, e.people["staff"], f"/transfers/{t['id']}/complete").status_code == 200
    m = get(client, h, "/dashboard/movements", granularity="day")
    tot = m["totals"]
    assert tot["transferred"] == {"crates": 2, "kg": "40.000"}  # counted once (OUT side only)
    assert tot["put_away"] == {"crates": 23, "kg": "460.000"}  # 10 + 4 + 3 + 6; transfers never add
    assert tot["dispatched"] == {"crates": 0, "kg": "0"}
    # "Received" comes from verified GRN lines (the helper's single GRN line: 10 000 crates).
    assert tot["received"] == {"crates": 10000, "kg": "100000.000"}
    assert len(m["points"]) == 1 and m["points"][0]["period_start"] == str(TODAY)


def test_aging_buckets(client: TestClient, db: Session, e: Env5) -> None:
    make_batch(client, db, e, bin_=e.locs.bin1, crates=1, kg="10", received_days_ago=0)
    make_batch(client, db, e, bin_=e.locs.bin1, crates=2, kg="20", received_days_ago=5)
    make_batch(client, db, e, bin_=e.locs.bin2, crates=3, kg="30", received_days_ago=20)
    make_batch(client, db, e, bin_=e.locs.bin2, crates=4, kg="40", received_days_ago=45)
    a = {
        b["bucket"]: b["saleable"]["crates"]
        for b in get(client, e.people["manager"], "/dashboard/aging")["buckets"]
    }
    assert a == {"0-3": 1, "4-7": 2, "8-14": 0, "15-30": 3, "30+": 4}


def test_expiry_classification(client: TestClient, db: Session, e: Env5) -> None:
    def mk(**kw: Any) -> None:
        make_batch(client, db, e, bin_=e.locs.bin1, crates=1, kg="10", **kw)

    mk(best_before=TODAY - timedelta(days=1))
    mk(estimated=TODAY - timedelta(days=1))
    mk(best_before=TODAY + timedelta(days=1))
    mk(estimated=TODAY + timedelta(days=3))
    mk(best_before=TODAY + timedelta(days=6))
    mk(best_before=TODAY + timedelta(days=12))
    mk(best_before=TODAY + timedelta(days=30))
    mk()
    ex = get(client, e.people["manager"], "/analytics/expiry")
    classes = {c["expiry_class"]: c["batches"] for c in ex["classes"]}
    assert classes == {"EXPIRED": 1, "ESTIMATE_PASSED": 1, "WITHIN_1": 1, "WITHIN_3": 1, "WITHIN_7": 1,
                       "WITHIN_15": 1, "SAFE": 1, "NO_DATE": 1}  # fmt: skip
    est = next(r for r in ex["rows"] if r["expiry_class"] == "WITHIN_3")
    assert (est["basis"], est["days_left"]) == ("ESTIMATED_EXPIRY", 3)  # estimates stay labelled
    only = get(client, e.people["manager"], "/analytics/expiry", expiry_class="EXPIRED")
    assert only["total"] == 1 and only["rows"][0]["basis"] == "BEST_BEFORE"
    get(client, e.people["staff"], "/analytics/expiry", 403)  # staff has dashboard, not analytics


def test_valuation_uses_po_prices_and_reports_coverage(
    client: TestClient, db: Session, e: Env5
) -> None:
    b1 = make_batch(client, db, e, bin_=e.locs.bin1, crates=10, kg="200")
    v = get(client, e.people["manager"], "/analytics/valuation")
    assert (
        v["value"] == "0.00" and v["unpriced_batches"] == 1 and not v["complete"] and v["warning"]
    )
    batch = db.get(Batch, uuid.UUID(b1))
    assert batch is not None
    item = db.get(PurchaseOrderItem, batch.po_item_id)
    assert item is not None
    item.unit_price, item.price_unit = D("50.00"), "KG"
    db.commit()
    # A batch from a different, unpriced PO line in the other warehouse chain.
    make_batch(client, db, e, bin_=e.locs2.bin1, crates=5, kg="100", warehouse=e.wh2)
    v = get(client, e.people["admin"], "/analytics/valuation")
    assert v["value"] == "10000.00"  # 200 kg × 50, the unpriced batch is not valued
    assert (v["priced"], v["on_hand"]) == (
        {"crates": 10, "kg": "200.000"},
        {"crates": 15, "kg": "300.000"},
    )
    assert v["coverage_kg_pct"] == "66.7" and v["unpriced_batches"] == 1 and v["warning"]
    item.unit_price, item.price_unit = D("12.50"), "CRATE"
    db.commit()
    v = get(
        client, e.people["manager"], "/analytics/valuation", warehouse_id=str(e.world.warehouse.id)
    )
    assert v["value"] == "125.00" and v["complete"] and v["warning"] is None


# ------------------------------------------------------------------ alerts


def alerts(client: TestClient, h: dict[str, str], **params: Any) -> list[dict[str, Any]]:
    return list(get(client, h, "/alerts", page_size=200, **params)["items"])


def test_expiry_alerts_are_generated_once_and_auto_resolve(
    client: TestClient, db: Session, e: Env5, stocked: dict[str, str]
) -> None:
    h = e.people["manager"]
    r1 = evaluate(client, h)
    assert r1["ran"] and r1["raised"] >= 2
    open1 = alerts(client, h, status=["ACTIVE"])
    types = sorted(
        a["alert_type"] for a in open1 if a["entity_id"] in (stocked["expired"], stocked["b"])
    )
    assert types == ["EXPIRED", "EXPIRING"]
    expired = next(a for a in open1 if a["alert_type"] == "EXPIRED")
    assert (
        expired["severity"] == "CRITICAL"
        and expired["entity_path"] == f"/inventory/batches/{stocked['expired']}"
    )
    evaluate(client, h)
    evaluate(client, h)
    assert len(alerts(client, h, status=["ACTIVE"])) == len(open1)  # no duplicates
    assert db.scalar(select(Alert.occurrences).where(Alert.id == uuid.UUID(expired["id"]))) == 3
    # The expired stock is written off: the alert resolves itself on the next run.
    w = post(client, e.people["staff"], "/wastage", {"batch_id": stocked["expired"], "location_id": str(e.locs.bin2.id),
             "crates": 4, "kg": "80", "reason": "QUALITY_DETERIORATION", "description": "Past best-before", "submit": True})  # fmt: skip
    post(client, h, f"/wastage/{w.json()['id']}/approve")
    assert post(client, h, f"/wastage/{w.json()['id']}/apply").status_code == 200
    r = evaluate(client, h)
    assert r["resolved"] >= 1
    a = get(client, h, f"/alerts/{expired['id']}")
    assert (a["status"], a["resolution"]) == ("RESOLVED", "AUTO")
    assert [x["event"] for x in a["history"]] == ["RAISED", "AUTO_RESOLVED"]


def test_stale_only_evaluation_is_throttled(client: TestClient, e: Env5) -> None:
    h = e.people["staff"]
    assert (
        post(client, h, "/alerts/evaluate", {"only_if_stale": False}).status_code == 403
    )  # force = manage only
    first = evaluate(client, e.people["manager"])
    assert first["ran"]
    assert evaluate(client, h, force=False)["ran"] is False  # just ran: skipped


def test_acknowledge_resolve_and_history(
    client: TestClient, db: Session, e: Env5, stocked: dict[str, str]
) -> None:
    evaluate(client, e.people["manager"])
    a = next(x for x in alerts(client, e.people["manager"]) if x["alert_type"] == "EXPIRING")
    assert post(client, e.people["staff"], f"/alerts/{a['id']}/acknowledge", {}).status_code == 403
    ack = post(
        client, e.people["manager"], f"/alerts/{a['id']}/acknowledge", {"note": "Moving to front"}
    ).json()
    assert ack["status"] == "ACKNOWLEDGED" and ack["acknowledged_by"]
    assert (
        post(client, e.people["manager"], f"/alerts/{a['id']}/acknowledge", {}).status_code == 409
    )
    res = post(
        client, e.people["manager"], f"/alerts/{a['id']}/resolve", {"note": "Sold to Lahore Fresh"}
    ).json()
    assert (res["status"], res["resolution"]) == ("RESOLVED", "MANUAL")
    assert [x["event"] for x in res["history"]] == ["RAISED", "ACKNOWLEDGED", "RESOLVED"]
    acts = {x.action for x in db.scalars(select(AuditLog).where(AuditLog.entity_id == a["id"]))}
    assert {"ACKNOWLEDGE", "RESOLVE"} <= acts
    # Still expiring: the next evaluation raises it again (the problem still exists).
    evaluate(client, e.people["manager"])
    again = [
        x
        for x in alerts(client, e.people["manager"], status=["ACTIVE"])
        if x["alert_type"] == "EXPIRING"
    ]
    assert len(again) == 1 and again[0]["id"] != a["id"]


def test_dismiss_rules(client: TestClient, e: Env5, stocked: dict[str, str]) -> None:
    h = e.people["manager"]
    evaluate(client, h)
    crit = next(x for x in alerts(client, h) if x["alert_type"] == "EXPIRED")
    assert (
        post(client, h, f"/alerts/{crit['id']}/dismiss", {"reason": "Not relevant"}).status_code
        == 409
    )
    soon = next(x for x in alerts(client, h) if x["alert_type"] == "EXPIRING")
    assert (
        post(
            client, e.people["staff"], f"/alerts/{soon['id']}/dismiss", {"reason": "Not relevant"}
        ).status_code
        == 403
    )
    d = post(
        client, h, f"/alerts/{soon['id']}/dismiss", {"reason": "Already promised to a customer"}
    ).json()
    assert d["status"] == "DISMISSED"
    evaluate(client, h)
    assert not [
        x for x in alerts(client, h, status=["ACTIVE"]) if x["alert_type"] == "EXPIRING"
    ]  # stays suppressed


def test_alert_visibility_is_warehouse_scoped(
    client: TestClient, e: Env5, stocked: dict[str, str]
) -> None:
    evaluate(client, e.people["manager"])
    assert alerts(client, e.people["staff"])  # warehouse 1
    # Warehouse 2 has no warehouse alerts. (Product-level alerts, warehouse = None, such as the
    # simplified product-wide low-stock alert, are shown to every warehouse; see Phase 6.)
    assert [a for a in alerts(client, e.people["staff2"]) if a["warehouse"]] == []
    some = next(a for a in alerts(client, e.people["staff"]) if a["warehouse"])
    assert client.get(f"{API}/alerts/{some['id']}", headers=e.people["staff2"]).status_code == 404


def test_threshold_configuration(
    client: TestClient, db: Session, e: Env5, stocked: dict[str, str]
) -> None:
    rules = get(client, e.people["admin"], "/alert-rules")
    low = next(r for r in rules if r["rule_type"] == "LOW_STOCK" and r["product"] is None)
    assert low["is_enabled"] is False and low["fields"] == ["threshold_kg", "threshold_crates"]
    body = {
        "rule_type": "LOW_STOCK",
        "product_id": str(e.world.orange.id),
        "threshold_kg": "500",
        "severity": "HIGH",
    }
    assert (
        post(client, e.people["manager"], "/alert-rules", body).status_code == 403
    )  # configure = admin only
    bad = post(client, e.people["admin"], "/alert-rules", {**body, "threshold_kg": None})
    assert bad.status_code == 422
    wrong_field = post(client, e.people["admin"], "/alert-rules", {**body, "threshold_hours": 3})
    assert wrong_field.status_code == 422
    r = post(client, e.people["admin"], "/alert-rules", body)
    assert r.status_code == 201, r.text
    assert (
        post(client, e.people["admin"], "/alert-rules", body).status_code == 409
    )  # same scope twice
    evaluate(client, e.people["manager"])
    lows = [a for a in alerts(client, e.people["manager"]) if a["alert_type"] == "LOW_STOCK"]
    w1 = [a for a in lows if a["warehouse"] and a["warehouse"]["id"] == str(e.world.warehouse.id)]
    assert (
        len(w1) == 1 and w1[0]["details"]["available_kg"] == "280.000"
    )  # 320 saleable − 40 reserved
    # Raise the threshold below current stock: next run resolves it.
    rule_id = r.json()["id"]
    upd = client.put(f"{API}/alert-rules/{rule_id}", json={"threshold_kg": "100", "severity": "HIGH", "version": 1},
                     headers={**e.people["admin"], "Idempotency-Key": str(uuid.uuid4())})  # fmt: skip
    assert upd.status_code == 200, upd.text
    evaluate(client, e.people["manager"])
    assert get(client, e.people["manager"], f"/alerts/{w1[0]['id']}")["status"] == "RESOLVED"
    glob = next(x for x in rules if x["rule_type"] == "EXPIRING")
    dele = client.delete(
        f"{API}/alert-rules/{glob['id']}",
        headers={**e.people["admin"], "Idempotency-Key": str(uuid.uuid4())},
    )
    assert dele.status_code == 409  # global rules are disabled, not deleted
    assert (
        db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.entity_type == "alert_rule")
        )
        or 0 >= 2
    )


def test_workflow_alerts(client: TestClient, db: Session, e: Env5, stocked: dict[str, str]) -> None:
    rule = db.scalar(select(AlertRule).where(AlertRule.rule_type == "PENDING_PUTAWAY", AlertRule.warehouse_id.is_(None),
                                             AlertRule.product_id.is_(None)))  # fmt: skip
    assert rule is not None
    rule.threshold_hours = 0
    po = PurchaseOrder(po_number=f"PO-L-{uuid.uuid4().hex[:6]}", supplier_id=e.world.supplier.id,
                       warehouse_id=e.world.warehouse.id, order_date=TODAY - timedelta(days=10),
                       expected_date=TODAY - timedelta(days=3), status="APPROVED", created_by=e.users["manager"].id,
                       approved_by=e.users["admin"].id, approved_at=utcnow())  # fmt: skip
    po.items = [PurchaseOrderItem(line_no=1, product_id=e.world.orange.id, ordered_kg=D(100))]
    db.add(po)
    db.commit()
    evaluate(client, e.people["manager"])
    by_type = {a["alert_type"]: a for a in alerts(client, e.people["manager"])}
    assert by_type["PENDING_PUTAWAY"]["entity_id"] == stocked["pending"]
    assert (
        by_type["DELAYED_PO"]["entity_id"] == str(po.id)
        and by_type["DELAYED_PO"]["details"]["days_late"] == 3
    )
    rule.is_enabled = False
    db.commit()
    evaluate(client, e.people["manager"])
    assert (
        get(client, e.people["manager"], f"/alerts/{by_type['PENDING_PUTAWAY']['id']}")["status"]
        == "RESOLVED"
    )
    assert (db.scalar(select(func.count()).select_from(AlertEvent)) or 0) > 0


# ------------------------------------------------------------------ reports


def test_report_totals_match_dashboard(
    client: TestClient, e: Env5, stocked: dict[str, str]
) -> None:
    h = e.people["manager"]
    r = get(client, h, "/reports/inventory", warehouse_id=str(e.world.warehouse.id))
    t = r["totals"]
    assert (
        t["saleable_crates"],
        t["reserved_crates"],
        t["available_crates"],
        t["expired_crates"],
        t["quarantine_crates"],
    ) == (16, 2, 14, 4, 3)
    assert D(str(t["saleable_kg"])) == D("320")
    assert {c["key"] for c in r["columns"]} >= {"saleable_kg", "available_kg"}


def test_report_filters_pagination_and_permissions(
    client: TestClient, e: Env5, stocked: dict[str, str]
) -> None:
    h = e.people["manager"]
    all_moves = get(client, h, "/reports/movements")
    assert all_moves["total"] == 4 and all_moves["totals"]["crates"] == 23
    assert (
        get(client, h, "/reports/movements", date_to=str(TODAY - timedelta(days=1)))["total"] == 0
    )
    page = get(client, h, "/reports/movements", page_size=1, page=2, sort="crates")
    assert page["total"] == 4 and len(page["rows"]) == 1
    assert get(client, h, "/reports/warehouse-stock", q="QA1")["total"] == 1
    assert (
        get(client, e.people["staff2"], "/reports/warehouse-stock")["total"] == 0
    )  # other warehouse
    get(
        client,
        e.people["staff2"],
        "/reports/warehouse-stock",
        403,
        warehouse_id=str(e.world.warehouse.id),
    )
    get(client, h, "/reports/nope", 404)
    get(client, h, "/reports/movements", 422, sort="password")
    catalog = get(client, e.people["sales"], "/reports")
    assert len(catalog) == 11


def test_csv_and_pdf_exports_match_the_view(
    client: TestClient, e: Env5, stocked: dict[str, str]
) -> None:
    h = e.people["manager"]
    view = get(client, h, "/reports/aging", warehouse_id=str(e.world.warehouse.id))
    r = client.get(
        f"{API}/reports/aging/export",
        params={"format": "csv", "warehouse_id": str(e.world.warehouse.id)},
        headers=h,
    )
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="invtrack-aging-' in r.headers["content-disposition"]
    lines = r.content.decode("utf-8-sig").strip().splitlines()
    assert lines[0].startswith("Batch,Product,Grade,Warehouse") and len(lines) - 1 == view["total"]
    pdf = client.get(f"{API}/reports/aging/export", params={"format": "pdf"}, headers=h)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    text = "".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf.content)).pages)
    assert "Batch aging" in text and "Asia/Karachi" in text
    staff = client.get(
        f"{API}/reports/aging/export", params={"format": "csv"}, headers=e.people["staff"]
    )
    assert staff.status_code == 403  # viewing does not imply exporting
    other = client.get(
        f"{API}/reports/aging/export",
        params={"format": "csv"},
        headers=login(client, e.users["staff2"]),
    )
    assert other.status_code == 403


def test_every_report_runs_and_exports(
    client: TestClient, e: Env5, stocked: dict[str, str]
) -> None:
    h = e.people["admin"]
    for r in get(client, h, "/reports"):
        res = get(
            client,
            h,
            f"/reports/{r['key']}",
            date_from=str(TODAY - timedelta(days=30)),
            date_to=str(TODAY + timedelta(days=30)),
        )
        assert res["key"] == r["key"] and isinstance(res["rows"], list)
        for fmt in ("csv", "pdf"):
            x = client.get(f"{API}/reports/{r['key']}/export", params={"format": fmt}, headers=h)
            assert x.status_code == 200, (r["key"], fmt, x.text[:200])
