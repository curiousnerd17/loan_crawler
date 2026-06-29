"""Risk validation (requirement 9).

Detects impossible / inconsistent situations in the structured inputs and the
produced risks — negative amounts, impossible interest, duplicate risks, conflicting
evidence and missing mandatory values. Returns structured findings; never raises.
"""

from __future__ import annotations

from .interfaces import RiskInput, RiskValidator
from .models import Risk, RiskValidationFinding

_AMOUNT_FIELDS = {"LOAN_AMOUNT", "SANCTION_AMOUNT", "DISBURSEMENT_AMOUNT", "EMI_AMOUNT"}
# Impossible-interest validation applies only to *disclosed* rate fields — never to
# derived/calculated fields. The Effective Annual Rate (EAR) is excluded because it
# is a derived value that may legitimately exceed 100% for a high nominal rate
# (e.g. 90% p.a. → EAR ≈ 138%), which is not an impossible disclosure (audit L4).
_DISCLOSED_RATE_FIELDS = {"INTEREST_RATE", "PENAL_INTEREST", "APR", "FLOATING_RATE", "FIXED_RATE"}


class DefaultRiskValidator(RiskValidator):
    def validate(self, data: RiskInput, risks: list[Risk]) -> list[RiskValidationFinding]:
        out: list[RiskValidationFinding] = []

        # Negative / impossible amounts.
        for f in data.financials:
            if f.field_type in _AMOUNT_FIELDS and f.value is not None and f.value < 0:
                out.append(RiskValidationFinding("error", "negative_amount", f"{f.field_type} is negative ({f.value}).", [f.field_id]))

        # Impossible interest (annualized > 100%) — only on disclosed, non-derived
        # rate fields, so a derived EAR never raises a spurious finding (audit L4).
        for f in data.financials:
            if f.field_type in _DISCLOSED_RATE_FIELDS and not f.derived:
                value = f.metric("annualized")
                if value is not None and value > 100:
                    out.append(RiskValidationFinding("error", "impossible_interest", f"{f.field_type} = {value}% exceeds 100%.", [f.field_id]))

        # Duplicate risks (defensive — the analyzer dedupes by type).
        seen: dict = {}
        for r in risks:
            seen.setdefault(r.risk_type, []).append(r.risk_id)
        for risk_type, ids in seen.items():
            if len(ids) > 1:
                out.append(RiskValidationFinding("warning", "duplicate_risk", f"{risk_type.value} produced {len(ids)} times.", ids))

        # Conflicting evidence (conflicting financial disclosures upstream).
        if "conflicting_disclosure" in data.validation_kinds:
            out.append(RiskValidationFinding("warning", "conflicting_evidence", "Conflicting financial disclosures were detected upstream.", []))

        # Missing mandatory values.
        if data.missing_disclosures:
            out.append(RiskValidationFinding(
                "warning", "missing_mandatory_values",
                f"{len(data.missing_disclosures)} mandatory disclosure(s) missing: {', '.join(data.missing_disclosures)}.",
                list(data.missing_disclosures),
            ))
        return out
