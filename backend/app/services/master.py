"""Product & partner master data services."""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.models.master import (
    CrateType,
    Customer,
    Product,
    ProductBarcode,
    ProductCategory,
    ProductGrade,
    ShelfLifeRule,
    Supplier,
    SupplierPrice,
)
from app.services import audit, crud, low_stock, product_barcodes
from app.services.audit import AuditAction
from app.services.errors import NotFound, Unprocessable
from app.services.idempotency import WriteContext

Hook = Callable[[Session, dict[str, Any], Any], None]


@dataclass
class Resource[M]:
    model: type[M]
    entity_type: str
    label: str
    search_cols: Callable[[], Sequence[InstrumentedAttribute[Any]]]
    order_by: Callable[[], Sequence[Any]]
    #: Columns that may not be set to null via PATCH.
    required: tuple[str, ...] = ("name", "is_active")
    validate: Hook | None = None
    filters: dict[str, Callable[[Any], Any]] = field(default_factory=dict)

    def list(
        self,
        db: Session,
        *,
        q: str | None,
        is_active: bool | None,
        page: int,
        page_size: int,
        **filters: Any,
    ) -> tuple[list[M], int]:
        stmt = select(self.model).order_by(*self.order_by())
        stmt = crud.apply_common_filters(
            stmt, self.model, q=q, search_cols=self.search_cols(), is_active=is_active
        )
        for name, value in filters.items():
            if value is not None:
                stmt = stmt.where(self.filters[name](value))
        return crud.paginate(db, stmt, page, page_size)

    def get(self, db: Session, entity_id: uuid.UUID) -> M:
        return crud.get_or_404(db, self.model, entity_id, self.label)

    def create(self, w: WriteContext, body: BaseModel) -> M:
        data = body.model_dump()
        if self.validate:
            self.validate(w.db, data, None)
        entity = self.model(**data)
        return crud.create_entity(w, entity, self.entity_type)  # type: ignore[no-any-return]

    def update(self, w: WriteContext, entity_id: uuid.UUID, body: Any) -> M:
        entity = w.db.get(self.model, entity_id, with_for_update={"of": self.model})
        if entity is None:
            raise NotFound(f"{self.label} not found.")
        changes: dict[str, Any] = body.model_dump(exclude_unset=True, exclude={"version"})
        for key in self.required:
            if key in changes and changes[key] is None:
                raise Unprocessable("This field cannot be empty.", field=key)
        if self.validate:
            self.validate(w.db, changes, entity)
        return crud.update_entity(  # type: ignore[no-any-return]
            w, entity, self.entity_type, changes, body.version
        )


def _require_active(
    db: Session, model: Any, entity_id: uuid.UUID | None, field_: str, label: str
) -> None:
    if entity_id is None:
        return
    obj = db.get(model, entity_id)
    if obj is None:
        raise Unprocessable(f"{label} does not exist.", field=field_)
    if not obj.is_active:
        raise Unprocessable(f"{label} is inactive.", field=field_)


def _validate_product(db: Session, data: dict[str, Any], existing: Product | None) -> None:
    for key, model, label in (
        ("category_id", ProductCategory, "Category"),
        ("default_crate_type_id", CrateType, "Crate type"),
    ):
        if key in data and (existing is None or getattr(existing, key) != data[key]):
            _require_active(db, model, data[key], key, label)
    crates = data.get("track_crates", existing.track_crates if existing else True)
    weight = data.get("track_weight", existing.track_weight if existing else True)
    if crates is None or weight is None:
        raise Unprocessable("Tracking units cannot be empty.")
    if not (crates or weight):
        raise Unprocessable(
            "Track at least one unit: crates and/or kilograms.", field="track_crates"
        )
    _validate_preferred_dealer(db, data, existing)


