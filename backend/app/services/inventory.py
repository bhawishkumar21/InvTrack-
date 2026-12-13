"""InventoryService: the ONLY code allowed to write inventory movements and balances.

Rules enforced here (and backed by database constraints):
- Ledger (`inventory_movements`) is append-only: every stock change is a new row with signed
  deltas and the resulting balance. A DB trigger rejects UPDATE / DELETE / TRUNCATE.
- Balances (`inventory_balances`) change only together with a ledger row, in the SAME
  transaction; if anything fails, the whole transaction rolls back (no partial writes).
- Balances can never go negative (CHECK) and stock never exceeds what was accepted:
  putaway draws down the batch's `unassigned_*` quantities, which can never go below zero.
- Rejected (quarantine) batches can only be placed in QUARANTINE locations; accepted batches
  only in BINs. The DB enforces this with a CHECK on inventory_balances as well.
- Crates and kg are independent quantities; neither is derived from the other.
- Concurrency: the batch row is locked first, then balance rows in location-id order, so
  concurrent putaways of the same batch serialize and cannot over-assign.
- Duplicate protection: idempotency key per request, plus a UNIQUE `dedupe_key` on every
  ledger row naming the document line that produced it ("putaway_line:<id>",
  "transfer:<id>:out", "adjustment:<id>:inc", "wastage:<id>", ...). The same document can
  therefore never post twice, whatever path the request took.
- Corrections never edit history: they are new ADJUSTMENT_* / RECONCILIATION_* rows.

Movement types:
- PUTAWAY / QUARANTINE_PLACEMENT    first stock-in of a batch (Phase 3)
- TRANSFER_OUT / TRANSFER_IN        internal transfer; the IN row links to its OUT row
- ADJUSTMENT_INCREASE / DECREASE    approved manual adjustment
- RECONCILIATION_INCREASE / DECREASE approved stock-count variance
- WASTAGE                           approved loss
- DISPATCH                          confirmed customer dispatch (Phase 5)

Reservations (Phase 5) live on the balance (`reserved_*`, CHECK 0 <= reserved <= on hand).
Reserving and releasing change only `reserved_*` (no ledger row: physical stock is
unchanged; the reservation documents and audit log record them). Every other decrease may
consume only unreserved stock; DISPATCH consumes its own reservation.

All non-putaway postings go through `_post`, which locks the balance, checks the result is
non-negative (and optionally that the balance still equals an expected value), updates the
balance and appends the ledger row. Callers lock the batch first, then balances in
location-id order.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.inventory import InventoryBalance, InventoryMovement, PutawayLine, PutawayOperation
from app.models.quality import Batch
from app.models.warehouse import WarehouseLocation
from app.schemas.inventory import PutawayLineIn
from app.services import audit
from app.services.audit import AuditAction
from app.services.errors import Conflict, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.numbering import next_number

ZERO = Decimal("0")


def lock_batch(db: Session, batch_id: uuid.UUID) -> Batch:
    """Lock the batch row (first lock taken by every stock posting)."""
    batch = db.scalar(
        select(Batch)
        .where(Batch.id == batch_id)
        .with_for_update(of=Batch)
        .execution_options(populate_existing=True)
    )
    if batch is None:
        raise NotFound("Batch not found.")
    return batch


def _lock_batch(db: Session, w: WriteContext, batch_id: uuid.UUID) -> Batch:
    batch = lock_batch(db, batch_id)
    if not w.actor.can_access_warehouse(batch.warehouse_id):
        raise NotFound("Batch not found.")
    return batch


def _ancestors_active(db: Session, loc: WarehouseLocation) -> bool:
    parent_id = loc.parent_id
    while parent_id is not None:
        parent = db.get(WarehouseLocation, parent_id)
        if parent is None or not parent.is_active:
            return False
        parent_id = parent.parent_id
    return True


def _validate_location(
    db: Session, batch: Batch, location_id: uuid.UUID, n: int
) -> WarehouseLocation:
    field = f"lines.{n - 1}.location_id"
    loc = db.get(WarehouseLocation, location_id)
    if loc is None or loc.warehouse_id != batch.warehouse_id:
        raise Unprocessable(f"Line {n}: location not found in this batch's warehouse.", field=field)
    if batch.is_quarantine and loc.location_type != "QUARANTINE":
        raise Unprocessable(
            f"Line {n}: rejected (quarantine) stock can only be placed in a quarantine location.",
            field=field,
        )
    if not batch.is_quarantine and loc.location_type != "BIN":
        raise Unprocessable(f"Line {n}: accepted stock must be put away into a bin.", field=field)
    if not loc.is_active or not _ancestors_active(db, loc):
        raise Unprocessable(
            f"Line {n}: location {loc.full_code} (or its zone/rack) is inactive.", field=field
        )
    return loc


def _validate_quantities(batch: Batch, lines: Sequence[PutawayLineIn]) -> tuple[int, Decimal]:
    tracks_crates = batch.initial_crates is not None
    tracks_kg = batch.initial_kg is not None
    total_c, total_k = 0, ZERO
    for n, ln in enumerate(lines, start=1):
        if ln.crates and not tracks_crates:
            raise Unprocessable(
                f"Line {n}: this product is not tracked in crates.", field=f"lines.{n - 1}.crates"
            )
        if ln.kg and not tracks_kg:
            raise Unprocessable(
                f"Line {n}: this product is not tracked by weight.", field=f"lines.{n - 1}.kg"
            )
        if ln.crates == 0 and ln.kg == ZERO:
            raise Unprocessable(
                f"Line {n}: enter crates and/or kg greater than zero.",
                field=f"lines.{n - 1}.crates",
            )
        total_c += ln.crates
        total_k += ln.kg
    if total_c > batch.unassigned_crates:
        raise Unprocessable(
            f"Cannot put away {total_c} crates: only {batch.unassigned_crates} remain unassigned.",
            field="lines",
        )
    if total_k > batch.unassigned_kg:
        raise Unprocessable(
            f"Cannot put away {total_k} kg: only {batch.unassigned_kg} kg remain unassigned.",
            field="lines",
        )
    return total_c, total_k


def _locked_balance(db: Session, batch: Batch, loc: WarehouseLocation) -> InventoryBalance:
    """Get-or-create the (batch, location) balance row and lock it."""
    db.execute(
        pg_insert(InventoryBalance)
        .values(
            id=uuid.uuid4(),
            batch_id=batch.id,
            is_quarantine=batch.is_quarantine,
            warehouse_id=loc.warehouse_id,
            location_id=loc.id,
            location_type=loc.location_type,
            product_id=batch.product_id,
            crates=0,
            kg=ZERO,
        )
        .on_conflict_do_nothing(index_elements=["batch_id", "location_id"])
    )
    bal = db.scalar(
        select(InventoryBalance)
        .where(InventoryBalance.batch_id == batch.id, InventoryBalance.location_id == loc.id)
        .with_for_update(of=InventoryBalance)
        .execution_options(populate_existing=True)
    )
    assert bal is not None
    return bal


def putaway(
    w: WriteContext, batch_id: uuid.UUID, lines: Sequence[PutawayLineIn], notes: str | None
) -> PutawayOperation:
    """Place (part of) a batch into one or more locations. One transaction; all or nothing."""
    db = w.db
    batch = _lock_batch(db, w, batch_id)
    if batch.unassigned_crates == 0 and batch.unassigned_kg == ZERO:
        raise Conflict("This batch has already been fully put away.")
    seen: set[uuid.UUID] = set()
    for n, ln in enumerate(lines, start=1):
        if ln.location_id in seen:
            raise Unprocessable(
                f"Line {n}: each location may appear only once.", field=f"lines.{n - 1}.location_id"
            )
        seen.add(ln.location_id)
    total_c, total_k = _validate_quantities(batch, lines)
    locations = {
        ln.location_id: _validate_location(db, batch, ln.location_id, n)
        for n, ln in enumerate(lines, start=1)
    }

    op = PutawayOperation(
        putaway_number=next_number(db, "PA"),
        batch_id=batch.id,
        warehouse_id=batch.warehouse_id,
        performed_by=w.actor.id,
        notes=notes,
        idempotency_key=w.idempotency_key,
        lines=[
            PutawayLine(line_no=n, location_id=ln.location_id, crates=ln.crates, kg=ln.kg)
            for n, ln in enumerate(lines, start=1)
        ],
    )
    db.add(op)
    db.flush()

    movement_type = "QUARANTINE_PLACEMENT" if batch.is_quarantine else "PUTAWAY"
    movements: list[dict[str, Any]] = []
    # Lock balance rows in a stable order (by location id) to avoid deadlocks.
    for pl in sorted(op.lines, key=lambda x: str(x.location_id)):
        loc = locations[pl.location_id]
        bal = _locked_balance(db, batch, loc)
        bal.crates += pl.crates
        bal.kg += pl.kg
        bal.version += 1
        db.flush()  # balance row first: the movement FK references (batch_id, location_id)
        mv = InventoryMovement(
            movement_type=movement_type,
            batch_id=batch.id,
            product_id=batch.product_id,
            warehouse_id=batch.warehouse_id,
            location_id=loc.id,
            crates_delta=pl.crates,
            kg_delta=pl.kg,
            balance_after_crates=bal.crates,
            balance_after_kg=bal.kg,
            reference_type="putaway",
            reference_id=op.id,
            putaway_line_id=pl.id,
            dedupe_key=f"putaway_line:{pl.id}",
            actor_id=w.actor.id,
            notes=notes,
            idempotency_key=w.idempotency_key,
        )
        db.add(mv)
        db.flush()
        movements.append(
            {
                "movement_id": str(mv.id),
                "location": loc.full_code,
                "crates": pl.crates,
                "kg": str(pl.kg),
            }
        )

    before = {
        "status": batch.status,
        "unassigned_crates": batch.unassigned_crates,
        "unassigned_kg": str(batch.unassigned_kg),
    }
    batch.unassigned_crates -= total_c
    batch.unassigned_kg -= total_k
    if batch.unassigned_crates == 0 and batch.unassigned_kg == ZERO:
        batch.status = "PUT_AWAY"
    else:
        batch.status = "PARTIALLY_PUT_AWAY"
    batch.version += 1
    db.flush()
    audit.record(
        db,
        action=AuditAction.PUTAWAY,
        entity_type="batch",
        entity_id=batch.id,
        actor_id=w.actor.id,
        meta=w.meta,
        before=before,
        after={
            "status": batch.status,
            "unassigned_crates": batch.unassigned_crates,
            "unassigned_kg": str(batch.unassigned_kg),
            "putaway_number": op.putaway_number,
            "movement_type": movement_type,
            "movements": movements,
        },
    )
    db.refresh(op)
    return op


# --------------------------------------------------------------------------------------
# Phase 4: transfers, adjustments, reconciliations, wastage
# --------------------------------------------------------------------------------------


def _lock_existing_balance(
    db: Session, batch_id: uuid.UUID, location_id: uuid.UUID
) -> InventoryBalance:
    bal = db.scalar(
        select(InventoryBalance)
        .where(InventoryBalance.batch_id == batch_id, InventoryBalance.location_id == location_id)
        .with_for_update(of=InventoryBalance)
        .execution_options(populate_existing=True)
    )
    if bal is None:
        raise NotFound("No stock of this batch at this location.")
    return bal


INCREASE_TYPES = frozenset(
    {
        "PUTAWAY",
        "QUARANTINE_PLACEMENT",
        "TRANSFER_IN",
        "ADJUSTMENT_INCREASE",
        "RECONCILIATION_INCREASE",
        "STOCK_IN",
    }
)


@dataclass(frozen=True)
class Posted:
    """One ledger row written by `_post`, with the balance before and after it."""

    movement: InventoryMovement
    location: WarehouseLocation
    before_crates: int
    before_kg: Decimal
    after_crates: int
    after_kg: Decimal


def _location(db: Session, location_id: uuid.UUID) -> WarehouseLocation:
    loc = db.get(WarehouseLocation, location_id)
    if loc is None:
        raise NotFound("Location not found.")
    return loc


def validate_destination(db: Session, batch: Batch, loc: WarehouseLocation) -> None:
    """A location that may RECEIVE this batch's stock (any warehouse)."""
    if batch.is_quarantine and loc.location_type != "QUARANTINE":
        raise Unprocessable(
            "Rejected (quarantine) stock can only move to a quarantine location.",
            field="dest_location_id",
        )
    if not batch.is_quarantine and loc.location_type != "BIN":
        raise Unprocessable("Accepted stock can only move to a bin.", field="dest_location_id")
    if not loc.is_active or not _ancestors_active(db, loc):
        raise Unprocessable(
            f"Destination {loc.full_code} (or its zone/rack) is inactive.",
            field="dest_location_id",
        )


