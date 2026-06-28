"""Structured output model for the Clause Intelligence Engine (requirement 12).

Downstream consumers (Financial / Risk / Knowledge Graph / Borrower Explanation)
read these typed objects — never raw regex matches. Every classification is
explainable: it carries the evidence and reasoning that produced it (requirement 5),
and every clause carries the metadata required by requirement 4.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .taxonomy import ClauseType, RelationshipType


@dataclass(frozen=True)
class Evidence:
    """A single signal that contributed to a classification (requirement 5)."""

    signal: str            # e.g. "synonym", "pattern", "heading", "value"
    matched_text: str      # the concrete text that matched
    detail: str = ""       # the pattern/keyword/rule that fired
    score: float = 0.0     # contribution to confidence

    def to_dict(self) -> dict:
        return {
            "signal": self.signal,
            "matched_text": self.matched_text,
            "detail": self.detail,
            "score": round(self.score, 4),
        }


@dataclass(frozen=True)
class ClauseRelationship:
    """A typed link from one clause to another (requirement 7)."""

    type: RelationshipType
    target_clause_id: str
    reason: str = ""

    def to_dict(self) -> dict:
        return {"type": self.type.value, "target_clause_id": self.target_clause_id, "reason": self.reason}


@dataclass
class Clause:
    """A single normalized, classified, explainable clause (requirement 4)."""

    clause_id: str
    clause_type: ClauseType
    confidence: float
    source_page: Optional[int]
    heading: str
    original_text: str
    normalized_text: str
    reasoning: str
    evidence: list[Evidence] = field(default_factory=list)
    document_reference: str = ""
    # Extra structure used by later stages / the Knowledge Graph.
    source_pages: list[int] = field(default_factory=list)
    path: str = ""                                   # outline path, e.g. "3.2"
    relationships: list[ClauseRelationship] = field(default_factory=list)
    rbi_references: list[str] = field(default_factory=list)
    extracted_values: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "clause_id": self.clause_id,
            "clause_type": self.clause_type.value,
            "confidence": round(self.confidence, 4),
            "source_page": self.source_page,
            "source_pages": self.source_pages,
            "heading": self.heading,
            "path": self.path,
            "original_text": self.original_text,
            "normalized_text": self.normalized_text,
            "reasoning": self.reasoning,
            "evidence": [e.to_dict() for e in self.evidence],
            "document_reference": self.document_reference,
            "relationships": [r.to_dict() for r in self.relationships],
            "rbi_references": self.rbi_references,
            "extracted_values": self.extracted_values,
        }


@dataclass(frozen=True)
class MissingClause:
    """A mandatory clause that is absent from the document (requirement 9)."""

    clause_type: ClauseType
    rbi_reference: str
    reason: str

    def to_dict(self) -> dict:
        return {"clause_type": self.clause_type.value, "rbi_reference": self.rbi_reference, "reason": self.reason}


@dataclass(frozen=True)
class Contradiction:
    """Two conflicting clauses in the same document (requirement 10)."""

    clause_type: ClauseType
    field: str
    clause_id_a: str
    value_a: Any
    clause_id_b: str
    value_b: Any
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "clause_type": self.clause_type.value,
            "field": self.field,
            "clause_id_a": self.clause_id_a,
            "value_a": self.value_a,
            "clause_id_b": self.clause_id_b,
            "value_b": self.value_b,
            "detail": self.detail,
        }


@dataclass
class ClauseDocument:
    """The engine's structured verdict for one document (requirement 12)."""

    document_reference: str
    document_type: str                                  # from the Classification engine (e.g. "KFS")
    clauses: list[Clause] = field(default_factory=list)
    missing_mandatory: list[MissingClause] = field(default_factory=list)
    contradictions: list[Contradiction] = field(default_factory=list)
    language: str = "en"
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def clause_types(self) -> set[ClauseType]:
        return {c.clause_type for c in self.clauses}

    def clauses_of(self, clause_type: ClauseType) -> list[Clause]:
        return [c for c in self.clauses if c.clause_type == clause_type]

    def to_dict(self) -> dict:
        return {
            "document_reference": self.document_reference,
            "document_type": self.document_type,
            "language": self.language,
            "clause_count": len(self.clauses),
            "clauses": [c.to_dict() for c in self.clauses],
            "missing_mandatory": [m.to_dict() for m in self.missing_mandatory],
            "contradictions": [c.to_dict() for c in self.contradictions],
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class CrossDocumentFinding:
    """An inconsistency / missing disclosure across documents (requirement 11)."""

    kind: str                          # "inconsistency" | "missing_disclosure" | "conflict"
    clause_type: ClauseType
    detail: str
    documents: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "clause_type": self.clause_type.value,
            "detail": self.detail,
            "documents": self.documents,
        }


@dataclass
class ClauseComparison:
    """Result of comparing multiple documents of one loan (requirement 11)."""

    documents: list[str] = field(default_factory=list)
    findings: list[CrossDocumentFinding] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "documents": self.documents,
            "findings": [f.to_dict() for f in self.findings],
        }
