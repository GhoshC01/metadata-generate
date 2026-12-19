"""Hybrid semantic + exact-match + layout-aware retrieval."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from app.config import Settings, get_settings
from app.services.embedding_service import EmbeddingIndex, EmbeddingService, TextChunk
from app.utils.text import normalize_text

# Field-specific multilingual queries (no hardcoded department/category values).
FIELD_QUERIES: dict[str, list[str]] = {
    "department": [
        "Which functional department is responsible for this administrative file?",
        "संबंधित विभाग विभागाने दिलेली टिपणी कार्यालय शाखा विभाग का नाम",
        "File owning office department branch section letterhead",
    ],
    "sub_department": [
        "Which subordinate unit branch or section owns this case?",
        "उपविभाग फाईल बॅकर शाखा अनुभाग उप विभाग",
        "File backer branch section sub department",
    ],
    "file_no": [
        "Original official file number File No नस्ती क्रमांक फाईल क्रमांक",
        "Administrative file number on the file cover",
    ],
    "year": [
        "File cover financial year वर्ष सन financial period year of file opening",
        "Document year or financial year For year सन",
    ],
    "subject": [
        "Main file subject purpose and action sought विषय अर्ज प्रस्ताव आदेश मान्यता",
        "Primary purpose of the complete administrative document",
    ],
    "purpose": [
        "Administrative purpose decision sought approval request proposal",
        "प्रशासकीय उद्देश प्रस्तावित बदल निर्णय",
    ],
    "keywords": [
        "Key subjects assets locations and actions central to the proposal",
        "मुख्य विषय प्रस्तावित बदल स्थान निर्णय",
    ],
    "category": [
        "Short category describing the main document purpose",
        "दस्तऐवजाचा मुख्य प्रकार श्रेणी",
    ],
    "record_no": [
        "Official record number Record No अभिलेख क्रमांक नोंद क्रमांक",
        "Record register number distinct from file number",
    ],
}

LABEL_PATTERNS: dict[str, str] = {
    "department": r"विभाग(?!ाच्या)|शाखा|department\b|\bbranch\b|\bsection of\b|कार्यालय",
    "subject": r"विषय|subject\b|proposed\s+(?:change|modification)|प्रस्ताव|आदेश",
    "file_no": r"file\s*(?:no|number)|फा[इई]ल\s*क्र(?:मांक)?|नस्ती\s*क्र(?:मांक)?",
    "record_no": r"record\s*(?:no|number)|नोंद\s*क्र(?:मांक)?|अभिलेख\s*क्र(?:मांक)?",
    "year": r"(?:\bfor|\byear|वर्ष|सन)\b",
}


@dataclass
class EvidencePack:
    field: str
    snippets: list[tuple[int, str]]

    def as_prompt_block(self, max_bytes: int) -> str:
        lines: list[str] = []
        seen: set[str] = set()
        used = 0
        for page_no, text in self.snippets:
            key = normalize_text(text)
            if key in seen:
                continue
            seen.add(key)
            line = f"[p{page_no}] {text}"
            encoded = len(line.encode("utf-8"))
            if used + encoded > max_bytes:
                continue
            lines.append(line)
            used += encoded + 1
        return "\n".join(lines)


class RetrievalService:
    def __init__(
        self,
        settings: Settings | None = None,
        embedding_service: EmbeddingService | None = None,
    ):
        self.settings = settings or get_settings()
        self.embedding_service = embedding_service or EmbeddingService(self.settings)

    def build_evidence(
        self,
        pages: dict[int, str],
        index: EmbeddingIndex,
    ) -> dict[str, EvidencePack]:
        query_map: list[tuple[str, str]] = []
        for field, queries in FIELD_QUERIES.items():
            for q in queries:
                query_map.append((field, q))

        query_vecs = self.embedding_service.embed_texts([q for _, q in query_map])
        hits_per_query = index.search(query_vecs, top_k=self.settings.top_k)

        field_hits: dict[str, list[tuple[TextChunk, float]]] = {f: [] for f in FIELD_QUERIES}
        for (field, _), hits in zip(query_map, hits_per_query):
            field_hits[field].extend(hits)

        packs: dict[str, EvidencePack] = {}
        for field, hits in field_hits.items():
            semantic = self._diversify(hits)
            label_hits = self._label_windows(pages, LABEL_PATTERNS.get(field, ""))
            head = self._document_head(pages)
            # Cover later pages too: take a mid and late sample for long docs.
            spread = self._spread_samples(pages, field)
            combined = self._merge_snippets(head + semantic + label_hits + spread)
            packs[field] = EvidencePack(field=field, snippets=combined)
        return packs

    def _diversify(self, hits: list[tuple[TextChunk, float]]) -> list[tuple[int, str]]:
        chosen: list[tuple[int, str]] = []
        seen_pages: set[int] = set()
        seen_norms: set[str] = set()
        for chunk, _score in sorted(hits, key=lambda x: -x[1]):
            key = normalize_text(chunk.text)
            if key in seen_norms:
                continue
            # Prefer page diversity but allow a second hit from busy pages later.
            if chunk.page_no in seen_pages and len(chosen) < self.settings.top_k:
                # allow if score gap is large enough via uniqueness only
                pass
            elif chunk.page_no in seen_pages:
                continue
            chosen.append((chunk.page_no, chunk.text))
            seen_pages.add(chunk.page_no)
            seen_norms.add(key)
            if len(chosen) >= self.settings.top_k:
                break
        return chosen

    def _label_windows(self, pages: dict[int, str], pattern: str) -> list[tuple[int, str]]:
        if not pattern:
            return []
        found: list[tuple[int, str]] = []
        for page_no, text in sorted(pages.items()):
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                start = max(0, match.start() - 55)
                end = min(len(text), match.end() + 120)
                found.append((page_no, text[start:end].strip()))
                break
        return found[:12]

    def _document_head(self, pages: dict[int, str]) -> list[tuple[int, str]]:
        if 1 not in pages:
            return []
        return [(1, pages[1][:400])]

    def _spread_samples(self, pages: dict[int, str], field: str) -> list[tuple[int, str]]:
        """Ensure later pages are considered for long documents."""
        if len(pages) <= 3:
            return []
        keys = sorted(pages)
        picks = {keys[len(keys) // 2], keys[-1]}
        if field in {"file_no", "record_no", "year", "department"}:
            picks.add(keys[0])
        out: list[tuple[int, str]] = []
        for n in sorted(picks):
            out.append((n, pages[n][:350]))
        return out

    @staticmethod
    def _merge_snippets(items: list[tuple[int, str]]) -> list[tuple[int, str]]:
        merged: list[tuple[int, str]] = []
        seen: set[str] = set()
        for page_no, text in items:
            key = normalize_text(text)
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append((page_no, text))
        return merged

    def pack_for_llm(self, packs: dict[str, EvidencePack], *fields: str) -> str:
        blocks = []
        for field in fields:
            pack = packs.get(field)
            if not pack:
                continue
            block = pack.as_prompt_block(self.settings.max_evidence_bytes // max(len(fields), 1))
            if block:
                blocks.append(f"### {field}\n{block}")
        return "\n\n".join(blocks)
