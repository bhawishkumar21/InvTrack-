"""Simplified stock system, Phase 6: dashboard KPIs, analytics, reports, alerts and reordering.

Every test runs through the real API (FastAPI TestClient) against the test database and is
rolled back afterwards. Figures are checked against the ledger and the batch balances, so the
dashboard, the analytics, the reports and the alerts are shown to agree with the stock records.
"""

import csv
import io
import uuid
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.alerts import Alert, AlertEvent
from app.models.audit import AuditLog
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import SupplierPrice
from app.models.procurement import PurchaseOrder
from app.models.quality import Batch
from app.models.stock_moves import StockIssue, StockReceipt
from app.models.warehouse import Warehouse
from tests import test_simple_stock_phase5 as p5
from tests.conftest import write_headers
from tests.phase3_helpers import make_locations
from tests.procurement_helpers import approved_po
from tests.test_simple_stock_phase5 import API, _product, assert_ledger_reconciles, issue, receive

#: The Phase 5 fixture (dealers, a warehouse with bins, a super admin and their headers).
env = p5.env

SIMPLE_KEYS = {
    "stock-summary", "product-inventory", "stock-in", "stock-out", "stock-ledger", "batch-aging",
    "valuation", "low-stock", "reorder", "purchase-orders", "dealer-purchases", "price-history",
}  # fmt: skip


