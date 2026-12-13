"""Stock In / Stock Out warehouse context: which warehouses a user may use, and that every
receipt and issue lands in (and only takes from) the warehouse that was chosen and allowed.

Runs through the real API against the test database; each test is rolled back afterwards.
"""

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product
from app.models.quality import Batch
from app.models.warehouse import Warehouse
from tests.conftest import login, write_headers
from tests.phase3_helpers import make_locations
from tests.test_simple_stock_phase5 import API, _product, assert_ledger_reconciles, issue, receive
from tests.test_simple_stock_phase5 import env as p5_env

env = p5_env


def _warehouse(db: Session, name: str, *, active: bool = True, bins: bool = True) -> Warehouse:
    wh = Warehouse(code=f"V{uuid.uuid4().hex[:6].upper()}", name=name, is_active=active)
    db.add(wh)
    db.commit()
    if bins:
        make_locations(db, wh)
    return wh


def _listed(client: TestClient, h: dict[str, str]) -> list[str]:
    r = client.get(f"{API}/stock/warehouses", headers=h)
    assert r.status_code == 200, r.text
    return [w["id"] for w in r.json()]


def _qty_in(db: Session, product_id: uuid.UUID, wh: Warehouse) -> int:
    return int(db.scalar(
        select(func.coalesce(func.sum(InventoryBalance.crates), 0))
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .where(InventoryBalance.product_id == product_id, Batch.warehouse_id == wh.id)
    ) or 0)  # fmt: skip


