"""Structured output model for the Risk Intelligence Engine (requirements 3, 4).

Downstream consumers (Borrower Explanation, Knowledge Graph) read these typed,
serializable objects. Every risk is explainable — it carries the matched clauses,
matched financial fields, supporting evidence and a reasoning string (requirement 4).
There are no opaque scores.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .taxonomy import RiskLevel, RiskRelationshipType, RiskType


@dataclass(frozen=True)
class RiskEvidence:
    """A single signal that contributed to a risk (requirement 4)."""

    kind: str            # "clause" | "financial" | "missing" | "validation" | "contradiction"
    reference: str       # clause_id / field_id / disclosure name
    detail: str = ""     # human-readable description
    score: float = 0.0

    def to_dict(self) -> dict:
        return {"kind": self.kind, "reference": self.reference, "detail": self.detail, "score": round(self.score, 4)}


@dataclass(frozen=True)
class RiskRelationship:
    type: RiskRelationshipType
    target_risk_id: str
    reason: str = ""

    def to_dict(self) -> dict:
        return {"type": self.type.value, "target_risk_id": self.target_risk_id, "reason": self.reason}


@dataclass
class Risk:
    """One explainable borrower risk (requirements 2, 4)."""

    risk_id: str
    risk_type: RiskType
    severity: RiskLevel
    confidence: float
    explanation: str
    reasoning: str
    rule_id: str = ""
    weight: float = 1.0
    matched_clauses: list[str] = field(default_factory=list)
    matched_financials: list[str] = field(default_factory=list)
    evidence: list[RiskEvidence] = field(default_factory=list)
    relationships: list[RiskRelationship] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "risk_id": self.risk_id,
            "risk_type": self.risk_type.value,
            "severity": self.severity.value,
            "confidence": round(self.confidence, 4),
            "explanation": self.explanation,
            "reasoning": self.reasoning,
            "rule_id": self.rule_id,
            "weight": self.weight,
            "matched_clauses": self.matched_clauses,
            "matched_financials": self.matched_financials,
            "evidence": [e.to_dict() for e in self.evidence],
            "relationships": [r.to_dict() for r in self.relationships],
        }


@dataclass(frozen=True)
class RiskValidationFinding:
    """An impossible / inconsistent situation (requirement 9)."""

    severity: str        # "error" | "warning"
    kind: str            # "negative_amount" | "impossible_interest" | "duplicate_risk" | …
    detail: str
    references: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"severity": self.severity, "kind": self.kind, "detail": self.detail, "references": self.references}


@dataclass
class RiskSummary:
    """Plain-language borrower summary (requirement 8)."""

    top_risks: list[str] = field(default_factory=list)
    recommended_attention: list[str] = field(default_factory=list)
    important_disclosures: list[str] = field(default_factory=list)
    missing_disclosures: list[str] = field(default_factory=list)
    explanation: str = ""

    def to_dict(self) -> dict:
        return {
            "top_risks": self.top_risks,
            "recommended_attention": self.recommended_attention,
            "important_disclosures": self.important_disclosures,
            "missing_disclosures": self.missing_disclosures,
            "explanation": self.explanation,
        }


@dataclass
class RiskDocument:
    """The engine's structured risk verdict for one document (requirement 3)."""

    document_reference: str
    document_type: str
    risks: list[Risk] = field(default_factory=list)
    overall_score: float = 0.0
    risk_level: RiskLevel = RiskLevel.SAFE
    validations: list[RiskValidationFinding] = field(default_factory=list)
    summary: Optional[RiskSummary] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    # Snapshots used by cross-document comparison (requirement 7).
    key_financials: dict[str, float] = field(default_factory=dict)
    missing_disclosures: list[str] = field(default_factory=list)
    contradiction_count: int = 0

    @property
    def risk_types(self) -> set[RiskType]:
        return {r.risk_type for r in self.risks}

    def to_dict(self) -> dict:
        return {
            "document_reference": self.document_reference,
            "document_type": self.document_type,
            "overall_score": round(self.overall_score, 2),
            "risk_level": self.risk_level.value,
            "risk_count": len(self.risks),
            "risks": [r.to_dict() for r in self.risks],
            "validations": [v.to_dict() for v in self.validations],
            "summary": self.summary.to_dict() if self.summary else None,
            "missing_disclosures": self.missing_disclosures,
            "contradiction_count": self.contradiction_count,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class CrossRiskFinding:
    """A cross-document risk finding (requirement 7)."""

    kind: str                    # "missing_disclosure" | "conflicting_financial" | "contradictory_clause" | "inconsistency"
    detail: str
    documents: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "detail": self.detail, "documents": self.documents}


@dataclass
class RiskComparison:
    documents: list[str] = field(default_factory=list)
    findings: list[CrossRiskFinding] = field(default_factory=list)
    overall_inconsistency: bool = False

    def to_dict(self) -> dict:
        return {
            "documents": self.documents,
            "overall_inconsistency": self.overall_inconsistency,
            "findings": [f.to_dict() for f in self.findings],
        }
