"""Structured, fully-serialisable output model for the Knowledge Graph (req: Output).

A :class:`GraphDocument` carries everything the phase must emit — Nodes,
Relationships, Provenance (per node), Evidence (per edge), Validation, Metadata and
Statistics — and every object exposes ``to_dict`` so the whole graph round-trips
through JSON unchanged. Nothing here is opaque (requirement 4: explainability):
every node names where it came from and every edge names why it exists.

The mutable containers (``Node``/``Relationship``/``GraphDocument``) are plain
dataclasses built once per ``build`` call and never shared across calls, so there is
no mutable global state (requirement 5).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from .identifiers import relationship_id
from .taxonomy import SYMMETRIC, NodeType, RelationshipType

SCHEMA_VERSION = "1.0.0"


@dataclass(frozen=True)
class Provenance:
    """Where a node (or one of its merged facets) came from (requirement 4).

    Attributes
    ----------
    source_phase: the producing phase — ``"classification"`` / ``"ocr"`` /
        ``"clause"`` / ``"financial"`` / ``"risk"`` / ``"graph"``.
    source_reference: the originating document reference.
    source_id: the upstream object's own id (``clause_id`` / ``field_id`` /
        ``risk_id`` / institution name …) — empty for synthesised nodes.
    method: how this node was derived (e.g. ``"clause_extraction"``, ``"merge"``).
    confidence: upstream confidence carried through, when known.
    detail: free-text explanation.
    """

    source_phase: str
    source_reference: str = ""
    source_id: str = ""
    method: str = ""
    confidence: float = 1.0
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "source_phase": self.source_phase,
            "source_reference": self.source_reference,
            "source_id": self.source_id,
            "method": self.method,
            "confidence": round(self.confidence, 4),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class Evidence:
    """Why an edge exists (requirement 4) — there are no edges without evidence."""

    kind: str            # "containment" | "classification" | "relationship" | "cross_document" | "validation" | …
    reference: str = ""  # the upstream id / value that justifies the edge
    detail: str = ""     # human-readable description
    confidence: float = 1.0

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "reference": self.reference,
            "detail": self.detail,
            "confidence": round(self.confidence, 4),
        }


@dataclass
class Node:
    """A typed, explainable graph node.

    ``id`` is deterministic (see :mod:`identifiers`). ``properties`` holds the typed
    payload (rate value, severity, document type …). ``provenance`` is never empty
    for a well-formed node — the validator flags any node missing it (requirement
    10). ``source_documents`` and ``aliases`` accumulate as the resolver merges
    duplicates across documents (requirement 2).
    """

    id: str
    type: NodeType
    label: str
    properties: dict[str, Any] = field(default_factory=dict)
    provenance: list[Provenance] = field(default_factory=list)
    confidence: float = 1.0
    aliases: list[str] = field(default_factory=list)
    source_documents: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type.value,
            "label": self.label,
            "confidence": round(self.confidence, 4),
            "properties": self.properties,
            "aliases": self.aliases,
            "source_documents": self.source_documents,
            "provenance": [p.to_dict() for p in self.provenance],
        }


@dataclass
class Relationship:
    """A typed, explainable directed edge between two node IDs.

    ``id`` is deterministic over (type, source, target). ``evidence`` is never empty
    for a well-formed edge. ``directed`` is ``False`` for the naturally symmetric
    types so consumers (and exporters) can treat the pair as one undirected link.
    """

    id: str
    type: RelationshipType
    source_id: str
    target_id: str
    evidence: list[Evidence] = field(default_factory=list)
    properties: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    directed: bool = True

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type.value,
            "source": self.source_id,
            "target": self.target_id,
            "directed": self.directed,
            "confidence": round(self.confidence, 4),
            "properties": self.properties,
            "evidence": [e.to_dict() for e in self.evidence],
        }


@dataclass(frozen=True)
class GraphValidationFinding:
    """One structural problem found by the validator (requirement 10)."""

    severity: str        # "error" | "warning"
    kind: str            # "orphan_node" | "broken_edge" | "duplicate_id" | "illegal_cycle" | "missing_provenance" | "invalid_reference"
    detail: str
    references: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"severity": self.severity, "kind": self.kind, "detail": self.detail, "references": self.references}


@dataclass
class GraphStatistics:
    """Aggregate counts describing the graph (requirement: Output → Statistics)."""

    node_count: int = 0
    relationship_count: int = 0
    document_count: int = 0
    merged_node_count: int = 0
    orphan_count: int = 0
    error_count: int = 0
    warning_count: int = 0
    node_type_counts: dict[str, int] = field(default_factory=dict)
    relationship_type_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "node_count": self.node_count,
            "relationship_count": self.relationship_count,
            "document_count": self.document_count,
            "merged_node_count": self.merged_node_count,
            "orphan_count": self.orphan_count,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "node_type_counts": self.node_type_counts,
            "relationship_type_counts": self.relationship_type_counts,
        }


@dataclass
class GraphDocument:
    """The engine's complete, serialisable verdict for one or many documents.

    Holds every required output channel. Provides read-only convenience accessors
    (``node_by_id``/``nodes_of``/``neighbors``) used by the validator, serialisers
    and downstream consumers — none of which mutate the graph.
    """

    nodes: list[Node] = field(default_factory=list)
    relationships: list[Relationship] = field(default_factory=list)
    validations: list[GraphValidationFinding] = field(default_factory=list)
    statistics: GraphStatistics = field(default_factory=GraphStatistics)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    # -- accessors (pure) ---------------------------------------------------- #

    def node_by_id(self, node_id: str) -> Optional[Node]:
        return self._index().get(node_id)

    def nodes_of(self, node_type: NodeType) -> list[Node]:
        return [n for n in self.nodes if n.type == node_type]

    def relationships_of(self, rel_type: RelationshipType) -> list[Relationship]:
        return [r for r in self.relationships if r.type == rel_type]

    def neighbors(self, node_id: str) -> list[Node]:
        """Nodes reachable from *node_id* by any outgoing edge."""
        index = self._index()
        out = [index.get(r.target_id) for r in self.relationships if r.source_id == node_id]
        return [n for n in out if n is not None]

    @property
    def is_empty(self) -> bool:
        return not self.nodes and not self.relationships

    @property
    def has_errors(self) -> bool:
        return any(v.severity == "error" for v in self.validations)

    def _index(self) -> dict[str, Node]:
        # Rebuilt on demand; the node list is small relative to typical doc sets and
        # graphs are short-lived per build, so a cached index is not worth the
        # staleness risk.
        return {n.id: n for n in self.nodes}

    # -- statistics ---------------------------------------------------------- #

    def recompute_statistics(self, *, document_count: Optional[int] = None, merged_node_count: Optional[int] = None) -> None:
        """Recompute counts from the current nodes/edges/validations in place."""
        stats = self.statistics
        stats.node_count = len(self.nodes)
        stats.relationship_count = len(self.relationships)
        stats.node_type_counts = dict(Counter(n.type.value for n in self.nodes))
        stats.relationship_type_counts = dict(Counter(r.type.value for r in self.relationships))
        stats.error_count = sum(1 for v in self.validations if v.severity == "error")
        stats.warning_count = sum(1 for v in self.validations if v.severity == "warning")
        stats.orphan_count = sum(1 for v in self.validations if v.kind == "orphan_node")
        if document_count is not None:
            stats.document_count = document_count
        if merged_node_count is not None:
            stats.merged_node_count = merged_node_count

    # -- serialisation ------------------------------------------------------- #

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "metadata": self.metadata,
            "statistics": self.statistics.to_dict(),
            "nodes": [n.to_dict() for n in self.nodes],
            "relationships": [r.to_dict() for r in self.relationships],
            "validations": [v.to_dict() for v in self.validations],
        }


# --------------------------------------------------------------------------- #
# Factory helpers — keep deterministic-ID + directedness logic in one place so
# every strategy mints identical, consistent nodes and edges.
# --------------------------------------------------------------------------- #


def new_node(
    node_id: str,
    node_type: NodeType,
    label: str,
    *,
    properties: Optional[dict[str, Any]] = None,
    provenance: Optional[list[Provenance]] = None,
    confidence: float = 1.0,
    aliases: Optional[list[str]] = None,
    source_documents: Optional[list[str]] = None,
) -> Node:
    return Node(
        id=node_id,
        type=node_type,
        label=label,
        properties=dict(properties or {}),
        provenance=list(provenance or []),
        confidence=confidence,
        aliases=list(aliases or []),
        source_documents=list(source_documents or []),
    )


def new_relationship(
    rel_type: RelationshipType,
    source_id: str,
    target_id: str,
    evidence: Optional[list[Evidence]] = None,
    *,
    properties: Optional[dict[str, Any]] = None,
    confidence: Optional[float] = None,
) -> Relationship:
    """Build a :class:`Relationship` with a deterministic ID, defaulting the edge
    confidence to the mean of its evidence and marking symmetric types undirected."""
    ev = list(evidence or [])
    if confidence is None:
        confidence = round(sum(e.confidence for e in ev) / len(ev), 4) if ev else 1.0
    return Relationship(
        id=relationship_id(rel_type, source_id, target_id),
        type=rel_type,
        source_id=source_id,
        target_id=target_id,
        evidence=ev,
        properties=dict(properties or {}),
        confidence=confidence,
        directed=rel_type not in SYMMETRIC,
    )