def _validate_preferred_dealer(db: Session, data: dict[str, Any], existing: Product | None) -> None:
    """Phase 7: the preferred dealer must be an active dealer with at least one recorded price
    for this product (without one there is nothing to compare or pre-fill). Clearing it (null) is
    always allowed; keeping the current value is not re-checked, so a dealer deactivated later
    does not block unrelated product edits."""
    if "preferred_supplier_id" not in data:
        return
    wanted = data["preferred_supplier_id"]
    if wanted is None or (existing is not None and existing.preferred_supplier_id == wanted):
        return
    dealer = db.get(Supplier, wanted)
    if dealer is None:
        raise Unprocessable("Dealer does not exist.", field="preferred_supplier_id")
    if not dealer.is_active:
        raise Unprocessable(
            f"{dealer.name} is inactive. Choose an active dealer.", field="preferred_supplier_id"
        )
    if (
        existing is None
        or db.scalar(
            select(SupplierPrice.id)
            .where(SupplierPrice.supplier_id == wanted, SupplierPrice.product_id == existing.id)
            .limit(1)
        )
        is None
    ):
        raise Unprocessable(
            f"Record {dealer.name}'s price for this product first, then choose it as the "
            "preferred dealer.",
            field="preferred_supplier_id",
        )


def _validate_shelf_life(db: Session, data: dict[str, Any], existing: ShelfLifeRule | None) -> None:
    if existing is None:  # target is fixed at creation
        _require_active(db, Product, data.get("product_id"), "product_id", "Product")
        _require_active(db, ProductCategory, data.get("category_id"), "category_id", "Category")
        _require_active(db, ProductGrade, data.get("grade_id"), "grade_id", "Grade")


categories: Resource[ProductCategory] = Resource(
    ProductCategory, "product_category", "Category",
    search_cols=lambda: [ProductCategory.code, ProductCategory.name],
    order_by=lambda: [ProductCategory.name],
)  # fmt: skip

crate_types: Resource[CrateType] = Resource(
    CrateType, "crate_type", "Crate type",
    search_cols=lambda: [CrateType.code, CrateType.name],
    order_by=lambda: [CrateType.name],
    required=("name", "is_active", "tare_weight_kg"),
)  # fmt: skip


