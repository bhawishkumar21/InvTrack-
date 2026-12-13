"""Batch labels (PDF) and barcode images (SVG), generated with reportlab.

Machine-readable content is ONLY the batch code (e.g. ``KHI1-SRV-261120-0003``): no user,
pricing or credential data. The code identifies a batch; it does not certify the physical
quantity in front of the scanner. USB scanners in keyboard mode type the code followed by
Enter, which the lookup screen accepts directly.

Label size is 100 x 60 mm (one label per page), printable on ordinary printers or label
printers via the browser's PDF viewer. Thermal (ZPL) output can be added later by rendering
the same `LabelData`.
"""

import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from reportlab.graphics import renderPDF, renderSVG
from reportlab.graphics.barcode import code128, createBarcodeDrawing, qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from app.models.quality import Batch

#: Standard PDF fonts are Latin-1 only, so label text uses ASCII separators.
LABEL_SIZE = landscape((60 * mm, 100 * mm))  # (width=100mm, height=60mm)
SYSTEM_NAME = "InvTrack Industrial"


@dataclass(frozen=True)
class LabelData:
    batch_code: str
    product: str
    sku: str
    grade: str
    warehouse: str
    received: date
    supplier_best_before: date | None
    estimated_expiry: date | None
    crates: int | None
    kg: Decimal | None
    quarantine: bool


def label_data(b: Batch) -> LabelData:
    return LabelData(
        batch_code=b.batch_code,
        product=b.product.name,
        sku=b.product.sku,
        grade=b.grade.name if b.grade else "—",
        warehouse=f"{b.warehouse.code} - {b.warehouse.name}",
        received=b.received_date,
        supplier_best_before=b.supplier_best_before,
        estimated_expiry=b.estimated_expiry_date,
        crates=b.initial_crates,
        kg=b.initial_kg,
        quarantine=b.is_quarantine,
    )


def _qr_drawing(value: str, size: float) -> Drawing:
    widget = qr.QrCodeWidget(value, barLevel="M")
    x1, y1, x2, y2 = widget.getBounds()
    d = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    d.add(widget)
    return d


def barcode_svg(value: str, symbology: str) -> bytes:
    if symbology == "qr":
        d = _qr_drawing(value, 160)
    else:
        d = createBarcodeDrawing(
            "Code128", value=value, barHeight=18 * mm, barWidth=0.4 * mm, humanReadable=True
        )
    return renderSVG.drawToString(d).encode()  # type: ignore[no-any-return]


def _fmt_qty(d: LabelData) -> str:
    parts = []
    if d.crates is not None:
        parts.append(f"{d.crates} crates")
    if d.kg is not None:
        parts.append(f"{d.kg} kg")
    return " / ".join(parts) or "-"


def _draw_label(c: canvas.Canvas, d: LabelData) -> None:
    w, h = LABEL_SIZE
    m = 4 * mm
    c.setLineWidth(0.6)
    c.rect(1.5 * mm, 1.5 * mm, w - 3 * mm, h - 3 * mm)
    # Header
    c.setFont("Helvetica-Bold", 8)
    c.drawString(m, h - m - 3 * mm, SYSTEM_NAME)
    if d.quarantine:
        c.setFont("Helvetica-Bold", 9)
        c.drawRightString(w - m, h - m - 3 * mm, "QUARANTINE - NOT FOR SALE")
    # QR (right side)
    qr_size = 30 * mm
    qd = _qr_drawing(d.batch_code, qr_size)
    renderPDF.draw(qd, c, w - m - qr_size, h - m - 6 * mm - qr_size)
    # Text block (left)
    x, y = m, h - m - 10 * mm
    c.setFont("Helvetica-Bold", 11)
    c.drawString(x, y, d.batch_code)
    y -= 5.5 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawString(x, y, f"{d.product} ({d.sku})"[:48])
    y -= 4.5 * mm
    c.setFont("Helvetica", 8)
    for line in (
        f"Grade: {d.grade}",
        f"Warehouse: {d.warehouse}"[:52],
        f"Received: {d.received.isoformat()}",
        f"Supplier best-before: {d.supplier_best_before.isoformat()}"
        if d.supplier_best_before
        else None,
        f"Est. expiry (estimate): {d.estimated_expiry.isoformat()}"
        if d.estimated_expiry
        else "Est. expiry: not configured",
        f"Qty at batch creation: {_fmt_qty(d)}",
    ):
        if line:
            c.drawString(x, y, line)
            y -= 4 * mm
    # Code 128 along the bottom
    bc = code128.Code128(
        d.batch_code, barHeight=9 * mm, barWidth=0.33 * mm, humanReadable=False, quiet=False
    )
    bc.drawOn(c, m, 3.5 * mm)


def labels_pdf(items: list[LabelData], copies: int = 1) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=LABEL_SIZE, pageCompression=0)
    c.setTitle("InvTrack batch labels")
    c.setAuthor(SYSTEM_NAME)
    for d in items:
        for _ in range(copies):
            _draw_label(c, d)
            c.showPage()
    c.save()
    return buf.getvalue()
