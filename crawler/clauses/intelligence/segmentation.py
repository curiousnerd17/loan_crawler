"""Structural clause segmentation (requirement 1).

Splits source lines into logical clauses, handling numbered/nested clauses,
parenthesised sub-clauses, bullet lists, headings, annexures, schedules, wrapped
paragraphs and clauses that continue across pages. It is deliberately
*conservative*: a new clause begins only on a clear marker or heading, so clauses
are never split mid-sentence.
"""

from __future__ import annotations

import re

from .interfaces import ClauseSegment, ClauseSegmenter, SourceLine

# A numbered marker: "3.", "3.2", "3.2.1)" — each component 1–3 digits (rejects years).
_NUMBERED = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3}){0,4})[.)]\s+(.*\S)?", re.DOTALL)
# A parenthesised lettered/roman sub-clause: "(a)", "a)", "(iv)".
_SUB = re.compile(r"^\s*\(?([a-z]{1,4})\)\s+(.*\S)?", re.IGNORECASE | re.DOTALL)
# A bullet — treated as a continuation of the enclosing clause, not a new clause.
_BULLET = re.compile(r"^\s*[•●▪‣⁃•·*\-]\s+")
# Section headings that open a new structural region.
_SECTION = re.compile(
    r"^\s*(annexure|schedule|appendix|part|section|article|chapter|exhibit)\b",
    re.IGNORECASE,
)
_ROMAN = re.compile(r"^(x{0,3})(ix|iv|v?i{0,3})$", re.IGNORECASE)


class _Builder:
    __slots__ = ("segment_id", "heading", "marker", "path", "depth", "_parts", "_pages")

    def __init__(self, segment_id, heading, marker, path, depth):
        self.segment_id = segment_id
        self.heading = heading
        self.marker = marker
        self.path = path
        self.depth = depth
        self._parts: list[str] = []
        self._pages: list[int] = []

    def add_text(self, text: str) -> None:
        if text:
            self._parts.append(text.strip())

    def add_page(self, page: int) -> None:
        if page is not None and page not in self._pages:
            self._pages.append(page)

    @property
    def text(self) -> str:
        return " ".join(p for p in self._parts if p).strip()

    def build(self) -> ClauseSegment:
        return ClauseSegment(
            segment_id=self.segment_id,
            heading=self.heading,
            text=self.text,
            source_pages=sorted(self._pages),
            path=self.path,
            marker=self.marker,
            depth=self.depth,
        )


class StructuralSegmenter(ClauseSegmenter):
    """Heuristic, dependency-free segmenter."""

    heading_max_words: int = 9
    heading_max_chars: int = 75

    def segment(self, lines: list[SourceLine]) -> list[ClauseSegment]:
        segments: list[ClauseSegment] = []
        current: _Builder | None = None
        heading = ""               # governs all clauses until the next heading
        last_number_path = ""
        last_number_depth = 0
        counter = 0

        def flush() -> None:
            nonlocal current
            if current is not None and current.text:
                segments.append(current.build())
            current = None

        def open_segment(marker: str, path: str, depth: int, page: int) -> _Builder:
            nonlocal current, counter
            flush()
            counter += 1
            current = _Builder(f"seg-{counter}", heading, marker, path, depth)
            current.add_page(page)
            return current

        for line in lines:
            raw = (line.text or "").strip()
            if not raw:
                continue

            # Annexure/schedule section keywords always open a new region.
            if _SECTION.match(raw):
                flush()
                heading = raw
                continue

            # Clause MARKERS are checked before heading detection: a line that
            # starts with a clause number ("4. EMI") is a numbered clause, not a
            # heading — even when its remainder is upper-case. Checking headings
            # first would mis-read "4. EMI" as a heading and pollute the clauses
            # that follow.
            numbered = _NUMBERED.match(raw)
            if numbered:
                marker = numbered.group(1)
                last_number_path = marker
                last_number_depth = marker.count(".") + 1
                seg = open_segment(marker, marker, last_number_depth, line.page)
                rest = numbered.group(2) or ""
                # A short inline title ("1. Interest Rate") becomes THIS clause's
                # heading instead of inheriting the document title — otherwise a
                # document-level title (e.g. "KEY FACTS STATEMENT") would govern and
                # mis-bias every clause's classification.
                if self._is_inline_title(rest):
                    seg.heading = rest
                seg.add_text(rest)
                continue

            sub = _SUB.match(raw)
            if sub and self._is_sub_marker(sub.group(1)):
                marker = f"({sub.group(1).lower()})"
                path = f"{last_number_path}{marker}" if last_number_path else marker
                seg = open_segment(marker, path, last_number_depth + 1, line.page)
                rest = sub.group(2) or ""
                if self._is_inline_title(rest):
                    seg.heading = rest
                seg.add_text(rest)
                continue

            # A *strong* heading (ALL-CAPS / colon) always starts a new region; a
            # *weak* title-case line only when it is NOT a continuation of an
            # in-progress sentence — otherwise a wrapped body fragment like
            # "Reducing Balance Method" would falsely split the clause (audit H1).
            heading_kind = self._heading_kind(raw)
            if heading_kind == "strong" or (heading_kind == "weak" and not self._is_continuation(current)):
                flush()
                heading = raw
                continue

            # Bullet or plain wrapped line → continuation of the current clause.
            if current is None:
                current = open_segment("", "", 0, line.page)
            text = _BULLET.sub("", raw) if _BULLET.match(raw) else raw
            current.add_text(text)
            current.add_page(line.page)

        flush()
        return segments

    # -- heading / marker heuristics ---------------------------------------- #

    def _heading_kind(self, line: str) -> str | None:
        """Classify a line as a "strong" heading, a "weak" heading, or not a heading.

        * strong — ALL-CAPS-ish or ends with ':' (reliable even mid-flow).
        * weak   — short title-case line (only a heading when not a continuation).
        """
        t = line.strip()
        if not t or len(t) > self.heading_max_chars:
            return None
        if t.endswith((".", ";", ",")):
            return None
        words = t.split()
        if len(words) > self.heading_max_words:
            return None
        letters = [c for c in t if c.isalpha()]
        if not letters:
            return None
        upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
        if upper_ratio >= 0.6:                       # MOSTLY UPPERCASE heading
            return "strong"
        if t.endswith(":"):                          # "Interest Rate:" style
            return "strong"
        capitalised = sum(1 for w in words if w[:1].isupper())
        if len(words) <= 6 and capitalised / len(words) >= 0.8 and not re.search(r"[.;]", t):
            return "weak"                            # title-case — needs context
        return None

    def _is_heading(self, line: str) -> bool:
        return self._heading_kind(line) is not None

    def _is_inline_title(self, text: str) -> bool:
        """True when a numbered clause's remainder is a short title (not a sentence)."""
        t = text.strip()
        return bool(t) and len(t.split()) <= self.heading_max_words and self._heading_kind(t) is not None

    @staticmethod
    def _is_continuation(current: "_Builder | None") -> bool:
        """True when *current* is an open clause whose last sentence is unfinished."""
        if current is None:
            return False
        text = current.text.rstrip()
        return bool(text) and text[-1] not in ".:?!)"

    @staticmethod
    def _is_sub_marker(token: str) -> bool:
        tok = token.lower()
        if len(tok) == 1 and tok.isalpha():          # (a) … (z)
            return True
        return bool(_ROMAN.fullmatch(tok)) and tok not in ("", )  # (i), (ii), (iv) …
