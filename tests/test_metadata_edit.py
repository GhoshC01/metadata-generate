"""Metadata edit + Excel download tests."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient


def _wait_complete(client: TestClient, job_id: str) -> dict:
    final = None
    for _ in range(120):
        final = client.get(f"/api/metadata/{job_id}").json()
        if final["status"] in {"completed", "failed"}:
            break
        time.sleep(0.25)
    assert final is not None
    assert final["status"] == "completed", final
    return final


def test_edit_and_download_excel(app_client: TestClient, sample_pdf_bytes: bytes):
    created = app_client.post(
        "/api/metadata",
        files={"file": ("edit_me.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert created.status_code == 202
    job_id = created.json()["job_id"]
    done = _wait_complete(app_client, job_id)
    assert done["metadata"]["FILE NAME"] == "edit_me.pdf"

    updated = {
        **done["metadata"],
        "Department Name": "Test Dept",
        "Keyword": "alpha, beta",
    }
    put = app_client.put(f"/api/metadata/{job_id}", json=updated)
    assert put.status_code == 200, put.text
    assert put.json()["metadata"]["Department Name"] == "Test Dept"

    status = app_client.get(f"/api/metadata/{job_id}").json()
    assert status["metadata"]["Department Name"] == "Test Dept"

    excel = app_client.get(f"/api/metadata/{job_id}/excel")
    assert excel.status_code == 200
    assert "spreadsheetml" in excel.headers.get("content-type", "")
    assert excel.content[:2] == b"PK"

    all_excel = app_client.get("/api/exports/metadata.xlsx")
    assert all_excel.status_code == 200
    assert all_excel.content[:2] == b"PK"

    jobs = app_client.get("/api/jobs").json()
    row = next(j for j in jobs["jobs"] if j["job_id"] == job_id)
    assert row["metadata"]["Department Name"] == "Test Dept"
