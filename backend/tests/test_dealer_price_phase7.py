"""Simplified roadmap Phase 7: dealer price warning & alternatives.

Preferred dealer (configured per product), price increases compared with the LAST ACCEPTED price,
accept / reject decisions (auditable, once per price-change event), alternatives, purchase-order
reference prices and overrides. Orders are never submitted or approved automatically.
"""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.master import PriceDecision, Product
from app.models.procurement import PurchaseOrder
from tests.conftest import write_headers

API = "/api/v1"


def tag() -> str:
    return uuid.uuid4().hex[:6].upper()


@pytest.fixture
def admin(as_role: Any) -> dict[str, str]:
    return dict(as_role("SUPER_ADMIN", all_warehouses=True))


@pytest.fixture
def wh(make_warehouse: Any) -> Any:
    return make_warehouse()


def post(client: TestClient, h: dict[str, str], path: str, body: dict[str, Any],
         key: str | None = None) -> Any:  # fmt: skip
    return client.post(f"{API}{path}", json=body, headers=write_headers(h, key))


def product(client: TestClient, h: dict[str, str], *, weighed: bool = False, **kw: Any) -> dict[str, Any]:  # fmt: skip
    body = {"sku": f"P7{tag()}", "name": f"Phase7 item {tag()}", "track_crates": not weighed,
            "track_weight": weighed, "unit": "box", **kw}  # fmt: skip
    r = post(client, h, "/products", body)
    assert r.status_code == 201, r.text
    return dict(r.json())


def dealer(client: TestClient, h: dict[str, str], name: str | None = None) -> dict[str, Any]:
    r = post(client, h, "/suppliers", {"code": f"D{tag()}", "name": name or f"Dealer {tag()}"})
    assert r.status_code == 201, r.text
    return dict(r.json())


