"""Configurable OCR: Tesseract (CPU) and Chitrapathak-2 (GPU)."""

from __future__ import annotations

import logging
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Literal

import pymupdf

from app.config import Settings, get_settings
from app.services.pdf_service import PageInfo, PDFService
from app.utils.text import is_likely_truncated, looks_like_repetition_loop

logger = logging.getLogger(__name__)

OCREngineName = Literal["tesseract", "chitrapathak"]


def gpu_available() -> bool:
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        return False


class OCRService:
    """Singleton-friendly OCR facade. Heavy GPU model loads once."""

    _gpu_lock = threading.Lock()
    _processor = None
    _model = None
    _model_name: str | None = None

    def __init__(self, settings: Settings | None = None, pdf_service: PDFService | None = None):
        self.settings = settings or get_settings()
        self.pdf_service = pdf_service or PDFService(self.settings)
        self._engine = self.resolve_engine()

    @property
    def engine(self) -> OCREngineName:
        return self._engine

    def resolve_engine(self) -> OCREngineName:
        configured = self.settings.ocr_engine
        if configured == "tesseract":
            return "tesseract"
        if configured == "chitrapathak":
            if not gpu_available():
                logger.warning("Chitrapathak requested but CUDA unavailable; using Tesseract")
                return "tesseract"
            return "chitrapathak"
        # auto
        return "chitrapathak" if gpu_available() else "tesseract"

    def extract_page(
        self,
        page: pymupdf.Page,
        info: PageInfo,
        *,
        temp_dir: Path | None = None,
    ) -> tuple[str, str, bool]:
        """
        Return (text, page_type, is_blank).
        Uses digital text when reliable; OCR for scanned/mixed pages.
        """
        page_type = info.page_type
        if page_type == "blank":
            return "", "blank", True

        if page_type == "digital" and info.digital_text:
            return info.digital_text, "digital", False

        text = ""
        last_error: Exception | None = None
        for attempt in range(1, self.settings.ocr_max_retries + 1):
            try:
                if self._engine == "chitrapathak":
                    text = self._ocr_chitrapathak(page)
                else:
                    text = self._ocr_tesseract(page, temp_dir=temp_dir)
                text = (text or "").strip()
                if looks_like_repetition_loop(text):
                    logger.warning(
                        "OCR repetition loop on page %s attempt %s", info.page_no, attempt
                    )
                    text = self._trim_repetition(text)
                if is_likely_truncated(text) and attempt < self.settings.ocr_max_retries:
                    raise RuntimeError("Truncated OCR output")
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning(
                    "OCR failed page %s attempt %s: %s", info.page_no, attempt, exc
                )
                text = ""

        if not text and info.digital_text:
            text = info.digital_text
            page_type = "mixed"

        if not text:
            if last_error:
                logger.error("Unreadable page %s: %s", info.page_no, last_error)
            return "", "unreadable", True

        # Mixed: prefer OCR when digital text is short, else combine carefully.
        if info.page_type == "mixed" and info.digital_text and text != info.digital_text:
            if len(info.digital_text) >= self.settings.ocr_min_digital_chars:
                # Keep digital body; append OCR only if it adds new content.
                if info.digital_text not in text and text not in info.digital_text:
                    text = f"{info.digital_text}\n{text}"
                else:
                    text = info.digital_text if len(info.digital_text) >= len(text) else text

        is_blank = len(text.strip()) < 3
        return text, ("blank" if is_blank else page_type), is_blank

    def _ocr_tesseract(self, page: pymupdf.Page, *, temp_dir: Path | None = None) -> str:
        png = self.pdf_service.render_page_png(page, grayscale=True)
        png = self._preprocess_png(png)
        with tempfile.NamedTemporaryFile(
            suffix=".png", dir=temp_dir or self.settings.resolved_temp_dir, delete=True
        ) as tmp:
            tmp.write(png)
            tmp.flush()
            result = subprocess.run(
                [
                    "tesseract",
                    tmp.name,
                    "stdout",
                    "-l",
                    self.settings.ocr_languages,
                    "--psm",
                    "6",
                ],
                capture_output=True,
                timeout=self.settings.ocr_page_timeout,
                check=False,
            )
        if result.returncode != 0:
            stderr = (result.stderr or b"").decode(errors="replace")[:300]
            raise RuntimeError(f"Tesseract failed: {stderr}")
        return result.stdout.decode("utf-8", errors="replace").strip()

    def _ocr_chitrapathak(self, page: pymupdf.Page) -> str:
        processor, model = self._load_chitrapathak()
        import torch
        from PIL import Image

        # Color render at moderate DPI for handwriting fidelity.
        png = self.pdf_service.render_page_png(page, dpi=min(self.settings.ocr_dpi, 220), grayscale=False)
        png = self._preprocess_png(png, aggressive=False)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=True) as tmp:
            tmp.write(png)
            tmp.flush()
            image = Image.open(tmp.name).convert("RGB")

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": image},
                    {
                        "type": "text",
                        "text": (
                            "Transcribe all visible text exactly in its original script. "
                            "Preserve Marathi/Hindi Devanagari characters. "
                            "Do not translate. Do not invent missing text."
                        ),
                    },
                ],
            }
        ]
        prompt = processor.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = processor(text=[prompt], images=[image], return_tensors="pt").to(model.device)
        with self._gpu_lock:
            with torch.inference_mode():
                ids = model.generate(
                    **inputs,
                    max_new_tokens=2048,
                    do_sample=False,
                    no_repeat_ngram_size=8,
                )
            text = processor.decode(
                ids[0, inputs.input_ids.shape[1] :],
                skip_special_tokens=True,
                clean_up_tokenization_spaces=False,
            ).strip()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        return text

    def _load_chitrapathak(self):
        if OCRService._processor is not None and OCRService._model is not None:
            return OCRService._processor, OCRService._model
        with OCRService._gpu_lock:
            if OCRService._processor is not None and OCRService._model is not None:
                return OCRService._processor, OCRService._model
            if not gpu_available():
                raise RuntimeError("CUDA required for Chitrapathak OCR")
            import torch
            from transformers import AutoModelForImageTextToText, AutoProcessor

            name = self.settings.ocr_model
            logger.info("Loading OCR model once: %s", name)
            processor = AutoProcessor.from_pretrained(name)
            model = AutoModelForImageTextToText.from_pretrained(
                name,
                dtype=torch.float16,
                device_map={"": 0},
                attn_implementation="sdpa",
            ).eval()
            OCRService._processor = processor
            OCRService._model = model
            OCRService._model_name = name
            return processor, model

    @staticmethod
    def _preprocess_png(png_bytes: bytes, *, aggressive: bool = False) -> bytes:
        """Light OpenCV preprocessing; avoid aggressive thresholding on handwriting."""
        try:
            import cv2
            import numpy as np
        except Exception:  # noqa: BLE001
            return png_bytes

        arr = np.frombuffer(png_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
        if img is None:
            return png_bytes
        if len(img.shape) == 3 and img.shape[2] == 4:
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        if len(img.shape) == 3:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        else:
            gray = img
        # Mild denoise + contrast; keep strokes for handwriting.
        denoised = cv2.fastNlMeansDenoising(gray, None, 7, 7, 21)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(denoised)
        if aggressive:
            enhanced = cv2.adaptiveThreshold(
                enhanced, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11
            )
        ok, encoded = cv2.imencode(".png", enhanced)
        return encoded.tobytes() if ok else png_bytes

    @staticmethod
    def _trim_repetition(text: str) -> str:
        lines = text.splitlines()
        if not lines:
            return text
        cleaned: list[str] = []
        prev = None
        streak = 0
        for line in lines:
            key = line.strip()
            if key and key == prev:
                streak += 1
                if streak >= 3:
                    continue
            else:
                streak = 0
            cleaned.append(line)
            prev = key or prev
        return "\n".join(cleaned).strip()
