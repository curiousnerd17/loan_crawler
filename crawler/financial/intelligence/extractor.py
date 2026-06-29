"""Rule-based financial field extractor (requirements 1–5).

Reads values from a normalized clause (the **primary source** — never raw OCR),
anchoring on field labels for specificity (so "floating rate" doesn't capture a
plain "interest rate" value), then normalizing the value. Each field carries the
evidence and reasoning behind it. A clause whose value can't be typed yields an
explainable ``UNKNOWN`` field rather than being dropped.

This is the default :class:`FieldExtractor`; a future ML/LLM extractor implements
the same interface and is injected unchanged.
"""

from __future__ import annotations

from .config import FieldRule, load_field_rules
from .interfaces import ClauseView, FieldExtractor
from .models import FinancialEvidence, FinancialField
from .normalization import ValueNormalizer, ValueToken
from .taxonomy import Currency, FinancialFieldType, RateBasis, ValueKind

# The field a clause is *primarily about*, so its value can be read without a label.
_PRIMARY_FIELD = {
    "INTEREST": FinancialFieldType.INTEREST_RATE,
    "PENAL_INTEREST": FinancialFieldType.PENAL_INTEREST,
    "EMI": FinancialFieldType.EMI_AMOUNT,
    "REPAYMENT": FinancialFieldType.TENURE,
    "FORECLOSURE": FinancialFieldType.FORECLOSURE_CHARGES,
    "PREPAYMENT": FinancialFieldType.PREPAYMENT_CHARGES,
    "PROCESSING_FEE": FinancialFieldType.PROCESSING_FEE,
    "INSURANCE": FinancialFieldType.INSURANCE_PREMIUM,
    "NACH": FinancialFieldType.NACH_CHARGES,
    "ECS": FinancialFieldType.ECS_CHARGES,
    "COLLECTION": FinancialFieldType.COLLECTION_CHARGES,
    "RECOVERY": FinancialFieldType.RECOVERY_CHARGES,
}

_WINDOW = 70


class RuleBasedFieldExtractor(FieldExtractor):
    name = "rule_based"

    def __init__(self, *, rules_path: str | None = None, normalizer: ValueNormalizer | None = None) -> None:
        self._rules = load_field_rules(rules_path)
        self._by_type = {r.field_type: r for r in self._rules}
        self._normalizer = normalizer or ValueNormalizer()

    def extract(self, clause: ClauseView) -> list[FinancialField]:
        text = clause.text or ""
        if not text.strip():
            return []
        fields: list[FinancialField] = []
        seen: set[tuple[FinancialFieldType, float | None]] = set()

        # 1. Label-anchored extraction across all rules (specificity).
        for rule in self._rules:
            for label in rule.labels:
                match = label.search(text)
                if not match:
                    continue
                token, kind = self._value_near(text, match.start(), match.end(), rule.value_kinds)
                if token is None:
                    continue
                key = (rule.field_type, token.value)
                if key in seen:
                    break
                seen.add(key)
                strength = 0.9 + (0.05 if clause.clause_type in rule.clause_hints else 0.0)
                fields.append(self._build(clause, rule.field_type, kind, token, match.group(0), text, strength))
                break  # one value per rule per clause

        # 2. Primary field for the clause type — read without a label if not already found.
        primary = _PRIMARY_FIELD.get(clause.clause_type)
        if primary is not None and not any(f.field_type == primary for f in fields):
            rule = self._by_type.get(primary)
            if rule is not None:
                token, kind = self._first_value(text, rule.value_kinds)
                if token is not None and (primary, token.value) not in seen:
                    seen.add((primary, token.value))
                    fields.append(self._build(clause, primary, kind, token, clause.clause_type, text, 0.72))

        # 3. UNKNOWN fallback — a value exists but couldn't be typed (requirement 1).
        if not fields:
            token, kind = self._first_value(text, (ValueKind.CURRENCY, ValueKind.PERCENT))
            if token is not None:
                fields.append(self._build(clause, FinancialFieldType.UNKNOWN, kind, token, "untyped value", text, 0.4))

        return fields

    # -- value location ------------------------------------------------------ #

    def _value_near(self, text, start, end, kinds):
        forward = text[start:end + _WINDOW]
        token, kind = self._first_value(forward, kinds)
        if token is not None:
            return token, kind
        around = text[max(0, start - 25):end + _WINDOW]
        return self._first_value(around, kinds)

    def _first_value(self, window, kinds):
        # Currency may consume a bare number only when it is the field's sole kind;
        # otherwise it must see a currency indicator so it can't steal a percentage
        # (audit M1) — which also keeps the UNKNOWN fallback's percent values typed
        # as percent (audit M4).
        currency_only = tuple(kinds) == (ValueKind.CURRENCY,)
        for kind in kinds:
            token = self._parse(kind, window, require_indicator=not currency_only)
            if token is not None:
                return token, kind
        return None, None

    def _parse(self, kind: ValueKind, window: str, *, require_indicator: bool = True) -> ValueToken | None:
        if kind == ValueKind.CURRENCY:
            return self._normalizer.currency(window, require_indicator=require_indicator)
        if kind == ValueKind.PERCENT:
            return self._normalizer.percent(window)
        if kind == ValueKind.COUNT:
            return self._normalizer.count(window)
        if kind == ValueKind.DURATION:
            return self._normalizer.duration(window)
        return None

    # -- field construction -------------------------------------------------- #

    def _build(self, clause, field_type, kind, token, matched_label, text, strength) -> FinancialField:
        confidence = round(min(0.99, max(0.05, clause.confidence * strength)), 4)
        unit = token.unit if kind != ValueKind.DURATION else "months"
        if kind == ValueKind.COUNT:
            unit = "count"
        basis_note = f" ({token.basis.value})" if token.basis != RateBasis.UNSPECIFIED else ""
        reasoning = (
            f"Extracted {field_type.value} from clause {clause.clause_id} "
            f"({clause.clause_type}) via '{matched_label}' → {token.value}{token.unit}{basis_note}."
        )
        return FinancialField(
            field_id=f"{clause.clause_id}:{field_type.value}",
            field_type=field_type,
            normalized_value=token.value,
            raw_value=token.raw,
            currency=token.currency if token.currency != Currency.UNKNOWN else Currency.UNKNOWN,
            unit=unit,
            source_clause=clause.clause_id,
            source_page=clause.source_page,
            confidence=confidence,
            reasoning=reasoning,
            evidence=[FinancialEvidence(rule=str(matched_label), matched_text=token.raw, source_text=text[:200], score=strength)],
            value_kind=kind,
            basis=token.basis,
            annualized_value=token.annualized,
            document_reference=clause.document_reference,
        )
