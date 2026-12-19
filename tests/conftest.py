"""Pytest fixtures."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient


class MockOllamaHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A003
        return

    def do_GET(self):  # noqa: N802
        if self.path.endswith("/api/tags"):
            body = {
                "models": [
                    {"name": "llama3.1:latest"},
                    {"name": "bge-m3:latest"},
                ]
            }
            self._json(200, body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        data = json.loads(self.rfile.read(length) or b"{}")
        if self.path.endswith("/api/embed"):
            inputs = data.get("input") or []
            # Deterministic tiny vectors
            embeddings = []
            for i, text in enumerate(inputs):
                seed = (sum(ord(c) for c in text) % 97) + 1
                embeddings.append([float(seed), float((i + 1) % 7 + 1), 1.0])
            self._json(200, {"embeddings": embeddings})
            return
        if self.path.endswith("/api/chat"):
            props = (data.get("format") or {}).get("properties") or {}
            answer = {}
            for key, schema in props.items():
                if schema.get("type") == "array":
                    answer[key] = []
                else:
                    answer[key] = ""
            # Provide grounded sample when OCR contains File No.
            user = ""
            for msg in data.get("messages") or []:
                if msg.get("role") == "user":
                    user += msg.get("content") or ""
            if "Department Name" in props:
                if "File No" in user or "123/2015" in user:
                    answer["Year"] = "2015-2016"
                    answer["File No"] = "123/2015"
                answer["Keyword"] = "sample"
                answer["Category Name"] = "प्रशासन"
            if "department" in props:
                answer["department"] = ""
                answer["department_quote"] = ""
                answer["subdepartment"] = ""
                answer["subdepartment_quote"] = ""
            if "category" in props:
                answer["primary_purpose"] = "administrative"
                answer["category"] = "प्रशासन"
                answer["main"] = ["विषय"]
                answer["extra"] = ["आदेश"]
            self._json(200, {"message": {"content": json.dumps(answer, ensure_ascii=False)}})
            return
        self._json(404, {"error": "not found"})

    def _json(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def mock_ollama():
    server = HTTPServer(("127.0.0.1", 0), MockOllamaHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield f"http://127.0.0.1:{port}"
    server.shutdown()


@pytest.fixture
def app_client(tmp_path: Path, mock_ollama: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("API_KEY", "test-key")
    monkeypatch.setenv("OLLAMA_BASE_URL", mock_ollama)
    monkeypatch.setenv("OCR_ENGINE", "tesseract")
    monkeypatch.setenv("OCR_LANGUAGES", "eng")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MAX_WORKERS", "1")
    monkeypatch.setenv("MAX_INBOX_PDFS", "15")
    monkeypatch.setenv("UPLOAD_INTERVAL_SECONDS", "0")

    from app.config import get_settings
    from app.database import db as db_module
    from app.utils.rate_limit import reset_upload_limiter
    from app.workers import processor as processor_module

    get_settings.cache_clear()
    reset_upload_limiter()
    db_module._db = None
    processor_module._processor = None

    from app.main import create_app

    application = create_app()
    with TestClient(application) as client:
        client.headers.update({"X-API-Key": "test-key"})
        yield client

    get_settings.cache_clear()
    reset_upload_limiter()
    db_module._db = None
    processor_module._processor = None


@pytest.fixture
def sample_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 100),
        (
            "File No. 123/2015\n"
            "For 2015-2016\n"
            "Department Office Note regarding administrative proposal.\n"
            "Subject: Sample administrative purpose for unit testing.\n"
        ),
        fontsize=14,
    )
    data = doc.tobytes()
    doc.close()
    return data
