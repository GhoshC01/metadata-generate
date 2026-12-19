"""API and mocked-Ollama integration tests."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient


def test_health_requires_api_key(app_client: TestClient):
    response = app_client.get("/api/health", headers={"X-API-Key": "wrong-key"})
    assert response.status_code == 401
    ok = app_client.get("/api/health")
    assert ok.status_code == 200
    body = ok.json()
    assert body["success"] is True
    assert "ollama" in body


def test_rejects_missing_api_key(app_client: TestClient):
    response = app_client.post(
        "/api/metadata",
        headers={"X-API-Key": "wrong-key"},
        files={"file": ("x.pdf", b"%PDF-1.4", "application/pdf")},
    )
    assert response.status_code == 401


def test_rejects_non_pdf(app_client: TestClient):
    response = app_client.post(
        "/api/metadata",
        files={"file": ("note.txt", b"hello world", "text/plain")},
    )
    assert response.status_code == 400


def test_submit_and_complete(app_client: TestClient, sample_pdf_bytes: bytes):
    response = app_client.post(
        "/api/metadata",
        files={"file": ("test.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["success"] is True
    assert payload["status"] == "queued"
    assert payload["job_id"]

    job_id = payload["job_id"]
    final = None
    for _ in range(120):
        status = app_client.get(f"/api/metadata/{job_id}")
        assert status.status_code == 200
        final = status.json()
        if final["status"] in {"completed", "failed"}:
            break
        time.sleep(0.25)

    assert final is not None
    assert final["status"] == "completed", final
    assert final["progress"] == 100
    metadata = final["metadata"]
    assert len(metadata) == 11
    assert metadata["FILE NAME"] == "test.pdf"
    assert metadata["Folder Name"] is None
    assert metadata["Page No"] == 1
    assert metadata["Year"] == "2015-2016"
    assert metadata["File No"] == "123/2015"
    assert final.get("folder") == "completed"
    # OCR text must not leak into response
    assert "ocr" not in final
    blob = str(final).lower()
    assert "department office note" not in blob


def test_list_jobs(app_client: TestClient, sample_pdf_bytes: bytes):
    created = app_client.post(
        "/api/metadata",
        files={"file": ("a.pdf", sample_pdf_bytes, "application/pdf")},
    )
    assert created.status_code == 202
    job_id = created.json()["job_id"]
    for _ in range(120):
        status = app_client.get(f"/api/metadata/{job_id}").json()
        if status["status"] in {"completed", "failed"}:
            break
        time.sleep(0.25)
    response = app_client.get("/api/jobs")
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["count"] >= 1


@pytest.mark.integration
def test_ollama_live_optional():
    """Runs only when RUN_OLLAMA_INTEGRATION=1 and Ollama is reachable."""
    import os

    if os.getenv("RUN_OLLAMA_INTEGRATION") != "1":
        pytest.skip("Set RUN_OLLAMA_INTEGRATION=1 to run live Ollama checks")

    from app.config import get_settings
    from app.services.ollama_service import OllamaService

    get_settings.cache_clear()
    service = OllamaService(get_settings())
    health = service.health()
    assert health["ok"] is True
    vectors = service.embed(["test document"])
    assert len(vectors) == 1
    assert len(vectors[0]) > 8
