"""Application configuration loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_port: int = 5005
    api_key: str = ""

    ollama_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = "llama3.1:latest"
    embedding_model: str = "bge-m3:latest"
    llm_temperature: float = 0.0
    llm_context_size: int = 8192
    llm_num_predict: int = 800
    ollama_timeout: int = 900
    ollama_max_retries: int = 3
    embed_batch_size: int = 12

    ocr_engine: Literal["auto", "tesseract", "chitrapathak"] = "auto"
    ocr_model: str = "krutrim-ai-labs/Chitrapathak-2"
    ocr_languages: str = "mar+hin+eng"
    ocr_dpi: int = 250
    ocr_page_timeout: int = 240
    ocr_max_retries: int = 2
    ocr_min_digital_chars: int = 80

    chunk_size: int = 1000
    chunk_overlap: int = 150
    top_k: int = 8
    max_evidence_bytes: int = 5200

    max_workers: int = 1
    max_upload_size_mb: int = 500
    max_inbox_pdfs: int = 15
    upload_interval_seconds: float = 1.0
    ui_session_hours: float = 8.0
    job_retention_hours: int = 72
    cleanup_interval_minutes: int = 60
    inbox_poll_seconds: int = 5

    data_dir: Path = Field(default_factory=lambda: ROOT_DIR / "data")
    jobs_dir: Path | None = None
    uploads_dir: Path | None = None
    temp_dir: Path | None = None
    inbox_dir: Path | None = None
    processing_dir: Path | None = None
    completed_dir: Path | None = None
    failed_dir: Path | None = None
    ocr_dir: Path | None = None
    database_url: str | None = None

    @field_validator("ollama_base_url")
    @classmethod
    def normalize_ollama_url(cls, value: str) -> str:
        base = value.rstrip("/")
        for suffix in ("/api/chat", "/api/embed", "/api"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
        if not base.startswith(("http://", "https://")):
            raise ValueError("OLLAMA_BASE_URL must start with http:// or https://")
        return base

    @property
    def resolved_jobs_dir(self) -> Path:
        return self.jobs_dir or (self.data_dir / "jobs")

    @property
    def resolved_uploads_dir(self) -> Path:
        return self.uploads_dir or (self.data_dir / "uploads")

    @property
    def resolved_temp_dir(self) -> Path:
        return self.temp_dir or (self.data_dir / "temp")

    @property
    def resolved_inbox_dir(self) -> Path:
        return self.inbox_dir or (self.data_dir / "inbox")

    @property
    def resolved_processing_dir(self) -> Path:
        return self.processing_dir or (self.data_dir / "processing")

    @property
    def resolved_completed_dir(self) -> Path:
        return self.completed_dir or (self.data_dir / "completed")

    @property
    def resolved_failed_dir(self) -> Path:
        return self.failed_dir or (self.data_dir / "failed")

    @property
    def resolved_ocr_dir(self) -> Path:
        return self.ocr_dir or (self.data_dir / "ocr")

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        db_path = self.data_dir / "jobs.db"
        return f"sqlite:///{db_path}"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.resolved_jobs_dir,
            self.resolved_uploads_dir,
            self.resolved_temp_dir,
            self.resolved_inbox_dir,
            self.resolved_processing_dir,
            self.resolved_completed_dir,
            self.resolved_failed_dir,
            self.resolved_ocr_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
            try:
                path.chmod(0o700)
            except OSError:
                pass


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
