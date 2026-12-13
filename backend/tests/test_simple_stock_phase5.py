"""Simplified stock system, Phase 5: Stock In, FIFO Stock Out, ledger, low-stock alerts, reorder.

All tests run through the real API (FastAPI TestClient) against the test database; each test is
rolled back afterwards. Real multi-connection concurrency is in test_simple_stock_phase5_concurrency.
"""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import business_today
from app.models.alerts import Alert
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, Supplier, SupplierPrice
from app.models.procurement import PurchaseOrder, PurchaseOrderItem
from app.models.quality import Batch
from app.models.stock_moves import StockIssue, StockReceipt
from app.models.warehouse import Warehouse, WarehouseLocation
from app.services import alert_engine
from tests.conftest import login, write_headers
from tests.phase3_helpers import make_locations
from tests.procurement_helpers import approved_po, create_po

API = "/api/v1"


def _product(
    db: Session, name: str, *, min_stock: int = 0, reorder: int = 25, **kw: Any
) -> Product:
    p = Product(sku=f"P{uuid.uuid4().hex[:7].upper()}", name=name, unit=kw.pop("unit", "pack"),
                track_crates=True, track_weight=False, min_stock_level=min_stock,
                reorder_qty=reorder, **kw)  # fmt: skip
    db.add(p)
    db.commit()
    return p


@pytest.fixture
def env(db: Session, make_user: Any, client: TestClient) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:6].upper()
    dealer = Supplier(code=f"D{tag}", name=f"Dealer {tag}")
    dealer2 = Supplier(code=f"E{tag}", name=f"Second Dealer {tag}")
    wh = Warehouse(code=f"W{tag}", name=f"Store {tag}")
    db.add_all([dealer, dealer2, wh])
    db.commit()
    locs = make_locations(db, wh)
    admin = make_user("SUPER_ADMIN", all_warehouses=True)
    salt = _product(db, "National Salt")
    return {"dealer": dealer, "dealer2": dealer2, "wh": wh, "locs": locs, "admin": admin,
            "h": login(client, admin), "salt": salt}  # fmt: skip


def receive(client: TestClient, env: dict[str, Any], product: Product, qty: Any, *,
            cost: Any = "10.00", days_ago: int = 0, key: str | None = None,
            h: dict[str, str] | None = None, **extra: Any) -> Any:  # fmt: skip
    body = {"product_id": str(product.id), "supplier_id": str(env["dealer"].id),
            "warehouse_id": str(env["wh"].id), "quantity": qty, "unit_cost": cost,
            "received_date": (business_today() - timedelta(days=days_ago)).isoformat(), **extra}  # fmt: skip
    return client.post(f"{API}/stock/receipts", json={k: v for k, v in body.items() if v is not ...},
                       headers=write_headers(h or env["h"], key))  # fmt: skip


def issue(client: TestClient, env: dict[str, Any], product: Product, qty: Any, *,
          reason: str = "GENERAL", key: str | None = None, h: dict[str, str] | None = None,
          **extra: Any) -> Any:  # fmt: skip
    body = {"product_id": str(product.id), "warehouse_id": str(env["wh"].id), "quantity": qty,
            "reason": reason, **extra}  # fmt: skip
    return client.post(f"{API}/stock/issues", json={k: v for k, v in body.items() if v is not ...},
                       headers=write_headers(h or env["h"], key))  # fmt: skip


def stock_of(client: TestClient, env: dict[str, Any], product: Product) -> int:
    r = client.get(f"{API}/stock/products/{product.id}", headers=env["h"])
    assert r.status_code == 200, r.text
    return int(r.json()["current_stock"])


def batch_left(db: Session, batch_id: str) -> int:
    left = db.scalar(select(func.coalesce(func.sum(InventoryBalance.crates), 0))
                     .where(InventoryBalance.batch_id == uuid.UUID(batch_id)))  # fmt: skip
    return int(left or 0)


def assert_ledger_reconciles(db: Session, product: Product) -> None:
    """Every balance equals the sum of its ledger rows; product stock = sum of balances."""
    sums = dict(((b, loc), int(s)) for b, loc, s in db.execute(
        select(InventoryMovement.batch_id, InventoryMovement.location_id,
               func.sum(InventoryMovement.crates_delta))
        .where(InventoryMovement.product_id == product.id)
        .group_by(InventoryMovement.batch_id, InventoryMovement.location_id)))  # fmt: skip
    bals = {(b.batch_id, b.location_id): b.crates for b in db.scalars(
        select(InventoryBalance).where(InventoryBalance.product_id == product.id))}  # fmt: skip
    assert sums == bals
    assert all(v >= 0 for v in bals.values())


# =============================================================================== Stock In


