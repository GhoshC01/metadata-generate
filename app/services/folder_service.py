"""Inbox / processing / completed / failed folder workflow + OCR file storage."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any, Literal

from app.config import Settings, get_settings
from app.utils.security import sanitize_filename

logger = logging.getLogger(__name__)

FolderKind = Literal["inbox", "processing", "completed", "failed"]


class FolderService:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()

    def ensure(self) -> None:
        for path in (
            self.settings.resolved_inbox_dir,
            self.settings.resolved_processing_dir,
            self.settings.resolved_completed_dir,
            self.settings.resolved_failed_dir,
            self.settings.resolved_ocr_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
            try:
                path.chmod(0o700)
            except OSError:
                pass

    def inbox_path(self, job_id: str, file_name: str) -> Path:
        safe = sanitize_filename(file_name)
        return self.settings.resolved_inbox_dir / f"{job_id}__{safe}"

    def staging_name(self, job_id: str, file_name: str) -> str:
        return f"{job_id}__{sanitize_filename(file_name)}"

    def ocr_path(self, job_id: str) -> Path:
        return self.settings.resolved_ocr_dir / f"{job_id}.json"

    def metadata_sidecar_path(self, pdf_path: Path) -> Path:
        return pdf_path.with_suffix(pdf_path.suffix + ".metadata.json")

    def move_to(
        self,
        source: Path,
        *,
        kind: FolderKind,
        job_id: str,
        file_name: str,
    ) -> Path:
        self.ensure()
        targets = {
            "inbox": self.settings.resolved_inbox_dir,
            "processing": self.settings.resolved_processing_dir,
            "completed": self.settings.resolved_completed_dir,
            "failed": self.settings.resolved_failed_dir,
        }
        dest_dir = targets[kind]
        dest = dest_dir / self.staging_name(job_id, file_name)
        if source.resolve() == dest.resolve():
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        shutil.move(str(source), str(dest))
        logger.info("Moved %s → %s (%s)", source.name, dest, kind)
        return dest

    def save_ocr_file(self, job_id: str, pages: dict[int, str]) -> Path:
        self.ensure()
        path = self.ocr_path(job_id)
        payload = {
            "job_id": job_id,
            "pages": {str(k): v for k, v in sorted(pages.items())},
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        return path

    def load_ocr_file(self, job_id: str) -> dict[int, str] | None:
        path = self.ocr_path(job_id)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        pages = data.get("pages") or {}
        return {int(k): str(v) for k, v in pages.items()}

    def delete_ocr_file(self, job_id: str) -> None:
        path = self.ocr_path(job_id)
        path.unlink(missing_ok=True)
        path.with_suffix(".tmp").unlink(missing_ok=True)

    def write_metadata_sidecar(self, pdf_path: Path, metadata: dict[str, Any]) -> Path:
        side = self.metadata_sidecar_path(pdf_path)
        side.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        return side

    def list_inbox_pdfs(self) -> list[Path]:
        self.ensure()
        return sorted(
            p
            for p in self.settings.resolved_inbox_dir.glob("*.pdf")
            if p.is_file() and not p.name.startswith(".")
        )

    def detect_kind(self, pdf_path: Path | None) -> FolderKind | None:
        if not pdf_path:
            return None
        try:
            resolved = Path(pdf_path).resolve()
        except OSError:
            return None
        mapping = (
            ("inbox", self.settings.resolved_inbox_dir),
            ("processing", self.settings.resolved_processing_dir),
            ("completed", self.settings.resolved_completed_dir),
            ("failed", self.settings.resolved_failed_dir),
        )
        for kind, folder in mapping:
            try:
                if str(resolved).startswith(str(folder.resolve())):
                    return kind  # type: ignore[return-value]
            except OSError:
                continue
        return None

    @staticmethod
    def parse_job_id_from_name(name: str) -> str | None:
        """Files saved as `{job_id}__original.pdf`."""
        if "__" not in name:
            return None
        prefix = name.split("__", 1)[0]
        if len(prefix) >= 8:
            return prefix
        return None