def test_one_assigned_warehouse_is_listed_and_used_automatically(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    clerk = login(client, make_user("WAREHOUSE_STAFF", warehouses=[env["wh"]]))
    assert _listed(client, clerk) == [str(env["wh"].id)]
    # No warehouse_id sent: the only allowed one is used.
    r = receive(client, env, env["salt"], 12, h=clerk, warehouse_id=...)
    assert r.status_code == 201, r.text
    assert r.json()["warehouse"]["id"] == str(env["wh"].id)
    out = issue(client, env, env["salt"], 5, h=clerk, warehouse_id=...)
    assert out.status_code == 201, out.text
    assert out.json()["warehouse"]["id"] == str(env["wh"].id)
    assert _qty_in(db, env["salt"].id, env["wh"]) == 7
    assert_ledger_reconciles(db, env["salt"])


def test_several_assigned_warehouses_must_be_chosen_and_the_choice_is_used(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    second = _warehouse(db, "Branch")
    clerk = login(client, make_user("WAREHOUSE_STAFF", warehouses=[env["wh"], second]))
    assert sorted(_listed(client, clerk)) == sorted([str(env["wh"].id), str(second.id)])

    missing = receive(client, env, env["salt"], 5, h=clerk, warehouse_id=...)
    assert missing.status_code == 422 and "warehouse_id" in missing.text
    assert issue(client, env, env["salt"], 1, h=clerk, warehouse_id=...).status_code == 422

    r = receive(client, env, env["salt"], 9, h=clerk, warehouse_id=str(second.id))
    assert r.status_code == 201, r.text
    assert r.json()["warehouse"]["id"] == str(second.id)
    batch = db.get(Batch, uuid.UUID(r.json()["batch_id"]))
    assert batch is not None and batch.warehouse_id == second.id
    mv = db.scalars(select(InventoryMovement).where(InventoryMovement.batch_id == batch.id)).all()
    assert [(m.movement_type, m.crates_delta) for m in mv] == [("STOCK_IN", 9)]
    assert _qty_in(db, env["salt"].id, second) == 9
    assert _qty_in(db, env["salt"].id, env["wh"]) == 0


def test_stock_out_only_takes_fifo_batches_of_the_chosen_warehouse(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    second = _warehouse(db, "Branch")
    mgr = login(client, make_user("WAREHOUSE_MANAGER", warehouses=[env["wh"], second]))
    tea = _product(db, "Warehouse Tea")
    # The OLDEST batch is in the other warehouse: FIFO must not reach into it.
    assert (
        receive(client, env, tea, 10, h=mgr, days_ago=5, warehouse_id=str(second.id)).status_code
        == 201
    )
    old = receive(client, env, tea, 4, h=mgr, days_ago=3).json()  # env["wh"]
    new = receive(client, env, tea, 6, h=mgr, days_ago=1).json()  # env["wh"]

    prev = client.get(f"{API}/stock/issues/preview", headers=mgr,
                      params={"product_id": str(tea.id), "quantity": 7,
                              "warehouse_id": str(env["wh"].id)})  # fmt: skip
    assert prev.status_code == 200 and prev.json()["available"] == 10

    out = issue(client, env, tea, 7, h=mgr)
    assert out.status_code == 201, out.text
    assert [s["batch_id"] for s in out.json()["lines"]] == [old["batch_id"], new["batch_id"]]
    assert _qty_in(db, tea.id, env["wh"]) == 3 and _qty_in(db, tea.id, second) == 10
    # Never below zero: only 3 are left here even though 10 more sit in the other warehouse.
    over = issue(client, env, tea, 4, h=mgr)
    assert over.status_code == 422
    assert _qty_in(db, tea.id, env["wh"]) == 3
    assert_ledger_reconciles(db, tea)


def test_user_without_an_assigned_warehouse_gets_a_clear_error(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    nobody = login(client, make_user("WAREHOUSE_STAFF", warehouses=[]))
    assert _listed(client, nobody) == []
    r = receive(client, env, env["salt"], 5, h=nobody, warehouse_id=...)
    assert r.status_code == 422 and "No active warehouse is available to you" in r.text
    assert issue(client, env, env["salt"], 1, h=nobody, warehouse_id=...).status_code == 422
    # Naming a warehouse does not get round it.
    assert receive(client, env, env["salt"], 5, h=nobody).status_code == 422
    assert db.scalar(select(func.count()).select_from(Batch)
                     .where(Batch.product_id == env["salt"].id)) == 0  # fmt: skip


def test_inactive_warehouse_is_not_offered_and_is_refused(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    closed = _warehouse(db, "Closed shop", active=False)
    clerk = login(client, make_user("WAREHOUSE_STAFF", warehouses=[closed]))
    assert _listed(client, clerk) == []  # the only assigned warehouse is inactive
    r = receive(client, env, env["salt"], 5, h=clerk, warehouse_id=str(closed.id))
    assert r.status_code == 422 and "inactive" in r.text
    assert receive(client, env, env["salt"], 5, h=clerk, warehouse_id=...).status_code == 422


def test_unassigned_warehouse_is_refused_even_by_id(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    other = _warehouse(db, "Someone else's")
    clerk = login(client, make_user("WAREHOUSE_STAFF", warehouses=[env["wh"]]))
    assert str(other.id) not in _listed(client, clerk)
    r = receive(client, env, env["salt"], 5, h=clerk, warehouse_id=str(other.id))
    assert r.status_code == 422 and "warehouse_id" in r.text
    assert (
        receive(client, env, env["salt"], 5, h=env["h"], warehouse_id=str(other.id)).status_code
        == 201
    )
    out = issue(client, env, env["salt"], 1, h=clerk, warehouse_id=str(other.id))
    assert out.status_code == 422
    prev = client.get(f"{API}/stock/issues/preview", headers=clerk,
                      params={"product_id": str(env["salt"].id), "quantity": 1,
                              "warehouse_id": str(other.id)})  # fmt: skip
    assert prev.status_code in (403, 404, 422)
    assert _qty_in(db, env["salt"].id, other) == 5


def test_admin_creates_activates_and_assigns_a_warehouse_through_the_api(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    clerk_user = make_user("WAREHOUSE_STAFF", warehouses=[])
    clerk = login(client, clerk_user)
    assert _listed(client, clerk) == []

    # Only users with access to all warehouses may create one.
    scoped_mgr = login(client, make_user("WAREHOUSE_MANAGER", warehouses=[env["wh"]]))
    body = {"code": f"N{uuid.uuid4().hex[:5].upper()}", "name": "New depot"}
    assert (
        client.post(f"{API}/warehouses", json=body, headers=write_headers(scoped_mgr)).status_code
        == 403
    )
    staff_try = client.post(f"{API}/warehouses", json=body, headers=write_headers(clerk))
    assert staff_try.status_code == 403

    created = client.post(f"{API}/warehouses", json=body, headers=write_headers(env["h"]))
    assert created.status_code == 201, created.text
    wh = created.json()
    assert wh["is_active"] is True

    # Assign it to the clerk (Settings → Users).
    user = client.get(f"{API}/users/{clerk_user.id}", headers=env["h"]).json()
    upd = client.patch(f"{API}/users/{clerk_user.id}",
                       json={"warehouse_ids": [wh["id"]], "version": user["version"]},
                       headers=write_headers(env["h"]))  # fmt: skip
    assert upd.status_code == 200, upd.text
    assert _listed(client, clerk) == [wh["id"]]
    r = receive(client, env, env["salt"], 3, h=clerk, warehouse_id=...)
    assert r.status_code == 201, r.text
    assert r.json()["warehouse"]["id"] == wh["id"]

    # Deactivated: no longer offered; reactivated: offered again.
    off = client.patch(f"{API}/warehouses/{wh['id']}", json={"is_active": False, "version": wh["version"]},
                       headers=write_headers(env["h"]))  # fmt: skip
    assert off.status_code == 200, off.text
    assert _listed(client, clerk) == []
    on = client.patch(f"{API}/warehouses/{wh['id']}",
                      json={"is_active": True, "version": off.json()["version"]},
                      headers=write_headers(env["h"]))  # fmt: skip
    assert on.status_code == 200 and _listed(client, clerk) == [wh["id"]]


def test_scanned_secondary_barcode_drives_stock_in_and_out_end_to_end(
    client: TestClient, db: Session, env: dict[str, Any], make_user: Any
) -> None:
    """Scan → lookup → Stock In / Stock Out: the product found by ANY of its barcodes is the one
    whose batch, ledger, balance and dashboard change; Stock Out stays FIFO and never negative."""
    from tests.test_product_images_barcodes import new_ean, new_product

    first, second = new_ean(), new_ean()
    p = new_product(client, env["h"], barcodes=[first, second], min_stock_level=0)
    clerk = login(client, make_user("WAREHOUSE_STAFF", warehouses=[env["wh"]]))
    before = client.get(f"{API}/stock/dashboard", headers=clerk).json()

    found = client.get(f"{API}/stock/lookup", params={"code": second}, headers=clerk)
    assert found.status_code == 200, found.text
    assert found.json()["product"]["id"] == p["id"] and found.json()["available_for_operations"]
    assert (
        client.get(f"{API}/stock/lookup", params={"code": new_ean()}, headers=clerk).status_code
        == 404
    )

    pid = uuid.UUID(p["id"])
    body = {"product_id": p["id"], "supplier_id": str(env["dealer"].id), "quantity": 8,
            "unit_cost": "4.00", "received_date": "2026-12-01"}  # fmt: skip
    r1 = client.post(f"{API}/stock/receipts", json=body, headers=write_headers(clerk))
    assert r1.status_code == 201, r1.text
    r2 = client.post(f"{API}/stock/receipts", json={**body, "quantity": 5, "received_date": "2026-12-05"},
                     headers=write_headers(clerk))  # fmt: skip
    assert r2.status_code == 201, r2.text
    for r in (r1, r2):
        assert r.json()["warehouse"]["id"] == str(env["wh"].id)
        b = db.get(Batch, uuid.UUID(r.json()["batch_id"]))
        assert b is not None and b.product_id == pid and b.warehouse_id == env["wh"].id
    assert _qty_in(db, pid, env["wh"]) == 13
    stock = client.get(f"{API}/stock/products/{p['id']}", headers=clerk).json()
    assert stock["current_stock"] == 13
    after_in = client.get(f"{API}/stock/dashboard", headers=clerk).json()
    assert after_in["on_hand_quantity"] - before["on_hand_quantity"] == 13
    assert after_in["stock_in_quantity"] - before["stock_in_quantity"] == 13

    out = client.post(f"{API}/stock/issues", json={"product_id": p["id"], "quantity": 10, "reason": "GENERAL"},
                      headers=write_headers(clerk))  # fmt: skip
    assert out.status_code == 201, out.text
    # FIFO: the older receipt (8) is used up first, then 2 from the newer one.
    assert [s["batch_id"] for s in out.json()["lines"]] == [
        r1.json()["batch_id"],
        r2.json()["batch_id"],
    ]
    over = client.post(f"{API}/stock/issues", json={"product_id": p["id"], "quantity": 4, "reason": "GENERAL"},
                       headers=write_headers(clerk))  # fmt: skip
    assert over.status_code == 422  # only 3 left: never negative
    assert _qty_in(db, pid, env["wh"]) == 3
    mv = db.scalars(select(InventoryMovement).where(InventoryMovement.product_id == pid)
                    .order_by(InventoryMovement.occurred_at, InventoryMovement.crates_delta.desc())).all()  # fmt: skip
    assert sorted(m.crates_delta for m in mv) == [-8, -2, 5, 8]
    after_out = client.get(f"{API}/stock/dashboard", headers=clerk).json()
    assert after_out["on_hand_quantity"] - before["on_hand_quantity"] == 3
    assert after_out["stock_out_quantity"] - before["stock_out_quantity"] == 10
    product = db.get(Product, pid)
    assert product is not None
    assert_ledger_reconciles(db, product)
