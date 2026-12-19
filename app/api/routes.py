"""HTTP routes for metadata extraction."""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path
from uuid import uuid4

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

from app import __version__
from app.api.deps import require_api_key
from app.config import get_settings
from app.database.db import get_db
from app.schemas.jobs import (
    DeleteResponse,
    HealthResponse,
    JobListResponse,
    JobStatusResponse,
    JobSummary,
    MetadataUpdateResponse,
    RetryResponse,
    SubmitResponse,
)
from app.schemas.metadata import MetadataRecord
from app.services.excel_service import build_metadata_workbook
from app.services.folder_service import FolderService
from app.services.ocr_service import gpu_available
from app.services.ollama_service import OllamaService
from app.utils.rate_limit import RateLimitError, get_upload_limiter
from app.utils.security import is_pdf_header, sanitize_filename
from app.workers.processor import get_processor

logger = logging.getLogger(__name__)

router = APIRouter()
# All API routes require API key — no anonymous access.
protected = APIRouter(dependencies=[Depends(require_api_key)])


@router.get("/api/ui-config")
def ui_config():
    """Public UI settings only (no secrets)."""
    settings = get_settings()
    return {
        "success": True,
        "session_hours": settings.ui_session_hours,
    }


def _job_response(job: dict) -> JobStatusResponse:
    settings = get_settings()
    folders = FolderService(settings)
    status = job["status"]
    metadata = None
    if job.get("metadata_json"):
        try:
            metadata = json.loads(job["metadata_json"])
        except json.JSONDecodeError:
            metadata = None

    pdf_path = job.get("pdf_path")
    folder = folders.detect_kind(Path(pdf_path) if pdf_path else None)
    if folder is None and status == "queued":
        folder = "inbox"
    elif folder is None and status == "processing":
        folder = "processing"
    elif folder is None and status == "completed":
        folder = "completed"
    elif folder is None and status == "failed":
        folder = "failed"

    return JobStatusResponse(
        success=True,
        status=status,
        stage=job.get("stage"),
        total_pages=job.get("total_pages"),
        processed_pages=job.get("processed_pages"),
        progress=int(job.get("progress") or 0),
        folder=folder,
        pdf_path=pdf_path,
        metadata=metadata if status == "completed" else None,
        error=job.get("error") if status == "failed" else None,
        message=None if status != "queued" else "PDF queued for processing",
    )


@protected.post("/api/metadata", response_model=SubmitResponse, status_code=202)
async def submit_metadata(
    file: UploadFile = File(..., description="PDF file only"),
):
    """Accept PDF only. Max 1 upload/sec. Max 15 queued in inbox. FIFO processing."""
    settings = get_settings()
    db = get_db(settings)
    processor = get_processor(settings)
    folders = FolderService(settings)
    folders.ensure()

    limiter = get_upload_limiter(settings.upload_interval_seconds)
    try:
        limiter.check_or_raise()
    except RateLimitError as exc:
        raise HTTPException(status_code=429, detail=exc.message) from exc

    available, inbox_count, inbox_limit = processor.inbox_slots_available()
    if not available:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Inbox full ({inbox_count}/{inbox_limit}). "
                "Wait until a PDF starts processing or delete a queued file."
            ),
        )

    file_name = sanitize_filename(file.filename)
    job_id = str(uuid4())
    inbox_path = folders.inbox_path(job_id, file_name)

    size = 0
    with tempfile.NamedTemporaryFile(
        dir=settings.resolved_inbox_dir, delete=False, suffix=".pdf"
    ) as tmp:
        tmp_path = Path(tmp.name)
        try:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                if size == 0 and not is_pdf_header(chunk):
                    raise HTTPException(status_code=400, detail="Expected a PDF file")
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise HTTPException(status_code=413, detail="PDF too large")
                tmp.write(chunk)
            if size == 0:
                raise HTTPException(status_code=400, detail="Empty file")
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    try:
        tmp_path.replace(inbox_path)
        db.create_job(
            file_name=file_name,
            folder_name=None,
            pdf_path=str(inbox_path),
            job_id=job_id,
        )
    except Exception:
        tmp_path.unlink(missing_ok=True)
        inbox_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Failed to store upload")

    processor.enqueue(job_id)
    new_count = db.count_inbox_jobs()
    return SubmitResponse(
        job_id=job_id,
        message="PDF accepted into inbox and queued (FIFO)",
        inbox_count=new_count,
        inbox_limit=inbox_limit,
    )


