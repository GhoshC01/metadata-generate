"""Build Excel workbooks for metadata records."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.schemas.metadata import METADATA_FIELDS


def build_metadata_workbook(rows: list[dict[str, Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Metadata"
    ws.append(METADATA_FIELDS)
    for row in rows:
        ws.append([row.get(field) for field in METADATA_FIELDS])

    widths = [28, 26, 21, 45, 22, 39, 17, 51, 38, 13, 22]
    header_fill = PatternFill("solid", fgColor="105560")
    body_fill = PatternFill("solid", fgColor="EFF7F7")
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
        cell = ws.cell(1, i)
        cell.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        for r in range(2, ws.max_row + 1):
            body = ws.cell(r, i)
            body.font = Font(name="Calibri", size=11, color="153754")
            body.fill = body_fill
            body.alignment = Alignment(wrap_text=True, vertical="center")

    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "B2"
    ws.sheet_view.showGridLines = False

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
