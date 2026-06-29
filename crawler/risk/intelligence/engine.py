"""Risk Intelligence orchestrator (requirements 1, 7, 10, 11).

Consumes ONLY the structured Clause + Financial documents (duck-typed) — it never
parses OCR or re-runs extraction (requirement 1). Wires the analyzer, aggregator and
validator behind constructor injection and produces a :class:`RiskDocument` with a
borrower summary. Cross-document comparison is :meth:`compare`. Every public method
is defensive — malformed/None/empty input yields a degraded :class:`RiskDocument`,
never a crash (requirement 11).
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional

from .aggregator import WeightedRiskAggregator
from .analyzer import RuleBasedRiskAnalyzer
from .interfaces import ClauseRef, FinancialRef, RiskAggregator, RiskAnalyzer, RiskInput, RiskValidator
from .models import (
    CrossRiskFinding,
    Risk,
    RiskComparison,
    RiskDocument,
    RiskRelationship,
)
from .summary import build_summary
from .taxonomy import RiskLevel, RiskRelationshipType, RiskType
from .validation import DefaultRiskValidator

logger = logging.getLogger(__name__)

_PERCENT_FIELDS = {"INTEREST_RATE", "PENAL_INTEREST", "APR", "FLOATING_RATE", "FIXED_RATE",
                   "EFFECTIVE_INTEREST_RATE", "FORECLOSURE_CHARGES", "PREPAYMENT_CHARGES", "GST"}


class RiskIntelligenceEngine:
    """Turns structured intelligence into explainable borrower risk. All
    collaborators are injectable (requirement 10)."""

    def __init__(
        self,
        *,
        analyzer: Optional[RiskAnalyzer] = None,
        aggregator: Optional[RiskAggregator] = None,
        validator: Optional[RiskValidator] = None,
    ) -> None:
        self.analyzer = analyzer or RuleBasedRiskAnalyzer()
        self.aggregator = aggregator or WeightedRiskAggregator()
        self.validator = validator or DefaultRiskValidator()

    # -- public entry points ------------------------------------------------- #

    def analyze(
        self,
        clause_document: Any = None,
        financial_document: Any = None,
        *,
        document_type: str | None = None,
        reference: str | None = None,
    ) -> RiskDocument:
        """Assess borrower risk from the structured clause + financial documents."""
        try:
            data = self._build_input(clause_document, financial_document, document_type, reference)
            risks = self._safe(lambda: self.analyzer.analyze(data), [])
            self._link_relationships(risks)
            score, level = self._safe(lambda: self.aggregator.aggregate(risks), (0.0, RiskLevel.SAFE))
            validations = self._safe(lambda: self.validator.validate(data, risks), [])
            summary = self._safe(
                lambda: build_summary(risks, risk_level=level, missing_disclosures=data.missing_disclosures), None
            )
            return RiskDocument(
                document_reference=data.document_reference,
                document_type=data.document_type,
                risks=risks,
                overall_score=score,
                risk_level=level,
                validations=validations,
                summary=summary,
                metadata={"analyzer": getattr(self.analyzer, "name", "rule_based"), "risk_count": len(risks)},
                key_financials=self._key_financials(data),
                missing_disclosures=list(data.missing_disclosures),
                contradiction_count=data.contradictions,
            )
        except Exception as exc:  # never crash (requirement 11)
            logger.warning("Risk analysis failed for %s: %s", reference, exc)
            return RiskDocument(reference or "document", document_type or "UNKNOWN", metadata={"error": str(exc)})

    def compare(self, documents: list[RiskDocument]) -> RiskComparison:
        """Cross-document risk comparison (requirement 7)."""
        refs = [d.document_reference for d in documents]
        findings: list[CrossRiskFinding] = []
        try:
            findings.extend(self._missing_across(documents))
            findings.extend(self._conflicting_financials(documents))
            findings.extend(self._contradictory_clauses(documents))
        except Exception as exc:
            logger.warning("Risk comparison failed: %s", exc)
        inconsistent = any(f.kind in ("conflicting_financial", "missing_disclosure") for f in findings)
        return RiskComparison(documents=refs, findings=findings, overall_inconsistency=inconsistent)

    # -- input building (duck-typed, structured only) ------------------------ #

    @staticmethod
    def _build_input(clause_doc, financial_doc, document_type, reference) -> RiskInput:
        clauses: list[ClauseRef] = []
        financials: list[FinancialRef] = []
        missing: list[str] = []
        contradictions = 0
        validation_kinds: list[str] = []
        doc_type = document_type
        ref = reference

        if clause_doc is not None:
            for c in getattr(clause_doc, "clauses", []) or []:
                ct = getattr(getattr(c, "clause_type", None), "value", None) or str(getattr(c, "clause_type", "UNKNOWN"))
                clauses.append(ClauseRef(getattr(c, "clause_id", ""), ct,
                                         float(getattr(c, "confidence", 1.0) or 1.0), getattr(c, "source_page", None)))
            for m in getattr(clause_doc, "missing_mandatory", []) or []:
                mt = getattr(getattr(m, "clause_type", None), "value", None) or str(getattr(m, "clause_type", ""))
                if mt:
                    missing.append(mt)
            contradictions = len(getattr(clause_doc, "contradictions", []) or [])
            doc_type = doc_type or getattr(clause_doc, "document_type", None)
            ref = ref or getattr(clause_doc, "document_reference", None)

        if financial_doc is not None:
            for f in getattr(financial_doc, "fields", []) or []:
                ft = getattr(getattr(f, "field_type", None), "value", None) or str(getattr(f, "field_type", "UNKNOWN"))
                financials.append(FinancialRef(
                    getattr(f, "field_id", ""), ft, getattr(f, "normalized_value", None),
                    getattr(f, "annualized_value", None), float(getattr(f, "confidence", 1.0) or 1.0),
                    bool(getattr(f, "derived", False)), getattr(f, "source_clause", "") or "", getattr(f, "source_page", None)))
            for v in getattr(financial_doc, "validations", []) or []:
                kind = getattr(v, "kind", "")
                if kind:
                    validation_kinds.append(kind)
            doc_type = doc_type or getattr(financial_doc, "document_type", None)
            ref = ref or getattr(financial_doc, "document_reference", None)

        return RiskInput(ref or "document", doc_type or "UNKNOWN", clauses, financials,
                         missing, contradictions, validation_kinds)

    @staticmethod
    def _key_financials(data: RiskInput) -> dict[str, float]:
        """Best comparable value per field type (for cross-document comparison)."""
        best: dict[str, FinancialRef] = {}
        for f in data.financials:
            if f.derived:
                continue
            cur = best.get(f.field_type)
            if cur is None or f.confidence > cur.confidence:
                best[f.field_type] = f
        out: dict[str, float] = {}
        for ft, f in best.items():
            value = f.metric("annualized") if ft in _PERCENT_FIELDS else f.value
            if value is not None:
                out[ft] = value
        return out

    # -- relationships (requirement 3) --------------------------------------- #

    @staticmethod
    def _link_relationships(risks: list[Risk]) -> None:
        by_type = {r.risk_type: r for r in risks}
        # Semantic: variable EMI is derived from a floating rate.
        if RiskType.VARIABLE_EMI in by_type and RiskType.FLOATING_RATE in by_type:
            by_type[RiskType.VARIABLE_EMI].relationships.append(
                RiskRelationship(RiskRelationshipType.DERIVED_FROM, by_type[RiskType.FLOATING_RATE].risk_id,
                                 "variable EMI follows from the floating rate"))
        # Risks that share a matched clause or financial field are related.
        for i, a in enumerate(risks):
            a_refs = set(a.matched_clauses) | set(a.matched_financials)
            for b in risks[i + 1:]:
                if a_refs & (set(b.matched_clauses) | set(b.matched_financials)):
                    a.relationships.append(RiskRelationship(RiskRelationshipType.RELATED_TO, b.risk_id, "shared evidence"))
                    b.relationships.append(RiskRelationship(RiskRelationshipType.RELATED_TO, a.risk_id, "shared evidence"))

    # -- cross-document ------------------------------------------------------ #

    @staticmethod
    def _missing_across(documents) -> list[CrossRiskFinding]:
        findings = []
        for d in documents:
            for name in d.missing_disclosures:
                findings.append(CrossRiskFinding("missing_disclosure",
                                                 f"{name} is missing from {d.document_reference} ({d.document_type}).",
                                                 [d.document_reference]))
        return findings

    @staticmethod
    def _conflicting_financials(documents) -> list[CrossRiskFinding]:
        index: dict[str, list[tuple[str, float]]] = {}
        for d in documents:
            for ft, value in d.key_financials.items():
                index.setdefault(ft, []).append((d.document_reference, value))
        findings = []
        for ft, entries in index.items():
            if len({round(v, 4) for _, v in entries}) > 1:
                detail = f"{ft} differs across documents: " + ", ".join(f"{ref}={v}" for ref, v in entries)
                findings.append(CrossRiskFinding("conflicting_financial", detail, [ref for ref, _ in entries]))
        return findings

    @staticmethod
    def _contradictory_clauses(documents) -> list[CrossRiskFinding]:
        return [
            CrossRiskFinding("contradictory_clause",
                             f"{d.document_reference} contains {d.contradiction_count} contradictory clause(s).",
                             [d.document_reference])
            for d in documents if d.contradiction_count > 0
        ]

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default


# --------------------------------------------------------------------------- #
# Process-wide default engine (cached, thread-safe)
# --------------------------------------------------------------------------- #

_DEFAULT_ENGINE: Optional[RiskIntelligenceEngine] = None
_DEFAULT_LOCK = threading.Lock()


def get_default_engine() -> RiskIntelligenceEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_ENGINE is None:
                _DEFAULT_ENGINE = RiskIntelligenceEngine()
    return _DEFAULT_ENGINE
