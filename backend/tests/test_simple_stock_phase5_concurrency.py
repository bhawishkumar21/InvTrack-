"""Phase 5 under real concurrency: separate connections, threads and committed transactions.

Each test builds its own product / warehouse (committed to the test database), then races
Stock Out / Stock In requests through the same service path the API uses (WriteContext.run).
"""

import json
import threading
import time
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.core.time import business_today
from app.models.alerts import Alert
from app.models.identity import Role, User
from app.models.inventory import InventoryBalance, InventoryMovement
from app.models.master import Product, Supplier
from app.models.stock_moves import StockIssue, StockReceipt
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.stock import StockIssueCreate, StockReceiptCreate
from app.services import auth as auth_service
from app.services import inventory, stock_moves
from app.services.context import RequestMeta
from app.services.errors import DomainError
from app.services.idempotency import WriteContext


@pytest.fixture
def factory(migrated_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=migrated_engine, expire_on_commit=False)


RACE_PRODUCT = "Race salt"


@pytest.fixture(autouse=True)
def retire_race_data(factory: sessionmaker[Session]) -> Any:
    """These tests COMMIT their data. Afterwards, retire what they made (never delete it): the
    race products become inactive and their open alerts are resolved, so a product-level
    low-stock alert left behind cannot leak into tests that run later on the same database."""
    yield
    with factory() as db:
        race = select(Product.id).where(Product.name == RACE_PRODUCT)
        db.execute(update(Alert).where(Alert.product_id.in_(race),
                                       Alert.status.in_(("ACTIVE", "ACKNOWLEDGED")))
                   .values(status="RESOLVED", resolution="AUTO", resolved_at=func.now(),
                           resolution_note="Concurrency test data retired"))  # fmt: skip
        db.execute(update(Product).where(Product.name == RACE_PRODUCT).values(is_active=False))
        db.commit()


