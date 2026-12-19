"""Text normalization helpers."""

from __future__ import annotations

import re
import unicodedata

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def normalize_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def normalize_marathi_digits(value: str) -> str:
    return value.translate(_DEVANAGARI_DIGITS)


def collapse_whitespace(value: str) -> str:
    return " ".join(value.split())


def looks_like_repetition_loop(text: str, *, min_len: int = 80) -> bool:
    """Detect OCR generation loops (same n-gram repeated many times)."""
    if len(text) < min_len:
        return False
    compact = re.sub(r"\s+", "", text)
    if len(compact) < min_len:
        return False
    for ngram in (4, 8, 12, 20):
        if len(compact) < ngram * 6:
            continue
        # Sample a few candidate n-grams from the first third of the text.
        for offset in (0, ngram, ngram * 2):
            if offset + ngram > len(compact):
                break
            chunk = compact[offset : offset + ngram]
            if not chunk.strip():
                continue
            repeats = compact.count(chunk)
            if repeats >= 8 and (repeats * ngram) / len(compact) > 0.45:
                return True
    return False


def is_likely_truncated(text: str) -> bool:
    stripped = text.rstrip()
    if len(stripped) < 40:
        return False
    if stripped.endswith(("...", "…", "-", "—", ",")):
        return True
    # Ends mid-Devanagari word without terminal punctuation
    if re.search(r"[\u0900-\u097F]{3,}$", stripped) and not re.search(
        r"[।.!?:;]$", stripped
    ):
        # Only flag when the page has lots of content already
        return len(stripped) > 1200 and stripped.count(" ") < 3
    return False