def dashboard(client: TestClient, h: dict[str, str]) -> dict[str, Any]:
    r = client.get(f"{API}/stock/dashboard", headers=h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def report(client: TestClient, h: dict[str, str], key: str, **params: Any) -> dict[str, Any]:
    r = client.get(f"{API}/reports/{key}", headers=h, params=params)
    assert r.status_code == 200, r.text
    return dict(r.json())


def ledger_and_balances(db: Session, wh: Warehouse) -> tuple[int, int]:
    """(sum of ledger quantities, sum of balances) in a warehouse, quarantine excluded."""
    ledger = db.scalar(
        select(func.coalesce(func.sum(InventoryMovement.crates_delta), 0)).where(
            InventoryMovement.warehouse_id == wh.id
        )
    )
    bal = db.scalar(
        select(func.coalesce(func.sum(InventoryBalance.crates), 0)).where(
            InventoryBalance.warehouse_id == wh.id, InventoryBalance.is_quarantine.is_(False)
        )
    )
    return int(ledger or 0), int(bal or 0)


# =============================================================================== dashboard


def test_dashboard_kpis_follow_stock_in_and_fifo_stock_out(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    h = env["h"]
    before = dashboard(client, h)
    rice = _product(db, "Basmati Rice", min_stock=5)
    oil = _product(db, "Cooking Oil", min_stock=2)
    receive(client, env, rice, 30, cost="10.00", days_ago=3)
    receive(client, env, rice, 20, cost="12.00")
    receive(client, env, oil, 8, cost="5.50")
    # One Stock Out that spans BOTH rice batches (FIFO: 30 from the older, 10 from the newer).
    out = issue(client, env, rice, 40).json()
    assert [(s["quantity"], s["unit_cost"]) for s in out["lines"]] == [(30, "10.00"), (10, "12.00")]
    issue(client, env, oil, 8)  # oil is now out of stock

    d = dashboard(client, h)
    assert d["on_hand_quantity"] - before["on_hand_quantity"] == 10
    assert d["available_quantity"] - before["available_quantity"] == 10
    assert d["stock_in_quantity"] - before["stock_in_quantity"] == 58
    assert d["stock_in_count"] - before["stock_in_count"] == 3
    assert d["stock_out_quantity"] - before["stock_out_quantity"] == 48
    # Two issues, although the first one wrote two ledger rows.
    assert d["stock_out_count"] - before["stock_out_count"] == 2
    assert d["movement_count"] - before["movement_count"] == 6
    assert d["active_batches"] - before["active_batches"] == 1  # only the newer rice batch
    assert Decimal(d["stock_value"]) - Decimal(before["stock_value"] or 0) == Decimal("120.00")
    assert d["out_of_stock_count"] - before["out_of_stock_count"] == 1  # oil (salt never had any)
    assert d["low_stock_count"] - before["low_stock_count"] == 1  # oil: 0 <= 2; rice 10 > 5
    assert d["period_days"] == 30 and d["period_from"]
    for p in (rice, oil):
        assert_ledger_reconciles(db, p)
    ledger, balances = ledger_and_balances(db, env["wh"])
    assert ledger == balances


def test_value_is_hidden_without_analytics_access(
    client: TestClient, env: dict[str, Any], as_role: Any
) -> None:
    staff = as_role("WAREHOUSE_STAFF", warehouses=[env["wh"]])
    before_staff, before_admin = dashboard(client, staff), dashboard(client, env["h"])
    receive(client, env, env["salt"], 10, cost="3.00")
    d = dashboard(client, staff)
    assert d["stock_value"] is None
    assert d["on_hand_quantity"] - before_staff["on_hand_quantity"] == 10
    inv = client.get(f"{API}/stock/analytics/inventory", headers=staff).json()
    assert inv["valuation"]["visible"] is False and inv["valuation"]["value"] is None
    assert all(r["value"] is None for r in inv["by_product"])
    after_admin = dashboard(client, env["h"])["stock_value"]
    assert Decimal(after_admin) - Decimal(before_admin["stock_value"]) == Decimal("30.00")


# =============================================================================== analytics


def test_movement_trends_group_fill_and_count_documents_once(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    tea = _product(db, "Tea")
    receive(client, env, tea, 10, cost="2.00")
    receive(client, env, tea, 10, cost="2.50")
    issue(client, env, tea, 15)  # two batches, one issue
    params = {"product_id": str(tea.id), "warehouse_id": str(env["wh"].id)}

    day = client.get(f"{API}/stock/analytics/movements", headers=env["h"], params=params).json()
    assert len(day["points"]) == 30  # every day of the default window, zeros included
    t = day["totals"]
    assert (t["stock_in"], t["stock_out"], t["net"], t["receipts"], t["issues"]) == (
        20,
        15,
        5,
        2,
        1,
    )
    assert (t["other_in"], t["other_out"]) == (0, 0) and day["has_other_movements"] is False
    assert sum(p["stock_in"] for p in day["points"]) == 20
    assert [p["stock_out"] for p in day["points"] if p["stock_out"]] == [15]
    assert day["by_product"][0]["product_id"] == str(tea.id)
    assert (day["by_product"][0]["stock_in"], day["by_product"][0]["stock_out"]) == (20, 15)

    for granularity in ("week", "month"):
        g = client.get(
            f"{API}/stock/analytics/movements", headers=env["h"],
            params={**params, "granularity": granularity},
        ).json()  # fmt: skip
        assert g["totals"]["stock_in"] == 20 and g["totals"]["stock_out"] == 15
        assert sum(p["net"] for p in g["points"]) == 5

    # A window that ended yesterday contains none of today's movements.
    first = day["date_from"]
    old = client.get(
        f"{API}/stock/analytics/movements", headers=env["h"],
        params={**params, "date_from": first, "date_to": day["points"][-2]["period_start"]},
    ).json()  # fmt: skip
    assert old["totals"]["stock_in"] == 0 and old["totals"]["stock_out"] == 0

    bad = client.get(
        f"{API}/stock/analytics/movements", headers=env["h"],
        params={"date_from": "2026-12-10", "date_to": "2026-12-01"},
    )  # fmt: skip
    assert bad.status_code == 422
    too_many = client.get(
        f"{API}/stock/analytics/movements", headers=env["h"],
        params={"date_from": "2020-01-01", "date_to": "2026-12-01", "granularity": "day"},
    )  # fmt: skip
    assert too_many.status_code == 422 and "granularity" in too_many.text


def test_inventory_analytics_aging_valuation_and_status(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    flour = _product(db, "Flour", min_stock=50)
    sugar = _product(db, "Sugar", min_stock=5)
    old = receive(client, env, flour, 20, cost="4.00", days_ago=10).json()
    receive(client, env, flour, 10, cost="5.00")
    receive(client, env, sugar, 40, cost="1.00")
    # A batch without a stored cost (as created by the earlier warehouse workflow).
    b = db.get(Batch, uuid.UUID(old["batch_id"]))
    assert b is not None
    b.unit_price = None
    db.commit()

    inv = client.get(
        f"{API}/stock/analytics/inventory", headers=env["h"],
        params={"warehouse_id": str(env["wh"].id)},
    ).json()  # fmt: skip
    assert (inv["on_hand"], inv["available"], inv["active_batches"]) == (70, 70, 3)
    v = inv["valuation"]
    assert Decimal(v["value"]) == Decimal("90.00")  # 10 x 5.00 + 40 x 1.00
    assert (v["priced_quantity"], v["unpriced_quantity"], v["unpriced_batches"]) == (50, 20, 1)
    assert Decimal(v["coverage_pct"]) == Decimal("71.4") and v["complete"] is False
    assert "not valued" in v["warning"]
    bands = {a["band"]: a for a in inv["aging"]}
    assert (bands["8-14"]["quantity"], bands["8-14"]["batches"]) == (20, 1)
    assert bands["0-3"]["quantity"] == 50
    assert Decimal(bands["8-14"]["value"]) == 0  # unpriced
    rows = {r["name"]: r for r in inv["by_product"]}
    assert rows["Sugar"]["status"] == "OK" and rows["Flour"]["status"] == "LOW"
    assert inv["status_counts"]["low"] >= 1 and inv["status_counts"]["out"] >= 1  # salt: none


def test_analytics_and_reports_never_write(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    receive(client, env, env["salt"], 10)
    issue(client, env, env["salt"], 4)

    def counts() -> tuple[int, ...]:
        return tuple(
            int(db.scalar(select(func.count()).select_from(m)) or 0)
            for m in (InventoryMovement, InventoryBalance, StockReceipt, StockIssue, Batch,
                      PurchaseOrder, Alert, AuditLog)
        )  # fmt: skip

    before = counts()
    sums = ledger_and_balances(db, env["wh"])
    h = env["h"]
    assert client.get(f"{API}/stock/dashboard", headers=h).status_code == 200
    assert client.get(f"{API}/stock/analytics/movements", headers=h).status_code == 200
    assert client.get(f"{API}/stock/analytics/inventory", headers=h).status_code == 200
    for key in SIMPLE_KEYS:
        assert client.get(f"{API}/reports/{key}", headers=h).status_code == 200, key
        for fmt in ("csv", "pdf"):
            r = client.get(f"{API}/reports/{key}/export", headers=h, params={"format": fmt})
            assert r.status_code == 200, (key, fmt)
    assert counts() == before
    assert ledger_and_balances(db, env["wh"]) == sums


# =============================================================================== reports


def test_report_catalog_suites_and_permissions(
    client: TestClient, env: dict[str, Any], as_role: Any
) -> None:
    simple = client.get(f"{API}/reports", headers=env["h"], params={"suite": "simple"}).json()
    assert {r["key"] for r in simple} == SIMPLE_KEYS
    original = client.get(f"{API}/reports", headers=env["h"]).json()
    assert len(original) == 11 and not SIMPLE_KEYS & {r["key"] for r in original}

    staff = as_role("WAREHOUSE_STAFF", warehouses=[env["wh"]])
    keys = {r["key"] for r in client.get(f"{API}/reports", headers=staff,
                                         params={"suite": "simple"}).json()}  # fmt: skip
    # No analytics access: no valuation. No dealer access: no prices.
    assert keys == SIMPLE_KEYS - {"valuation", "reorder", "dealer-purchases", "price-history"}
    assert client.get(f"{API}/reports/valuation", headers=staff).status_code == 403
    assert client.get(f"{API}/reports/price-history", headers=staff).status_code == 403
    assert client.get(f"{API}/reports/stock-in", headers=staff).status_code == 200
    # Viewing is not exporting.
    r = client.get(f"{API}/reports/stock-in/export", headers=staff, params={"format": "csv"})
    assert r.status_code == 403
    sales = as_role("SALES_STAFF", warehouses=[env["wh"]])
    assert client.get(f"{API}/reports/purchase-orders", headers=sales).status_code == 403
    assert client.get(f"{API}/reports/stock-in/export", headers=sales).status_code == 200
    assert client.get(f"{API}/reports/stock-in").status_code == 401
    assert client.get(f"{API}/reports/nope", headers=env["h"]).status_code == 404


def test_stock_in_report_filters_totals_pagination_and_sort(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    jam = _product(db, "Jam")
    receive(client, env, jam, 5, cost="2.00", days_ago=5, lot_number="LOT-A")
    receive(client, env, jam, 7, cost="3.00")
    receive(client, env, jam, 9, cost="4.00", supplier_id=str(env["dealer2"].id))
    base = {"product_id": str(jam.id), "warehouse_id": str(env["wh"].id)}

    all_rows = report(client, env["h"], "stock-in", **base, page_size=50)
    assert all_rows["total"] == 3
    assert (all_rows["totals"]["quantity"], Decimal(all_rows["totals"]["total_cost"])) == (
        21, Decimal("67.00"))  # fmt: skip
    pages = [report(client, env["h"], "stock-in", **base, page=i, page_size=1) for i in (1, 2, 3)]
    assert all(p["totals"] == all_rows["totals"] and p["total"] == 3 for p in pages)
    assert len({p["rows"][0]["number"] for p in pages}) == 3

    by_dealer = report(client, env["h"], "stock-in", **base, supplier_id=str(env["dealer2"].id))
    assert by_dealer["total"] == 1 and by_dealer["totals"]["quantity"] == 9
    old = (pages[0]["rows"][0]["received_date"], all_rows["rows"][-1]["received_date"])
    dated = report(client, env["h"], "stock-in", **base, date_to=min(old))
    assert dated["total"] == 1 and dated["rows"][0]["lot_number"] == "LOT-A"
    searched = report(client, env["h"], "stock-in", **base, q="lot-a")
    assert searched["total"] == 1
    asc = report(client, env["h"], "stock-in", **base, sort="quantity")
    assert [r["quantity"] for r in asc["rows"]] == [5, 7, 9]
    bad = client.get(f"{API}/reports/stock-in", headers=env["h"], params={"sort": "nope"})
    assert bad.status_code == 422


def test_stock_out_and_ledger_reports_reconcile(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    nuts = _product(db, "Nuts")
    receive(client, env, nuts, 10, cost="6.00", days_ago=1)
    receive(client, env, nuts, 10, cost="8.00")
    iss = issue(client, env, nuts, 14, reason="INTERNAL_USE", reference="Lab 3").json()
    f = {"product_id": str(nuts.id)}

    out = report(client, env["h"], "stock-out", **f)
    row = out["rows"][0]
    assert (row["number"], row["quantity"], row["batches_used"], row["reason"]) == (
        iss["issue_number"], 14, 2, "INTERNAL_USE")  # fmt: skip
    assert Decimal(row["cost"]) == Decimal("92.00")  # 10 x 6.00 + 4 x 8.00 (FIFO)
    assert row["unpriced_qty"] == 0

    led = report(client, env["h"], "stock-ledger", **f, page_size=200)
    assert led["total"] == 4  # 2 STOCK_IN + 2 STOCK_OUT rows
    assert (led["totals"]["qty_in"], led["totals"]["qty_out"], led["totals"]["net"]) == (20, 14, 6)
    on_hand = report(client, env["h"], "stock-summary", **f)["totals"]["on_hand"]
    assert on_hand == 6 == led["totals"]["net"]
    docs = {r["document"] for r in led["rows"]}
    assert iss["issue_number"] in docs and any(d.startswith("RCV-") for d in docs)


def test_exports_match_the_report_view(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    pens = _product(db, "Pens")
    for qty in (3, 4, 5):
        receive(client, env, pens, qty, cost="1.25")
    f = {"product_id": str(pens.id), "sort": "quantity"}
    view = report(client, env["h"], "stock-in", **f)

    csv_r = client.get(f"{API}/reports/stock-in/export", headers=env["h"],
                       params={**f, "format": "csv"})  # fmt: skip
    assert csv_r.status_code == 200 and csv_r.headers["X-Report-Truncated"] == "false"
    assert csv_r.content.startswith("﻿".encode())  # UTF-8 BOM
    rows = list(csv.reader(io.StringIO(csv_r.content.decode("utf-8-sig"))))
    labels = [c["label"] for c in view["columns"]]
    assert rows[0] == labels and len(rows) - 1 == view["total"] == 3
    qty_col, cost_col = labels.index("Quantity"), labels.index("Total cost")
    assert [int(r[qty_col]) for r in rows[1:]] == [r["quantity"] for r in view["rows"]]
    assert [r[cost_col] for r in rows[1:]] == ["3.75", "5.00", "6.25"]

    pdf = client.get(f"{API}/reports/stock-in/export", headers=env["h"],
                     params={**f, "format": "pdf"})  # fmt: skip
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["X-Report-Rows"] == "3"


def test_inventory_reports_reconcile_with_analytics(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    a = _product(db, "Alpha", min_stock=1)
    b = _product(db, "Beta", min_stock=1)
    receive(client, env, a, 12, cost="2.00", days_ago=20)
    receive(client, env, b, 30, cost="0.50")
    issue(client, env, b, 6)
    wh = {"warehouse_id": str(env["wh"].id)}
    inv = client.get(f"{API}/stock/analytics/inventory", headers=env["h"], params=wh).json()

    summary = report(client, env["h"], "stock-summary", **wh)["totals"]
    products = report(client, env["h"], "product-inventory", **wh)["totals"]
    valuation = report(client, env["h"], "valuation", **wh)["totals"]
    aging = report(client, env["h"], "batch-aging", **wh)["totals"]
    assert summary["on_hand"] == products["on_hand"] == valuation["on_hand"] == inv["on_hand"] == 36
    assert aging["remaining"] == 36 and summary["available"] == inv["available"]
    assert Decimal(valuation["value"]) == Decimal(inv["valuation"]["value"]) == Decimal("36.00")
    assert products["received_in_period"] == 42 and products["issued_in_period"] == 6
    ledger, balances = ledger_and_balances(db, env["wh"])
    assert ledger == balances == 36
    rows = {r["product"]: r for r in report(client, env["h"], "batch-aging", **wh)["rows"]}
    assert (rows["Alpha"]["age_days"], rows["Alpha"]["age_band"]) == (20, "15-30")


# =============================================================================== reorder


def test_low_stock_and_reorder_reports_match_the_alerts_page(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    tea = _product(db, "Reorder Tea", min_stock=20, reorder=60)
    soap = _product(db, "Reorder Soap", min_stock=10, reorder=15)
    receive(client, env, tea, 8, cost="31.00")
    db.add_all([
        SupplierPrice(supplier_id=env["dealer"].id, product_id=tea.id, unit_price=Decimal("33.00")),
        SupplierPrice(supplier_id=env["dealer2"].id, product_id=tea.id, unit_price=Decimal("29.50")),
    ])  # fmt: skip
    db.commit()

    page = {s["product"]["id"]: s for s in
            client.get(f"{API}/stock/reorder-suggestions", headers=env["h"]).json()}  # fmt: skip
    t = page[str(tea.id)]
    assert t["preferred_dealer"]["id"] == str(env["dealer2"].id)
    assert (t["estimated_amount"], t["price_status"]) == ("1770.00", "PRICED")  # 60 x 29.50
    s = page[str(soap.id)]
    assert (s["estimated_amount"], s["price_status"], s["preferred_dealer"]) == (
        None, "NO_PRICE", None)  # fmt: skip

    rep = {r["sku"]: r for r in report(client, env["h"], "reorder", page_size=200)["rows"]}
    assert {tea.sku, soap.sku} <= set(rep)
    assert (rep[tea.sku]["preferred_dealer"], Decimal(rep[tea.sku]["dealer_price"])) == (
        env["dealer2"].name, Decimal("29.50"))  # fmt: skip
    assert Decimal(rep[tea.sku]["estimated_amount"]) == Decimal("1770.00")
    assert rep[soap.sku]["dealer_price"] is None and rep[soap.sku]["estimated_amount"] is None
    assert rep[soap.sku]["price_status"] == "No current dealer price"
    by_dealer = report(client, env["h"], "reorder", supplier_id=str(env["dealer2"].id))
    assert [r["sku"] for r in by_dealer["rows"]] == [tea.sku]

    low = {r["sku"]: r for r in report(client, env["h"], "low-stock", page_size=200)["rows"]}
    assert set(low) == set(rep)
    assert (low[soap.sku]["status"], low[soap.sku]["shortfall"]) == ("OUT_OF_STOCK", 10)
    assert (low[tea.sku]["status"], low[tea.sku]["shortfall"]) == ("LOW", 12)
    assert set(low) == {p["product"]["sku"] for p in page.values()}


def test_reorder_follows_stock_threshold_and_price_changes(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    gum = _product(db, "Gum", min_stock=10, reorder=40)
    receive(client, env, gum, 12, cost="1.00")

    def suggestion() -> dict[str, Any] | None:
        rows = client.get(f"{API}/stock/reorder-suggestions", headers=env["h"]).json()
        return next((s for s in rows if s["product"]["id"] == str(gum.id)), None)

    assert suggestion() is None  # 12 > 10
    issue(client, env, gum, 3)
    s = suggestion()
    assert s is not None and s["current_stock"] == 9 and s["shortfall"] == 1
    # A dealer price appears, then a cheaper one: the suggestion follows the current prices.
    for dealer, price in ((env["dealer"], "2.00"), (env["dealer2"], "1.80")):
        r = client.post(f"{API}/supplier-prices", headers=write_headers(env["h"]), json={
            "supplier_id": str(dealer.id), "product_id": str(gum.id), "unit_price": price})  # fmt: skip
        assert r.status_code == 201, r.text
    s = suggestion()
    assert s is not None and s["preferred_price"] == "1.80" and s["estimated_amount"] == "72.00"
    # A lower threshold, or a delivery, clears it.
    gum.min_stock_level = 5
    db.commit()
    assert suggestion() is None
    gum.min_stock_level = 10
    db.commit()
    receive(client, env, gum, 30)
    assert suggestion() is None


# =============================================================================== alerts


def test_out_of_stock_escalates_one_alert_through_its_lifecycle(
    client: TestClient, db: Session, env: dict[str, Any], as_role: Any
) -> None:
    milk = _product(db, "Milk Powder", min_stock=5, reorder=20)
    receive(client, env, milk, 10)

    def open_alerts() -> list[Alert]:
        return list(db.scalars(select(Alert).where(
            Alert.product_id == milk.id, Alert.status.in_(("ACTIVE", "ACKNOWLEDGED")))))  # fmt: skip

    issue(client, env, milk, 7)
    [a] = open_alerts()
    assert (a.severity, a.title) == ("MEDIUM", "Low stock: Milk Powder")
    issue(client, env, milk, 3)
    db.expire_all()
    [a2] = open_alerts()
    assert a2.id == a.id and (a2.severity, a2.title) == ("HIGH", "Out of stock: Milk Powder")

    # Neither the page refresh nor a full evaluation adds a second alert.
    assert (
        client.post(f"{API}/stock/alerts/refresh", headers=write_headers(env["h"])).status_code
        == 200
    )
    r = client.post(f"{API}/alerts/evaluate", headers=write_headers(env["h"]),
                    json={"only_if_stale": False})  # fmt: skip
    assert r.status_code == 200, r.text
    db.expire_all()
    assert [x.id for x in open_alerts()] == [a.id]

    # A warehouse-scoped manager can act on this product-level alert (no warehouse).
    mgr = as_role("WAREHOUSE_MANAGER", warehouses=[env["wh"]])
    got = client.get(f"{API}/alerts/{a.id}", headers=mgr)
    assert got.status_code == 200 and "acknowledge" in got.json()["actions"]
    ack = client.post(f"{API}/alerts/{a.id}/acknowledge", headers=write_headers(mgr),
                      json={"note": "Ordering today"})  # fmt: skip
    assert ack.status_code == 200 and ack.json()["status"] == "ACKNOWLEDGED"
    staff = as_role("WAREHOUSE_STAFF", warehouses=[env["wh"]])
    denied = client.post(f"{API}/alerts/{a.id}/resolve", headers=write_headers(staff), json={})
    assert denied.status_code == 403
    assert db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.entity_type == "alert", AuditLog.entity_id == str(a.id))) == 1  # fmt: skip

    receive(client, env, milk, 25)  # replenished above the minimum: auto-resolved
    db.expire_all()
    assert open_alerts() == []
    # (Inside a test everything shares one transaction, so event times are equal: compare sets.)
    events = sorted(
        e.event for e in db.scalars(select(AlertEvent).where(AlertEvent.alert_id == a.id))
    )
    assert events == ["ACKNOWLEDGED", "AUTO_RESOLVED", "ESCALATED", "RAISED"]
    done = db.get(Alert, a.id)
    assert done is not None and (done.status, done.resolution) == ("RESOLVED", "AUTO")
    hist = client.get(f"{API}/alerts/{a.id}", headers=mgr).json()["history"]
    assert sorted(h["event"] for h in hist) == events

    assert (
        issue(client, env, milk, 25).status_code == 201
    )  # runs out again: a NEW alert, the old one stays history
    db.expire_all()
    [a3] = open_alerts()
    assert a3.id != a.id
    assert (
        db.scalar(select(func.count()).select_from(Alert).where(Alert.product_id == milk.id)) == 2
    )


def test_dismissed_alert_stays_quiet_until_the_condition_clears(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    pins = _product(db, "Pins", min_stock=3)
    receive(client, env, pins, 3)  # 3 <= 3: low
    [a] = db.scalars(select(Alert).where(Alert.product_id == pins.id))
    r = client.post(f"{API}/alerts/{a.id}/dismiss", headers=write_headers(env["h"]),
                    json={"reason": "Discontinued soon"})  # fmt: skip
    assert r.status_code == 200, r.text
    issue(client, env, pins, 1)
    client.post(f"{API}/stock/alerts/refresh", headers=write_headers(env["h"]))
    assert db.scalar(select(func.count()).select_from(Alert).where(
        Alert.product_id == pins.id)) == 1  # still suppressed  # fmt: skip
    resolved = client.get(f"{API}/stock/alerts", headers=env["h"],
                          params={"status": "resolved", "q": "Pins"}).json()  # fmt: skip
    assert resolved["items"][0]["status"] == "DISMISSED"


# =============================================================================== scoping


def test_figures_are_scoped_to_the_users_warehouses(
    client: TestClient, db: Session, env: dict[str, Any], as_role: Any
) -> None:
    other = Warehouse(code=f"X{uuid.uuid4().hex[:5].upper()}", name="Other store")
    db.add(other)
    db.commit()
    make_locations(db, other)
    soda = _product(db, "Soda")
    receive(client, env, soda, 10)
    receive(client, env, soda, 99, warehouse_id=str(other.id))

    local = as_role("WAREHOUSE_MANAGER", warehouses=[env["wh"]])
    f = {"product_id": str(soda.id)}
    assert report(client, local, "stock-summary", **f)["totals"]["on_hand"] == 10
    assert report(client, env["h"], "stock-summary", **f)["totals"]["on_hand"] == 109
    assert report(client, local, "stock-in", **f)["totals"]["quantity"] == 10
    tr = client.get(f"{API}/stock/analytics/movements", headers=local, params=f).json()
    assert tr["totals"]["stock_in"] == 10
    inv = client.get(f"{API}/stock/analytics/inventory", headers=local).json()
    assert {r["name"]: r["on_hand"] for r in inv["by_product"]}["Soda"] == 10
    forbidden = {"warehouse_id": str(other.id)}
    assert client.get(f"{API}/reports/stock-summary", headers=local,
                      params=forbidden).status_code == 403  # fmt: skip
    assert client.get(f"{API}/stock/analytics/inventory", headers=local,
                      params=forbidden).status_code == 403  # fmt: skip
    assert client.get(f"{API}/stock/analytics/movements", headers=local,
                      params=forbidden).status_code == 403  # fmt: skip


# =============================================================================== purchasing


def test_purchase_order_dealer_and_price_history_reports(
    client: TestClient, db: Session, env: dict[str, Any], as_role: Any
) -> None:
    ink = _product(db, "Ink")
    mgr = as_role("WAREHOUSE_MANAGER", warehouses=[env["wh"]])
    admin2 = as_role("ADMIN", all_warehouses=True)
    po = approved_po(client, mgr, admin2, {
        "supplier_id": str(env["dealer"].id), "warehouse_id": str(env["wh"].id),
        "lines": [{"product_id": str(ink.id), "ordered_crates": 60, "unit_price": "4.00",
                   "price_unit": "CRATE"}]})  # fmt: skip
    receive(client, env, ink, 25, cost="4.00", po_id=po["id"])
    receive(client, env, ink, 5, cost="6.00")

    rows = report(client, env["h"], "purchase-orders", product_id=str(ink.id))["rows"]
    [r] = [x for x in rows if x["number"] == po["po_number"]]
    assert (r["ordered_qty"], r["received_qty"], r["outstanding_qty"]) == (60, 25, 35)
    assert Decimal(r["order_value"]) == Decimal("240.00")

    dp = report(client, env["h"], "dealer-purchases", product_id=str(ink.id))
    [d] = dp["rows"]
    assert (d["dealer"], d["receipts"], d["quantity"]) == (env["dealer"].name, 2, 30)
    assert Decimal(d["total_cost"]) == Decimal("130.00") and Decimal(d["avg_unit_cost"]) == Decimal(
        "4.33"
    )
    assert (Decimal(d["min_unit_cost"]), Decimal(d["max_unit_cost"])) == (
        Decimal("4.00"),
        Decimal("6.00"),
    )
    assert d["current_price"] is None

    for price in ("5.00", "5.50"):
        assert client.post(f"{API}/supplier-prices", headers=write_headers(env["h"]), json={
            "supplier_id": str(env["dealer"].id), "product_id": str(ink.id),
            "unit_price": price}).status_code == 201  # fmt: skip
    hist = report(client, env["h"], "price-history", product_id=str(ink.id), sort="recorded_at")
    assert [(Decimal(h["price"]), h["previous_price"]) for h in hist["rows"]] == [
        (Decimal("5.00"), None), (Decimal("5.50"), "5.00")]  # fmt: skip
    assert Decimal(hist["rows"][1]["change_pct"]) == Decimal("10.0")
    d2 = report(client, env["h"], "dealer-purchases", product_id=str(ink.id))["rows"][0]
    assert Decimal(d2["current_price"]) == Decimal("5.50")
