import re
import uuid
from collections.abc import Callable
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from app.core.gs1 import gs1_valid


def _strip(v: object) -> object:
    return v.strip() if isinstance(v, str) else v


def _blank_to_none(v: object) -> object:
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def _upper(v: object) -> object:
    return v.strip().upper() if isinstance(v, str) else v


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _email(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.lower()
    if not _EMAIL_RE.match(v):
        raise ValueError("Enter a valid email address")
    return v


#: Master-data code / SKU: normalized to upper case. Letters, digits, '-' and '_'.
Code = Annotated[
    str,
    BeforeValidator(_upper),
    Field(min_length=1, max_length=32, pattern=r"^[A-Z0-9][A-Z0-9_-]{0,31}$"),
]
#: Location segment code: letters and digits only (segments are joined with '-').
LocationCode = Annotated[
    str, BeforeValidator(_upper), Field(min_length=1, max_length=12, pattern=r"^[A-Z0-9]{1,12}$")
]
Name = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=150)]
OptStr = Annotated[str | None, BeforeValidator(_blank_to_none)]


def _max_chars(limit: int) -> Callable[[str | None], str | None]:
    """Length limit for an optional text. (A Field(max_length) on `str | None` is also applied to
    None in this pydantic version and fails with a server error, so the limit is checked here.)"""

    def check(v: str | None) -> str | None:
        if v is not None and len(v) > limit:
            raise ValueError(f"At most {limit} characters")
        return v

    return check


OptText = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(_max_chars(2000))]

#: Optional phone. Blank -> None. The length / pattern constraints sit on the `str` branch of the
#: union only, so None is never checked against them (a Field constraint on `str | None` is also
#: applied to None in this pydantic version and fails with a server error), while the OpenAPI
#: schema still documents them.
PHONE_PATTERN = r"^[0-9+()\-.\s]{3,40}$"
Phone = Annotated[
    Annotated[str, Field(max_length=40, pattern=PHONE_PATTERN)] | None,
    BeforeValidator(_blank_to_none),
]
Email = Annotated[str, BeforeValidator(_strip), AfterValidator(_email), Field(max_length=254)]


def _barcode(v: str | None) -> str | None:
    """Product barcode (EAN-13, EAN-8, UPC-A, UPC-E, Code 128 ...). An all-digit code of 8, 12 or
    13 digits is an EAN-8 / UPC-E / UPC-A / EAN-13 number, so its check digit must be correct:
    this catches typing mistakes that would otherwise make scanning fail later."""
    if v is None:
        return None
    if not re.fullmatch(r"[!-~]{1,64}", v):
        raise ValueError(
            "A barcode may contain letters, digits and symbols, without spaces (max 64)"
        )
    if v.isdigit() and len(v) in (8, 12, 13) and not gs1_valid(v):
        raise ValueError(
            f"The check digit of this {len(v)}-digit barcode is wrong. Check for a typing mistake."
        )
    return v


def _unit(v: object) -> object:
    return v.strip().lower() if isinstance(v, str) else v


#: Optional email. Blank -> None; a present value must be a valid address of at most 254 chars
#: (constraints on the `str` branch only, as for `Phone`).
OptEmail = Annotated[
    Annotated[str, Field(max_length=254), AfterValidator(_email)] | None,
    BeforeValidator(_blank_to_none),
]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int


class VersionedUpdate(BaseModel):
    """Base for PATCH bodies. `version` enables optimistic concurrency (409 if stale)."""

    model_config = ConfigDict(extra="forbid")
    version: int | None = Field(default=None, ge=1)


class StrictCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Ref(ORMModel):
    id: uuid.UUID
    code: str
    name: str


# ------------------------------------------------------------------ simplified stock system

#: Optional product barcode (blank = none).
#: (Length is checked by _barcode: a max_length constraint here would also be applied to None.)
Barcode = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(_barcode)]
#: A barcode that must be present (one entry of a product's barcode list).
RequiredBarcode = Annotated[
    str, BeforeValidator(lambda v: v.strip() if isinstance(v, str) else v), AfterValidator(_barcode)
]
#: Unit of measurement shown with quantities, e.g. "pcs", "box", "kg", "litre".
Unit = Annotated[
    str,
    BeforeValidator(_unit),
    Field(min_length=1, max_length=20, pattern=r"^[a-z][a-z0-9 ./-]{0,19}$"),
]
#: Whole-number stock quantities.
StockLevel = Annotated[int, Field(ge=0, le=1_000_000_000)]
ReorderQty = Annotated[int, Field(ge=1, le=1_000_000_000)]
