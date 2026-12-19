"""Legacy Colab/helper adapter.

Prefer app.services.metadata_service.MetadataService for the API pipeline.
This module keeps a thin `run()` helper for notebook-style usage.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import Settings
from app.services.metadata_service import MetadataService
from app.services.ollama_service import OllamaService

FIELDS = [
    "Department Name",
    "Sub Department Name",
    "Folder Name",
    "FILE NAME",
    "File No",
    "Keyword",
    "Year",
    "additional key words",
    "Category Name",
    "Page No",
    "RECORD NO",
]

CACHE: dict = {}


def run(
    all_pages_ocr: dict,
    PDF_PATH: str,
    total_pages: int,
    OLLAMA_URL: str,
    extra=(),
    out: str | None = None,
    lang: str = "Marathi in Devanagari",
    post=None,
):
    """Extract one metadata row from page OCR text."""
    settings = Settings(ollama_base_url=OLLAMA_URL)
    ollama = OllamaService(settings)
    service = MetadataService(settings, ollama)
    path = Path(PDF_PATH)
    folder = None if str(path.parent) in {".", "/content", "/"} else path.parent.name
    pages = {int(k): str(v).strip() for k, v in all_pages_ocr.items()}
    record, flags, evidence = service.extract(
        pages,
        file_name=path.name,
        folder_name=folder,
        total_pages=total_pages,
    )
    row = record.to_api_dict()
    if out:
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Alignment, Font, PatternFill
            from openpyxl.utils import get_column_letter

            wb = Workbook()
            ws = wb.active
            ws.title = "Metadata"
            ws.append(FIELDS)
            ws.append([row[f] for f in FIELDS])
            for i, width in enumerate([28, 26, 21, 45, 22, 39, 17, 51, 38, 13, 22], 1):
                ws.column_dimensions[get_column_letter(i)].width = width
                for j in (1, 2):
                    cell = ws.cell(j, i)
                    cell.font = Font(
                        name="Calibri",
                        size=11,
                        bold=j == 1,
                        color="FFFFFF" if j == 1 else "153754",
                    )
                    cell.fill = PatternFill(
                        "solid", fgColor="105560" if j == 1 else "EFF7F7"
                    )
                    cell.alignment = Alignment(
                        wrap_text=True, vertical="center", indent=1
                    )
            wb.save(out)
        except ImportError:
            pass
    return row, {"flags": flags.model_dump(), "evidence": evidence, "lang": lang, "extra": extra, "post": post}
