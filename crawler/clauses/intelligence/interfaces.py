"""Extension points for the Clause Intelligence Engine (requirement 13).

Segmentation and classification are abstract strategies injected into the engine.
A future ML / LLM clause classifier implements :class:`ClauseClassifier` and is
passed to :class:`~crawler.clauses.intelligence.engine.ClauseIntelligenceEngine`
without any downstream change — the orchestrator depends only on these interfaces.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .models import Evidence
from .taxonomy import ClauseType


@dataclass
class SourceLine:
    """One line of source text with its originating page (engine ↔ segmenter)."""

    text: str
    page: int


@dataclass
class ClauseSegment:
    """A logically segmented clause, before classification (requirement 1)."""

    segment_id: str
    heading: str
    text: str
    source_pages: list[int] = field(default_factory=list)
    path: str = ""           # outline path, e.g. "3.2"
    marker: str = ""         # the list/number marker that started it, e.g. "3.2", "(a)"
    depth: int = 0           # nesting depth

    @property
    def source_page(self) -> int | None:
        return self.source_pages[0] if self.source_pages else None


@dataclass
class Classification:
    """A classifier's verdict for a segment (requirement 5 — explainable)."""

    clause_type: ClauseType
    confidence: float
    evidence: list[Evidence] = field(default_factory=list)
    reasoning: str = ""


class ClauseSegmenter(ABC):
    """Splits source lines into logical clause segments (requirement 1)."""

    @abstractmethod
    def segment(self, lines: list[SourceLine]) -> list[ClauseSegment]:
        ...


class ClauseClassifier(ABC):
    """Classifies one segment into a canonical clause type (requirements 2, 5)."""

    name: str = "abstract"

    @abstractmethod
    def classify(self, segment: ClauseSegment) -> Classification:
        ...
