"""API request/response schemas for jobs and health."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.metadata import MetadataRecord

JobStatus = Literal["queued", "processing", "completed", "failed"]
JobStage = Literal[
    "queued",
    "ocr",
    "embedding",
    "retrieval",
    "llm",
    "validation",
    "completed",
    "failed",
]


class SubmitResponse(BaseModel):
    success: bool = True
    job_id: str
    status: Literal["queued"] = "queued"
    message: str = "PDF processing started"
    inbox_count: int | None = None
    inbox_limit: int | None = None


class DeleteResponse(BaseModel):
    success: bool = True
    job_id: str
    message: str = "PDF deleted"
    inbox_count: int | None = None


class JobStatusResponse(BaseModel):
    success: bool = True
    status: JobStatus
    stage: JobStage | None = None
    total_pages: int | None = None
    processed_pages: int | None = None
    progress: int = 0
    folder: str | None = None
    pdf_path: str | None = None
    metadata: dict[str, Any] | None = None
    error: str | None = None
    message: str | None = None


class JobSummary(BaseModel):
    job_id: str
    status: JobStatus
    stage: JobStage | None = None
    file_name: str | None = None
    folder: str | None = None
    progress: int = 0
    created_at: str | None = None
    updated_at: str | None = None
    error: str | None = None
    metadata: dict[str, Any] | None = None


class MetadataUpdateResponse(BaseModel):
    success: bool = True
    job_id: str
    metadata: dict[str, Any]
    message: str = "Metadata updated"


class JobListResponse(BaseModel):
    success: bool = True
    count: int
    inbox_count: int = 0
    inbox_limit: int = 15
    jobs: list[JobSummary] = Field(default_factory=list)


class HealthResponse(BaseModel):
    success: bool = True
    status: Literal["ok", "degraded"] = "ok"
    ollama: bool = False
    llm_model: str | None = None
    embedding_model: str | None = None
    ocr_engine: str | None = None
    gpu_available: bool = False
    version: str | None = None


class RetryResponse(BaseModel):
    success: bool = True
    job_id: str
    status: Literal["queued"] = "queued"
    message: str = "Job re-queued from inbox"