@protected.get("/api/metadata/{job_id}", response_model=JobStatusResponse)
def get_metadata_status(job_id: str):
    job = get_db().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")
    return _job_response(job)


@protected.put("/api/metadata/{job_id}", response_model=MetadataUpdateResponse)
async def update_metadata(job_id: str, request: Request):
    """Edit metadata fields for a completed job."""
    settings = get_settings()
    db = get_db(settings)
    folders = FolderService(settings)
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")
    if job["status"] != "completed":
        raise HTTPException(status_code=409, detail="Only completed jobs can be edited")

    try:
        request_body = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Invalid JSON body") from exc
    if not isinstance(request_body, dict):
        raise HTTPException(status_code=400, detail="JSON object required")

    raw = (
        request_body.get("metadata")
        if isinstance(request_body.get("metadata"), dict)
        else request_body
    )
    try:
        record = MetadataRecord.model_validate(raw)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    metadata = record.to_api_dict()
    if not db.update_metadata(job_id, metadata):
        raise HTTPException(status_code=409, detail="Could not update metadata")

    pdf_path = Path(job.get("pdf_path") or "")
    if pdf_path.exists():
        folders.write_metadata_sidecar(pdf_path, metadata)

    return MetadataUpdateResponse(job_id=job_id, metadata=metadata)


@protected.get("/api/metadata/{job_id}/excel")
def download_job_excel(job_id: str):
    db = get_db()
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")
    if job["status"] != "completed" or not job.get("metadata_json"):
        raise HTTPException(status_code=409, detail="No metadata available for Excel export")
    try:
        metadata = json.loads(job["metadata_json"])
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="Corrupt metadata") from exc
    content = build_metadata_workbook([metadata])
    filename = f"{job.get('file_name') or job_id}.metadata.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@protected.get("/api/exports/metadata.xlsx")
def download_all_excel():
    db = get_db()
    rows = []
    for job in db.list_completed_with_metadata():
        try:
            rows.append(json.loads(job["metadata_json"]))
        except json.JSONDecodeError:
            continue
    if not rows:
        raise HTTPException(status_code=404, detail="No completed metadata to export")
    content = build_metadata_workbook(rows)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="metadata_all.xlsx"'},
    )


@protected.delete("/api/metadata/{job_id}", response_model=DeleteResponse)
def delete_job(job_id: str):
    """Delete a wrongly uploaded PDF. Allowed for queued/failed/completed — not while OCR is running."""
    settings = get_settings()
    db = get_db(settings)
    folders = FolderService(settings)
    processor = get_processor(settings)
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")

    if job["status"] == "processing":
        raise HTTPException(
            status_code=409,
            detail="Cannot delete while processing. Wait for completion or failure.",
        )

    # Atomic delete — fails if worker flipped status to processing mid-request.
    removed = db.delete_job_if_not_processing(job_id)
    if not removed:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete while processing. Wait for completion or failure.",
        )

    pdf_path = Path(job.get("pdf_path") or "")
    if pdf_path.exists():
        pdf_path.unlink(missing_ok=True)
    name = folders.staging_name(job_id, job.get("file_name") or "document.pdf")
    for folder in (
        settings.resolved_inbox_dir,
        settings.resolved_processing_dir,
        settings.resolved_failed_dir,
        settings.resolved_completed_dir,
    ):
        candidate = folder / name
        candidate.unlink(missing_ok=True)
        meta = folders.metadata_sidecar_path(candidate)
        meta.unlink(missing_ok=True)

    folders.delete_ocr_file(job_id)
    processor.enqueue()

    return DeleteResponse(
        job_id=job_id,
        message="PDF deleted",
        inbox_count=db.count_inbox_jobs(),
    )