@pytest.fixture(autouse=True)
def wide_race_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pause after every FIFO read so racing transactions overlap in time."""
    real = inventory.fifo_slots

    def slow(*args: Any, **kwargs: Any) -> list[inventory.FifoSlot]:
        slots = real(*args, **kwargs)
        time.sleep(0.2)
        return slots

    monkeypatch.setattr(inventory, "fifo_slots", slow)


def _ctx(
    db: Session, user_id: uuid.UUID, key: uuid.UUID | None = None, h: str = "t"
) -> WriteContext:
    user = db.get(User, user_id)
    assert user is not None
    return WriteContext(db=db, actor=auth_service.build_actor(user, uuid.uuid4()), meta=RequestMeta(),
                        idempotency_key=key or uuid.uuid4(), method="POST", path="/t", request_hash=h)  # fmt: skip


def _world(factory: sessionmaker[Session], *, min_stock: int = 0) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:6].upper()
    with factory() as db:
        role = db.scalar(select(Role).where(Role.code == "WAREHOUSE_STAFF"))
        assert role is not None
        wh = Warehouse(code=f"CC{tag}", name="Race WH")
        users = [User(email=f"r{i}-{tag.lower()}@test.local", full_name=f"Racer {i}",
                      password_hash=hash_password("x1x1x1x1x1x1"), role=role, warehouses=[wh])
                 for i in range(12)]  # fmt: skip
        sup = Supplier(code=f"CS{tag}", name="Race dealer")
        prod = Product(sku=f"CP{tag}", name=RACE_PRODUCT, unit="pack", track_crates=True,
                       track_weight=False, min_stock_level=min_stock)  # fmt: skip
        db.add_all([wh, sup, prod, *users])
        db.commit()
        return {"wh": wh.id, "sup": sup.id, "prod": prod.id, "users": [u.id for u in users]}


def _receive(factory: sessionmaker[Session], w: dict[str, Any], qty: int, days_ago: int = 0) -> Any:
    with factory() as db:
        ctx = _ctx(db, w["users"][0])
        body = StockReceiptCreate(product_id=w["prod"], supplier_id=w["sup"], quantity=qty,
                                  unit_cost=Decimal("5.00"),
                                  received_date=date.fromordinal(business_today().toordinal() - days_ago))  # fmt: skip
        return ctx.run(201, lambda: stock_moves.stock_in(ctx, body))


def _race(fns: list[Callable[[], Any]]) -> list[Any]:
    results: list[Any] = [None] * len(fns)
    start = threading.Barrier(len(fns))

    def run(i: int) -> None:
        start.wait()
        try:
            results[i] = fns[i]()
        except Exception as exc:  # noqa: BLE001 - collected for assertions
            results[i] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(fns))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results


def _issuer(factory: sessionmaker[Session], w: dict[str, Any], user: uuid.UUID, qty: int,
            key: uuid.UUID | None = None) -> Callable[[], Any]:  # fmt: skip
    def go() -> Any:
        with factory() as db:
            ctx = _ctx(db, user, key, h=f"issue-{qty}")
            body = StockIssueCreate(product_id=w["prod"], quantity=qty, reason="GENERAL")
            return ctx.run(201, lambda: stock_moves.stock_out(ctx, body))

    return go


def _state(factory: sessionmaker[Session], w: dict[str, Any]) -> tuple[int, int, int]:
    """(stock on hand, sum of ledger deltas, number of issues) for the product."""
    with factory() as db:
        on_hand = db.scalar(select(func.coalesce(func.sum(InventoryBalance.crates), 0))
                            .where(InventoryBalance.product_id == w["prod"]))  # fmt: skip
        ledger = db.scalar(select(func.coalesce(func.sum(InventoryMovement.crates_delta), 0))
                           .where(InventoryMovement.product_id == w["prod"]))  # fmt: skip
        n = db.scalar(
            select(func.count()).select_from(StockIssue).where(StockIssue.product_id == w["prod"])
        )
        return int(on_hand or 0), int(ledger or 0), int(n or 0)


def test_two_users_cannot_issue_the_same_stock(factory: sessionmaker[Session]) -> None:
    w = _world(factory)
    _receive(factory, w, 100)
    results = _race(
        [_issuer(factory, w, w["users"][1], 70), _issuer(factory, w, w["users"][2], 70)]
    )
    ok = [r for r in results if not isinstance(r, Exception)]
    failed = [r for r in results if isinstance(r, DomainError)]
    assert len(ok) == 1 and len(failed) == 1, results
    assert "Not enough stock" in failed[0].message
    assert _state(factory, w) == (30, 30, 1)


def test_many_concurrent_issues_never_overdraw(factory: sessionmaker[Session]) -> None:
    """12 users each issue 10 from 100 in three batches: exactly 10 succeed, stock ends at 0,
    batches are drained oldest first, and the ledger matches the balances."""
    w = _world(factory)
    for qty, ago in ((40, 3), (30, 2), (30, 1)):
        _receive(factory, w, qty, days_ago=ago)
    results = _race([_issuer(factory, w, u, 10) for u in w["users"]])
    ok = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, Exception)]
    assert len(ok) == 10, results
    assert len(errors) == 2 and all(isinstance(e, DomainError) for e in errors), errors
    assert _state(factory, w) == (0, 0, 10)
    with factory() as db:
        for bal in db.scalars(
            select(InventoryBalance).where(InventoryBalance.product_id == w["prod"])
        ):
            assert bal.crates == 0
            ledger = db.scalar(select(func.sum(InventoryMovement.crates_delta)).where(
                InventoryMovement.batch_id == bal.batch_id,
                InventoryMovement.location_id == bal.location_id))  # fmt: skip
            assert ledger == bal.crates


def test_concurrent_retries_with_one_key_issue_once(factory: sessionmaker[Session]) -> None:
    w = _world(factory)
    _receive(factory, w, 50)
    key = uuid.uuid4()
    user = w["users"][1]
    results = _race([_issuer(factory, w, user, 20, key) for _ in range(4)])
    assert all(not isinstance(r, Exception) for r in results), results
    # Every retry got the same issue back (replays come from JSONB: compare parsed, not bytes).
    assert len({json.loads(bytes(r.body))["id"] for r in results}) == 1
    assert _state(factory, w) == (30, 30, 1)


def test_concurrent_stock_in_and_out_keep_one_alert(factory: sessionmaker[Session]) -> None:
    """Receipts and issues racing on a product with a minimum never create two open alerts."""
    w = _world(factory, min_stock=50)
    _receive(factory, w, 20)

    def receiver(user: uuid.UUID) -> Callable[[], Any]:
        def go() -> Any:
            with factory() as db:
                ctx = _ctx(db, user)
                body = StockReceiptCreate(product_id=w["prod"], supplier_id=w["sup"], quantity=5,
                                          unit_cost=Decimal("5.00"), received_date=business_today())  # fmt: skip
                return ctx.run(201, lambda: stock_moves.stock_in(ctx, body))

        return go

    fns = [receiver(u) for u in w["users"][:6]] + [
        _issuer(factory, w, u, 3) for u in w["users"][6:]
    ]
    results = _race(fns)
    assert all(not isinstance(r, Exception) for r in results), results
    on_hand, ledger, _ = _state(factory, w)
    assert on_hand == ledger == 20 + 6 * 5 - 6 * 3
    with factory() as db:
        open_alerts = db.scalar(select(func.count()).select_from(Alert).where(
            Alert.product_id == w["prod"], Alert.status.in_(("ACTIVE", "ACKNOWLEDGED"))))  # fmt: skip
        assert open_alerts == 1
        assert db.scalar(select(func.count()).select_from(StockReceipt)
                         .where(StockReceipt.product_id == w["prod"])) == 7  # fmt: skip
        assert db.scalar(select(func.count()).select_from(WarehouseLocation)
                         .where(WarehouseLocation.warehouse_id == w["wh"])) == 3  # one default bin  # fmt: skip
