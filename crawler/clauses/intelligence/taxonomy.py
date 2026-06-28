"""Canonical clause taxonomy and relationship vocabulary.

The Clause Intelligence Engine speaks in *canonical* clause types — different
wordings ("late payment fee", "delay charges", "penal charges") normalize to one
canonical type (``PENAL_INTEREST``). These enums are the stable vocabulary the
downstream Financial / Risk / Knowledge-Graph / Borrower-Explanation consumers
depend on.

This is intentionally separate from the *frozen* legacy ``crawler.clauses.detectors``
vocabulary (``INTEREST_RATE``, ``ASSET_SEIZURE`` …) which feeds the risk engine and
must not change. The two can coexist; this taxonomy is the richer, explainable one.
"""

from __future__ import annotations

from enum import Enum


class ClauseType(str, Enum):
    """Canonical loan-clause types (requirement 2). ``UNKNOWN`` is the fallback."""

    INTEREST = "INTEREST"
    PENAL_INTEREST = "PENAL_INTEREST"
    EMI = "EMI"
    REPAYMENT = "REPAYMENT"
    FORECLOSURE = "FORECLOSURE"
    PREPAYMENT = "PREPAYMENT"
    PROCESSING_FEE = "PROCESSING_FEE"
    CHARGES = "CHARGES"
    INSURANCE = "INSURANCE"
    DEFAULT = "DEFAULT"
    DELAY = "DELAY"
    SECURITY = "SECURITY"
    COLLATERAL = "COLLATERAL"
    GUARANTOR = "GUARANTOR"
    ARBITRATION = "ARBITRATION"
    JURISDICTION = "JURISDICTION"
    PRIVACY = "PRIVACY"
    CONSENT = "CONSENT"
    RECOVERY = "RECOVERY"
    COLLECTION = "COLLECTION"
    NACH = "NACH"
    ECS = "ECS"
    KFS_MANDATORY = "KFS_MANDATORY"
    MITC_MANDATORY = "MITC_MANDATORY"
    RBI_MANDATORY = "RBI_MANDATORY"
    OTHER = "OTHER"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_str(cls, value: str | None) -> "ClauseType":
        if not value:
            return cls.UNKNOWN
        try:
            return cls(value.strip().upper())
        except ValueError:
            return cls.UNKNOWN


class RelationshipType(str, Enum):
    """Inter-clause relationships (requirement 7) — fed later to the Knowledge Graph."""

    DEPENDS_ON = "depends_on"
    OVERRIDES = "overrides"
    CONTRADICTS = "contradicts"
    REFERENCES = "references"
    EXTENDS = "extends"
