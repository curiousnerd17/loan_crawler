"""Structured output model for the Financial Intelligence Engine (requirement 10).

Downstream consumers (Risk / Knowledge Graph / Borrower Explanation) read these
typed objects — never raw regex matches. Every field is explainable (requirement 4)
and carries the metadata required by requirement 3.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .taxonomy import (
    Currency,
    FinancialFieldType,
    FinancialRelationshipType,
    RateBasis,
    ValueKind,
)


@dataclass(frozen=True)
class FinancialEvidence:
    """A signal that produced or supports a financial value (requirement 4)."""

    rule: str            # extraction rule / field label that fired
    matched_text: str    # the concrete text matched
    source_text: str = ""  # the surrounding clause text
    score: float = 0.0

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "matched_text": self.matched_text,
            "source_text": self.source_text,
            "score": round(self.score, 4),
        }


@dataclass(frozen=True)
class FinancialRelationship:
    type: FinancialRelationshipType
    target_field_id: str
    reason: str = ""

    def to_dict(self) -> dict:
        return {"type": self.type.value, "target_field_id": self.target_field_id, "reason": self.reason}


@dataclass
class FinancialField:
    """One extracted, normalized, explained financial fact (requirement 3)."""

    field_id: str
    field_type: FinancialFieldType
    normalized_value: Optional[float]
    raw_value: str
    currency: Currency
    unit: str                       # "%", "INR", "USD", "months", "count", …
    source_clause: str              # clause_id this came from
    source_page: Optional[int]
    confidence: float
    reasoning: str
    evidence: list[FinancialEvidence] = field(default_factory=list)
    value_kind: ValueKind = ValueKind.UNKNOWN
    basis: RateBasis = RateBasis.UNSPECIFIED
    annualized_value: Optional[float] = None     # for percentages quoted per-month
    derived: bool = False                        # True for calculated values (req 9)
    document_reference: str = ""
    relationships: list[FinancialRelationship] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "field_id": self.field_id,
            "field_type": self.field_type.value,
            "normalized_value": self.normalized_value,
            "raw_value": self.raw_value,
            "currency": self.currency.value,
            "unit": self.unit,
            "value_kind": self.value_kind.value,
            "basis": self.basis.value,
            "annualized_value": self.annualized_value,
            "derived": self.derived,
            "source_clause": self.source_clause,
            "source_page": self.source_page,
            "confidence": round(self.confidence, 4),
            "reasoning": self.reasoning,
            "evidence": [e.to_dict() for e in self.evidence],
            "document_reference": self.document_reference,
            "relationships": [r.to_dict() for r in self.relationships],
        }


@dataclass(frozen=True)
class ValidationFinding:
    """A structured validation result (requirement 8)."""

    severity: str        # "error" | "warning"
    kind: str            # "impossible_percentage" | "duplicate" | "inconsistent_units" | …
    field_ids: list[str]
    detail: str

    def to_dict(self) -> dict:
        return {"severity": self.severity, "kind": self.kind, "field_ids": self.field_ids, "detail": self.detail}


@dataclass
class FinancialDocument:
    """The engine's structured verdict for one document (requirement 10)."""

    document_reference: str
    document_type: str
    fields: list[FinancialField] = field(default_factory=list)
    validations: list[ValidationFinding] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def fields_of(self, field_type: FinancialFieldType) -> list[FinancialField]:
        return [f for f in self.fields if f.field_type == field_type]

    @property
    def field_types(self) -> set[FinancialFieldType]:
        return {f.field_type for f in self.fields}

    def to_dict(self) -> dict:
        return {
            "document_reference": self.document_reference,
            "document_type": self.document_type,
            "field_count": len(self.fields),
            "fields": [f.to_dict() for f in self.fields],
            "validations": [v.to_dict() for v in self.validations],
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class CrossDocFinancialFinding:
    """An inconsistency / missing disclosure across documents (requirement 6)."""

    kind: str                    # "inconsistency" | "missing_disclosure"
    field_type: FinancialFieldType
    detail: str
    documents: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "field_type": self.field_type.value,
            "detail": self.detail,
            "documents": self.documents,
        }


@dataclass
class FinancialComparison:
    documents: list[str] = field(default_factory=list)
    findings: list[CrossDocFinancialFinding] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"documents": self.documents, "findings": [f.to_dict() for f in self.findings]}
