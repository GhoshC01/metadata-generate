"""Upload validation and path safety helpers."""

from __future__ import annotations

import re
from pathlib import Path

_SAFE_NAME = re.compile(r"[^\w.\- ()\[\]]+", re.UNICODE)


def sanitize_filename(name: str | None, fallback: str = "document.pdf") -> str:
    raw = Path(name or fallback).name.strip() or fallback
    cleaned = _SAFE_NAME.sub("_", raw).strip("._") or fallback
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    # Prevent path traversal artifacts
    return Path(cleaned).name[:200]


def is_pdf_header(chunk: bytes) -> bool:
    head = chunk[:1024]
    return b"%PDF-" in head


def safe_job_dir(base: Path, job_id: str) -> Path:
    candidate = (base / job_id).resolve()
    base_resolved = base.resolve()
    if not str(candidate).startswith(str(base_resolved)):
        raise ValueError("Invalid job path")
    return candidate
