"""Financial validation (requirement 8).

Returns structured findings (never raises): impossible percentages, unspecified/
invalid currency, duplicate values, inconsistent units for one field type, and
conflicting disclosures (same field type, different values). Percentages are
compared on an annualized basis so unit differences are not false conflicts.
"""

from __future__ import annotations

from .interfaces import Validator
from .models import FinancialField, ValidationFinding
from .taxonomy import Currency, FinancialFieldType, ValueKind

# Rate-like fields where a value > 100% is implausible (a fee can exceed 100%, but
# an interest/penal/APR/foreclosure/prepayment rate cannot reasonably).
_RATE_FIELDS = {
    FinancialFieldType.INTEREST_RATE,
    FinancialFieldType.FLOATING_RATE,
    FinancialFieldType.FIXED_RATE,
    FinancialFieldType.APR,
    FinancialFieldType.EFFECTIVE_INTEREST_RATE,
    FinancialFieldType.PENAL_INTEREST,
    FinancialFieldType.FORECLOSURE_CHARGES,
    FinancialFieldType.PREPAYMENT_CHARGES,
    FinancialFieldType.GST,
}


class FinancialValidator(Validator):
    def validate(self, fields: list[FinancialField]) -> list[ValidationFinding]:
        out: list[ValidationFinding] = []
        out.extend(self._impossible_percentages(fields))
        out.extend(self._invalid_currency(fields))
        out.extend(self._by_type_checks(fields))
        return out

    def _impossible_percentages(self, fields) -> list[ValidationFinding]:
        out = []
        for f in fields:
            if f.value_kind != ValueKind.PERCENT or f.normalized_value is None:
                continue
            value = f.annualized_value if f.annualized_value is not None else f.normalized_value
            if value < 0 or (f.field_type in _RATE_FIELDS and value > 100):
                out.append(ValidationFinding(
                    "error", "impossible_percentage", [f.field_id],
                    f"{f.field_type.value} = {value}% is outside the plausible 0–100% range.",
                ))
        return out

    def _invalid_currency(self, fields) -> list[ValidationFinding]:
        out = []
        for f in fields:
            if f.value_kind == ValueKind.CURRENCY and not f.derived and f.currency == Currency.UNKNOWN:
                out.append(ValidationFinding(
                    "warning", "currency_unspecified", [f.field_id],
                    f"{f.field_type.value} amount {f.normalized_value} has no currency symbol; assumed local currency.",
                ))
        return out

    def _by_type_checks(self, fields) -> list[ValidationFinding]:
        out: list[ValidationFinding] = []
        by_type: dict[FinancialFieldType, list[FinancialField]] = {}
        for f in fields:
            if f.derived or f.field_type == FinancialFieldType.UNKNOWN:
                continue
            by_type.setdefault(f.field_type, []).append(f)

        for field_type, group in by_type.items():
            if len(group) < 2:
                continue
            comparables = {self._comparable(f) for f in group}
            units = {f.unit for f in group}
            if len(units) > 1:
                out.append(ValidationFinding(
                    "warning", "inconsistent_units", [f.field_id for f in group],
                    f"{field_type.value} appears with mixed units {sorted(units)}.",
                ))
            if len(comparables) == 1:
                out.append(ValidationFinding(
                    "info", "duplicate", [f.field_id for f in group],
                    f"{field_type.value} disclosed {len(group)} times with the same value.",
                ))
            elif len(comparables) > 1 and len(units) == 1:
                out.append(ValidationFinding(
                    "error", "conflicting_disclosure", [f.field_id for f in group],
                    f"{field_type.value} disclosed with conflicting values {sorted(comparables)}.",
                ))
        return out

    @staticmethod
    def _comparable(f: FinancialField) -> float | None:
        if f.value_kind == ValueKind.PERCENT and f.annualized_value is not None:
            return f.annualized_value
        return f.normalized_value
