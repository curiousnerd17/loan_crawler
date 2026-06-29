"""Canonical risk vocabulary for the Risk Intelligence Engine.

Separate from the *frozen* legacy ``crawler.risk.engine`` risk levels
(``SAFE``/``CAUTION``/``RISKY``/``DANGEROUS``) which feed the existing pipeline and
must not change. This taxonomy is the richer, explainable one consumed by the
Borrower Explanation / Knowledge-Graph layers.
"""

from __future__ import annotations

from enum import Enum


class RiskType(str, Enum):
    """Canonical borrower risk types (requirement 2). ``UNKNOWN`` is the fallback."""

    HIGH_INTEREST = "HIGH_INTEREST"
    PENAL_INTEREST = "PENAL_INTEREST"
    HIDDEN_CHARGES = "HIDDEN_CHARGES"
    FORECLOSURE_RISK = "FORECLOSURE_RISK"
    PREPAYMENT_RESTRICTIONS = "PREPAYMENT_RESTRICTIONS"
    PROCESSING_FEE = "PROCESSING_FEE"
    FLOATING_RATE = "FLOATING_RATE"
    VARIABLE_EMI = "VARIABLE_EMI"
    CROSS_DEFAULT = "CROSS_DEFAULT"
    ARBITRATION = "ARBITRATION"
    JURISDICTION = "JURISDICTION"
    AUTO_DEBIT = "AUTO_DEBIT"
    INSURANCE_BUNDLING = "INSURANCE_BUNDLING"
    MISSING_MANDATORY_DISCLOSURE = "MISSING_MANDATORY_DISCLOSURE"
    DOCUMENTATION_RISK = "DOCUMENTATION_RISK"
    COLLECTION_RISK = "COLLECTION_RISK"
    RECOVERY_RISK = "RECOVERY_RISK"
    LEGAL_RISK = "LEGAL_RISK"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_str(cls, value: str | None) -> "RiskType":
        if not value:
            return cls.UNKNOWN
        try:
            return cls(value.strip().upper())
        except ValueError:
            return cls.UNKNOWN


class RiskLevel(str, Enum):
    """Severity of a single risk, and the aggregated document level (requirement 6)."""

    SAFE = "safe"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @classmethod
    def from_str(cls, value: str | None) -> "RiskLevel":
        if not value:
            return cls.SAFE
        try:
            return cls(value.strip().lower())
        except ValueError:
            return cls.SAFE

    @property
    def rank(self) -> int:
        return {"safe": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}[self.value]


class RiskRelationshipType(str, Enum):
    """Relationships between risks (requirement 3) — later feed the Knowledge Graph."""

    SUPPORTED_BY = "supported_by"
    ESCALATES = "escalates"
    CONFLICTS_WITH = "conflicts_with"
    DERIVED_FROM = "derived_from"
    RELATED_TO = "related_to"