class ProductResource(Resource[Product]):
    """Products also carry several barcodes (product_barcodes, migration 0010)."""

    def list(
        self,
        db: Session,
        *,
        q: str | None,
        is_active: bool | None,
        page: int,
        page_size: int,
        **filters: Any,
    ) -> tuple[list[Product], int]:
        stmt = select(Product).order_by(*self.order_by())
        stmt = crud.apply_common_filters(stmt, Product, q=None, search_cols=[], is_active=is_active)
        cond = crud.search_filter(q, *self.search_cols())
        if cond is not None:
            # Any of the product's barcodes matches, not only the primary one.
            by_barcode = crud.search_filter(q, ProductBarcode.barcode)
            assert by_barcode is not None
            stmt = stmt.where(
                or_(
                    cond,
                    exists().where(
                        ProductBarcode.product_id == Product.id,
                        ProductBarcode.is_active.is_(True),
                        by_barcode,
                    ),
                )
            )
        for name, value in filters.items():
            if value is not None:
                stmt = stmt.where(self.filters[name](value))
        return crud.paginate(db, stmt, page, page_size)

    def create(self, w: WriteContext, body: BaseModel) -> Product:
        data = body.model_dump()
        legacy = data.pop("barcode", None)
        listed = data.pop("barcodes", [])
        wanted = ([legacy] if legacy else []) + listed
        field = "barcode" if legacy and not listed else "barcodes"
        if self.validate:
            self.validate(w.db, data, None)
        product = Product(**data)
        if not wanted:
            created: Product = crud.create_entity(w, product, self.entity_type)
            low_stock.sync(w.db, [created.id])  # a minimum above 0 with no stock alerts at once
            return created
        product.created_by = product.updated_by = w.actor.id
        w.db.add(product)
        w.db.flush()
        product_barcodes.set_barcodes(w, product, wanted, field=field)
        w.db.refresh(product)
        audit.record(
            w.db, action=AuditAction.CREATE, entity_type=self.entity_type, entity_id=product.id,
            actor_id=w.actor.id, meta=w.meta,
            after=audit.snapshot(product) | {"barcodes": product_barcodes.active_codes(product)},
        )  # fmt: skip
        low_stock.sync(w.db, [product.id])
        return product

    def update(self, w: WriteContext, entity_id: uuid.UUID, body: Any) -> Product:
        entity = w.db.get(Product, entity_id, with_for_update={"of": Product})
        if entity is None:
            raise NotFound(f"{self.label} not found.")
        changes: dict[str, Any] = body.model_dump(exclude_unset=True, exclude={"version"})
        for key in self.required:
            if key in changes and changes[key] is None:
                raise Unprocessable("This field cannot be empty.", field=key)
        if self.validate:
            self.validate(w.db, changes, entity)
        wanted: list[str] | None = changes.pop("barcodes", None)
        field = "barcodes"
        if "barcode" in changes:
            field = "barcode"  # the older single-barcode field
            wanted = product_barcodes.legacy_update(entity, changes.pop("barcode"))
        if wanted is None:
            updated: Product = crud.update_entity(
                w, entity, self.entity_type, changes, body.version
            )
        else:
            crud.check_version(entity, body.version)
            before = {"barcode": entity.barcode, "barcodes": product_barcodes.active_codes(entity)}
            product_barcodes.set_barcodes(w, entity, wanted, field=field)
            # The barcode columns are already updated: put the old values back into the "before".
            after = {"barcodes": product_barcodes.active_codes(entity)}
            updated = crud.update_entity(
                w, entity, self.entity_type, changes, body.version,
                extra_before=before, extra_after=after,
            )  # fmt: skip
        # The minimum stock level or the active flag may have changed: re-check its alert.
        low_stock.sync(w.db, [updated.id])
        return updated


products: ProductResource = ProductResource(
    Product, "product", "Product",
    search_cols=lambda: [Product.sku, Product.name, Product.barcode],
    order_by=lambda: [Product.name],
    required=(
        "name", "is_active", "track_crates", "track_weight", "unit", "min_stock_level",
        "reorder_qty",
    ),
    validate=_validate_product,
    filters={"category_id": lambda v: Product.category_id == v},
)  # fmt: skip

grades: Resource[ProductGrade] = Resource(
    ProductGrade, "product_grade", "Grade",
    search_cols=lambda: [ProductGrade.code, ProductGrade.name],
    order_by=lambda: [ProductGrade.sort_order, ProductGrade.code],
    required=("name", "is_active", "is_rejection", "sort_order"),
)  # fmt: skip

shelf_life: Resource[ShelfLifeRule] = Resource(
    ShelfLifeRule, "shelf_life_rule", "Shelf-life rule",
    search_cols=lambda: [ShelfLifeRule.notes, ShelfLifeRule.storage_conditions],
    order_by=lambda: [ShelfLifeRule.created_at.desc()],
    required=("is_active", "duration_value", "duration_unit"),
    validate=_validate_shelf_life,
    filters={
        "product_id": lambda v: ShelfLifeRule.product_id == v,
        "category_id": lambda v: ShelfLifeRule.category_id == v,
        "grade_id": lambda v: ShelfLifeRule.grade_id == v,
    },
)  # fmt: skip

suppliers: Resource[Supplier] = Resource(
    Supplier, "supplier", "Supplier",
    search_cols=lambda: [Supplier.code, Supplier.name, Supplier.contact_person, Supplier.phone],
    order_by=lambda: [Supplier.name],
)  # fmt: skip

customers: Resource[Customer] = Resource(
    Customer, "customer", "Customer",
    search_cols=lambda: [Customer.code, Customer.name, Customer.contact_person, Customer.phone],
    order_by=lambda: [Customer.name],
)  # fmt: skip