def test_stock_in_creates_batch_receipt_ledger_and_stock(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    r = receive(client, env, env["salt"], 40, cost="12.50", lot_number="L-2026/07",
                manufacturing_date=(business_today() - timedelta(days=30)).isoformat(),
                expiry_date=(business_today() + timedelta(days=300)).isoformat(),
                reference="INV-881", notes="First delivery")  # fmt: skip
    assert r.status_code == 201, r.text
    rec = r.json()
    assert rec["receipt_number"].startswith("RCV-") and rec["batch_code"] == rec["receipt_number"]
    assert (rec["quantity"], rec["unit_cost"], rec["total_cost"]) == (40, "12.50", "500.00")
    assert rec["batch_remaining"] == 40 and rec["lot_number"] == "L-2026/07"
    assert rec["supplier"]["id"] == str(env["dealer"].id)
    assert rec["location_code"] == env["locs"].bin1.full_code  # first active bin by code

    batch = db.get(Batch, uuid.UUID(rec["batch_id"]))
    assert batch is not None
    assert (batch.product_id, batch.supplier_id, batch.unit_price) == (
        env["salt"].id, env["dealer"].id, Decimal("12.50"))  # fmt: skip
    assert batch.initial_crates == 40 and batch.status == "PUT_AWAY" and not batch.is_quarantine
    assert batch.supplier_best_before == business_today() + timedelta(days=300)
    receipt = db.scalar(select(StockReceipt).where(StockReceipt.batch_id == batch.id))
    assert receipt is not None and str(receipt.id) == rec["id"]

    mv = db.scalars(select(InventoryMovement).where(InventoryMovement.batch_id == batch.id)).all()
    assert [(m.movement_type, m.crates_delta, m.balance_after_crates, m.reference_type,
             m.reference_id) for m in mv] == [("STOCK_IN", 40, 40, "stock_receipt", receipt.id)]  # fmt: skip
    assert mv[0].actor_id == env["admin"].id and mv[0].dedupe_key == f"stock_receipt:{receipt.id}"
    assert stock_of(client, env, env["salt"]) == 40
    assert_ledger_reconciles(db, env["salt"])

    got = client.get(f"{API}/stock/receipts/{rec['id']}", headers=env["h"])
    assert got.status_code == 200 and got.json()["receipt_number"] == rec["receipt_number"]


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"quantity": 0}, "quantity"),
        ({"quantity": -5}, "quantity"),
        ({"quantity": 2.5}, "quantity"),
        ({"unit_cost": "0"}, "unit_cost"),
        ({"unit_cost": "-1.00"}, "unit_cost"),
        ({"unit_cost": "1.234"}, "unit_cost"),
        ({"unit_cost": "abc"}, "unit_cost"),
        ({"days_ago": -1}, "received_date"),
        ({"expiry_date": "2001-01-01"}, "expiry_date"),
    ],
)
def test_stock_in_rejects_invalid_input(
    client: TestClient, db: Session, env: dict[str, Any], change: dict[str, Any], field: str
) -> None:
    before = db.scalar(select(func.count()).select_from(StockReceipt))
    kw = dict(change)
    qty = kw.pop("quantity", 5)
    r = receive(client, env, env["salt"], qty, **kw)
    assert r.status_code == 422, r.text
    assert field in r.text
    assert db.scalar(select(func.count()).select_from(StockReceipt)) == before
    assert stock_of(client, env, env["salt"]) == 0


