from __future__ import annotations

import re

# Unicode block ranges for scripts common in Indian financial documents.
# Each pattern matches characters belonging to one script.
_SCRIPT_LANGS: list[tuple[str, re.Pattern[str]]] = [
    ("hi", re.compile(r"[ऀ-ॿ]")),  # Devanagari → Hindi/Marathi/Nepali
    ("bn", re.compile(r"[ঀ-৿]")),  # Bengali
    ("gu", re.compile(r"[઀-૿]")),  # Gujarati
    ("pa", re.compile(r"[਀-੿]")),  # Gurmukhi → Punjabi
    ("kn", re.compile(r"[ಀ-೿]")),  # Kannada
    ("ml", re.compile(r"[ഀ-ൿ]")),  # Malayalam
    ("ta", re.compile(r"[஀-௿]")),  # Tamil
    ("te", re.compile(r"[ఀ-౿]")),  # Telugu
]

# Minimum fraction of non-whitespace characters that must match a script before
# we call the language.  Set deliberately high to avoid false positives on pages
# that contain a handful of stray Unicode characters.
_MIN_SCRIPT_RATIO = 0.15


def detect_language(text: str | None, *, sample_size: int = 3000) -> str:
    """Return an ISO 639-1 language code for *text*.

    Detection strategy (in priority order):
    1. ``langdetect`` library — handles mixed/short text well when installed.
    2. Unicode script-ratio heuristic — counts characters in each Indian script
       block; if any exceeds :data:`_MIN_SCRIPT_RATIO` of non-whitespace chars
       in the sample, that language is returned.
    3. Default: ``'en'``.

    The *sample_size* parameter limits processing to the first N characters so
    this function remains O(1) with respect to document size.
    """
    if not text or not text.strip():
        return "en"

    # --- strategy 1: langdetect ------------------------------------------
    try:
        from langdetect import detect as _ld
        from langdetect.lang_detect_exception import LangDetectException  # type: ignore[import-untyped]

        try:
            result = _ld(text[:sample_size])
            return result or "en"
        except LangDetectException:
            pass
    except ImportError:
        pass

    # --- strategy 2: script-ratio heuristic ------------------------------
    sample = text[:sample_size]
    non_ws = sum(1 for c in sample if not c.isspace())
    if not non_ws:
        return "en"

    best_lang = "en"
    best_ratio = _MIN_SCRIPT_RATIO

    for lang_code, pattern in _SCRIPT_LANGS:
        ratio = len(pattern.findall(sample)) / non_ws
        if ratio > best_ratio:
            best_ratio = ratio
            best_lang = lang_code

    return best_lang