def check_dimensions(batch: Batch, crates: int, kg: Decimal) -> None:
    """Reject quantities in a unit the batch's product does not track."""
    if crates and batch.initial_crates is None:
        raise Unprocessable("This product is not tracked in crates.", field="crates")
    if kg and batch.initial_kg is None:
        raise Unprocessable("This product is not tracked by weight.", field="kg")


def _post(
    w: WriteContext,
    *,
    batch: Batch,
    loc: WarehouseLocation,
    movement_type: str,
    crates_delta: int,
    kg_delta: Decimal,
    reference_type: str,
    reference_id: uuid.UUID,
    dedupe_key: str,
    notes: str | None,
    from_location_id: uuid.UUID | None = None,
    to_location_id: uuid.UUID | None = None,
    related_movement_id: uuid.UUID | None = None,
    expected: tuple[int, Decimal] | None = None,
    consume_reserved: tuple[int, Decimal] = (0, ZERO),
    sales_order_id: uuid.UUID | None = None,
) -> Posted:
    """Change one (batch, location) balance and append the matching ledger row.

    The caller must already hold the batch lock. Raises (and the caller's transaction rolls
    back) if the result would be negative or the balance differs from `expected`.
    """
    db = w.db
    increase = movement_type in INCREASE_TYPES
    if (increase and (crates_delta < 0 or kg_delta < ZERO)) or (
        not increase and (crates_delta > 0 or kg_delta > ZERO)
    ):
        raise ValueError(f"delta sign does not match {movement_type}")  # programming error
    if crates_delta == 0 and kg_delta == ZERO:
        raise ValueError("empty posting")  # programming error
    if db.scalar(select(InventoryMovement.id).where(InventoryMovement.dedupe_key == dedupe_key)):
        raise Conflict("This document has already been posted to the stock ledger.")

    bal = _locked_balance(db, batch, loc)
    before_c, before_k = bal.crates, bal.kg
    if expected is not None and (before_c, before_k) != expected:
        raise Conflict(
            f"Stock of {batch.batch_code} at {loc.full_code} changed since it was counted "
            f"(system quantity was {expected[0]} crates / {expected[1]} kg, now {before_c} "
            f"crates / {before_k} kg). Recount before reconciling."
        )
    after_c, after_k = before_c + crates_delta, before_k + kg_delta
    if after_c < 0 or after_k < ZERO:
        raise Unprocessable(
            f"Insufficient stock of {batch.batch_code} at {loc.full_code}: "
            f"{before_c} crates / {before_k} kg on hand, "
            f"{-crates_delta} crates / {-kg_delta} kg requested.",
            field="quantity",
        )
    # Reserved stock belongs to sales orders: only DISPATCH (consume_reserved) may take it.
    res_c, res_k = bal.reserved_crates - consume_reserved[0], bal.reserved_kg - consume_reserved[1]
    if res_c < 0 or res_k < ZERO:
        raise ValueError("consuming more than is reserved")  # programming error
    if after_c < res_c or after_k < res_k:
        raise Unprocessable(
            f"{bal.reserved_crates} crates / {bal.reserved_kg} kg of {batch.batch_code} at "
            f"{loc.full_code} are reserved for sales orders; only "
            f"{before_c - bal.reserved_crates} crates / {before_k - bal.reserved_kg} kg are free.",
            field="quantity",
        )
    bal.crates, bal.kg = after_c, after_k
    bal.reserved_crates, bal.reserved_kg = res_c, res_k
    bal.version += 1
    db.flush()
    mv = InventoryMovement(
        movement_type=movement_type,
        batch_id=batch.id,
        product_id=batch.product_id,
        warehouse_id=loc.warehouse_id,
        location_id=loc.id,
        crates_delta=crates_delta,
        kg_delta=kg_delta,
        balance_after_crates=after_c,
        balance_after_kg=after_k,
        reference_type=reference_type,
        reference_id=reference_id,
        dedupe_key=dedupe_key,
        from_location_id=from_location_id,
        to_location_id=to_location_id,
        related_movement_id=related_movement_id,
        sales_order_id=sales_order_id,
        actor_id=w.actor.id,
        notes=notes,
        idempotency_key=w.idempotency_key,
    )
    db.add(mv)
    db.flush()
    return Posted(mv, loc, before_c, before_k, after_c, after_k)


