"""Borrower-facing summary (requirement 8).

Turns the structured risks into a plain-language summary: top risks, why they
matter, what to pay attention to, important and missing disclosures, and a simple
one-paragraph explanation. Purely a presentation of the explainable risks — it adds
no new scoring.
"""

from __future__ import annotations

from .models import Risk, RiskSummary
from .taxonomy import RiskLevel

_HUMAN = {
    "HIGH_INTEREST": "a high interest rate",
    "PENAL_INTEREST": "penal interest on late payments",
    "HIDDEN_CHARGES": "additional charges beyond interest",
    "FORECLOSURE_RISK": "foreclosure charges for closing early",
    "PREPAYMENT_RESTRICTIONS": "prepayment charges",
    "PROCESSING_FEE": "a processing fee",
    "FLOATING_RATE": "a floating (variable) interest rate",
    "VARIABLE_EMI": "EMIs that can change",
    "CROSS_DEFAULT": "cross-default / loan-recall terms",
    "ARBITRATION": "mandatory arbitration",
    "JURISDICTION": "a fixed legal jurisdiction",
    "AUTO_DEBIT": "auto-debit (NACH/ECS) repayment",
    "INSURANCE_BUNDLING": "bundled insurance",
    "MISSING_MANDATORY_DISCLOSURE": "missing mandatory disclosures",
    "DOCUMENTATION_RISK": "documentation charges",
    "COLLECTION_RISK": "third-party collection terms",
    "RECOVERY_RISK": "aggressive recovery/repossession terms",
    "LEGAL_RISK": "legal ambiguity from conflicting terms",
}


def build_summary(
    risks: list[Risk],
    *,
    risk_level: RiskLevel,
    missing_disclosures: list[str],
    top_n: int = 5,
) -> RiskSummary:
    ordered = sorted(risks, key=lambda r: (-r.severity.rank, -r.confidence))
    top = ordered[:top_n]

    top_risks = [r.risk_type.value for r in top]
    recommended = [r.explanation for r in ordered if r.severity.rank >= RiskLevel.HIGH.rank]
    important = [r.explanation for r in ordered if r.severity == RiskLevel.MEDIUM]

    if not risks:
        explanation = "No notable borrower risks were detected from the available clauses and financials."
    else:
        phrases = [_HUMAN.get(r.risk_type.value, r.risk_type.value.lower().replace("_", " ")) for r in top]
        joined = "; ".join(phrases)
        explanation = (
            f"Overall risk is {risk_level.value.upper()}. "
            f"The main things to note are: {joined}."
        )
        if missing_disclosures:
            explanation += f" Note: {len(missing_disclosures)} mandatory disclosure(s) appear to be missing."

    return RiskSummary(
        top_risks=top_risks,
        recommended_attention=recommended,
        important_disclosures=important,
        missing_disclosures=list(missing_disclosures),
        explanation=explanation,
    )
