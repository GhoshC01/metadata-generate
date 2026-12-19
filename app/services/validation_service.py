"""Validate LLM metadata against original OCR evidence."""

from __future__ import annotations

import re
from typing import Any

from app.schemas.metadata import FieldReviewFlags, MetadataRecord
from app.utils.text import normalize_marathi_digits, normalize_text


class ValidationService:
    def validate_record(
        self,
        record: MetadataRecord,
        *,
        pages: dict[int, str],
        evidence_text: str,
        identifier_candidates: dict[str, list[str]],
    ) -> tuple[MetadataRecord, FieldReviewFlags]:
        flags = FieldReviewFlags()
        corpus = normalize_marathi_digits("\n".join(pages.values()) + "\n" + evidence_text)
        corpus_norm = normalize_text(corpus)

        # Department / sub-department must be grounded in OCR (fuzzy containment).
        if record.department_name and not self._supported(record.department_name, corpus_norm):
            flags.weak_department_evidence = True
            flags.notes.append("Department Name not found in OCR evidence")
            record.department_name = None
            record.sub_department_name = None

        if record.sub_department_name:
            if not record.department_name or not self._supported(
                record.sub_department_name, corpus_norm
            ):
                flags.notes.append("Sub Department Name unsupported")
                record.sub_department_name = None

        # Official identifiers: prefer deterministic candidates; never invent.
        file_candidates = identifier_candidates.get("file_no", [])
        record_candidates = identifier_candidates.get("record_no", [])
        year_candidates = identifier_candidates.get("year", [])

        if len(file_candidates) > 1:
            flags.conflicting_file_numbers = True
            flags.notes.append(f"Conflicting File No candidates: {file_candidates}")
            if record.file_no and normalize_text(record.file_no) not in {
                normalize_text(c) for c in file_candidates
            }:
                record.file_no = None
            elif not record.file_no:
                record.file_no = None
            # Keep value only if uniquely matching after normalization collision
            if len({normalize_text(c) for c in file_candidates}) > 1:
                record.file_no = None
            else:
                record.file_no = file_candidates[0]
        elif len(file_candidates) == 1:
            record.file_no = file_candidates[0]
        elif record.file_no and not self._id_supported(record.file_no, corpus):
            record.file_no = None

        if len(record_candidates) > 1:
            flags.notes.append(f"Conflicting RECORD NO candidates: {record_candidates}")
            record.record_no = None
        elif len(record_candidates) == 1:
            record.record_no = record_candidates[0]
        elif record.record_no and not self._id_supported(record.record_no, corpus):
            record.record_no = None

        if len(year_candidates) > 1:
            flags.conflicting_years = True
            # Prefer financial-year style if present
            fy = [y for y in year_candidates if "-" in y]
            record.year = fy[0] if len(fy) == 1 else (year_candidates[0] if len(year_candidates) == 1 else None)
            if record.year is None:
                flags.notes.append(f"Conflicting Year candidates: {year_candidates}")
        elif len(year_candidates) == 1:
            record.year = year_candidates[0]
        elif record.year and not self._year_supported(record.year, corpus):
            record.year = None

        if record.category_name and len(record.category_name) > 80:
            record.category_name = record.category_name[:80].rstrip()
            flags.weak_category_evidence = True

        # Deduplicate keywords
        record.keyword = self._dedupe_keywords(record.keyword, limit=5)
        record.additional_key_words = self._dedupe_keywords(
            record.additional_key_words,
            limit=10,
            exclude=record.keyword,
        )

        # Page No must be total pages
        if record.page_no is None:
            record.page_no = len(pages)

        blank_pages = [
            n
            for n, t in pages.items()
            if not t or t.strip() in {"", "[blank or unreadable]"}
        ]
        flags.unreadable_pages = blank_pages
        return record, flags

    @staticmethod
    def _supported(value: str, corpus_norm: str) -> bool:
        needle = normalize_text(value)
        if not needle:
            return False
        if needle in corpus_norm:
            return True
        # Allow minor punctuation/whitespace differences already normalized.
        compact_corpus = re.sub(r"[\s\-_/.,|]+", "", corpus_norm)
        compact_value = re.sub(r"[\s\-_/.,|]+", "", needle)
        return len(compact_value) >= 3 and compact_value in compact_corpus

    @staticmethod
    def _id_supported(value: str, corpus: str) -> bool:
        needle = normalize_marathi_digits(value).strip()
        corpus_n = normalize_marathi_digits(corpus)
        if needle in corpus_n:
            return True
        compact = re.sub(r"[\s]", "", needle)
        return bool(compact) and compact in re.sub(r"[\s]", "", corpus_n)

    @staticmethod
    def _year_supported(value: str, corpus: str) -> bool:
        corpus_n = normalize_marathi_digits(corpus)
        value_n = normalize_marathi_digits(value)
        if value_n in corpus_n:
            return True
        m = re.match(r"^(19|20)\d{2}\s*[-–/]\s*(\d{2}|\d{4})$", value_n)
        if not m:
            return bool(re.search(re.escape(value_n[:4]), corpus_n))
        return value_n[:4] in corpus_n

    @staticmethod
    def _dedupe_keywords(
        value: str | None,
        *,
        limit: int,
        exclude: str | None = None,
    ) -> str | None:
        if not value:
            return None
        excluded = {
            normalize_text(p) for p in (exclude or "").split(",") if p.strip()
        }
        out: list[str] = []
        seen: set[str] = set()
        for part in value.split(","):
            item = " ".join(part.split()).strip()
            key = normalize_text(item)
            if not item or key in seen or key in excluded:
                continue
            seen.add(key)
            out.append(item)
            if len(out) >= limit:
                break
        return ", ".join(out) if out else None

    def extract_identifier_candidates(self, pages: dict[int, str]) -> dict[str, list[str]]:
        """Deterministic File No / Record No / Year extraction across all pages."""
        file_nos: set[str] = set()
        record_nos: set[str] = set()
        years: set[str] = set()

        file_label = r"file\s*(?:no|number)|फा[इई]ल\s*क्र(?:मांक)?|नस्ती\s*क्र(?:मांक)?"
        record_label = r"record\s*(?:no|number)|नोंद\s*क्र(?:मांक)?|अभिलेख\s*क्र(?:मांक)?"

        for text in pages.values():
            normalized = normalize_marathi_digits(text)
            for line in normalized.splitlines():
                for label, bucket in ((file_label, file_nos), (record_label, record_nos)):
                    match = re.search(
                        rf"(?<!\w)(?:{label})[. :\t#-]+([A-Za-z0-9][A-Za-z0-9._/-]{{1,70}})"
                        rf"(?=\s*(?:$|for\b|year\b|date\b|\|))",
                        line,
                        flags=re.IGNORECASE,
                    )
                    if match and re.search(r"\d{2}", match.group(1)):
                        bucket.add(match.group(1).strip("."))

                year_match = re.search(
                    r"(?:\bfor|\byear|वर्ष|सन)[. :\t-]+((?:19|20)\d{2})"
                    r"(?:\s*[-–/]\s*(\d{4}|\d{2}))?(?!\d)",
                    line,
                    flags=re.IGNORECASE,
                )
                if year_match:
                    y = int(year_match.group(1))
                    second = year_match.group(2)
                    if second and str(y + 1).endswith(second):
                        years.add(f"{y}-{y + 1}")
                    elif not second and re.fullmatch(r"[\s.]*", line[year_match.end() :]):
                        years.add(str(y))

        # Prefer FY over bare year when both exist for same start year.
        for y in list(years):
            if "-" in y:
                years.discard(y[:4])

        return {
            "file_no": sorted(file_nos),
            "record_no": sorted(record_nos),
            "year": sorted(years),
        }