def transfer_out(
    w: WriteContext,
    *,
    transfer_id: uuid.UUID,
    batch_id: uuid.UUID,
    source_location_id: uuid.UUID,
    dest_location_id: uuid.UUID,
    crates: int,
    kg: Decimal,
    notes: str | None,
) -> Posted:
    """Stock leaves the source location (cross-warehouse dispatch: it is now in transit)."""
    batch = lock_batch(w.db, batch_id)
    check_dimensions(batch, crates, kg)
    return _post(
        w,
        batch=batch,
        loc=_location(w.db, source_location_id),
        movement_type="TRANSFER_OUT",
        crates_delta=-crates,
        kg_delta=-kg,
        reference_type="transfer",
        reference_id=transfer_id,
        dedupe_key=f"transfer:{transfer_id}:out",
        notes=notes,
        from_location_id=source_location_id,
        to_location_id=dest_location_id,
    )


def transfer_in(
    w: WriteContext,
    *,
    transfer_id: uuid.UUID,
    batch_id: uuid.UUID,
    source_location_id: uuid.UUID,
    dest_location_id: uuid.UUID,
    crates: int,
    kg: Decimal,
    out_movement_id: uuid.UUID,
    notes: str | None,
) -> Posted:
    """Stock arrives at the destination (same batch, same grade; linked to its OUT row)."""
    batch = lock_batch(w.db, batch_id)
    dest = _location(w.db, dest_location_id)
    validate_destination(w.db, batch, dest)
    return _post(
        w,
        batch=batch,
        loc=dest,
        movement_type="TRANSFER_IN",
        crates_delta=crates,
        kg_delta=kg,
        reference_type="transfer",
        reference_id=transfer_id,
        dedupe_key=f"transfer:{transfer_id}:in",
        notes=notes,
        from_location_id=source_location_id,
        to_location_id=dest_location_id,
        related_movement_id=out_movement_id,
    )