def test_stock_in_rejects_unusable_product_or_dealer(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    inactive = _product(db, "Old item", is_active=False)
    weighed = Product(sku=f"KG{uuid.uuid4().hex[:6].upper()}", name="Loose oranges",
                      track_crates=True, track_weight=True)  # fmt: skip
    db.add(weighed)
    env["dealer2"].is_active = False
    db.commit()
    assert "inactive" in receive(client, env, inactive, 5).text
    assert "weight" in receive(client, env, weighed, 5).text
    r = receive(client, env, env["salt"], 5, supplier_id=str(env["dealer2"].id))
    assert r.status_code == 422 and "inactive" in r.text
    r = receive(client, env, env["salt"], 5, supplier_id=str(uuid.uuid4()))
    assert r.status_code == 422
    mfg_after = receive(client, env, env["salt"], 5, days_ago=3,
                        manufacturing_date=business_today().isoformat())  # fmt: skip
    assert mfg_after.status_code == 422 and "manufacturing_date" in mfg_after.text


def test_stock_in_retry_with_same_key_receives_once(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    key = str(uuid.uuid4())
    first = receive(client, env, env["salt"], 15, key=key)
    again = receive(client, env, env["salt"], 15, key=key)
    assert first.status_code == again.status_code == 201
    assert again.headers.get("Idempotent-Replay") == "true"
    assert again.json()["id"] == first.json()["id"]
    assert db.scalar(select(func.count()).select_from(StockReceipt)
                     .where(StockReceipt.product_id == env["salt"].id)) == 1  # fmt: skip
    assert stock_of(client, env, env["salt"]) == 15
    # The same key with a different body is refused, not silently replayed.
    assert receive(client, env, env["salt"], 16, key=key).status_code == 422


def test_stock_in_sets_up_default_bin_when_warehouse_has_none(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    bare = Warehouse(code=f"B{uuid.uuid4().hex[:6].upper()}", name="New shop")
    db.add(bare)
    db.commit()
    clerk = login(client, make_user("WAREHOUSE_STAFF", warehouses=[bare]))
    # One warehouse visible: it is chosen automatically (no warehouse_id sent).
    r = receive(client, env, env["salt"], 7, h=clerk, warehouse_id=...)
    assert r.status_code == 201, r.text
    assert r.json()["warehouse"]["id"] == str(bare.id)
    assert r.json()["location_code"] == "STOCK-R1-B1"
    locs = db.scalars(
        select(WarehouseLocation).where(WarehouseLocation.warehouse_id == bare.id)
    ).all()
    assert sorted((loc.location_type, loc.full_code) for loc in locs) == [
        ("BIN", "STOCK-R1-B1"), ("RACK", "STOCK-R1"), ("ZONE", "STOCK")]  # fmt: skip
    # The second receipt reuses it.
    r2 = receive(client, env, env["salt"], 3, h=clerk, warehouse_id=...)
    assert r2.json()["location_code"] == "STOCK-R1-B1"
    assert db.scalar(select(func.count()).select_from(WarehouseLocation)
                     .where(WarehouseLocation.warehouse_id == bare.id)) == 3  # fmt: skip


def test_warehouse_must_be_chosen_when_several_are_visible(
    client: TestClient, env: dict[str, Any], db: Session
) -> None:
    db.add(Warehouse(code=f"X{uuid.uuid4().hex[:6].upper()}", name="Second store"))
    db.commit()
    r = receive(client, env, env["salt"], 5, warehouse_id=...)  # super admin sees both
    assert r.status_code == 422 and "warehouse_id" in r.text
    assert issue(client, env, env["salt"], 1, warehouse_id=...).status_code == 422


def test_stock_in_links_purchase_order_without_changing_it(
    client: TestClient, db: Session, env: dict[str, Any], as_role: Any
) -> None:
    mgr = as_role("WAREHOUSE_MANAGER", warehouses=[env["wh"]])
    body = {"supplier_id": str(env["dealer"].id), "warehouse_id": str(env["wh"].id),
            "lines": [{"product_id": str(env["salt"].id), "ordered_crates": 100,
                       "unit_price": "9.50", "price_unit": "CRATE"}]}  # fmt: skip
    po = approved_po(client, mgr, env["h"], body)

    lines = client.get(f"{API}/stock/receipts/purchase-orders", headers=env["h"],
                       params={"product_id": str(env["salt"].id)})  # fmt: skip
    assert lines.status_code == 200
    line = next(x for x in lines.json() if x["po_id"] == po["id"])
    assert (line["ordered"], line["unit_price"], line["received_by_stock_in"]) == (100, "9.50", 0)

    r = receive(client, env, env["salt"], 60, cost="9.50", po_id=po["id"], warehouse_id=...)
    assert r.status_code == 201, r.text
    assert r.json()["purchase_order"]["code"] == po["po_number"]
    assert r.json()["warehouse"]["id"] == str(env["wh"].id)  # taken from the order
    batch = db.get(Batch, uuid.UUID(r.json()["batch_id"]))
    assert batch is not None and str(batch.po_id) == po["id"] and batch.po_item_id is not None

    order = db.get(PurchaseOrder, uuid.UUID(po["id"]))
    assert order is not None
    item = db.scalar(select(PurchaseOrderItem).where(PurchaseOrderItem.po_id == order.id))
    assert item is not None
    assert order.status == "APPROVED" and item.received_crates == 0  # the order is not changed
    line = next(x for x in client.get(f"{API}/stock/receipts/purchase-orders", headers=env["h"],
                params={"product_id": str(env["salt"].id)}).json() if x["po_id"] == po["id"])  # fmt: skip
    assert line["received_by_stock_in"] == 60

    # Wrong dealer, an order without this product, and a draft order are refused.
    wrong = receive(client, env, env["salt"], 1, po_id=po["id"], supplier_id=str(env["dealer2"].id))
    assert wrong.status_code == 422 and "supplier_id" in wrong.text
    other = _product(db, "Sugar")
    assert receive(client, env, other, 1, po_id=po["id"]).status_code == 422
    draft = create_po(client, mgr, body)
    assert "approved" in receive(client, env, env["salt"], 1, po_id=draft["id"]).text


# =============================================================================== FIFO Stock Out


def _three_batches(client: TestClient, env: dict[str, Any]) -> dict[str, str]:
    """The National Salt example, received out of order to prove FIFO uses the receiving date:
    A (9 days ago) 100, B (5 days ago) 80, C (today) 50."""
    ids = {}
    for name, qty, ago in (("C", 50, 0), ("A", 100, 9), ("B", 80, 5)):
        r = receive(client, env, env["salt"], qty, days_ago=ago, cost=f"{10 + ago}.00")
        assert r.status_code == 201, r.text
        ids[name] = r.json()["batch_id"]
    return ids


def test_fifo_preview_and_issue_consume_oldest_batches_first(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    ids = _three_batches(client, env)
    pv = client.get(f"{API}/stock/issues/preview", headers=env["h"], params={
        "product_id": str(env["salt"].id), "warehouse_id": str(env["wh"].id), "quantity": 130})  # fmt: skip
    assert pv.status_code == 200, pv.text
    p = pv.json()
    assert (p["available"], p["sufficient"], p["uses_expired_stock"]) == (230, True, False)
    assert [(s["batch_id"], s["quantity"], s["remaining_after"]) for s in p["slices"]] == [
        (ids["A"], 100, 0), (ids["B"], 30, 50)]  # fmt: skip
    # Preview is read-only.
    assert stock_of(client, env, env["salt"]) == 230

    r = issue(client, env, env["salt"], 130, reference="REQ-17")
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["issue_number"].startswith("ISS-") and out["reason"] == "GENERAL"
    assert [(s["batch_id"], s["quantity"]) for s in out["lines"]] == [
        (ids["A"], 100), (ids["B"], 30)]  # fmt: skip
    assert (batch_left(db, ids["A"]), batch_left(db, ids["B"]), batch_left(db, ids["C"])) == (
        0,
        50,
        50,
    )
    assert stock_of(client, env, env["salt"]) == 100

    rows = db.scalars(select(InventoryMovement).where(
        InventoryMovement.reference_type == "stock_issue",
        InventoryMovement.reference_id == uuid.UUID(out["id"]))).all()  # fmt: skip
    assert sorted((str(m.batch_id), m.movement_type, m.crates_delta, m.balance_after_crates)
                  for m in rows) == sorted([(ids["A"], "STOCK_OUT", -100, 0),
                                            (ids["B"], "STOCK_OUT", -30, 50)])  # fmt: skip
    assert all(m.actor_id == env["admin"].id for m in rows)
    assert_ledger_reconciles(db, env["salt"])

    # Next issue continues with B, then C.
    nxt = issue(client, env, env["salt"], 60, reason="INTERNAL_USE").json()
    assert [(s["batch_id"], s["quantity"]) for s in nxt["lines"]] == [
        (ids["B"], 50),
        (ids["C"], 10),
    ]
    assert stock_of(client, env, env["salt"]) == 40
    assert_ledger_reconciles(db, env["salt"])


def test_fifo_ties_on_receiving_date_follow_creation_order(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    first = receive(client, env, env["salt"], 10, days_ago=2).json()["batch_id"]
    second = receive(client, env, env["salt"], 10, days_ago=2).json()["batch_id"]
    out = issue(client, env, env["salt"], 12).json()
    assert [(s["batch_id"], s["quantity"]) for s in out["lines"]] == [(first, 10), (second, 2)]


def test_fifo_is_not_replaced_by_fefo(client: TestClient, db: Session, env: dict[str, Any]) -> None:
    """The older batch is issued first even though the newer one expires sooner; expired stock
    is flagged in the preview instead of being skipped."""
    today = business_today()
    old = receive(client, env, env["salt"], 5, days_ago=40,
                  expiry_date=(today - timedelta(days=3)).isoformat()).json()["batch_id"]  # fmt: skip
    new = receive(client, env, env["salt"], 5, days_ago=1,
                  expiry_date=(today + timedelta(days=2)).isoformat()).json()["batch_id"]  # fmt: skip
    pv = client.get(f"{API}/stock/issues/preview", headers=env["h"], params={
        "product_id": str(env["salt"].id), "warehouse_id": str(env["wh"].id), "quantity": 6}).json()  # fmt: skip
    assert [s["batch_id"] for s in pv["slices"]] == [old, new]
    assert pv["slices"][0]["is_expired"] and pv["uses_expired_stock"]
    out = issue(client, env, env["salt"], 6, reason="EXPIRED").json()
    assert [(s["batch_id"], s["quantity"]) for s in out["lines"]] == [(old, 5), (new, 1)]


def test_stock_out_never_goes_negative_and_rejects_bad_input(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    receive(client, env, env["salt"], 20)
    n_issues = db.scalar(select(func.count()).select_from(StockIssue))
    n_moves = db.scalar(select(func.count()).select_from(InventoryMovement))

    r = issue(client, env, env["salt"], 21)
    assert r.status_code == 422 and "Not enough stock" in r.text and "20" in r.text
    for bad in (0, -3, 1.5, "x"):
        assert issue(client, env, env["salt"], bad).status_code == 422
    assert issue(client, env, env["salt"], 1, reason="STOLEN").status_code == 422
    other = issue(client, env, env["salt"], 1, reason="OTHER")
    assert other.status_code == 422 and "notes" in other.text
    empty = _product(db, "Never received")
    assert issue(client, env, empty, 1).status_code == 422

    # Nothing was written by any failed attempt.
    assert db.scalar(select(func.count()).select_from(StockIssue)) == n_issues
    assert db.scalar(select(func.count()).select_from(InventoryMovement)) == n_moves
    assert stock_of(client, env, env["salt"]) == 20

    ok = issue(client, env, env["salt"], 20, reason="OTHER", notes="Sample for lab")
    assert ok.status_code == 201
    assert stock_of(client, env, env["salt"]) == 0
    assert issue(client, env, env["salt"], 1).status_code == 422
    assert_ledger_reconciles(db, env["salt"])


def test_stock_out_retry_with_same_key_issues_once(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    receive(client, env, env["salt"], 50)
    key = str(uuid.uuid4())
    a = issue(client, env, env["salt"], 30, key=key)
    b = issue(client, env, env["salt"], 30, key=key)
    assert a.status_code == b.status_code == 201
    assert b.headers.get("Idempotent-Replay") == "true" and a.json()["id"] == b.json()["id"]
    assert stock_of(client, env, env["salt"]) == 20
    assert db.scalar(select(func.count()).select_from(StockIssue)
                     .where(StockIssue.product_id == env["salt"].id)) == 1  # fmt: skip


def test_reserved_and_quarantined_stock_is_not_issued(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    """Stock set aside by the earlier sales workflow or in quarantine is never issued."""
    rec = receive(client, env, env["salt"], 10).json()
    bal = db.scalar(
        select(InventoryBalance).where(InventoryBalance.batch_id == uuid.UUID(rec["batch_id"]))
    )
    assert bal is not None
    bal.reserved_crates = 4  # as a sales reservation would
    db.commit()
    assert stock_of(client, env, env["salt"]) == 6
    assert issue(client, env, env["salt"], 7).status_code == 422
    assert issue(client, env, env["salt"], 6).status_code == 201
    db.refresh(bal)
    assert (bal.crates, bal.reserved_crates) == (4, 4)


# =============================================================================== history


def test_movement_history_filters(
    client: TestClient, db: Session, env: dict[str, Any], as_role: Any
) -> None:
    rec = receive(client, env, env["salt"], 30, reference="DN-55").json()
    out = issue(client, env, env["salt"], 8, reason="DAMAGED", reference="BROKEN-3").json()
    sugar = _product(db, "Sugar")
    receive(client, env, sugar, 4)

    def mv(**params: Any) -> list[dict[str, Any]]:
        r = client.get(f"{API}/stock/movements", headers=env["h"], params=params)
        assert r.status_code == 200, r.text
        return list(r.json()["items"])

    # One test transaction = one timestamp for every row, so sort by type instead of time.
    salt_rows = sorted(
        mv(product_id=str(env["salt"].id)), key=lambda m: m["movement_type"], reverse=True
    )
    assert [(m["movement_type"], m["quantity"], m["balance_after"]) for m in salt_rows] == [
        ("STOCK_OUT", -8, 22), ("STOCK_IN", 30, 30)]  # fmt: skip
    assert salt_rows[0]["document_number"] == out["issue_number"]
    assert salt_rows[0]["reason"] == "DAMAGED" and salt_rows[0]["document_reference"] == "BROKEN-3"
    assert salt_rows[1]["document_number"] == rec["receipt_number"]
    assert salt_rows[1]["unit_cost"] == "10.00" and salt_rows[1]["actor_name"]
    assert [m["product"]["name"] for m in mv(movement_type="STOCK_IN", reference="DN-55")] == [
        "National Salt"]  # fmt: skip
    assert len(mv(reference=out["issue_number"])) == 1
    assert len(mv(batch=rec["batch_code"])) == 2
    assert len(mv(batch_id=rec["batch_id"])) == 2
    mine = mv(actor_id=str(env["admin"].id))
    assert {m["product"]["name"] for m in mine} >= {"National Salt", "Sugar"}
    today = business_today().isoformat()
    assert len(mv(product_id=str(env["salt"].id), date_from=today, date_to=today)) == 2
    tomorrow = (business_today() + timedelta(days=1)).isoformat()
    assert mv(product_id=str(env["salt"].id), date_from=tomorrow) == []
    actors = client.get(f"{API}/stock/movements/actors", headers=env["h"]).json()
    assert str(env["admin"].id) in {a["id"] for a in actors}

    issues = client.get(f"{API}/stock/issues", headers=env["h"],
                        params={"product_id": str(env["salt"].id)}).json()  # fmt: skip
    assert issues["total"] == 1 and issues["items"][0]["lines"][0]["quantity"] == 8
    receipts = client.get(f"{API}/stock/receipts", headers=env["h"],
                          params={"product_id": str(env["salt"].id), "q": "DN-55"}).json()  # fmt: skip
    assert receipts["total"] == 1


def test_batch_history_shows_balances_fifo_order_and_ledger(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    ids = _three_batches(client, env)
    issue(client, env, env["salt"], 120)
    r = client.get(f"{API}/stock/batches", headers=env["h"],
                   params={"product_id": str(env["salt"].id)})  # fmt: skip
    assert r.status_code == 200
    rows = {b["id"]: b for b in r.json()["items"]}
    assert [b["id"] for b in r.json()["items"]] == [ids["A"], ids["B"], ids["C"]]  # oldest first
    a, b, c = rows[ids["A"]], rows[ids["B"]], rows[ids["C"]]
    assert (a["received_quantity"], a["issued_quantity"], a["remaining"], a["fifo_rank"]) == (
        100,
        100,
        0,
        None,
    )
    assert (b["received_quantity"], b["issued_quantity"], b["remaining"], b["fifo_rank"]) == (
        80,
        20,
        60,
        1,
    )
    assert (c["remaining"], c["fifo_rank"]) == (50, 2)
    assert a["receipt_number"] and a["unit_cost"] == "19.00"

    in_stock = client.get(f"{API}/stock/batches", headers=env["h"], params={
        "product_id": str(env["salt"].id), "stock": "in_stock"}).json()  # fmt: skip
    assert {x["id"] for x in in_stock["items"]} == {ids["B"], ids["C"]}

    detail = client.get(f"{API}/stock/batches/{ids['B']}", headers=env["h"]).json()
    # One test transaction = one timestamp for every row, so compare content, not order.
    assert sorted((m["movement_type"], m["quantity"], m["balance_after"]) for m in detail["movements"]) == [
        ("STOCK_IN", 80, 80), ("STOCK_OUT", -20, 60)]  # fmt: skip


# =============================================================================== alerts


def _alerts(client: TestClient, env: dict[str, Any], product: Product, status: str) -> list[Any]:
    r = client.get(f"{API}/stock/alerts", headers=env["h"],
                   params={"product_id": str(product.id), "status": status})  # fmt: skip
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


def test_low_stock_alert_lifecycle(client: TestClient, db: Session, env: dict[str, Any]) -> None:
    created = client.post(f"{API}/products", headers=write_headers(env["h"]), json={
        "sku": f"OIL{uuid.uuid4().hex[:5].upper()}", "name": "Cooking Oil", "unit": "bottle",
        "track_crates": True, "track_weight": False, "min_stock_level": 10, "reorder_qty": 40})  # fmt: skip
    assert created.status_code == 201, created.text
    oil = db.get(Product, uuid.UUID(created.json()["id"]))
    assert oil is not None
    # A new product (created through the API) with a minimum and no stock is low at once.
    active = _alerts(client, env, oil, "active")
    assert len(active) == 1 and active[0]["current_stock"] == 0 and active[0]["severity"] == "HIGH"
    first_id = active[0]["id"]

    receive(client, env, oil, 6)  # still at/below 10: same alert, refreshed (no duplicate)
    active = _alerts(client, env, oil, "active")
    assert [a["id"] for a in active] == [first_id]
    assert active[0]["current_stock"] == 6 and active[0]["severity"] == "MEDIUM"
    assert active[0]["min_stock_level"] == 10 and active[0]["reorder_qty"] == 40

    receive(client, env, oil, 4)  # exactly at the minimum: still low ("at or below")
    assert [a["id"] for a in _alerts(client, env, oil, "active")] == [first_id]

    receive(client, env, oil, 1)  # 11 > 10: replenished -> resolved automatically
    assert _alerts(client, env, oil, "active") == []
    resolved = _alerts(client, env, oil, "resolved")
    assert [a["id"] for a in resolved] == [first_id] and resolved[0]["resolution"] == "AUTO"

    issue(client, env, oil, 5)  # low again -> a NEW alert; the old one stays as history
    active = _alerts(client, env, oil, "active")
    assert len(active) == 1 and active[0]["id"] != first_id and active[0]["current_stock"] == 6
    open_rows = db.scalar(select(func.count()).select_from(Alert).where(
        Alert.product_id == oil.id, Alert.status.in_(("ACTIVE", "ACKNOWLEDGED"))))  # fmt: skip
    assert open_rows == 1

    # Refreshing (and a full evaluation of every alert rule) changes nothing and never duplicates.
    for _ in range(2):
        r = client.post(f"{API}/stock/alerts/refresh", headers=write_headers(env["h"]))
        assert r.status_code == 200, r.text
    alert_engine.evaluate(db, actor_id=None, source="CLI", only_if_stale=False)
    db.commit()
    assert [a["id"] for a in _alerts(client, env, oil, "active")] == [active[0]["id"]]

    dash = client.get(f"{API}/stock/dashboard", headers=env["h"]).json()
    assert dash["active_alert_count"] >= 1


def test_no_alert_without_minimum_and_minimum_changes_are_followed(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    receive(client, env, env["salt"], 3)  # min_stock_level 0 -> never alerts
    assert _alerts(client, env, env["salt"], "active") == []

    def patch(**changes: Any) -> None:
        cur = client.get(f"{API}/products/{env['salt'].id}", headers=env["h"]).json()
        r = client.patch(f"{API}/products/{env['salt'].id}", headers=write_headers(env["h"]),
                         json={**changes, "version": cur["version"]})  # fmt: skip
        assert r.status_code == 200, r.text

    patch(min_stock_level=5)  # 3 <= 5: alert raised by the product change
    assert len(_alerts(client, env, env["salt"], "active")) == 1
    patch(min_stock_level=2)  # 3 > 2: resolved
    assert _alerts(client, env, env["salt"], "active") == []
    patch(min_stock_level=8)
    assert len(_alerts(client, env, env["salt"], "active")) == 1
    patch(is_active=False)  # inactive products never alert
    assert _alerts(client, env, env["salt"], "active") == []


def test_alerts_are_based_on_available_not_received_stock(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    rice = _product(db, "Rice", min_stock=10)
    receive(client, env, rice, 100)
    assert _alerts(client, env, rice, "active") == []
    issue(client, env, rice, 95)  # 100 received in total, but only 5 available
    assert _alerts(client, env, rice, "active")[0]["current_stock"] == 5


# =============================================================================== reorder


def test_reorder_suggestions(
    client: TestClient, db: Session, env: dict[str, Any], as_role: Any
) -> None:
    tea = _product(db, "Green Tea", min_stock=20, reorder=60)
    fine = _product(db, "Plenty", min_stock=5)
    receive(client, env, tea, 8, cost="31.00", days_ago=2)
    receive(client, env, fine, 50)
    db.add_all([
        SupplierPrice(supplier_id=env["dealer"].id, product_id=tea.id, unit_price=Decimal("33.00")),
        SupplierPrice(supplier_id=env["dealer2"].id, product_id=tea.id, unit_price=Decimal("29.50")),
    ])  # fmt: skip
    db.commit()
    mgr = as_role("WAREHOUSE_MANAGER", warehouses=[env["wh"]])
    create_po(client, mgr, {"supplier_id": str(env["dealer2"].id), "warehouse_id": str(env["wh"].id),
                            "lines": [{"product_id": str(tea.id), "ordered_crates": 60}]})  # fmt: skip
    pos_before = db.scalar(select(func.count()).select_from(PurchaseOrder))

    r = client.get(f"{API}/stock/reorder-suggestions", headers=env["h"])
    assert r.status_code == 200, r.text
    by_name = {s["product"]["name"]: s for s in r.json()}
    assert "Plenty" not in by_name
    s = by_name["Green Tea"]
    assert (s["current_stock"], s["min_stock_level"], s["suggested_qty"], s["shortfall"]) == (
        8,
        20,
        60,
        12,
    )
    assert s["preferred_dealer"]["id"] == str(env["dealer2"].id) and s["preferred_price"] == "29.50"
    assert s["last_purchase_cost"] == "31.00" and s["last_dealer"]["id"] == str(env["dealer"].id)
    assert s["open_po_count"] == 1 and s["alert_id"]
    # Suggestions never create purchase orders.
    assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == pos_before

    # Without dealer access, prices and dealers are not shown.
    staff = as_role("WAREHOUSE_STAFF", warehouses=[env["wh"]])
    s2 = {
        x["product"]["name"]: x
        for x in client.get(f"{API}/stock/reorder-suggestions", headers=staff).json()
    }
    g = s2["Green Tea"]
    assert (
        g["preferred_dealer"] is None
        and g["last_purchase_cost"] is None
        and g["last_dealer"] is None
    )


# =============================================================================== access


def test_permissions(client: TestClient, db: Session, env: dict[str, Any], as_role: Any) -> None:
    receive(client, env, env["salt"], 10)
    staff = as_role("WAREHOUSE_STAFF", warehouses=[env["wh"]])
    sales = as_role("SALES_STAFF", warehouses=[env["wh"]])
    inspector = as_role("QUALITY_INSPECTOR", warehouses=[env["wh"]])

    dealers = client.get(f"{API}/stock/dealers", headers=staff)
    assert dealers.status_code == 200 and str(env["dealer"].id) in {d["id"] for d in dealers.json()}
    assert client.get(f"{API}/stock/dealers", headers=sales).status_code == 403
    assert receive(client, env, env["salt"], 1, h=staff).status_code == 201
    assert issue(client, env, env["salt"], 1, h=staff).status_code == 201
    assert receive(client, env, env["salt"], 1, h=sales).status_code == 403
    assert issue(client, env, env["salt"], 1, h=inspector).status_code == 403
    assert client.get(f"{API}/stock/issues/preview", headers=sales, params={
        "product_id": str(env["salt"].id), "quantity": 1}).status_code == 403  # fmt: skip
    # Read access to the history comes with inventory.read.
    assert client.get(f"{API}/stock/movements", headers=sales).status_code == 200
    assert client.get(f"{API}/stock/movements").status_code == 401
    # Stock in another warehouse is invisible to a scoped user.
    outsider = as_role("WAREHOUSE_MANAGER", warehouses=[])
    assert client.get(f"{API}/stock/movements", headers=outsider,
                      params={"product_id": str(env["salt"].id)}).json()["total"] == 0  # fmt: skip
    r = issue(client, env, env["salt"], 1, h=outsider)
    assert r.status_code == 422 and "warehouse_id" in r.text


def test_dashboard_lists_recent_stock_in_and_out(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    rec = receive(client, env, env["salt"], 12).json()
    out = issue(client, env, env["salt"], 2, reason="INTERNAL_USE").json()
    d = client.get(f"{API}/stock/dashboard", headers=env["h"]).json()
    assert d["recent_stock_in"][0]["number"] == rec["receipt_number"]
    assert d["recent_stock_in"][0]["detail"] == env["dealer"].name
    assert d["recent_stock_out"][0]["number"] == out["issue_number"]
    assert d["recent_stock_out"][0]["detail"] == "INTERNAL_USE"
    assert {a["movement_type"] for a in d["recent_activity"][:2]} == {"STOCK_IN", "STOCK_OUT"}


def test_legacy_stock_views_accept_ungraded_stock_in_batches(
    client: TestClient, db: Session, env: dict[str, Any]
) -> None:
    """Stock In batches have no grade; the older inventory views must still answer (was a 500)."""
    rec = receive(client, env, env["salt"], 7).json()
    batch_id = rec["batch_id"]
    issue(client, env, env["salt"], 2)
    h = env["h"]
    wh = str(env["wh"].id)
    r = client.get(f"{API}/inventory/dashboard", headers=h, params={"warehouse_id": wh})
    assert r.status_code == 200, r.text
    r = client.get(f"{API}/inventory/summary", headers=h, params={"warehouse_id": wh})
    assert r.status_code == 200, r.text
    row = next(x for x in r.json() if x["product"]["id"] == str(env["salt"].id))
    assert row["by_grade"] == []
    r = client.get(f"{API}/dashboard/inventory", headers=h, params={"warehouse_id": wh})
    assert r.status_code == 200, r.text
    assert any(g["label"] == "Ungraded" for g in r.json()["by_grade"])
    r = client.get(f"{API}/inventory/movements", headers=h,
                   params={"warehouse_id": wh, "product_id": str(env["salt"].id)})  # fmt: skip
    assert r.status_code == 200, r.text
    got = {(m["movement_type"], m["reference_number"]) for m in r.json()["items"]}
    assert ("STOCK_IN", rec["receipt_number"]) in got
    assert any(t == "STOCK_OUT" and (n or "").startswith("ISS-") for t, n in got), got
    for path, params in [
        ("/dashboard/expiry", {"warehouse_id": wh}),
        ("/inventory/balances", {"warehouse_id": wh}),
        ("/batches", {"warehouse_id": wh}),
        ("/batches/lookup", {"code": rec["batch_code"]}),
    ]:
        r = client.get(f"{API}{path}", headers=h, params=params)
        assert r.status_code == 200, (path, r.text)
    for key in ("inventory", "movements", "aging", "expiry", "warehouse-stock"):
        r = client.get(f"{API}/reports/{key}", headers=h, params={"warehouse_id": wh})
        assert r.status_code == 200, (key, r.text)
    rows = client.get(f"{API}/reports/inventory", headers=h, params={"warehouse_id": wh}).json()
    salt = [x for x in rows["rows"] if x["product"] == env["salt"].name]
    assert salt and salt[0]["grade"] is None and salt[0]["saleable_crates"] == 5, rows
    r = client.get(f"{API}/batches/labels.pdf", headers=h, params={"ids": batch_id})
    assert r.status_code == 200 and r.content.startswith(b"%PDF"), r.text[:200]
