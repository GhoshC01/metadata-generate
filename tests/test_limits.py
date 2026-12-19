"""Upload rate limit, inbox cap, delete."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient


def test_delete_after_complete(app_client: TestClient, sample_pdf_bytes: bytes):
    created = app_client.post(
        "/api/metadata",
        files={"file": ("wrong.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert created.status_code == 202
    job_id = created.json()["job_id"]

    final = None
    for _ in range(120):
        final = app_client.get(f"/api/metadata/{job_id}").json()
        if final["status"] in {"completed", "failed"}:
            break
        time.sleep(0.25)

    assert final is not None
    assert final["status"] in {"completed", "failed"}, final

    deleted = app_client.delete(f"/api/metadata/{job_id}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["success"] is True
    assert app_client.get(f"/api/metadata/{job_id}").status_code == 404


def test_delete_queued_before_worker(app_client: TestClient, sample_pdf_bytes: bytes):
    """Seed a queued job in DB and delete it without starting OCR."""
    from app.database.db import get_db

    db = get_db()
    job_id = db.create_job(
        file_name="mistaken.pdf",
        folder_name=None,
        pdf_path="/tmp/mistaken-not-required.pdf",
    )
    deleted = app_client.delete(f"/api/metadata/{job_id}")
    assert deleted.status_code == 200, deleted.text
    assert db.get_job(job_id) is None


def test_rate_limit_one_per_second(
    app_client: TestClient, sample_pdf_bytes: bytes, monkeypatch
):
    monkeypatch.setenv("UPLOAD_INTERVAL_SECONDS", "1")
    from app.config import get_settings
    from app.utils.rate_limit import reset_upload_limiter

    get_settings.cache_clear()
    reset_upload_limiter()

    first = app_client.post(
        "/api/metadata",
        files={"file": ("a.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert first.status_code == 202
    second = app_client.post(
        "/api/metadata",
        files={"file": ("b.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert second.status_code == 429


def test_inbox_max_rejects_upload(
    app_client: TestClient, sample_pdf_bytes: bytes, monkeypatch
):
    from app.workers.processor import get_processor

    proc = get_processor()
    monkeypatch.setattr(proc, "inbox_slots_available", lambda: (False, 15, 15))

    blocked = app_client.post(
        "/api/metadata",
        files={"file": ("overflow.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert blocked.status_code == 429
    assert "Inbox full" in blocked.text