def transfer_local(
    w: WriteContext,
    *,
    transfer_id: uuid.UUID,
    batch_id: uuid.UUID,
    source_location_id: uuid.UUID,
    dest_location_id: uuid.UUID,
    crates: int,
    kg: Decimal,
    notes: str | None,
) -> tuple[Posted, Posted]:
    """Same-warehouse transfer: OUT and IN in one transaction (total stock unchanged)."""
    db = w.db
    batch = lock_batch(db, batch_id)
    src = _location(db, source_location_id)
    dest = _location(db, dest_location_id)
    validate_destination(db, batch, dest)
    # Lock both balances in location-id order (deadlock-free against concurrent transfers).
    for loc in sorted((src, dest), key=lambda x: str(x.id)):
        _locked_balance(db, batch, loc)
    out = transfer_out(
        w,
        transfer_id=transfer_id,
        batch_id=batch_id,
        source_location_id=source_location_id,
        dest_location_id=dest_location_id,
        crates=crates,
        kg=kg,
        notes=notes,
    )
    inn = transfer_in(
        w,
        transfer_id=transfer_id,
        batch_id=batch_id,
        source_location_id=source_location_id,
        dest_location_id=dest_location_id,
        crates=crates,
        kg=kg,
        out_movement_id=out.movement.id,
        notes=notes,
    )
    return out, inn


