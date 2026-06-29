"""Deterministic derived calculations (requirement 9).

Produces clearly-marked derived values (``derived=True``) with a ``calculated_from``
relationship and a reasoning string stating the formula. Nothing here guesses —
every output follows deterministically from extracted inputs.

Supported: annualized rate (per-month → annual), effective annual rate (monthly
compounding), total payable (EMI × count), total interest (payable − principal),
and fee/charge percentage (amount ÷ loan amount).
"""

from __future__ import annotations

from .interfaces import Calculator
from .models import FinancialField, FinancialRelationship
from .taxonomy import (
    Currency,
    FinancialFieldType,
    FinancialRelationshipType,
    RateBasis,
    ValueKind,
)

_FEE_TYPES = {
    FinancialFieldType.PROCESSING_FEE,
    FinancialFieldType.DOCUMENTATION_CHARGES,
    FinancialFieldType.INSURANCE_PREMIUM,
    FinancialFieldType.STAMP_DUTY,
}


class DerivedCalculator(Calculator):
    def derive(self, fields: list[FinancialField]) -> list[FinancialField]:
        derived: list[FinancialField] = []
        best = self._best_by_type(fields)

        # 1. Annualized rate for per-month percentages (annual equivalent kept separately).
        #    A single-source transformation → derived_from.
        for f in fields:
            if f.value_kind == ValueKind.PERCENT and f.basis == RateBasis.PER_MONTH and not f.derived:
                derived.append(self._make(
                    f.field_type, f.annualized_value, "%", [f],
                    f"Annualized {f.field_type.value}: {f.normalized_value}% per month × 12 = {f.annualized_value}% per annum.",
                    basis=RateBasis.PER_ANNUM, value_kind=ValueKind.PERCENT, suffix="annualized",
                    relationship=FinancialRelationshipType.DERIVED_FROM,
                ))

        # 2. Effective annual rate (monthly compounding) from a nominal annual rate.
        #    A single-source transformation → derived_from.
        rate = best.get(FinancialFieldType.INTEREST_RATE) or best.get(FinancialFieldType.APR)
        if rate is not None and rate.annualized_value:
            r = rate.annualized_value / 100.0
            ear = round(((1 + r / 12) ** 12 - 1) * 100, 4)
            derived.append(self._make(
                FinancialFieldType.EFFECTIVE_INTEREST_RATE, ear, "%", [rate],
                f"Effective annual rate from nominal {rate.annualized_value}% p.a. (monthly compounding) = {ear}%.",
                value_kind=ValueKind.PERCENT, basis=RateBasis.PER_ANNUM,
                relationship=FinancialRelationshipType.DERIVED_FROM,
            ))

        # 3. Total payable = EMI × number of EMIs.
        emi = best.get(FinancialFieldType.EMI_AMOUNT)
        count = best.get(FinancialFieldType.EMI_COUNT)
        total_payable = None
        if emi and count and emi.normalized_value and count.normalized_value:
            total_payable = round(emi.normalized_value * count.normalized_value, 2)
            field = self._make(
                FinancialFieldType.REPAYMENT_AMOUNT, total_payable, emi.unit, [emi, count],
                f"Total payable = EMI {emi.normalized_value} × {int(count.normalized_value)} = {total_payable}.",
                value_kind=ValueKind.CURRENCY, currency=emi.currency,
            )
            derived.append(field)

        # 4. Total interest = total payable − principal.
        loan = best.get(FinancialFieldType.LOAN_AMOUNT) or best.get(FinancialFieldType.SANCTION_AMOUNT)
        if total_payable and loan and loan.normalized_value:
            total_interest = round(total_payable - loan.normalized_value, 2)
            if total_interest >= 0:
                derived.append(self._make(
                    FinancialFieldType.TOTAL_INTEREST, total_interest, loan.unit, [emi, count, loan],
                    f"Total interest = total payable {total_payable} − principal {loan.normalized_value} = {total_interest}.",
                    value_kind=ValueKind.CURRENCY, currency=loan.currency,
                ))

        # 5. Fee/charge percentage = amount ÷ loan amount × 100.
        if loan and loan.normalized_value:
            for f in fields:
                if f.field_type in _FEE_TYPES and f.value_kind == ValueKind.CURRENCY and f.normalized_value:
                    pct = round(f.normalized_value / loan.normalized_value * 100, 4)
                    derived.append(self._make(
                        f.field_type, pct, "%", [f, loan],
                        f"{f.field_type.value} as % of loan = {f.normalized_value} ÷ {loan.normalized_value} × 100 = {pct}%.",
                        value_kind=ValueKind.PERCENT, suffix="pct_of_loan",
                    ))
        return derived

    # -- helpers ------------------------------------------------------------- #

    @staticmethod
    def _best_by_type(fields: list[FinancialField]) -> dict[FinancialFieldType, FinancialField]:
        best: dict[FinancialFieldType, FinancialField] = {}
        for f in fields:
            if f.derived:
                continue
            cur = best.get(f.field_type)
            if cur is None or f.confidence > cur.confidence:
                best[f.field_type] = f
        return best

    @staticmethod
    def _make(field_type, value, unit, sources, reasoning, *, value_kind, basis=RateBasis.UNSPECIFIED,
              currency=Currency.UNKNOWN, suffix="derived",
              relationship=FinancialRelationshipType.CALCULATED_FROM) -> FinancialField:
        src_ids = [s.field_id for s in sources if s is not None]
        return FinancialField(
            field_id=f"{src_ids[0]}:{suffix}" if src_ids else f"derived:{field_type.value}",
            field_type=field_type,
            normalized_value=value,
            raw_value=f"{value}{unit}",
            currency=currency,
            unit=unit,
            source_clause=sources[0].source_clause if sources and sources[0] else "",
            source_page=sources[0].source_page if sources and sources[0] else None,
            confidence=round(min(s.confidence for s in sources if s is not None), 4) if src_ids else 0.5,
            reasoning=reasoning,
            evidence=[],
            value_kind=value_kind,
            basis=basis,
            derived=True,
            document_reference=sources[0].document_reference if sources and sources[0] else "",
            relationships=[
                FinancialRelationship(relationship, sid, "derived calculation")
                for sid in src_ids
            ],
        )
