"""Background job processor: queue + folder workflow + OCR file lifecycle."""

from __future__ import annotations

import gc
import logging
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.config import Settings, get_settings
from app.database.db import Database, get_db
from app.services.embedding_service import EmbeddingService
from app.services.folder_service import FolderService
from app.services.metadata_service import MetadataService
from app.services.ocr_service import OCRService
from app.services.ollama_service import OllamaService
from app.services.pdf_service import PDFService
from app.utils.security import is_pdf_header, sanitize_filename

logger = logging.getLogger(__name__)


class JobProcessor:
    def __init__(
        self,
        settings: Settings | None = None,
        db: Database | None = None,
    ):
        self.settings = settings or get_settings()
        self.db = db or get_db(self.settings)
        self.folders = FolderService(self.settings)
        self.folders.ensure()

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._current_job_id: str | None = None
        self._worker_thread: threading.Thread | None = None
        self._cleanup_thread: threading.Thread | None = None
        self._inbox_thread: threading.Thread | None = None

        self.ollama = OllamaService(self.settings)
        self.pdf_service = PDFService(self.settings)
        self.ocr_service = OCRService(self.settings, self.pdf_service)
        self.embedding_service = EmbeddingService(self.settings, self.ollama)
        self.metadata_service = MetadataService(
            self.settings,
            self.ollama,
            self.embedding_service,
        )

    def start(self) -> None:
        self._worker_thread = threading.Thread(
            target=self._fifo_loop, name="fifo-worker", daemon=True
        )
        self._worker_thread.start()
        self._cleanup_thread = threading.Thread(
            target=self._cleanup_loop, name="job-cleanup", daemon=True
        )
        self._cleanup_thread.start()
        self._inbox_thread = threading.Thread(
            target=self._inbox_loop, name="inbox-watcher", daemon=True
        )
        self._inbox_thread.start()
        self.scan_inbox()
        self.enqueue()  # wake FIFO worker for any resumable jobs

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def enqueue(self, job_id: str | None = None) -> None:
        """Wake the FIFO worker. Jobs are always taken oldest-first from DB."""
        if job_id:
            logger.debug("Queue signal for job %s", job_id)
        self._wake.set()

    def inbox_slots_available(self) -> tuple[bool, int, int]:
        count = self.db.count_inbox_jobs()
        limit = int(self.settings.max_inbox_pdfs)
        return count < limit, count, limit

    def scan_inbox(self) -> list[str]:
        """Create queued jobs for PDFs dropped into the inbox folder (FIFO by mtime)."""
        created: list[str] = []
        paths = sorted(
            self.folders.list_inbox_pdfs(),
            key=lambda p: p.stat().st_mtime if p.exists() else 0,
        )
        for path in paths:
            available, count, limit = self.inbox_slots_available()
            # Allow claiming files that already have a job_id prefix / DB row.
            parsed = self.folders.parse_job_id_from_name(path.name)
            if parsed and self.db.get_job(parsed):
                pass
            elif not available:
                logger.warning(
                    "Inbox full (%s/%s); leaving unclaimed drop %s",
                    count,
                    limit,
                    path.name,
                )
                break
            try:
                job_id = self._claim_inbox_pdf(path)
            except Exception:  # noqa: BLE001
                logger.exception("Failed to claim inbox PDF %s", path)
                continue
            if job_id:
                created.append(job_id)
        if created:
            self.enqueue()
        return created

    def _fifo_loop(self) -> None:
        """Process one PDF at a time in upload order (created_at ASC)."""
        while not self._stop.is_set():
            job = self.db.get_next_fifo_job()
            if not job:
                self._wake.wait(timeout=2.0)
                self._wake.clear()
                continue
            job_id = job["job_id"]
            with self._lock:
                self._current_job_id = job_id
            try:
                logger.info(
                    "FIFO start job %s (%s) created_at=%s",
                    job_id,
                    job.get("file_name"),
                    job.get("created_at"),
                )
                self._run_job(job_id)
            finally:
                with self._lock:
                    self._current_job_id = None

    def cancel_queued_job(self, job_id: str) -> bool:
        """Delete is only safe when job is not the active FIFO worker job."""
        with self._lock:
            if self._current_job_id == job_id:
                return False
        return True

    def _claim_inbox_pdf(self, path: Path) -> str | None:
        # Already tracked by exact path?
        existing = self.db.find_job_by_pdf_path(str(path))
        if existing:
            if existing["status"] in {"queued", "processing"}:
                self.enqueue(existing["job_id"])
            return None

        parsed_id = self.folders.parse_job_id_from_name(path.name)
        if parsed_id:
            by_id = self.db.get_job(parsed_id)
            if by_id:
                if by_id["status"] in {"queued", "processing"}:
                    if by_id.get("pdf_path") != str(path):
                        self.db.update_job(parsed_id, pdf_path=str(path))
                    self.enqueue(parsed_id)
                return None
            # Filename has job_id prefix but no DB row — recover job.
            original = path.name.split("__", 1)[-1]
            self.db.create_job(
                file_name=sanitize_filename(original),
                folder_name=None,
                pdf_path=str(path),
                job_id=parsed_id,
            )
            return parsed_id

        # Raw drop: validate PDF header then create a new job and rename.
        head = path.read_bytes()[:1024]
        if not is_pdf_header(head):
            logger.warning("Skipping non-PDF in inbox: %s", path.name)
            return None

        job_id = str(uuid4())
        file_name = sanitize_filename(path.name)
        dest = self.folders.inbox_path(job_id, file_name)
        if path.resolve() != dest.resolve():
            path.replace(dest)
            path = dest
        self.db.create_job(
            file_name=file_name,
            folder_name=None,
            pdf_path=str(path),
            job_id=job_id,
        )
        return job_id

    def _run_job(self, job_id: str) -> None:
        job = self.db.get_job(job_id)
        if not job:
            return
        if job["status"] not in {"queued", "processing"}:
            return
        try:
            # Mark processing before heavy work so delete API can reject safely.
            self.db.update_job(
                job_id,
                status="processing",
                stage="ocr",
                started_at=job.get("started_at") or _utcnow(),
            )
            job = self.db.get_job(job_id) or job
            job = self._move_to_processing(job)
            pages = self._ensure_ocr(job)
            total_pages = int(job.get("total_pages") or len(pages))

            def on_progress(stage: str, pct: int) -> None:
                self.db.set_progress(
                    job_id,
                    stage=stage,
                    processed_pages=total_pages,
                    total_pages=total_pages,
                    progress=pct,
                )

            record, flags, _internal = self.metadata_service.extract(
                pages,
                file_name=job.get("file_name") or "document.pdf",
                folder_name=job.get("folder_name"),
                total_pages=total_pages,
                on_progress=on_progress,
            )
            metadata = record.to_api_dict()
            self.db.complete_job(job_id, metadata, review_flags=flags.model_dump())
            self._finalize_success(job_id, metadata)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Job %s failed", job_id)
            stage = "failed"
            current = self.db.get_job(job_id)
            if current and current.get("stage"):
                stage = current["stage"]
            self.db.fail_job(job_id, f"{type(exc).__name__}: {exc}", stage=stage)
            self._finalize_failure(job_id)
        finally:
            self.embedding_service.clear_cache()
            gc.collect()

    def _move_to_processing(self, job: dict[str, Any]) -> dict[str, Any]:
        job_id = job["job_id"]
        pdf_path = Path(job["pdf_path"] or "")
        kind = self.folders.detect_kind(pdf_path)
        if kind == "processing" and pdf_path.exists():
            return job
        if not pdf_path.exists():
            # Try recover from inbox/processing by job_id pattern.
            recovered = self._find_pdf_for_job(job_id, job.get("file_name") or "document.pdf")
            if not recovered:
                raise FileNotFoundError("Uploaded PDF no longer available for processing")
            pdf_path = recovered
        dest = self.folders.move_to(
            pdf_path,
            kind="processing",
            job_id=job_id,
            file_name=job.get("file_name") or "document.pdf",
        )
        self.db.update_job(job_id, pdf_path=str(dest))
        job = dict(job)
        job["pdf_path"] = str(dest)
        return job

    def _find_pdf_for_job(self, job_id: str, file_name: str) -> Path | None:
        name = self.folders.staging_name(job_id, file_name)
        for folder in (
            self.settings.resolved_processing_dir,
            self.settings.resolved_inbox_dir,
            self.settings.resolved_failed_dir,
        ):
            candidate = folder / name
            if candidate.exists():
                return candidate
        return None

    def _ensure_ocr(self, job: dict[str, Any]) -> dict[int, str]:
        job_id = job["job_id"]
        pdf_path = Path(job["pdf_path"])
        if not pdf_path.exists():
            raise FileNotFoundError("Uploaded PDF no longer available for processing")

        # Prefer existing OCR file when resuming after crash mid-LLM.
        cached = self.folders.load_ocr_file(job_id)
        db_pages = self.db.get_completed_pages(job_id)
        if cached and set(cached.keys()) == set(db_pages.keys()) and cached:
            total_pages = max(cached.keys())
            self.db.set_progress(
                job_id,
                stage="ocr",
                total_pages=total_pages,
                processed_pages=total_pages,
                progress=50,
            )
            return cached

        total_pages = self.pdf_service.page_count(pdf_path)
        self.db.set_progress(
            job_id,
            stage="ocr",
            total_pages=total_pages,
            processed_pages=0,
            progress=1,
        )

        completed = dict(db_pages)
        pending = [n for n in range(1, total_pages + 1) if n not in completed]

        temp_dir = self.settings.resolved_temp_dir / job_id
        temp_dir.mkdir(parents=True, exist_ok=True)
        try:
            if pending:
                with self.pdf_service.open_document(pdf_path) as doc:
                    for page_no in pending:
                        page = doc.load_page(page_no - 1)
                        info = self.pdf_service.classify_page(page, page_no=page_no)
                        text, page_type, is_blank = self.ocr_service.extract_page(
                            page, info, temp_dir=temp_dir
                        )
                        if not text:
                            text = "[blank or unreadable]"
                        self.db.save_page_ocr(
                            job_id,
                            page_no,
                            text,
                            page_type=page_type,
                            is_blank=is_blank,
                        )
                        completed[page_no] = text
                        progress = int((len(completed) / total_pages) * 50)
                        self.db.set_progress(
                            job_id,
                            stage="ocr",
                            total_pages=total_pages,
                            processed_pages=len(completed),
                            progress=progress,
                        )
                        page = None
            else:
                self.db.set_progress(
                    job_id,
                    stage="ocr",
                    total_pages=total_pages,
                    processed_pages=total_pages,
                    progress=50,
                )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        if set(completed.keys()) != set(range(1, total_pages + 1)):
            raise ValueError("OCR incomplete after processing")

        readable = [
            t
            for t in completed.values()
            if t and t.strip() and t.strip() != "[blank or unreadable]"
        ]
        if not readable:
            raise ValueError("No readable text in PDF")

        pages = {n: completed[n] for n in range(1, total_pages + 1)}
        # One OCR file per job — kept until final metadata is ready.
        self.folders.save_ocr_file(job_id, pages)
        self.db.update_job(job_id, total_pages=total_pages, processed_pages=total_pages)
        return pages

    def _finalize_success(self, job_id: str, metadata: dict[str, Any]) -> None:
        job = self.db.get_job(job_id)
        if not job:
            return
        pdf_path = Path(job.get("pdf_path") or "")
        file_name = job.get("file_name") or "document.pdf"
        if pdf_path.exists():
            dest = self.folders.move_to(
                pdf_path,
                kind="completed",
                job_id=job_id,
                file_name=file_name,
            )
            self.folders.write_metadata_sidecar(dest, metadata)
            self.db.update_job(job_id, pdf_path=str(dest))
        # Final metadata ready → delete OCR file + DB page checkpoints.
        self.folders.delete_ocr_file(job_id)
        self.db.clear_page_ocr(job_id)
        job_temp = self.settings.resolved_temp_dir / job_id
        shutil.rmtree(job_temp, ignore_errors=True)

    def _finalize_failure(self, job_id: str) -> None:
        job = self.db.get_job(job_id)
        if not job:
            return
        pdf_path = Path(job.get("pdf_path") or "")
        file_name = job.get("file_name") or "document.pdf"
        if pdf_path.exists():
            kind = self.folders.detect_kind(pdf_path)
            if kind != "failed":
                dest = self.folders.move_to(
                    pdf_path,
                    kind="failed",
                    job_id=job_id,
                    file_name=file_name,
                )
                self.db.update_job(job_id, pdf_path=str(dest))
        # Keep OCR file for retry; do not delete yet.
        job_temp = self.settings.resolved_temp_dir / job_id
        shutil.rmtree(job_temp, ignore_errors=True)

    def _inbox_loop(self) -> None:
        interval = max(2, int(self.settings.inbox_poll_seconds))
        while not self._stop.wait(interval):
            try:
                self.scan_inbox()
            except Exception:  # noqa: BLE001
                logger.exception("Inbox scan failed")

    def _cleanup_loop(self) -> None:
        interval = max(60, self.settings.cleanup_interval_minutes * 60)
        while not self._stop.wait(interval):
            try:
                self.cleanup_retained()
            except Exception:  # noqa: BLE001
                logger.exception("Retention cleanup failed")

    def cleanup_retained(self) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=self.settings.job_retention_hours)
        for job in self.db.stale_jobs(cutoff.isoformat()):
            job_id = job["job_id"]
            self.folders.delete_ocr_file(job_id)
            self.db.clear_page_ocr(job_id)
            logger.info("Cleaned OCR for retained job %s", job_id)


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


_processor: JobProcessor | None = None
_processor_lock = threading.Lock()


def get_processor(settings: Settings | None = None) -> JobProcessor:
    global _processor
    if _processor is not None:
        return _processor
    with _processor_lock:
        if _processor is None:
            _processor = JobProcessor(settings=settings or get_settings())
        return _processor