def apply_correction(
    w: WriteContext,
    *,
    kind: str,
    adjustment_id: uuid.UUID,
    batch_id: uuid.UUID,
    location_id: uuid.UUID,
    crates_delta: int,
    kg_delta: Decimal,
    notes: str | None,
    expected: tuple[int, Decimal] | None = None,
) -> list[Posted]:
    """Apply an approved adjustment (kind ADJUSTMENT) or count variance (RECONCILIATION).

    Crates and kg are independent, so one correction may raise one and lower the other.
    That is posted as two rows (DECREASE, then INCREASE), each with its own dedupe key.
    `expected` (count reconciliations) is checked against the balance before any change.
    """
    if kind not in ("ADJUSTMENT", "RECONCILIATION"):
        raise ValueError(kind)
    batch = lock_batch(w.db, batch_id)
    check_dimensions(batch, crates_delta, kg_delta)
    loc = _location(w.db, location_id)
    parts = (
        ("dec", "DECREASE", min(crates_delta, 0), min(kg_delta, ZERO)),
        ("inc", "INCREASE", max(crates_delta, 0), max(kg_delta, ZERO)),
    )
    posted: list[Posted] = []
    for suffix, direction, c, k in parts:
        if c == 0 and k == ZERO:
            continue
        posted.append(
            _post(
                w,
                batch=batch,
                loc=loc,
                movement_type=f"{kind}_{direction}",
                crates_delta=c,
                kg_delta=k,
                reference_type="stock_adjustment",
                reference_id=adjustment_id,
                dedupe_key=f"adjustment:{adjustment_id}:{suffix}",
                notes=notes,
                expected=None if posted else expected,
            )
        )
    return posted


