"""Extension points + neutral input model for the Knowledge Graph (requirement 8).

The five pluggable strategies — :class:`GraphBuilder`, :class:`EntityResolver`,
:class:`RelationshipResolver`, :class:`GraphValidator`, :class:`GraphSerializer` —
are abstract; the default implementations live in their own modules and a future
graph builder (e.g. an embedding-aware or LLM-assisted one) implements the same
interface and is injected with **no downstream change**.

Crucially the strategies operate on the *neutral* :class:`SourceDocument` view, not
on the frozen Classification / OCR / Clause / Financial / Risk objects. The engine
performs all duck-typed distillation into these views (exactly as
``RiskIntelligenceEngine._build_input`` does), so the strategies never import or
couple to the upstream packages and the phase only ever *consumes* structured
intelligence — it never parses, OCRs, classifies, extracts or scores.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from .models import Node, Relationship


# --------------------------------------------------------------------------- #
# Neutral input views — what the strategies see (distilled from frozen docs)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RelationView:
    """An upstream inter-entity relationship, neutralised.

    ``target`` is the *local* id used by the producing phase (e.g. a
    ``target_clause_id`` like ``"seg-2"``); the relationship resolver maps it to a
    graph node id using the same deterministic helpers the builder used.
    """

    type: str            # upstream relationship value, e.g. "depends_on", "derived_from"
    target: str          # local id within the same source document
    reason: str = ""


@dataclass(frozen=True)
class ClauseView:
    clause_id: str
    clause_type: str
    confidence: float = 1.0
    heading: str = ""
    source_page: Optional[int] = None
    text: str = ""                                  # normalized snippet (bounded by the engine)
    rbi_references: tuple[str, ...] = ()
    relationships: tuple[RelationView, ...] = ()
    extracted_values: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FinancialView:
    field_id: str
    field_type: str
    value: Optional[float] = None
    annualized: Optional[float] = None
    unit: str = ""
    currency: str = ""
    source_clause: str = ""
    confidence: float = 1.0
    derived: bool = False
    relationships: tuple[RelationView, ...] = ()


@dataclass(frozen=True)
class RiskView:
    risk_id: str
    risk_type: str
    severity: str = ""
    confidence: float = 1.0
    explanation: str = ""
    matched_clauses: tuple[str, ...] = ()
    matched_financials: tuple[str, ...] = ()
    relationships: tuple[RelationView, ...] = ()


@dataclass(frozen=True)
class EntityView:
    """A structured named entity (Person/Address/Date/Reference) from a future
    extraction phase. Supplied via the engine's optional ``entities`` channel — this
    layer never synthesises names (it performs no NER)."""

    type: str            # a NodeType value, e.g. "Person", "Date", "Address", "Reference"
    name: str
    source_id: str = ""
    confidence: float = 1.0
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass
class SourceDocument:
    """Everything the graph needs about ONE document, distilled and neutral.

    Built by the engine from any subset of the five frozen inputs (all optional —
    a graph can be built from a Clause document alone, or a full stack). Carries the
    cross-document keys (``version``/``version_group``/``supersedes_reference``/
    ``content_hash``) the relationship resolver uses for versioning (requirement 3)
    and duplicate detection (requirement 2).
    """

    reference: str
    document_type: str = "UNKNOWN"
    language: str = "en"
    institution: Optional[str] = None
    institution_confidence: float = 1.0
    product: Optional[str] = None
    product_confidence: float = 1.0
    version: Optional[str] = None
    version_group: Optional[str] = None
    supersedes_reference: Optional[str] = None
    content_hash: Optional[str] = None
    clauses: list[ClauseView] = field(default_factory=list)
    financials: list[FinancialView] = field(default_factory=list)
    risks: list[RiskView] = field(default_factory=list)
    regulations: list[str] = field(default_factory=list)
    missing_mandatory: list[str] = field(default_factory=list)
    entities: list[EntityView] = field(default_factory=list)
    document_confidence: float = 1.0
    metadata: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Strategy results
# --------------------------------------------------------------------------- #


@dataclass
class BuildResult:
    """A single document's contribution to the graph (nodes + structural edges)."""

    nodes: list[Node] = field(default_factory=list)
    relationships: list[Relationship] = field(default_factory=list)


@dataclass
class ResolutionResult:
    """Outcome of entity resolution over the merged node list (requirement 2)."""

    nodes: list[Node] = field(default_factory=list)
    duplicate_edges: list[Relationship] = field(default_factory=list)
    merged_count: int = 0


# --------------------------------------------------------------------------- #
# Strategy interfaces (requirement 8)
# --------------------------------------------------------------------------- #


class GraphBuilder(ABC):
    """Turns one :class:`SourceDocument` into nodes + intrinsic structural edges."""

    name: str = "abstract"

    @abstractmethod
    def build(self, source: SourceDocument) -> BuildResult:
        ...


class EntityResolver(ABC):
    """Merges *true* duplicate nodes (same deterministic id) across documents and
    flags — never merges — near-duplicates (requirement 2)."""

    name: str = "abstract"

    @abstractmethod
    def resolve(self, nodes: list[Node]) -> ResolutionResult:
        ...


class RelationshipResolver(ABC):
    """Adds upstream-mapped inter-entity edges and cross-document edges (versioning,
    duplicates) over the resolved node set (requirements 3, 9)."""

    name: str = "abstract"

    @abstractmethod
    def resolve(self, sources: list[SourceDocument], nodes_by_id: dict[str, Node]) -> list[Relationship]:
        ...


class GraphValidator(ABC):
    """Detects orphan nodes, broken edges, duplicate ids, illegal cycles, missing
    provenance and invalid references (requirement 10)."""

    name: str = "abstract"

    @abstractmethod
    def validate(self, nodes: list[Node], relationships: list[Relationship]) -> list:
        ...


class GraphSerializer(ABC):
    """Serialises a built graph to a target format (requirement 11). Implement and
    register to add a new format (NetworkX / Neo4j / GraphRAG / …) without touching
    the engine."""

    name: str = "abstract"
    fmt: str = "abstract"

    @abstractmethod
    def serialize(self, graph: Any) -> Any:
        ...
