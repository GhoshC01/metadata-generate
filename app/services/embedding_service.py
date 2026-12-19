"""Embedding generation via Ollama bge-m3 with optional FAISS index."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

import numpy as np

from app.config import Settings, get_settings
from app.services.ollama_service import OllamaService

logger = logging.getLogger(__name__)


@dataclass
class TextChunk:
    chunk_id: int
    page_no: int
    text: str


class EmbeddingIndex:
    """In-memory cosine similarity index with optional FAISS acceleration."""

    def __init__(self, vectors: np.ndarray, chunks: list[TextChunk]):
        if vectors.ndim != 2 or len(vectors) != len(chunks):
            raise ValueError("Vector/chunk length mismatch")
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if np.any(norms == 0):
            raise ValueError("Zero embedding returned")
        self.vectors = (vectors / norms).astype(np.float32)
        self.chunks = chunks
        self._faiss_index = None
        try:
            import faiss  # type: ignore

            index = faiss.IndexFlatIP(self.vectors.shape[1])
            index.add(self.vectors)
            self._faiss_index = index
        except Exception:  # noqa: BLE001
            logger.debug("FAISS unavailable; using NumPy cosine search")

    def search(self, query_vectors: np.ndarray, top_k: int) -> list[list[tuple[TextChunk, float]]]:
        norms = np.linalg.norm(query_vectors, axis=1, keepdims=True)
        q = (query_vectors / np.maximum(norms, 1e-12)).astype(np.float32)
        results: list[list[tuple[TextChunk, float]]] = []
        k = min(top_k, len(self.chunks))
        if self._faiss_index is not None:
            scores, indices = self._faiss_index.search(q, k)
            for row_scores, row_idx in zip(scores, indices):
                hits = []
                for score, idx in zip(row_scores, row_idx):
                    if idx < 0:
                        continue
                    hits.append((self.chunks[int(idx)], float(score)))
                results.append(hits)
            return results

        scores = q @ self.vectors.T
        for row in scores:
            idx = np.argsort(-row)[:k]
            results.append([(self.chunks[int(i)], float(row[int(i)])) for i in idx])
        return results


class EmbeddingService:
    def __init__(
        self,
        settings: Settings | None = None,
        ollama: OllamaService | None = None,
    ):
        self.settings = settings or get_settings()
        self.ollama = ollama or OllamaService(self.settings)
        self._cache: dict[tuple[str, str, str], np.ndarray] = {}

    def chunk_pages(self, pages: dict[int, str]) -> list[TextChunk]:
        size = self.settings.chunk_size
        overlap = min(self.settings.chunk_overlap, max(size - 1, 0))
        chunks: list[TextChunk] = []
        chunk_id = 0
        for page_no in sorted(pages):
            text = pages[page_no]
            if not text or not text.strip():
                continue
            start = 0
            length = len(text)
            while start < length:
                end = min(length, start + size)
                if end < length:
                    # Prefer breaking on newline/whitespace
                    window = text[start:end]
                    br = window.rfind("\n")
                    if br < size * 0.4:
                        br = window.rfind(" ")
                    if br > size * 0.4:
                        end = start + br + 1
                piece = text[start:end].strip()
                if piece:
                    chunks.append(TextChunk(chunk_id=chunk_id, page_no=page_no, text=piece))
                    chunk_id += 1
                if end >= length:
                    break
                start = max(end - overlap, start + 1)
        return chunks

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        model = self.settings.embedding_model
        base = self.settings.ollama_base_url
        ids = [
            (base, model, hashlib.sha256(t.encode("utf-8")).hexdigest()) for t in texts
        ]
        missing = {key: text for key, text in zip(ids, texts) if key not in self._cache}
        keys = list(missing)
        batch_size = self.settings.embed_batch_size
        for start in range(0, len(keys), batch_size):
            batch_keys = keys[start : start + batch_size]
            batch_texts = [missing[k] for k in batch_keys]
            vectors = np.asarray(
                self.ollama.embed(batch_texts, truncate=True),
                dtype=np.float32,
            )
            if vectors.ndim != 2 or len(vectors) != len(batch_keys) or not np.isfinite(vectors).all():
                raise ValueError("Bad embedding batch")
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            if np.any(norms == 0):
                raise ValueError("Zero embedding returned")
            for key, vec in zip(batch_keys, vectors / norms):
                self._cache[key] = vec
            logger.info("Embedded %s / %s", start + len(batch_keys), len(keys))
        return np.stack([self._cache[k] for k in ids]).astype(np.float32)

    def build_index(self, pages: dict[int, str]) -> tuple[EmbeddingIndex, list[TextChunk]]:
        chunks = self.chunk_pages(pages)
        if not chunks:
            raise ValueError("No OCR text available for embedding")
        vectors = self.embed_texts([c.text for c in chunks])
        return EmbeddingIndex(vectors, chunks), chunks

    def clear_cache(self) -> None:
        self._cache.clear()
