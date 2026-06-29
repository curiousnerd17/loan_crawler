"""Canonical financial vocabulary for the Financial Intelligence Engine.

Separate from the *frozen* legacy ``crawler.financial.detectors`` field names
(``interest_rate``, ``processing_fee`` …) which feed the existing pipeline and must
not change. This taxonomy is the richer, explainable one consumed by Risk /
Knowledge-Graph / Borrower-Explanation downstream.
"""

from __future__ import annotations

from enum import Enum


class FinancialFieldType(str, Enum):
    """Canonical financial field types (requirement 1). ``UNKNOWN`` is the fallback."""

    LOAN_AMOUNT = "LOAN_AMOUNT"
    SANCTION_AMOUNT = "SANCTION_AMOUNT"
    DISBURSEMENT_AMOUNT = "DISBURSEMENT_AMOUNT"
    INTEREST_RATE = "INTEREST_RATE"
    FLOATING_RATE = "FLOATING_RATE"
    FIXED_RATE = "FIXED_RATE"
    APR = "APR"
    EFFECTIVE_INTEREST_RATE = "EFFECTIVE_INTEREST_RATE"
    PENAL_INTEREST = "PENAL_INTEREST"
    EMI_AMOUNT = "EMI_AMOUNT"
    EMI_COUNT = "EMI_COUNT"
    TENURE = "TENURE"
    MORATORIUM = "MORATORIUM"
    PROCESSING_FEE = "PROCESSING_FEE"
    DOCUMENTATION_CHARGES = "DOCUMENTATION_CHARGES"
    INSURANCE_PREMIUM = "INSURANCE_PREMIUM"
    GST = "GST"
    STAMP_DUTY = "STAMP_DUTY"
    FORECLOSURE_CHARGES = "FORECLOSURE_CHARGES"
    PREPAYMENT_CHARGES = "PREPAYMENT_CHARGES"
    BOUNCE_CHARGES = "BOUNCE_CHARGES"
    LATE_PAYMENT_CHARGES = "LATE_PAYMENT_CHARGES"
    NACH_CHARGES = "NACH_CHARGES"
    ECS_CHARGES = "ECS_CHARGES"
    COLLECTION_CHARGES = "COLLECTION_CHARGES"
    RECOVERY_CHARGES = "RECOVERY_CHARGES"
    TOTAL_COST = "TOTAL_COST"
    TOTAL_INTEREST = "TOTAL_INTEREST"
    REPAYMENT_AMOUNT = "REPAYMENT_AMOUNT"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def from_str(cls, value: str | None) -> "FinancialFieldType":
        if not value:
            return cls.UNKNOWN
        try:
            return cls(value.strip().upper())
        except ValueError:
            return cls.UNKNOWN


class ValueKind(str, Enum):
    """The shape of a field's value — decides how it is parsed and validated."""

    CURRENCY = "currency"
    PERCENT = "percent"
    COUNT = "count"
    DURATION = "duration"   # months
    UNKNOWN = "unknown"


class Currency(str, Enum):
    INR = "INR"
    USD = "USD"
    EUR = "EUR"
    GBP = "GBP"
    UNKNOWN = "UNKNOWN"


class RateBasis(str, Enum):
    """Period a rate is quoted on; percentages are also kept annualized."""

    PER_ANNUM = "per_annum"
    PER_MONTH = "per_month"
    PER_DAY = "per_day"
    FLAT = "flat"
    UNSPECIFIED = "unspecified"


class FinancialRelationshipType(str, Enum):
    """Inter-field relationships (requirement 7) — later feed the Knowledge Graph."""

    DERIVED_FROM = "derived_from"
    CALCULATED_FROM = "calculated_from"
    DISCLOSED_IN = "disclosed_in"
    VALIDATED_AGAINST = "validated_against"
    CONFLICTS_WITH = "conflicts_with"