@protected.post("/api/metadata/{job_id}/retry", response_model=RetryResponse)
def retry_job(job_id: str):
    settings = get_settings()
    db = get_db(settings)
    folders = FolderService(settings)
    processor = get_processor(settings)
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")
    if job["status"] not in {"failed", "completed"}:
        raise HTTPException(status_code=409, detail="Job is still active")

    available, inbox_count, inbox_limit = processor.inbox_slots_available()
    if not available:
        raise HTTPException(
            status_code=429,
            detail=f"Inbox full ({inbox_count}/{inbox_limit}). Delete a queued file first.",
        )

    pdf_path = Path(job["pdf_path"] or "")
    if not pdf_path.exists():
        recovered = None
        name = folders.staging_name(job_id, job.get("file_name") or "document.pdf")
        for folder in (
            settings.resolved_failed_dir,
            settings.resolved_completed_dir,
            settings.resolved_processing_dir,
            settings.resolved_inbox_dir,
        ):
            candidate = folder / name
            if candidate.exists():
                recovered = candidate
                break
        if not recovered:
            raise HTTPException(
                status_code=409,
                detail="Original PDF not found; re-upload required",
            )
        pdf_path = recovered
        db.update_job(job_id, pdf_path=str(pdf_path))

    dest = folders.move_to(
        pdf_path,
        kind="inbox",
        job_id=job_id,
        file_name=job.get("file_name") or "document.pdf",
    )
    db.update_job(job_id, pdf_path=str(dest))

    clear_pages = job["status"] == "completed"
    if clear_pages:
        folders.delete_ocr_file(job_id)
    db.reset_for_retry(job_id, clear_pages=clear_pages)
    processor.enqueue(job_id)
    return RetryResponse(job_id=job_id, message="Job re-queued from inbox (FIFO)")


@protected.get("/api/jobs", response_model=JobListResponse)
def list_jobs():
    settings = get_settings()
    folders = FolderService(settings)
    db = get_db(settings)
    jobs = db.list_jobs(limit=200)
    summaries = []
    for j in jobs:
        folder = folders.detect_kind(Path(j["pdf_path"]) if j.get("pdf_path") else None)
        if folder is None:
            folder = {
                "queued": "inbox",
                "processing": "processing",
                "completed": "completed",
                "failed": "failed",
            }.get(j["status"])
        meta = None
        if j["status"] == "completed" and j.get("metadata_json"):
            try:
                meta = json.loads(j["metadata_json"])
            except json.JSONDecodeError:
                meta = None
        summaries.append(
            JobSummary(
                job_id=j["job_id"],
                status=j["status"],
                stage=j.get("stage"),
                file_name=j.get("file_name"),
                folder=folder,
                progress=int(j.get("progress") or 0),
                created_at=j.get("created_at"),
                updated_at=j.get("updated_at"),
                error=j.get("error"),
                metadata=meta,
            )
        )
    return JobListResponse(
        count=len(summaries),
        inbox_count=db.count_inbox_jobs(),
        inbox_limit=settings.max_inbox_pdfs,
        jobs=summaries,
    )


@protected.get("/api/health", response_model=HealthResponse)
def health():
    settings = get_settings()
    ollama = OllamaService(settings)
    info = ollama.health()
    models = set(info.get("models") or [])
    llm_ok = settings.llm_model in models or any(
        m.startswith(settings.llm_model.split(":")[0]) for m in models
    )
    emb_ok = settings.embedding_model in models or any(
        m.startswith(settings.embedding_model.split(":")[0]) for m in models
    )
    ok = bool(info.get("ok")) and llm_ok and emb_ok
    engine = get_processor(settings).ocr_service.engine
    return HealthResponse(
        success=True,
        status="ok" if ok else "degraded",
        ollama=bool(info.get("ok")),
        llm_model=settings.llm_model,
        embedding_model=settings.embedding_model,
        ocr_engine=engine,
        gpu_available=gpu_available(),
        version=__version__,
    )