def apply_wastage(
    w: WriteContext,
    *,
    wastage_id: uuid.UUID,
    batch_id: uuid.UUID,
    location_id: uuid.UUID,
    crates: int,
    kg: Decimal,
    notes: str | None,
) -> Posted:
    batch = lock_batch(w.db, batch_id)
    check_dimensions(batch, crates, kg)
    return _post(
        w,
        batch=batch,
        loc=_location(w.db, location_id),
        movement_type="WASTAGE",
        crates_delta=-crates,
        kg_delta=-kg,
        reference_type="wastage",
        reference_id=wastage_id,
        dedupe_key=f"wastage:{wastage_id}",
        notes=notes,
    )


def balance_of(db: Session, batch_id: uuid.UUID, location_id: uuid.UUID) -> tuple[int, Decimal]:
    """Current (unlocked) balance; (0, 0) if the batch was never at that location."""
    row = db.execute(
        select(InventoryBalance.crates, InventoryBalance.kg).where(
            InventoryBalance.batch_id == batch_id, InventoryBalance.location_id == location_id
        )
    ).first()
    return (row[0], row[1]) if row else (0, ZERO)


def reserved_of(db: Session, batch_id: uuid.UUID, location_id: uuid.UUID) -> tuple[int, Decimal]:
    """Quantities reserved for sales orders on one balance (unlocked read)."""
    row = db.execute(
        select(InventoryBalance.reserved_crates, InventoryBalance.reserved_kg).where(
            InventoryBalance.batch_id == batch_id, InventoryBalance.location_id == location_id
        )
    ).first()
    return (row[0], row[1]) if row else (0, ZERO)


# --------------------------------------------------------------------------------------
# Phase 5: reservations and dispatch
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reserved:
    crates: int
    kg: Decimal
    #: Balance state after reserving (for audit).
    on_hand_crates: int
    on_hand_kg: Decimal
    reserved_crates: int
    reserved_kg: Decimal


