"""SQLite persistence for jobs and page-level OCR checkpoints."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from app.config import Settings, get_settings


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=60)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    file_name TEXT,
                    folder_name TEXT,
                    pdf_path TEXT,
                    total_pages INTEGER,
                    processed_pages INTEGER DEFAULT 0,
                    progress INTEGER DEFAULT 0,
                    metadata_json TEXT,
                    review_flags_json TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS page_ocr (
                    job_id TEXT NOT NULL,
                    page_no INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    page_type TEXT,
                    is_blank INTEGER DEFAULT 0,
                    attempts INTEGER DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (job_id, page_no),
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
                CREATE INDEX IF NOT EXISTS idx_jobs_updated ON jobs(updated_at);
                """
            )

    def create_job(
        self,
        *,
        file_name: str,
        folder_name: str | None,
        pdf_path: str,
        job_id: str | None = None,
    ) -> str:
        job_id = job_id or str(uuid4())
        now = _utcnow()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, status, stage, file_name, folder_name, pdf_path,
                    total_pages, processed_pages, progress, created_at, updated_at
                ) VALUES (?, 'queued', 'queued', ?, ?, ?, NULL, 0, 0, ?, ?)
                """,
                (job_id, file_name, folder_name, pdf_path, now, now),
            )
        return job_id

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_resumable_jobs(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status IN ('queued', 'processing')
                ORDER BY created_at ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def count_inbox_jobs(self) -> int:
        """Queued jobs waiting in inbox (not yet processing)."""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM jobs WHERE status = 'queued'"
            ).fetchone()
        return int(row["n"] if row else 0)

    def get_next_fifo_job(self) -> dict[str, Any] | None:
        """Oldest processing job first (resume), else oldest queued — FIFO OCR order."""
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'processing'
                ORDER BY created_at ASC
                LIMIT 1
                """
            ).fetchone()
            if row:
                return dict(row)
            row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'queued'
                ORDER BY created_at ASC
                LIMIT 1
                """
            ).fetchone()
        return dict(row) if row else None

    def find_job_by_pdf_path(self, pdf_path: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE pdf_path = ? ORDER BY created_at DESC LIMIT 1",
                (pdf_path,),
            ).fetchone()
        return dict(row) if row else None

    def find_job_by_id_prefix_path(self, job_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        return dict(row) if row else None

    def clear_page_ocr(self, job_id: str) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM page_ocr WHERE job_id = ?", (job_id,))

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields = dict(fields)
        fields["updated_at"] = _utcnow()
        columns = ", ".join(f"{key} = ?" for key in fields)
        values = list(fields.values()) + [job_id]
        with self.connection() as conn:
            conn.execute(f"UPDATE jobs SET {columns} WHERE job_id = ?", values)

    def set_progress(
        self,
        job_id: str,
        *,
        stage: str,
        status: str = "processing",
        total_pages: int | None = None,
        processed_pages: int | None = None,
        progress: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {"stage": stage, "status": status}
        if total_pages is not None:
            payload["total_pages"] = total_pages
        if processed_pages is not None:
            payload["processed_pages"] = processed_pages
        if progress is not None:
            payload["progress"] = max(0, min(100, progress))
        if stage == "ocr" and "started_at" not in payload:
            job = self.get_job(job_id)
            if job and not job.get("started_at"):
                payload["started_at"] = _utcnow()
        self.update_job(job_id, **payload)

    def save_page_ocr(
        self,
        job_id: str,
        page_no: int,
        text: str,
        *,
        page_type: str = "unknown",
        is_blank: bool = False,
        attempts: int = 1,
    ) -> None:
        now = _utcnow()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO page_ocr (
                    job_id, page_no, text, page_type, is_blank, attempts, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, page_no) DO UPDATE SET
                    text = excluded.text,
                    page_type = excluded.page_type,
                    is_blank = excluded.is_blank,
                    attempts = excluded.attempts,
                    updated_at = excluded.updated_at
                """,
                (job_id, page_no, text, page_type, int(is_blank), attempts, now),
            )

    def get_completed_pages(self, job_id: str) -> dict[int, str]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT page_no, text FROM page_ocr WHERE job_id = ? ORDER BY page_no",
                (job_id,),
            ).fetchall()
        return {int(r["page_no"]): r["text"] for r in rows}

    def get_page_meta(self, job_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT page_no, page_type, is_blank, attempts
                FROM page_ocr WHERE job_id = ? ORDER BY page_no
                """,
                (job_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def complete_job(
        self,
        job_id: str,
        metadata: dict[str, Any],
        review_flags: dict[str, Any] | None = None,
    ) -> None:
        self.update_job(
            job_id,
            status="completed",
            stage="completed",
            progress=100,
            metadata_json=json.dumps(metadata, ensure_ascii=False),
            review_flags_json=json.dumps(review_flags or {}, ensure_ascii=False),
            error=None,
            completed_at=_utcnow(),
        )

    def update_metadata(self, job_id: str, metadata: dict[str, Any]) -> bool:
        with self.connection() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                SET metadata_json = ?, updated_at = ?
                WHERE job_id = ? AND status = 'completed'
                """,
                (json.dumps(metadata, ensure_ascii=False), _utcnow(), job_id),
            )
            return cur.rowcount > 0

    def list_completed_with_metadata(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'completed' AND metadata_json IS NOT NULL
                ORDER BY created_at ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def fail_job(self, job_id: str, error: str, stage: str | None = None) -> None:
        payload: dict[str, Any] = {
            "status": "failed",
            "stage": stage or "failed",
            "error": error[:2000],
            "completed_at": _utcnow(),
        }
        self.update_job(job_id, **payload)

    def reset_for_retry(self, job_id: str, *, clear_pages: bool = False) -> None:
        with self.connection() as conn:
            if clear_pages:
                conn.execute("DELETE FROM page_ocr WHERE job_id = ?", (job_id,))
            conn.execute(
                """
                UPDATE jobs SET
                    status = 'queued',
                    stage = 'queued',
                    progress = 0,
                    error = NULL,
                    metadata_json = NULL,
                    review_flags_json = NULL,
                    started_at = NULL,
                    completed_at = NULL,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (_utcnow(), job_id),
            )

    def delete_job(self, job_id: str) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM page_ocr WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))

    def delete_job_if_not_processing(self, job_id: str) -> bool:
        """Delete job unless it is currently processing. Returns True if deleted."""
        with self.connection() as conn:
            cur = conn.execute(
                """
                DELETE FROM jobs
                WHERE job_id = ? AND status != 'processing'
                """,
                (job_id,),
            )
            if cur.rowcount < 1:
                return False
            conn.execute("DELETE FROM page_ocr WHERE job_id = ?", (job_id,))
            return True

    def stale_jobs(self, older_than_iso: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status IN ('completed', 'failed')
                  AND updated_at < ?
                """,
                (older_than_iso,),
            ).fetchall()
        return [dict(r) for r in rows]


_db: Database | None = None
_db_lock = threading.Lock()


def get_db(settings: Settings | None = None) -> Database:
    global _db
    if _db is not None:
        return _db
    with _db_lock:
        if _db is None:
            settings = settings or get_settings()
            settings.ensure_directories()
            db_path = Path(settings.resolved_database_url.replace("sqlite:///", ""))
            _db = Database(db_path)
        return _db
