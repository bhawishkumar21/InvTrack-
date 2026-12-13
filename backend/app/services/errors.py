"""Domain errors raised by services and mapped to safe HTTP responses."""

from typing import Any

from psycopg import errors as pg_errors
from sqlalchemy.exc import IntegrityError


class DomainError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field

    def body(self) -> dict[str, Any]:
        body: dict[str, Any] = {"detail": self.message, "code": self.code}
        if self.field:
            body["field"] = self.field
        return body


class Unauthorized(DomainError):
    status_code = 401
    code = "unauthorized"


class Forbidden(DomainError):
    status_code = 403
    code = "forbidden"


class NotFound(DomainError):
    status_code = 404
    code = "not_found"


class Conflict(DomainError):
    status_code = 409
    code = "conflict"


class Unprocessable(DomainError):
    status_code = 422
    code = "invalid"


class TooManyRequests(DomainError):
    status_code = 429
    code = "rate_limited"

    def __init__(self, message: str, *, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = max(1, retry_after)


class ServiceUnavailable(DomainError):
    status_code = 503
    code = "unavailable"


# Friendly messages for constraint violations: constraint name -> (field, message).
_CONSTRAINT_MESSAGES: dict[str, tuple[str | None, str]] = {
    "uq_users_email": ("email", "A user with this email already exists."),
    "uq_roles_code": ("code", "A role with this code already exists."),
    "uq_products_sku": ("sku", "A product with this product code already exists."),
    "uq_products_barcode": ("barcode", "Another product already has this barcode."),
    "uq_product_barcodes_active_barcode": (
        "barcodes",
        "One of these barcodes was just registered for another product. Reload and try again.",
    ),
    "uq_product_categories_code": ("code", "A category with this code already exists."),
    "uq_product_grades_code": ("code", "A grade with this code already exists."),
    "uq_crate_types_code": ("code", "A crate type with this code already exists."),
    "uq_suppliers_code": ("code", "A dealer with this code already exists."),
    "uq_price_decisions_supplier_price_id": (
        "supplier_price_id",
        "This price change has just been decided by someone else. Reload to see the decision.",
    ),
    "uq_customers_code": ("code", "A customer with this code already exists."),
    "uq_warehouses_code": ("code", "A warehouse with this code already exists."),
    "uq_warehouse_locations_full_code": (
        "code",
        "A location with this code already exists under the same parent.",
    ),
    "uq_batches_batch_code": ("batch_code", "This batch code is already in use."),
    "uq_shelf_life_rules_active_target": (
        None,
        "An active shelf-life rule already exists for this target and grade.",
    ),
    "ck_warehouse_locations_hierarchy_valid": (
        "parent_id",
        "Invalid hierarchy: zones sit directly in a warehouse, racks in a zone, bins in a rack.",
    ),
    "fk_warehouse_locations_parent": (
        "parent_id",
        "The parent location must exist in the same warehouse and be of the correct type.",
    ),
}


def from_integrity_error(exc: IntegrityError) -> DomainError:
    """Translate a database constraint violation into a safe, user-facing domain error."""
    orig = exc.orig
    name = getattr(getattr(orig, "diag", None), "constraint_name", None) or ""
    field, message = _CONSTRAINT_MESSAGES.get(name, (None, ""))
    if isinstance(orig, pg_errors.UniqueViolation):
        return Conflict(message or "This record conflicts with an existing one.", field=field)
    if isinstance(orig, pg_errors.ForeignKeyViolation):
        return Conflict(
            message or "A referenced record does not exist or is still in use.", field=field
        )
    if isinstance(orig, pg_errors.CheckViolation):
        return Unprocessable(message or "A value is outside the allowed range.", field=field)
    return Conflict("The change conflicts with existing data.")
