"""Product photos (migration 0010).

The image is a FILE in the media store (services/media_storage.py: a local folder in development,
a private Supabase Storage bucket when deployed), never a database column: the products row keeps
only a random file key and metadata (size, width, height, time).

Every upload is decoded and re-encoded (Pillow) before it is stored: only real JPEG / PNG / WebP
images are accepted, camera rotation is applied, hidden metadata (EXIF, including the location a
phone may record) is dropped, and the stored copy is a JPEG of at most FULL_PX pixels, plus a
small THUMB_PX thumbnail for lists. Each upload gets a new key, so a replaced image is never
served from a stale cache; the previous files are removed only after the database change is
committed, and new files are removed again if it is not, so no files are left behind.
"""

import io
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Response
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import get_settings
from app.models.master import Product
from app.services import crud
from app.services.errors import DomainError, NotFound, Unprocessable
from app.services.idempotency import WriteContext
from app.services.media_storage import StorageUnavailable, get_storage

log = logging.getLogger(__name__)

#: Upload types accepted (Content-Type of the request body) and the decoder used for each.
CONTENT_TYPES = {
    "image/jpeg": "JPEG",
    "image/jpg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}
#: Longest side of the stored image and of its thumbnail, in pixels.
FULL_PX = 1600
THUMB_PX = 320
#: Smallest and largest picture accepted (pixels per side / in total).
MIN_SIDE_PX = 32
MAX_PIXELS = 50_000_000


class TooLarge(DomainError):
    status_code = 413
    code = "too_large"


class UnsupportedType(DomainError):
    status_code = 415
    code = "unsupported_media_type"


@dataclass(frozen=True)
class Processed:
    full: bytes
    thumb: bytes
    width: int
    height: int


def object_name(key: str, *, thumb: bool = False) -> str:
    """Storage object for an image key (same layout as the former media folder)."""
    if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("invalid image key")  # keys are generated here; never a user path
    return f"products/{key}-thumb.jpg" if thumb else f"products/{key}.jpg"


def process(data: bytes, content_type: str | None) -> Processed:
    """Validate an uploaded image and produce the stored JPEG and thumbnail."""
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype not in CONTENT_TYPES:
        raise UnsupportedType("Choose a JPG, PNG or WebP image.", field="image")
    if not data:
        raise Unprocessable("The image file is empty.", field="image")
    limit = get_settings().product_image_max_bytes
    if len(data) > limit:
        raise TooLarge(
            f"The image is too large ({len(data) / 1048576:.1f} MB). The limit is "
            f"{limit / 1048576:.0f} MB.",
            field="image",
        )
    invalid = Unprocessable("This file is not a readable JPG, PNG or WebP image.", field="image")
    try:
        im: Image.Image = Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"])
        w, h = im.size
        if w * h > MAX_PIXELS:
            raise Unprocessable(
                "The image has too many pixels (at most 50 megapixels).", field="image"
            )
        if min(w, h) < MIN_SIDE_PX:
            raise Unprocessable(
                f"The image is too small (at least {MIN_SIDE_PX}×{MIN_SIDE_PX} pixels).",
                field="image",
            )
        im.load()
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P", "PA") or "transparency" in im.info:
            # Transparent areas become white (JPEG has no transparency).
            rgba = im.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            im = background
        else:
            im = im.convert("RGB")
    except DomainError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise invalid from exc

    def encode(size: int, quality: int) -> tuple[bytes, int, int]:
        copy = im.copy()
        copy.thumbnail((size, size), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        copy.save(out, "JPEG", quality=quality, optimize=True, progressive=True)
        return out.getvalue(), copy.width, copy.height

    full, width, height = encode(FULL_PX, 85)
    thumb, _, _ = encode(THUMB_PX, 80)
    return Processed(full=full, thumb=thumb, width=width, height=height)


def _write(key: str, image: Processed) -> None:
    store = get_storage()
    store.put(object_name(key), image.full, "image/jpeg")
    store.put(object_name(key, thumb=True), image.thumb, "image/jpeg")


def delete_files(key: str | None) -> None:
    """Remove an image's files. Never raises: a leftover file is logged, not an error."""
    if not key:
        return
    try:
        get_storage().delete([object_name(key), object_name(key, thumb=True)])
    except (OSError, StorageUnavailable):
        log.warning("could not remove product image file %s", key, exc_info=True)


def _apply(
    w: WriteContext, product_id: uuid.UUID, change: Callable[[Product], dict[str, object]]
) -> tuple[Response, str | None]:
    """Run one image change as an idempotent write; returns the response and the old key."""
    from app.schemas.master import ProductOut  # local: schemas import models, not services

    old: list[str | None] = []

    def run() -> ProductOut:
        product = w.db.get(Product, product_id, with_for_update={"of": Product})
        if product is None:
            raise NotFound("Product not found.")
        old.append(product.image_key)
        changes = change(product)
        crud.update_entity(w, product, "product", changes, None)
        return ProductOut.model_validate(product)

    response = w.run(200, run)
    return response, (old[0] if old else None)


def replace(
    w: WriteContext, product_id: uuid.UUID, data: bytes, content_type: str | None
) -> Response:
    """Store a new image for the product (adds one, or replaces the existing one)."""
    image = process(data, content_type)
    key = uuid.uuid4().hex
    try:
        _write(key, image)
        response, old_key = _apply(
            w,
            product_id,
            lambda _p: {
                "image_key": key,
                "image_size_bytes": len(image.full),
                "image_width": image.width,
                "image_height": image.height,
                "image_updated_at": datetime.now(UTC),
            },
        )
    except BaseException:
        delete_files(key)  # not committed: no orphan files
        raise
    if response.headers.get("Idempotent-Replay") == "true":
        delete_files(key)  # the earlier, identical request already stored its own copy
    elif old_key and old_key != key:
        delete_files(old_key)
    return response


def remove(w: WriteContext, product_id: uuid.UUID) -> Response:
    """Remove the product's image (the files are deleted after the change is committed)."""
    response, old_key = _apply(
        w,
        product_id,
        lambda _p: {
            "image_key": None,
            "image_size_bytes": None,
            "image_width": None,
            "image_height": None,
            "image_updated_at": None,
        },
    )
    if response.headers.get("Idempotent-Replay") != "true":
        delete_files(old_key)
    return response


def read(product: Product, *, thumb: bool) -> bytes:
    if not product.image_key:
        raise NotFound("This product has no image.")
    data = get_storage().get(object_name(product.image_key, thumb=thumb))
    if data is None:
        log.error("product %s: image file %s is missing", product.id, product.image_key)
        raise NotFound("The image file is missing. Upload the image again.")
    return data