def price(client: TestClient, h: dict[str, str], d: dict[str, Any], p: dict[str, Any], amount: str) -> str:  # fmt: skip
    r = post(client, h, "/supplier-prices",
             {"supplier_id": d["id"], "product_id": p["id"], "unit_price": amount})  # fmt: skip
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def get_product(client: TestClient, h: dict[str, str], p: dict[str, Any]) -> dict[str, Any]:
    r = client.get(f"{API}/products/{p['id']}", headers=h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def set_preferred(client: TestClient, h: dict[str, str], p: dict[str, Any], d: dict[str, Any] | None) -> Any:  # fmt: skip
    cur = get_product(client, h, p)
    return client.patch(f"{API}/products/{p['id']}", headers=write_headers(h),
                        json={"preferred_supplier_id": d["id"] if d else None,
                              "version": cur["version"]})  # fmt: skip


def prefer(client: TestClient, h: dict[str, str], p: dict[str, Any], d: dict[str, Any]) -> None:
    r = set_preferred(client, h, p, d)
    assert r.status_code == 200, r.text


def review(client: TestClient, h: dict[str, str], p: dict[str, Any], d: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    params = {"product_id": p["id"]} | ({"supplier_id": d["id"]} if d else {})
    r = client.get(f"{API}/supplier-prices/review", params=params, headers=h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def decide(client: TestClient, h: dict[str, str], event_id: str, decision: str,
           key: str | None = None) -> Any:  # fmt: skip
    return post(client, h, "/supplier-prices/decisions",
                {"supplier_price_id": event_id, "decision": decision}, key)  # fmt: skip


def suggestion(client: TestClient, h: dict[str, str], p: dict[str, Any]) -> dict[str, Any]:
    r = client.get(f"{API}/stock/reorder-suggestions", headers=h)
    assert r.status_code == 200, r.text
    return next(s for s in r.json() if s["product"]["id"] == p["id"])


def po(client: TestClient, h: dict[str, str], wh: Any, d: dict[str, Any], lines: list[dict[str, Any]]) -> Any:  # fmt: skip
    return post(client, h, "/purchase-orders",
                {"supplier_id": d["id"], "warehouse_id": str(wh.id), "lines": lines})  # fmt: skip


def line(p: dict[str, Any], unit_price: str | None, ref: str | None = None, **kw: Any) -> dict[str, Any]:  # fmt: skip
    out: dict[str, Any] = {"product_id": p["id"], "ordered_crates": 10}
    if unit_price is not None:
        out |= {"unit_price": unit_price, "price_unit": "CRATE"}
    if ref:
        out["reference_price_id"] = ref
    return out | kw


def _after(row: AuditLog) -> dict[str, Any]:
    assert row.after is not None
    return row.after


def money(v: Any) -> Decimal | None:
    return None if v is None else Decimal(str(v))


# ============================================================================ detection


def test_no_price_and_initial_price_have_no_warning(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p, a = product(client, admin), dealer(client, admin)
    assert review(client, admin, p, a)["status"] == "NO_PRICE"
    first = price(client, admin, a, p, "100.00")
    r = review(client, admin, p, a)
    assert r["status"] == "OK" and r["increase"] is None
    assert r["latest"]["id"] == first and r["baseline"]["id"] == first


def test_increase_decrease_and_unchanged(client: TestClient, admin: dict[str, str]) -> None:
    up, down, same = (product(client, admin) for _ in range(3))
    a = dealer(client, admin)
    price(client, admin, a, up, "100.00")
    event = price(client, admin, a, up, "120.00")
    r = review(client, admin, up, a)
    assert r["status"] == "INCREASE_PENDING" and r["event"]["id"] == event
    assert money(r["increase"]) == Decimal("20.00") and money(r["increase_percent"]) == Decimal(
        "20.0"
    )
    assert money(r["baseline"]["unit_price"]) == Decimal("100.00")

    price(client, admin, a, down, "100.00")
    lower = price(client, admin, a, down, "90.00")
    r = review(client, admin, down, a)
    assert r["status"] == "OK" and r["baseline"]["id"] == lower  # a decrease is accepted implicitly

    price(client, admin, a, same, "100.00")
    price(client, admin, a, same, "100.00")
    assert review(client, admin, same, a)["status"] == "OK"


def test_any_positive_increase_warns(client: TestClient, admin: dict[str, str]) -> None:
    p, a = product(client, admin), dealer(client, admin)
    price(client, admin, a, p, "100.00")
    price(client, admin, a, p, "100.01")
    assert review(client, admin, p, a)["status"] == "INCREASE_PENDING"


def test_increase_after_a_decrease_is_compared_with_the_lower_price(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p, a = product(client, admin), dealer(client, admin)
    for amount in ("100.00", "80.00", "90.00"):
        price(client, admin, a, p, amount)
    r = review(client, admin, p, a)
    assert r["status"] == "INCREASE_PENDING" and money(r["baseline"]["unit_price"]) == Decimal(
        "80.00"
    )


# ============================================================================ decisions


def _preferred_increase(client: TestClient, h: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any], str]:  # fmt: skip
    p, a = product(client, h), dealer(client, h)
    price(client, h, a, p, "100.00")
    prefer(client, h, p, a)
    event = price(client, h, a, p, "120.00")
    return p, a, event


def test_same_price_recorded_again_creates_no_new_warning(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    price(client, admin, a, p, "120.00")  # re-recorded before the decision: same event
    r = review(client, admin, p)
    assert r["event"]["id"] == event and r["can_decide"]
    assert decide(client, admin, event, "REJECTED").status_code == 201
    price(client, admin, a, p, "120.00")  # re-recorded after the decision: still decided
    r = review(client, admin, p)
    assert r["status"] == "INCREASE_REJECTED" and r["event"]["id"] == event and not r["can_decide"]
    assert r["decision"]["decision"] == "REJECTED"


def test_rejected_increase_followed_by_smaller_increase_still_warns(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    assert decide(client, admin, event, "REJECTED").status_code == 201
    smaller = price(client, admin, a, p, "110.00")
    r = review(client, admin, p)
    assert r["status"] == "INCREASE_PENDING" and r["event"]["id"] == smaller
    assert money(r["baseline"]["unit_price"]) == Decimal("100.00")  # rejected 120 is not a baseline
    assert money(r["increase"]) == Decimal("10.00")


def test_accepted_increase_becomes_the_baseline(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    assert decide(client, admin, event, "ACCEPTED").status_code == 201
    r = review(client, admin, p)
    assert r["status"] == "OK" and r["baseline"]["id"] == event
    price(client, admin, a, p, "120.00")
    assert review(client, admin, p)["status"] == "OK"
    newer = price(client, admin, a, p, "130.00")  # a new increase after the decision
    r = review(client, admin, p)
    assert r["status"] == "INCREASE_PENDING" and r["event"]["id"] == newer
    assert money(r["baseline"]["unit_price"]) == Decimal("120.00")


def test_rejected_price_coming_back_is_a_new_warning(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    assert decide(client, admin, event, "REJECTED").status_code == 201
    price(client, admin, a, p, "100.00")
    assert review(client, admin, p)["status"] == "OK"
    again = price(client, admin, a, p, "120.00")
    r = review(client, admin, p)
    assert r["status"] == "INCREASE_PENDING" and r["event"]["id"] == again != event


def test_decision_is_repeat_safe_and_never_duplicated(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    key = str(uuid.uuid4())
    first = decide(client, admin, event, "REJECTED", key)
    replay = decide(client, admin, event, "REJECTED", key)
    assert first.status_code == replay.status_code == 201
    assert replay.headers.get("Idempotent-Replay") == "true" and replay.json() == first.json()
    other = decide(client, admin, event, "ACCEPTED")  # a second decision, new request
    assert other.status_code == 409
    n = db.scalar(select(func.count()).select_from(PriceDecision)
                  .where(PriceDecision.supplier_price_id == uuid.UUID(event)))  # fmt: skip
    assert n == 1


def test_decision_on_an_outdated_event_is_refused(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    price(client, admin, a, p, "125.00")  # the dealer changed its price after the warning
    r = decide(client, admin, event, "ACCEPTED")
    assert r.status_code == 409 and "changed" in r.json()["detail"]


def test_invalid_decisions(client: TestClient, admin: dict[str, str]) -> None:
    p, a, event = _preferred_increase(client, admin)
    assert decide(client, admin, str(uuid.uuid4()), "ACCEPTED").status_code == 422
    assert post(client, admin, "/supplier-prices/decisions",
                {"supplier_price_id": event, "decision": "MAYBE"}).status_code == 422  # fmt: skip
    # Not the preferred dealer of the product.
    q, b = product(client, admin), dealer(client, admin)
    price(client, admin, b, q, "10.00")
    not_pref = price(client, admin, b, q, "12.00")
    assert decide(client, admin, not_pref, "ACCEPTED").status_code == 422
    # No increase to decide on.
    first = review(client, admin, p)["baseline"]["id"]
    assert decide(client, admin, first, "ACCEPTED").status_code == 409


def test_decisions_are_audited(client: TestClient, admin: dict[str, str], db: Session) -> None:
    p, a, event = _preferred_increase(client, admin)
    d = decide(client, admin, event, "REJECTED").json()
    log = db.scalars(select(AuditLog).where(AuditLog.entity_type == "price_decision",
                                            AuditLog.entity_id == d["id"])).all()  # fmt: skip
    assert [x.action for x in log] == ["REJECT"]
    assert _after(log[0])["supplier_price_id"] == event and _after(log[0])["new_price"] == "120.00"
    hist = client.get(f"{API}/supplier-prices/decisions", params={"product_id": p["id"]},
                      headers=admin).json()  # fmt: skip
    assert [h["id"] for h in hist] == [d["id"]] and hist[0]["decided_by_name"]


def test_decision_never_creates_or_submits_an_order(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    before = db.scalar(select(func.count()).select_from(PurchaseOrder))
    p, a, event = _preferred_increase(client, admin)
    assert decide(client, admin, event, "ACCEPTED").status_code == 201
    assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == before


# ============================================================================ preferred dealer


def test_preferred_dealer_validation(client: TestClient, admin: dict[str, str], as_role: Any) -> None:  # fmt: skip
    p, a = product(client, admin), dealer(client, admin)
    r = set_preferred(client, admin, p, a)
    assert r.status_code == 422 and r.json()["field"] == "preferred_supplier_id"  # no price
    price(client, admin, a, p, "50.00")
    unknown = {"id": str(uuid.uuid4())}
    assert set_preferred(client, admin, p, unknown).status_code == 422
    inactive = dealer(client, admin)
    price(client, admin, inactive, p, "40.00")
    assert client.patch(f"{API}/suppliers/{inactive['id']}", headers=write_headers(admin),
                        json={"is_active": False, "version": inactive["version"]}).status_code == 200  # fmt: skip
    assert set_preferred(client, admin, p, inactive).status_code == 422
    prefer(client, admin, p, a)
    got = get_product(client, admin, p)["preferred_supplier"]
    assert got["id"] == a["id"] and got["is_active"] is True
    staff = as_role("WAREHOUSE_STAFF")  # no products.manage
    assert set_preferred(client, staff, p, None).status_code == 403
    assert set_preferred(client, admin, p, None).status_code == 200  # clearing is allowed
    assert get_product(client, admin, p)["preferred_supplier"] is None


def test_preferred_dealer_is_kept_when_another_is_cheaper(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p = product(client, admin, min_stock_level=5, reorder_qty=10)
    a, b = dealer(client, admin), dealer(client, admin)
    a_price = price(client, admin, a, p, "100.00")
    prefer(client, admin, p, a)
    price(client, admin, b, p, "80.00")
    s = suggestion(client, admin, p)
    assert s["preferred_dealer"]["id"] == a["id"] and s["dealer_source"] == "PREFERRED"
    assert money(s["preferred_price"]) == Decimal("100.00") and s["price_id"] == a_price
    assert money(s["estimated_amount"]) == Decimal("1000.00") and s["review_status"] == "OK"
    assert s["prefill_price_allowed"] is True
    assert get_product(client, admin, p)["preferred_supplier"]["id"] == a["id"]
    alt = review(client, admin, p)["alternatives"]
    assert [x["supplier"]["id"] for x in alt] == [b["id"]] and alt[0]["is_lowest"]
    assert money(alt[0]["difference"]) == Decimal("-20.00")


def test_cheapest_dealer_is_the_fallback_without_a_preferred_dealer(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p = product(client, admin, min_stock_level=5)
    a, b = dealer(client, admin), dealer(client, admin)
    price(client, admin, a, p, "100.00")
    cheap = price(client, admin, b, p, "80.00")
    s = suggestion(client, admin, p)
    assert s["preferred_dealer"]["id"] == b["id"] and s["dealer_source"] == "CHEAPEST"
    assert s["price_id"] == cheap and s["review_status"] is None and s["configured_dealer"] is None
    r = review(client, admin, p)
    assert r["dealer"]["id"] == b["id"] and r["dealer_source"] == "CHEAPEST" and not r["can_decide"]


def test_inactive_preferred_dealer(client: TestClient, admin: dict[str, str]) -> None:
    p = product(client, admin, min_stock_level=5)
    a, b = dealer(client, admin), dealer(client, admin)
    price(client, admin, a, p, "100.00")
    prefer(client, admin, p, a)
    event = price(client, admin, a, p, "120.00")
    price(client, admin, b, p, "110.00")
    cur = client.get(f"{API}/suppliers/{a['id']}", headers=admin).json()
    assert client.patch(f"{API}/suppliers/{a['id']}", headers=write_headers(admin),
                        json={"is_active": False, "version": cur["version"]}).status_code == 200  # fmt: skip
    s = suggestion(client, admin, p)
    assert s["configured_dealer"]["id"] == a["id"] and s["configured_dealer_active"] is False
    assert s["dealer_source"] == "CHEAPEST" and s["preferred_dealer"]["id"] == b["id"]
    r = review(client, admin, p)
    assert r["preferred_dealer"]["is_active"] is False and r["dealer"]["id"] == b["id"]
    assert all(x["supplier"]["id"] != a["id"] for x in r["alternatives"])
    assert decide(client, admin, event, "ACCEPTED").status_code == 422
    # The preferred dealer was not changed automatically.
    assert get_product(client, admin, p)["preferred_supplier"]["id"] == a["id"]


def test_alternatives(client: TestClient, admin: dict[str, str]) -> None:
    p, a = product(client, admin), dealer(client, admin)
    price(client, admin, a, p, "100.00")
    prefer(client, admin, p, a)
    assert review(client, admin, p)["alternatives"] == []  # no other dealer
    b, c, gone = dealer(client, admin), dealer(client, admin), dealer(client, admin)
    dealer(client, admin)  # no price for this product: not an alternative
    price(client, admin, b, p, "95.00")
    price(client, admin, c, p, "105.00")
    price(client, admin, gone, p, "50.00")
    assert client.patch(f"{API}/suppliers/{gone['id']}", headers=write_headers(admin),
                        json={"is_active": False, "version": gone["version"]}).status_code == 200  # fmt: skip
    alt = review(client, admin, p)["alternatives"]
    assert [x["supplier"]["id"] for x in alt] == [b["id"], c["id"]]  # active only, cheapest first
    assert alt[0]["is_lowest"] and not alt[1]["is_lowest"]


def test_changing_the_preferred_dealer_does_not_transfer_decisions(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    assert decide(client, admin, event, "REJECTED").status_code == 201
    b = dealer(client, admin)
    price(client, admin, b, p, "100.00")
    b_up = price(client, admin, b, p, "130.00")
    prefer(client, admin, p, b)
    r = review(client, admin, p)
    assert r["dealer"]["id"] == b["id"] and r["status"] == "INCREASE_PENDING"
    assert r["event"]["id"] == b_up and r["decision"] is None and r["can_decide"]
    old = review(client, admin, p, a)
    assert old["status"] == "INCREASE_REJECTED" and old["decision"]["supplier_price_id"] == event


def test_reorder_report_uses_the_preferred_dealer(client: TestClient, admin: dict[str, str]) -> None:  # fmt: skip
    p = product(client, admin, min_stock_level=5, reorder_qty=2)
    a, b = dealer(client, admin, f"Pref {tag()}"), dealer(client, admin)
    price(client, admin, a, p, "30.00")
    price(client, admin, b, p, "20.00")
    rows = client.get(f"{API}/reports/reorder", params={"q": p["sku"], "page_size": 50},
                      headers=admin).json()["rows"]  # fmt: skip
    assert [r["preferred_dealer"] for r in rows if r["sku"] == p["sku"]] == [b["name"]]
    prefer(client, admin, p, a)
    rows = client.get(f"{API}/reports/reorder", params={"q": p["sku"], "page_size": 50},
                      headers=admin).json()["rows"]  # fmt: skip
    row = next(r for r in rows if r["sku"] == p["sku"])
    assert row["preferred_dealer"] == a["name"] and money(row["dealer_price"]) == Decimal("30.00")
    assert row["price_status"] == "Preferred dealer price"


# ============================================================================ permissions


def test_price_review_permissions(client: TestClient, admin: dict[str, str], as_role: Any) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    staff = as_role("WAREHOUSE_STAFF")  # no dealer-price access
    assert client.get(f"{API}/supplier-prices/review", params={"product_id": p["id"]},
                      headers=staff).status_code == 403  # fmt: skip
    assert client.get(f"{API}/supplier-prices/decisions", params={"product_id": p["id"]},
                      headers=staff).status_code == 403  # fmt: skip
    assert decide(client, staff, event, "ACCEPTED").status_code == 403
    inspector = as_role("QUALITY_INSPECTOR")  # suppliers.read, but cannot manage orders
    r = review(client, inspector, p)
    assert r["status"] == "INCREASE_PENDING" and r["can_decide"] is False
    assert decide(client, inspector, event, "ACCEPTED").status_code == 403
    manager = as_role("WAREHOUSE_MANAGER")  # suppliers.read + purchase_orders.manage
    assert review(client, manager, p)["can_decide"] is True
    assert decide(client, manager, event, "ACCEPTED").status_code == 201
    assert client.get(f"{API}/supplier-prices/review", params={"product_id": p["id"]}).status_code == 401  # fmt: skip


def test_reorder_suggestions_hide_dealers_without_price_access(client: TestClient, admin: dict[str, str], as_role: Any) -> None:  # fmt: skip
    p = product(client, admin, min_stock_level=5)
    a = dealer(client, admin)
    price(client, admin, a, p, "10.00")
    prefer(client, admin, p, a)
    role = "WAREHOUSE_STAFF"
    h = as_role(role)
    r = client.get(f"{API}/stock/reorder-suggestions", headers=h)
    if r.status_code == 403:
        pytest.skip(f"{role} cannot see reorder suggestions")
    s = next(x for x in r.json() if x["product"]["id"] == p["id"])
    assert s["price_status"] == "HIDDEN" and s["preferred_dealer"] is None
    assert s["configured_dealer"] is None and s["price_id"] is None and s["preferred_price"] is None


# ============================================================================ purchase orders


def test_counted_versus_weighed_products(client: TestClient, admin: dict[str, str], wh: Any) -> None:  # fmt: skip
    counted = product(client, admin, min_stock_level=5)
    weighed = product(client, admin, weighed=True, min_stock_level=5)
    a = dealer(client, admin)
    price(client, admin, a, counted, "10.00")
    w_price = price(client, admin, a, weighed, "300.00")
    assert suggestion(client, admin, counted)["prefill_price_allowed"] is True
    assert suggestion(client, admin, weighed)["prefill_price_allowed"] is False
    assert review(client, admin, weighed, a)["prefill_allowed"] is False
    r = po(client, admin, wh, a, [{"product_id": weighed["id"], "ordered_kg": "5.000",
                                   "unit_price": "300.00", "price_unit": "KG",
                                   "reference_price_id": w_price}])  # fmt: skip
    assert r.status_code == 422 and "weighed" in r.json()["detail"]


def test_reference_price_validation(client: TestClient, admin: dict[str, str], wh: Any) -> None:  # fmt: skip
    p, q = product(client, admin), product(client, admin)
    a, b = dealer(client, admin), dealer(client, admin)
    a_p = price(client, admin, a, p, "10.00")
    b_p = price(client, admin, b, p, "9.00")
    a_q = price(client, admin, a, q, "7.00")
    for ref in (b_p, a_q, str(uuid.uuid4())):  # other dealer / other product / unknown
        r = po(client, admin, wh, a, [line(p, "10.00", ref)])
        assert r.status_code == 422 and r.json()["field"] == "lines.0.reference_price_id"
    r = po(client, admin, wh, a, [line(p, None, a_p)])  # a reference needs a price per unit
    assert r.status_code == 422
    r = po(client, admin, wh, a, [line(p, "10.00", a_p)])
    assert r.status_code == 201, r.text
    ln = r.json()["lines"][0]
    assert ln["reference_price"]["id"] == a_p and ln["latest_dealer_price"]["id"] == a_p
    assert money(ln["difference_from_latest"]) == Decimal("0.00")
    assert r.json()["status"] == "DRAFT" and r.json()["submitted_at"] is None


def test_draft_price_can_be_edited_and_the_difference_stays_visible(client: TestClient, admin: dict[str, str], wh: Any, db: Session) -> None:  # fmt: skip
    p, a = product(client, admin), dealer(client, admin)
    ref = price(client, admin, a, p, "100.00")
    created = po(client, admin, wh, a, [line(p, "100.00", ref)]).json()
    newer = price(client, admin, a, p, "90.00")
    got = client.get(f"{API}/purchase-orders/{created['id']}", headers=admin).json()["lines"][0]
    assert got["reference_price"]["id"] == ref and got["latest_dealer_price"]["id"] == newer
    assert money(got["difference_from_latest"]) == Decimal("10.00")
    r = client.put(f"{API}/purchase-orders/{created['id']}", headers=write_headers(admin), json={
        "supplier_id": a["id"], "warehouse_id": str(wh.id), "version": created["version"],
        "lines": [line(p, "85.50", ref)]})  # fmt: skip
    assert r.status_code == 200, r.text
    ln = r.json()["lines"][0]
    assert money(ln["unit_price"]) == Decimal("85.50") and ln["reference_price"]["id"] == ref
    assert money(ln["difference_from_latest"]) == Decimal("-4.50")
    assert r.json()["status"] == "DRAFT"
    upd = db.scalars(select(AuditLog).where(AuditLog.entity_id == created["id"],
                                            AuditLog.action == "UPDATE")).all()  # fmt: skip
    assert upd and _after(upd[-1])["lines"][0]["unit_price"] == "85.50"


def test_price_details_hidden_on_orders_without_price_access(client: TestClient, admin: dict[str, str], wh: Any, as_role: Any) -> None:  # fmt: skip
    p, a = product(client, admin), dealer(client, admin)
    ref = price(client, admin, a, p, "10.00")
    created = po(client, admin, wh, a, [line(p, "10.00", ref)]).json()
    staff = as_role("WAREHOUSE_STAFF", all_warehouses=True)  # purchase_orders.read only
    got = client.get(f"{API}/purchase-orders/{created['id']}", headers=staff)
    assert got.status_code == 200, got.text
    ln = got.json()["lines"][0]
    assert ln["reference_price"] is None and ln["latest_dealer_price"] is None
    assert ln["difference_from_latest"] is None


def test_pending_increase_must_be_decided_before_ordering_above_the_accepted_price(client: TestClient, admin: dict[str, str], wh: Any) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    r = po(client, admin, wh, a, [line(p, "120.00", event)])
    assert r.status_code == 422 and "Accept or reject" in r.json()["detail"]
    assert po(client, admin, wh, a, [line(p, "100.00")]).status_code == 201  # at the accepted price
    assert decide(client, admin, event, "ACCEPTED").status_code == 201
    r = po(client, admin, wh, a, [line(p, "120.00", event)])
    assert r.status_code == 201 and r.json()["status"] == "DRAFT"


def test_rejected_price_needs_an_explicit_audited_override(client: TestClient, admin: dict[str, str], wh: Any, db: Session) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    assert decide(client, admin, event, "REJECTED").status_code == 201
    r = po(client, admin, wh, a, [line(p, "120.00", event)])
    assert r.status_code == 422 and r.json()["field"] == "lines.0.confirm_price_override"
    r = po(client, admin, wh, a, [line(p, "105.00")])  # still above the accepted 100: also refused
    assert r.status_code == 422
    ok = po(client, admin, wh, a, [line(p, "120.00", event, confirm_price_override=True)])
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert (
        body["status"] == "DRAFT" and body["submitted_at"] is None and body["approved_at"] is None
    )
    log = db.scalars(select(AuditLog).where(AuditLog.entity_id == body["id"],
                                            AuditLog.action == "PRICE_OVERRIDE")).all()  # fmt: skip
    assert len(log) == 1 and _after(log[0])["rejected_supplier_price_id"] == event
    assert (
        _after(log[0])["last_accepted_price"] == "100.00"
        and _after(log[0])["unit_price"] == "120.00"
    )
    # Ordering at or below the last accepted price never needs an override.
    assert po(client, admin, wh, a, [line(p, "100.00")]).status_code == 201


def test_alternative_dealer_order_uses_its_own_recorded_price(client: TestClient, admin: dict[str, str], wh: Any) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    b = dealer(client, admin)
    b_price = price(client, admin, b, p, "105.00")
    assert decide(client, admin, event, "REJECTED").status_code == 201
    alt = review(client, admin, p)["alternatives"]
    assert alt[0]["supplier"]["id"] == b["id"] and alt[0]["latest"]["id"] == b_price
    r = po(client, admin, wh, b, [line(p, alt[0]["latest"]["unit_price"], alt[0]["latest"]["id"])])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["supplier"]["id"] == b["id"] and body["status"] == "DRAFT"
    assert money(body["lines"][0]["unit_price"]) == Decimal("105.00")
    assert body["lines"][0]["reference_price"]["id"] == b_price


def test_no_automatic_submission_or_approval(client: TestClient, admin: dict[str, str], wh: Any, db: Session) -> None:  # fmt: skip
    p, a, event = _preferred_increase(client, admin)
    decide(client, admin, event, "ACCEPTED")
    created = po(client, admin, wh, a, [line(p, "120.00", event)]).json()
    row = db.get(PurchaseOrder, uuid.UUID(created["id"]))
    assert row is not None and row.status == "DRAFT"
    assert row.submitted_at is None and row.approved_at is None
    actions = {
        x.action for x in db.scalars(select(AuditLog).where(AuditLog.entity_id == str(row.id)))
    }
    assert actions == {"CREATE"}


def test_products_keep_working_without_a_preferred_dealer(client: TestClient, admin: dict[str, str], db: Session) -> None:  # fmt: skip
    p = product(client, admin)
    assert get_product(client, admin, p)["preferred_supplier"] is None
    r = client.patch(f"{API}/products/{p['id']}", headers=write_headers(admin),
                     json={"name": "Renamed", "version": p["version"]})  # fmt: skip
    assert r.status_code == 200 and r.json()["preferred_supplier"] is None
    assert db.get(Product, uuid.UUID(p["id"])) is not None
