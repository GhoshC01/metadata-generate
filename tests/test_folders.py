"""Folder queue + OCR file lifecycle tests."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient


def test_upload_lands_in_inbox_then_completed(
    app_client: TestClient, sample_pdf_bytes: bytes, tmp_path: Path
):
    from app.config import get_settings

    settings = get_settings()
    response = app_client.post(
        "/api/metadata",
        files={"file": ("queue.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 202
    job_id = response.json()["job_id"]

    inbox_matches = list(settings.resolved_inbox_dir.glob(f"{job_id}__*.pdf"))
    # May already have moved to processing if worker is fast.
    processing_matches = list(settings.resolved_processing_dir.glob(f"{job_id}__*.pdf"))
    assert inbox_matches or processing_matches

    final = None
    for _ in range(120):
        final = app_client.get(f"/api/metadata/{job_id}").json()
        if final["status"] in {"completed", "failed"}:
            break
        time.sleep(0.25)

    assert final is not None
    assert final["status"] == "completed", final
    assert final["folder"] == "completed"

    completed = list(settings.resolved_completed_dir.glob(f"{job_id}__*.pdf"))
    assert len(completed) == 1
    sidecar = completed[0].with_suffix(completed[0].suffix + ".metadata.json")
    assert sidecar.exists()
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    assert meta["FILE NAME"] == "queue.pdf"

    # OCR file deleted after final metadata
    ocr_file = settings.resolved_ocr_dir / f"{job_id}.json"
    assert not ocr_file.exists()


def test_inbox_drop_is_queued(app_client: TestClient, sample_pdf_bytes: bytes):
    from app.config import get_settings
    from app.workers.processor import get_processor

    settings = get_settings()
    drop = settings.resolved_inbox_dir / "manual_drop.pdf"
    drop.write_bytes(sample_pdf_bytes)

    processor = get_processor(settings)
    created = processor.scan_inbox()
    assert created, "Expected inbox watcher to create a job"

    job_id = created[0]
    final = None
    for _ in range(120):
        final = app_client.get(f"/api/metadata/{job_id}").json()
        if final["status"] in {"completed", "failed"}:
            break
        time.sleep(0.25)

    assert final is not None
    assert final["status"] == "completed", final
    assert list(settings.resolved_completed_dir.glob(f"{job_id}__*.pdf"))
