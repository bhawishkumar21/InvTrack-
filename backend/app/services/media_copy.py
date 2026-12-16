"""One-time copy of product photos from a local media folder into the configured storage.

Used when moving from the Docker volume ("invtrack_media", mounted at /app/media) to Supabase
Storage. Driven by the DATABASE: every product with an image_key needs `<key>.jpg` and
`<key>-thumb.jpg`. For each file:

* already in the target with the same bytes -> skipped (so the copy can simply be run again
  after an interruption);
* otherwise uploaded, then downloaded again and compared by SHA-256 (verified, not assumed);
* missing from the source folder -> reported (never silently ignored).

The source folder is only read, never changed. Nothing in the database is changed.
"""

import hashlib
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.master import Product
from app.services.media_storage import MediaStorage
from app.services.product_images import object_name


@dataclass
class CopyReport:
    products: int = 0
    copied: list[str] = field(default_factory=list)
    already_present: list[str] = field(default_factory=list)
    missing_in_source: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing_in_source and not self.failed


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def copy_product_media(
    db: Session, source: MediaStorage, target: MediaStorage, *, dry_run: bool = False
) -> CopyReport:
    report = CopyReport()
    keys = db.scalars(
        select(Product.image_key).where(Product.image_key.is_not(None)).order_by(Product.id)
    ).all()
    report.products = len(keys)
    for key in keys:
        assert key is not None
        for thumb in (False, True):
            name = object_name(key, thumb=thumb)
            data = source.get(name)
            if data is None:
                report.missing_in_source.append(name)
                continue
            try:
                existing = target.get(name)
                if existing is not None and _sha(existing) == _sha(data):
                    report.already_present.append(name)
                    continue
                if dry_run:
                    report.copied.append(name)
                    continue
                target.put(name, data, "image/jpeg")
                back = target.get(name)
                if back is None or _sha(back) != _sha(data):
                    report.failed.append((name, "verification failed (bytes differ)"))
                else:
                    report.copied.append(name)
            except Exception as exc:  # report every file; never stop half-way silently
                report.failed.append((name, type(exc).__name__))
    return report