def reserve_up_to(
    db: Session,
    *,
    batch_id: uuid.UUID,
    location_id: uuid.UUID,
    want_crates: int,
    want_kg: Decimal,
) -> Reserved:
    """Reserve up to the wanted quantities of one saleable balance (what is free now, under
    lock). Returns what was actually reserved, possibly zero. Physical stock is unchanged."""
    if want_crates < 0 or want_kg < ZERO:
        raise ValueError("negative reservation")
    batch = lock_batch(db, batch_id)
    bal = _lock_existing_balance(db, batch_id, location_id)
    if batch.is_quarantine or bal.is_quarantine or bal.location_type != "BIN":
        raise Unprocessable(f"{batch.batch_code} is not saleable stock.", field="batch_id")
    free_c, free_k = bal.crates - bal.reserved_crates, bal.kg - bal.reserved_kg
    take_c, take_k = min(want_crates, max(free_c, 0)), min(want_kg, max(free_k, ZERO))
    if take_c or take_k:
        bal.reserved_crates += take_c
        bal.reserved_kg += take_k
        bal.version += 1
        db.flush()
    return Reserved(take_c, take_k, bal.crates, bal.kg, bal.reserved_crates, bal.reserved_kg)


def release(
    db: Session, *, batch_id: uuid.UUID, location_id: uuid.UUID, crates: int, kg: Decimal
) -> Reserved:
    """Give reserved quantities back to available stock (never creates physical stock)."""
    if crates < 0 or kg < ZERO:
        raise ValueError("negative release")
    lock_batch(db, batch_id)
    bal = _lock_existing_balance(db, batch_id, location_id)
    if crates > bal.reserved_crates or kg > bal.reserved_kg:
        raise ValueError("releasing more than is reserved")  # programming error
    if crates or kg:
        bal.reserved_crates -= crates
        bal.reserved_kg -= kg
        bal.version += 1
        db.flush()
    return Reserved(crates, kg, bal.crates, bal.kg, bal.reserved_crates, bal.reserved_kg)


def dispatch(
    w: WriteContext,
    *,
    dispatch_id: uuid.UUID,
    dispatch_line_id: uuid.UUID,
    sales_order_id: uuid.UUID,
    batch_id: uuid.UUID,
    location_id: uuid.UUID,
    crates: int,
    kg: Decimal,
    from_reserved: tuple[int, Decimal],
    notes: str | None,
) -> Posted:
    """Customer dispatch: one DISPATCH row consuming stock (and its reservation) from a bin.

    `from_reserved` is the part covered by the order's own reservation; any rest (a unit the
    order did not reserve, e.g. measured kg) must come from unreserved stock."""
    batch = lock_batch(w.db, batch_id)
    check_dimensions(batch, crates, kg)
    return _post(
        w,
        batch=batch,
        loc=_location(w.db, location_id),
        movement_type="DISPATCH",
        crates_delta=-crates,
        kg_delta=-kg,
        reference_type="dispatch",
        reference_id=dispatch_id,
        dedupe_key=f"dispatch_line:{dispatch_line_id}",
        notes=notes,
        consume_reserved=from_reserved,
        sales_order_id=sales_order_id,
    )


# --------------------------------------------------------------------------------------
# Simplified stock system, Phase 5: Stock In (new batch) and FIFO Stock Out
# --------------------------------------------------------------------------------------
#
# Quantities are whole numbers in the product's unit, kept in the ledger's integer column
# (`crates`); kg stays 0. Callers hold the product's stock lock (services/stock_moves), so
# Stock In / Stock Out of one product are serialized; every posting additionally takes the
# usual batch -> balance locks, so they are also safe against any other stock operation.


