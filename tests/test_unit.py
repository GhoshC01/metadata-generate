"""Unit tests that do not require a live Ollama server."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from app.schemas.metadata import METADATA_FIELDS, MetadataRecord
from app.services.embedding_service import EmbeddingService
from app.services.pdf_service import PDFService
from app.services.validation_service import ValidationService
from app.utils.language import detect_primary_language
from app.utils.security import sanitize_filename
from app.utils.text import looks_like_repetition_loop, normalize_marathi_digits


def test_metadata_fields_count():
    assert len(METADATA_FIELDS) == 11
    record = MetadataRecord(page_no=3, file_name="a.pdf")
    payload = record.to_api_dict()
    assert list(payload.keys()) == METADATA_FIELDS
    assert payload["Page No"] == 3


def test_sanitize_filename_blocks_traversal():
    assert sanitize_filename("../../etc/passwd.pdf") == "passwd.pdf"
    assert sanitize_filename("report").endswith(".pdf")


def test_normalize_marathi_digits():
    assert normalize_marathi_digits("२०१५") == "2015"


def test_repetition_loop_detection():
    assert looks_like_repetition_loop(("अभ्यास ") * 40)
    assert not looks_like_repetition_loop("Normal administrative paragraph text.")


def test_language_detection_marathi():
    pages = {
        1: "महाराष्ट्र शासन कार्यालय विषय अर्ज आहे त्यासाठी विभाग",
    }
    assert detect_primary_language(pages) == "marathi"


def test_language_detection_english():
    pages = {1: "This is an English administrative office note regarding approval."}
    assert detect_primary_language(pages) == "english"


def test_identifier_extraction():
    pages = {
        1: "File No. 123/2015\nFor 2015-2016\nRecord No. R-99/2015",
        2: "Subject: road widening",
    }
    candidates = ValidationService().extract_identifier_candidates(pages)
    assert candidates["file_no"] == ["123/2015"]
    assert candidates["year"] == ["2015-2016"]
    assert candidates["record_no"] == ["R-99/2015"]


def test_chunking_preserves_page_refs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CHUNK_SIZE", "40")
    monkeypatch.setenv("CHUNK_OVERLAP", "10")
    from app.config import get_settings

    get_settings.cache_clear()
    service = EmbeddingService(get_settings())
    pages = {1: "A" * 90, 2: "B" * 50}
    chunks = service.chunk_pages(pages)
    assert chunks
    assert {c.page_no for c in chunks} == {1, 2}
    get_settings.cache_clear()


def test_pdf_digital_classification(tmp_path: Path):
    path = tmp_path / "digital.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Digital text content for classification testing " * 3)
    doc.save(path)
    doc.close()

    service = PDFService()
    with service.open_document(path) as opened:
        page = opened.load_page(0)
        info = service.classify_page(page, page_no=1)
    assert info.page_type in {"digital", "mixed"}
    assert len(info.digital_text) > 20
