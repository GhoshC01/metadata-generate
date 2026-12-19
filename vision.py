"""Legacy GPU OCR adapter. Prefer app.services.ocr_service.OCRService."""

from __future__ import annotations

from app.services.ocr_service import OCRService, gpu_available
from app.services.pdf_service import PDFService


def load():
    if not gpu_available():
        raise RuntimeError("CUDA required for vision mode")
    service = OCRService()
    return service._load_chitrapathak()


def read(page):
    pdf = PDFService()
    info = pdf.classify_page(page, page_no=1)
    text, _page_type, _blank = OCRService().extract_page(page, info)
    return text
