"""Rule-based risk analyzer (requirements 2, 4, 5).

Evaluates the config-driven rules against a :class:`RiskInput` and produces
explainable :class:`Risk` objects — each with the clauses and financial fields that
triggered it, supporting evidence and a reasoning string. No ML, no opaque scores.

This is the default :class:`RiskAnalyzer`; a future ML analyzer implements the same
interface and is injected unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .config import RiskRule, load_risk_rules
from .interfaces import RiskAnalyzer, RiskInput
from .models import Risk, RiskEvidence
from .taxonomy import RiskType

_OPS = {
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    "<": lambda a, b: a < b,
    "==": lambda a, b: a == b,
}


@dataclass
class _Match:
    clauses: list[str]
    financials: list[str]
    evidence: list[RiskEvidence]
    confidences: list[float]


class RuleBasedRiskAnalyzer(RiskAnalyzer):
    name = "rule_based"

    def __init__(self, *, rules_path: str | None = None) -> None:
        self._rules = load_risk_rules(rules_path)

    def analyze(self, data: RiskInput) -> list[Risk]:
        best: dict[RiskType, Risk] = {}
        for rule in self._rules:
            evidence = self._evaluate(rule, data)
            if evidence is None:
                continue
            risk = self._build(rule, evidence)
            current = best.get(rule.risk_type)
            if current is None or risk.severity.rank > current.severity.rank:
                if current is not None:                       # merge weaker rule's evidence in
                    risk = self._merge(risk, current)
                best[rule.risk_type] = risk
            elif current is not None:
                best[rule.risk_type] = self._merge(current, risk)
        return sorted(best.values(), key=lambda r: (-r.severity.rank, r.risk_type.value))

    # -- rule evaluation ----------------------------------------------------- #

    def _evaluate(self, rule: RiskRule, data: RiskInput) -> Optional["_Match"]:
        when = rule.when
        clauses: list[str] = []
        financials: list[str] = []
        evidence: list[RiskEvidence] = []
        confidences: list[float] = []

        if "clause_any" in when:
            matched = [c for t in when["clause_any"] for c in data.clauses_of(t)]
            if not matched:
                return None
            for c in matched:
                clauses.append(c.clause_id)
                confidences.append(c.confidence)
                evidence.append(RiskEvidence("clause", c.clause_id, f"{c.clause_type} clause", c.confidence))

        if "clause_all" in when:
            present = data.clause_types()
            if not all(t in present for t in when["clause_all"]):
                return None
            for t in when["clause_all"]:
                for c in data.clauses_of(t):
                    clauses.append(c.clause_id)
                    confidences.append(c.confidence)
                    evidence.append(RiskEvidence("clause", c.clause_id, f"{c.clause_type} clause", c.confidence))

        if "financial" in when:
            for cond in when["financial"]:
                ok = False
                for f in data.financials_of(cond["field"]):
                    actual = f.metric(cond.get("metric", "value"))
                    if actual is not None and _OPS.get(cond["op"], lambda a, b: False)(actual, cond["value"]):
                        ok = True
                        financials.append(f.field_id)
                        confidences.append(f.confidence)
                        evidence.append(RiskEvidence(
                            "financial", f.field_id,
                            f"{f.field_type} {cond.get('metric', 'value')}={actual} {cond['op']} {cond['value']}", f.confidence))
                if not ok:
                    return None

        if "financial_present" in when:
            matched = [f for t in when["financial_present"] for f in data.financials_of(t)]
            if not matched:
                return None
            for f in matched:
                financials.append(f.field_id)
                confidences.append(f.confidence)
                evidence.append(RiskEvidence("financial", f.field_id, f"{f.field_type} disclosed", f.confidence))

        if when.get("missing"):
            if not data.missing_disclosures:
                return None
            for name in data.missing_disclosures:
                evidence.append(RiskEvidence("missing", name, f"mandatory disclosure '{name}' is absent", 0.9))
            confidences.append(0.9)

        if when.get("contradictions"):
            if data.contradictions <= 0:
                return None
            evidence.append(RiskEvidence("contradiction", "contradictions", f"{data.contradictions} contradictory clause(s)", 0.85))
            confidences.append(0.85)

        if "validation_any" in when:
            kinds = [k for k in when["validation_any"] if k in data.validation_kinds]
            if not kinds:
                return None
            for k in kinds:
                evidence.append(RiskEvidence("validation", k, f"validation finding '{k}'", 0.85))
            confidences.append(0.85)

        if not evidence:
            return None
        return _Match(clauses, financials, evidence, confidences)

    def _build(self, rule: RiskRule, match: "_Match") -> Risk:
        confidence = round(sum(match.confidences) / len(match.confidences), 4) if match.confidences else 0.8
        reasoning = (
            f"{rule.risk_type.value} ({rule.severity.value}) fired by rule '{rule.id}': {rule.explanation} "
            f"[{len(match.clauses)} clause(s), {len(match.financials)} financial field(s)]"
        )
        return Risk(
            risk_id=f"risk:{rule.risk_type.value}",
            risk_type=rule.risk_type,
            severity=rule.severity,
            confidence=confidence,
            explanation=rule.explanation,
            reasoning=reasoning,
            rule_id=rule.id,
            weight=rule.weight,
            matched_clauses=list(dict.fromkeys(match.clauses)),
            matched_financials=list(dict.fromkeys(match.financials)),
            evidence=match.evidence,
        )

    @staticmethod
    def _merge(primary: Risk, secondary: Risk) -> Risk:
        primary.matched_clauses = list(dict.fromkeys(primary.matched_clauses + secondary.matched_clauses))
        primary.matched_financials = list(dict.fromkeys(primary.matched_financials + secondary.matched_financials))
        primary.evidence = primary.evidence + secondary.evidence
        primary.confidence = round(max(primary.confidence, secondary.confidence), 4)
        return primary
