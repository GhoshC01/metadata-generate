"""Primary document language detection."""

from __future__ import annotations

import re
from collections import Counter

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_LATIN = re.compile(r"[A-Za-z]")

# Lightweight Marathi vs Hindi cues in Devanagari text.
_MARATHI_CUES = (
    "आहे",
    "त्या",
    "साठी",
    "करण्यात",
    "विभाग",
    "विषय",
    "अर्ज",
    "आदेश",
    "महाराष्ट्र",
    "कार्यालय",
    "फाईल",
    "नस्ती",
)
_HINDI_CUES = (
    "है",
    "के",
    "में",
    "की",
    "और",
    "यह",
    "इस",
    "विभाग",
    "विषय",
    "आवेदन",
    "आदेश",
)


def detect_primary_language(pages: dict[int, str]) -> str:
    """Return 'marathi', 'hindi', or 'english'."""
    sample_pages = sorted(pages)[:8] + sorted(pages)[-2:]
    text = "\n".join(pages[n] for n in sample_pages if n in pages)
    if not text.strip():
        return "english"

    dev_chars = len(_DEVANAGARI.findall(text))
    lat_chars = len(_LATIN.findall(text))
    total = max(dev_chars + lat_chars, 1)

    if lat_chars / total > 0.72 and dev_chars < 40:
        return "english"

    scores = Counter()
    for cue in _MARATHI_CUES:
        scores["marathi"] += text.count(cue)
    for cue in _HINDI_CUES:
        scores["hindi"] += text.count(cue)

    if scores["marathi"] >= scores["hindi"] and scores["marathi"] > 0:
        return "marathi"
    if scores["hindi"] > scores["marathi"]:
        return "hindi"
    # Default Devanagari government docs in this deployment lean Marathi.
    return "marathi" if dev_chars >= lat_chars else "english"


def output_language_instruction(language: str) -> str:
    if language == "marathi":
        return (
            "Marathi in Devanagari script. Do not transliterate into Latin script. "
            "Do not translate into English unless the source term is already English."
        )
    if language == "hindi":
        return (
            "Hindi in Devanagari script. Do not transliterate into Latin script. "
            "Do not translate into English unless the source term is already English."
        )
    return "English. Keep official identifiers exactly as printed."
