"""Phase 7 under real concurrency: separate connections, threads and committed transactions.

Racing accept / reject decisions on the same price increase must save exactly one decision.
The test data is committed, then retired (the product is deactivated; nothing is deleted).
"""

import json
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.models.identity import Role, User
from app.models.master import PriceDecision, Product, Supplier, SupplierPrice
from app.schemas.stock import PriceDecisionCreate
from app.services import auth as auth_service
from app.services import price_review
from app.services.context import RequestMeta
from app.services.errors import Conflict
from app.services.idempotency import WriteContext

RACE_PRODUCT = "Race price item"


@pytest.fixture
def factory(migrated_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=migrated_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
def retire_race_data(factory: sessionmaker[Session]) -> Any:
    """These tests COMMIT their data to the TEST database. Afterwards the race products are
    retired (inactive, no preferred dealer) and their synthetic decisions removed, so later tests
    that walk the migration chain (downgrade below 0012 refuses while Phase 7 data exists) and
    reorder / price tests are not affected. Price rows are kept."""
    yield
    with factory() as db:
        race = select(Product.id).where(Product.name == RACE_PRODUCT)
        db.execute(delete(PriceDecision).where(PriceDecision.product_id.in_(race)))
        db.execute(update(Product).where(Product.name == RACE_PRODUCT)
                   .values(is_active=False, preferred_supplier_id=None))  # fmt: skip
        db.commit()


def _world(factory: sessionmaker[Session]) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:6].upper()
    with factory() as db:
        role = db.scalar(select(Role).where(Role.code == "WAREHOUSE_MANAGER"))
        assert role is not None
        users = [User(email=f"pd{i}-{tag.lower()}@test.local", full_name=f"Decider {i}",
                      password_hash=hash_password("x1x1x1x1x1x1"), role=role, all_warehouses=True)
                 for i in range(8)]  # fmt: skip
        sup = Supplier(code=f"PR{tag}", name="Race price dealer")
        prod = Product(sku=f"PR{tag}", name=RACE_PRODUCT, unit="box", track_crates=True,
                       track_weight=False)  # fmt: skip
        db.add_all([sup, prod, *users])
        db.flush()
        t0 = datetime.now(UTC) - timedelta(minutes=5)
        base = SupplierPrice(supplier_id=sup.id, product_id=prod.id, unit_price=Decimal("100.00"),
                             recorded_at=t0)  # fmt: skip
        up = SupplierPrice(supplier_id=sup.id, product_id=prod.id, unit_price=Decimal("120.00"),
                           recorded_at=t0 + timedelta(minutes=1))  # fmt: skip
        db.add_all([base, up])
        prod.preferred_supplier_id = sup.id
        db.commit()
        return {"prod": prod.id, "event": up.id, "users": [u.id for u in users]}


def _ctx(db: Session, user_id: uuid.UUID, key: uuid.UUID, h: str) -> WriteContext:
    user = db.get(User, user_id)
    assert user is not None
    return WriteContext(db=db, actor=auth_service.build_actor(user, uuid.uuid4()), meta=RequestMeta(),
                        idempotency_key=key, method="POST", path="/t", request_hash=h)  # fmt: skip


def _decider(factory: sessionmaker[Session], w: dict[str, Any], user: uuid.UUID, decision: str,
             key: uuid.UUID | None = None) -> Callable[[], Any]:  # fmt: skip
    def go() -> Any:
        with factory() as db:
            ctx = _ctx(db, user, key or uuid.uuid4(), h=f"decide-{decision}")
            body = PriceDecisionCreate(supplier_price_id=w["event"], decision=decision)
            return ctx.run(201, lambda: price_review.decide(ctx, body))

    return go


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


def _decisions(factory: sessionmaker[Session], w: dict[str, Any]) -> int:
    with factory() as db:
        return int(db.scalar(select(func.count()).select_from(PriceDecision)
                             .where(PriceDecision.supplier_price_id == w["event"])) or 0)  # fmt: skip


def test_concurrent_decisions_save_exactly_one(factory: sessionmaker[Session]) -> None:
    w = _world(factory)
    fns = [_decider(factory, w, u, "ACCEPTED" if i % 2 else "REJECTED")
           for i, u in enumerate(w["users"])]  # fmt: skip
    results = _race(fns)
    ok = [r for r in results if not isinstance(r, Exception) and r.status_code == 201]
    refused = [r for r in results if isinstance(r, Conflict)]
    assert len(ok) == 1 and len(refused) == len(fns) - 1, results
    assert _decisions(factory, w) == 1


def test_concurrent_retries_with_the_same_key_return_the_same_decision(factory: sessionmaker[Session]) -> None:  # fmt: skip
    w = _world(factory)
    key, user = uuid.uuid4(), w["users"][0]
    results = _race([_decider(factory, w, user, "REJECTED", key) for _ in range(5)])
    assert all(not isinstance(r, Exception) and r.status_code == 201 for r in results), results
    bodies = {json.loads(r.body)["id"] for r in results}
    assert len(bodies) == 1 and _decisions(factory, w) == 1
