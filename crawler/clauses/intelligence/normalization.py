"""Text normalization and canonical clause mapping (requirement 3).

``normalize_text`` produces a stable, comparable form of clause text (de-hyphenated
across line/page breaks, lowercased, whitespace-collapsed). ``ClauseNormalizer``
maps a *phrase* to its canonical :class:`ClauseType` via the configured synonyms,
so different wordings ("late payment fee", "delay charges", "penal charges") all
resolve to one canonical type (``PENAL_INTEREST``).
"""

from __future__ import annotations

import re

from .config import load_clause_rules
from .taxonomy import ClauseType

_SOFT_HYPHEN = "­"
_HYPHEN_BREAK = re.compile(r"(?<=\w)-\s*\n\s*(?=\w)")
_WS = re.compile(r"\s+")


def normalize_text(text: str | None) -> str:
    """Return a normalized, comparable form of *text*."""
    if not text:
        return ""
    text = text.replace(_SOFT_HYPHEN, "")
    text = _HYPHEN_BREAK.sub("", text)          # join "pre-\npayment" → "prepayment"
    text = _WS.sub(" ", text)
    return text.strip().lower()


class ClauseNormalizer:
    """Maps phrases to canonical clause types using the configured synonyms."""

    def __init__(self, rules_path: str | None = None) -> None:
        # Longest synonyms first so the most specific wording wins.
        index: list[tuple[str, ClauseType]] = []
        for rule in load_clause_rules(rules_path):
            for synonym in rule.synonyms:
                index.append((synonym, rule.clause_type))
        index.sort(key=lambda pair: len(pair[0]), reverse=True)
        self._index = index

    def canonical_for(self, phrase: str | None) -> ClauseType:
        """Return the canonical type whose synonym appears in *phrase* (else UNKNOWN)."""
        norm = normalize_text(phrase)
        if not norm:
            return ClauseType.UNKNOWN
        for synonym, clause_type in self._index:
            if re.search(rf"\b{re.escape(synonym)}\b", norm):
                return clause_type
        return ClauseType.UNKNOWN
