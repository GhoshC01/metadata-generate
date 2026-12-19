"""PyMuPDF page iteration with digital/scanned/mixed detection."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Literal

import pymupdf

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

PageType = Literal["digital", "scanned", "mixed", "blank", "unreadable"]


@dataclass
class PageInfo:
    page_no: int
    page_type: PageType
    digital_text: str
    width: float
    height: float


class PDFError(ValueError):
    pass


class PDFService:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()

    def open_document(self, path: Path) -> pymupdf.Document:
        try:
            doc = pymupdf.open(path)
        except Exception as exc:  # noqa: BLE001
            raise PDFError(f"Unable to open PDF: {exc}") from exc
        if doc.is_encrypted:
            # Try empty password; fail clearly otherwise.
            if not doc.authenticate(""):
                doc.close()
                raise PDFError("Password-protected PDFs are not supported")
        if doc.page_count < 1:
            doc.close()
            raise PDFError("PDF has no pages")
        return doc

    def page_count(self, path: Path) -> int:
        with self.open_document(path) as doc:
            return doc.page_count

    def iter_pages(self, path: Path) -> Iterator[tuple[pymupdf.Document, pymupdf.Page, PageInfo]]:
        """Yield pages one at a time without materializing all page objects."""
        doc = self.open_document(path)
        try:
            for index in range(doc.page_count):
                page = doc.load_page(index)
                info = self.classify_page(page, page_no=index + 1)
                yield doc, page, info
        finally:
            doc.close()

    def classify_page(self, page: pymupdf.Page, page_no: int) -> PageInfo:
        digital = (page.get_text("text") or "").strip()
        has_images = bool(page.get_images())
        min_chars = self.settings.ocr_min_digital_chars
        reliable = (
            len(digital) >= min_chars
            and "�" not in digital
            and not self._mostly_garbage(digital)
        )

        if not digital and not has_images:
            page_type: PageType = "blank"
        elif reliable and not has_images:
            page_type = "digital"
        elif reliable and has_images:
            page_type = "mixed"
        elif not digital:
            page_type = "scanned"
        else:
            page_type = "mixed" if has_images else "scanned"

        return PageInfo(
            page_no=page_no,
            page_type=page_type,
            digital_text=digital,
            width=float(page.rect.width),
            height=float(page.rect.height),
        )

    def render_page_png(self, page: pymupdf.Page, *, dpi: int | None = None, grayscale: bool = True) -> bytes:
        dpi = dpi or self.settings.ocr_dpi
        scale = dpi / 72.0
        # Cap extreme page sizes to limit RAM.
        max_dim = max(page.rect.width, page.rect.height)
        if max_dim * scale > 5000:
            scale = 5000 / max_dim
        area = page.rect.get_area()
        if area > 0:
            max_scale = (12_000_000 / area) ** 0.5
            scale = min(scale, max_scale)
        matrix = pymupdf.Matrix(scale, scale)
        colorspace = pymupdf.csGRAY if grayscale else pymupdf.csRGB
        pix = page.get_pixmap(matrix=matrix, colorspace=colorspace, alpha=False)
        try:
            return pix.tobytes("png")
        finally:
            pix = None  # help GC release C buffer

    @staticmethod
    def _mostly_garbage(text: str) -> bool:
        if not text:
            return True
        printable = sum(1 for ch in text if ch.isprintable() or ch.isspace())
        return printable / max(len(text), 1) < 0.85
