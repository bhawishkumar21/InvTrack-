"""Shared helpers for stock-control documents (transfers, adjustments, wastage, counts).

These services own the DOCUMENTS (status, approvals, reasons). Stock itself is changed only
by calling InventoryService (app/services/inventory.py).
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.permissions import P
from app.models.quality import Batch
from app.models.warehouse import Warehouse, WarehouseLocation
from app.schemas.procurement import GradeRef, ProductRef, UserRef
from app.schemas.stock_ops import BalanceSnapshot, BatchBrief
from app.services import audit, inventory
from app.services.audit import AuditAction
from app.services.context import Actor
from app.services.errors import Conflict, Forbidden, NotFound, Unprocessable
from app.services.idempotency import WriteContext

ZERO = Decimal("0")


def batch_brief(b: Batch) -> BatchBrief:
    return BatchBrief(
        id=b.id,
        batch_code=b.batch_code,
        product=ProductRef.model_validate(b.product),
        grade=GradeRef.model_validate(b.grade) if b.grade else None,
        is_quarantine=b.is_quarantine,
        estimated_expiry_date=b.estimated_expiry_date,
        tracks_crates=b.initial_crates is not None,
        tracks_kg=b.initial_kg is not None,
    )


def snapshot(crates: int | None, kg: Decimal | None) -> BalanceSnapshot | None:
    return None if crates is None and kg is None else BalanceSnapshot(crates=crates, kg=kg)


def human(status: str) -> str:
    return status.replace("_", " ").lower()


def check_status(status: str, allowed: tuple[str, ...], action: str, label: str) -> None:
    if status not in allowed:
        raise Conflict(f"Cannot {action} a {label} that is {human(status)}.")


def check_not_own(actor: Actor, requester_id: uuid.UUID, what: str) -> None:
    """Segregation of duties: nobody approves their own request (Super Admin excepted)."""
    if requester_id == actor.id and not actor.is_super_admin:
        raise Forbidden(
            f"You cannot approve or reject a {what} you requested. Ask another approver."
        )


def require_any(actor: Actor, *perms: P) -> None:
    if not any(actor.has(p) for p in perms):
        raise Forbidden("You do not have permission to perform this action.")


def get_batch(db: Session, batch_id: uuid.UUID) -> Batch:
    b = db.get(Batch, batch_id)
    if b is None:
        raise Unprocessable("Batch not found.", field="batch_id")
    return b


def location_in_scope(
    db: Session, actor: Actor, location_id: uuid.UUID, field: str, role: str = ""
) -> WarehouseLocation:
    """A location the actor's warehouse access covers (404-style message otherwise)."""
    loc = db.get(WarehouseLocation, location_id)
    if loc is None:
        raise Unprocessable("Location not found.", field=field)
    if not actor.can_access_warehouse(loc.warehouse_id):
        raise Forbidden(
            f"You do not have access to the {role + ' ' if role else ''}warehouse"
            f" of {loc.full_code}."
        )
    wh = db.get(Warehouse, loc.warehouse_id)
    if wh is None or not wh.is_active:
        raise Unprocessable(f"Warehouse of {loc.full_code} is inactive.", field=field)
    return loc


def check_quantity(crates: int, kg: Decimal) -> None:
    if crates == 0 and kg == ZERO:
        raise Unprocessable("Enter crates and/or kg greater than zero.", field="crates")


def check_available(
    db: Session, batch: Batch, loc: WarehouseLocation, crates: int, kg: Decimal
) -> tuple[int, Decimal]:
    """Early, friendly check that the location holds enough of the batch (re-checked under
    lock by InventoryService when the document is executed)."""
    have_c, have_k = inventory.balance_of(db, batch.id, loc.id)
    if have_c == 0 and have_k == ZERO:
        raise Unprocessable(
            f"Batch {batch.batch_code} has no stock at {loc.full_code}.", field="location_id"
        )
    res_c, res_k = inventory.reserved_of(db, batch.id, loc.id)
    free_c, free_k = have_c - res_c, have_k - res_k
    if crates > free_c or kg > free_k:
        reserved = (
            f" ({res_c} crates / {res_k} kg reserved for sales orders)" if res_c or res_k else ""
        )
        raise Unprocessable(
            f"Only {free_c} crates / {free_k} kg of {batch.batch_code} at {loc.full_code} are"
            f" free{reserved}.",
            field="crates" if crates > free_c else "kg",
        )
    return have_c, have_k


def record(
    w: WriteContext,
    entity_type: str,
    entity_id: uuid.UUID,
    action: AuditAction,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    audit.record(
        w.db, action=action, entity_type=entity_type, entity_id=entity_id, actor_id=w.actor.id,
        meta=w.meta, before=before, after=after,
    )  # fmt: skip


def not_found(label: str) -> NotFound:
    return NotFound(f"{label} not found.")


def user(users: dict[uuid.UUID, UserRef], uid: uuid.UUID | None) -> UserRef | None:
    return users.get(uid) if uid else None