def stock_in(
    w: WriteContext,
    *,
    batch_id: uuid.UUID,
    location_id: uuid.UUID,
    quantity: int,
    receipt_id: uuid.UUID,
    notes: str | None,
) -> Posted:
    """First stock of a batch created by Stock In: one STOCK_IN ledger row."""
    if quantity <= 0:
        raise ValueError("stock in needs a positive quantity")  # programming error
    db = w.db
    batch = lock_batch(db, batch_id)
    loc = _location(db, location_id)
    validate_destination(db, batch, loc)
    return _post(
        w,
        batch=batch,
        loc=loc,
        movement_type="STOCK_IN",
        crates_delta=quantity,
        kg_delta=ZERO,
        reference_type="stock_receipt",
        reference_id=receipt_id,
        dedupe_key=f"stock_receipt:{receipt_id}",
        notes=notes,
    )


@dataclass(frozen=True)
class FifoSlot:
    """Issuable stock of one batch at one bin, in FIFO order (unlocked read)."""

    batch_id: uuid.UUID
    location_id: uuid.UUID
    free: int


def fifo_slots(db: Session, *, product_id: uuid.UUID, warehouse_id: uuid.UUID) -> list[FifoSlot]:
    """The product's issuable stock in one warehouse, oldest first.

    FIFO priority = the batch's received date, then its receiving time, creation time and id
    (deterministic for batches received on the same day); within a batch, bins by code.
    Only saleable stock counts: quarantined stock is never issued and stock reserved for sales
    orders stays with its order. Expired stock is NOT skipped: the policy is FIFO, not FEFO
    (the preview warns about expired batches instead).
    """
    free = InventoryBalance.crates - InventoryBalance.reserved_crates
    rows = db.execute(
        select(InventoryBalance.batch_id, InventoryBalance.location_id, free)
        .join(Batch, Batch.id == InventoryBalance.batch_id)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryBalance.location_id)
        .where(
            InventoryBalance.product_id == product_id,
            InventoryBalance.warehouse_id == warehouse_id,
            InventoryBalance.is_quarantine.is_(False),
            free > 0,
        )
        .order_by(
            Batch.received_date,
            Batch.received_at,
            Batch.created_at,
            # Receipt numbers are sequential: keeps creation order even within one transaction.
            Batch.batch_code,
            Batch.id,
            WarehouseLocation.full_code,
        )
    ).all()
    return [FifoSlot(b, loc, int(f)) for b, loc, f in rows]


def issue_fifo(
    w: WriteContext,
    *,
    product_id: uuid.UUID,
    warehouse_id: uuid.UUID,
    quantity: int,
    issue_id: uuid.UUID,
    notes: str | None,
) -> list[Posted]:
    """Stock Out: take `quantity` from the oldest batches first (one STOCK_OUT row per batch and
    bin used). All or nothing: if the stock is not there, nothing is posted (the caller's
    transaction rolls back). Each balance is re-read under its lock before it is drawn down, so
    concurrent operations can never issue the same stock twice or drive a balance negative."""
    if quantity <= 0:
        raise ValueError("stock out needs a positive quantity")  # programming error
    db = w.db
    remaining = quantity
    posted: list[Posted] = []
    for slot in fifo_slots(db, product_id=product_id, warehouse_id=warehouse_id):
        if remaining == 0:
            break
        batch = lock_batch(db, slot.batch_id)
        bal = _lock_existing_balance(db, slot.batch_id, slot.location_id)
        take = min(remaining, bal.crates - bal.reserved_crates)
        if take <= 0:
            continue  # taken by another operation since it was read
        posted.append(
            _post(
                w,
                batch=batch,
                loc=_location(db, slot.location_id),
                movement_type="STOCK_OUT",
                crates_delta=-take,
                kg_delta=ZERO,
                reference_type="stock_issue",
                reference_id=issue_id,
                # Compact (hex) ids: the key column holds 120 characters.
                dedupe_key=f"stock_issue:{issue_id.hex}:{slot.batch_id.hex}:{slot.location_id.hex}",
                notes=notes,
            )
        )
        remaining -= take
    if remaining:
        raise Unprocessable(
            f"Not enough stock: {quantity - remaining} available, {quantity} requested. "
            "Nothing was issued.",
            field="quantity",
        )
    return posted
