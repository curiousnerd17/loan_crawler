"""Financial Intelligence orchestrator (requirements 5, 6, 7, 11–13).

Consumes the frozen Clause Intelligence output (``ClauseDocument`` → ``Clause``) by
duck-typing — the clause is the **primary source**; raw OCR is never re-parsed. Wires
the extractor, calculator and validator behind constructor injection and produces a
structured :class:`FinancialDocument`. Cross-document comparison (requirement 6) is
``compare``. Every public method is defensive — bad input yields an empty result,
never a crash (requirement 13).
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional

from .calculator import DerivedCalculator
from .config import load_mandatory_disclosures
from .extractor import RuleBasedFieldExtractor
from .interfaces import Calculator, ClauseView, FieldExtractor, Validator
from .models import (
    CrossDocFinancialFinding,
    FinancialComparison,
    FinancialDocument,
    FinancialField,
    FinancialRelationship,
)
from .taxonomy import FinancialFieldType, FinancialRelationshipType, ValueKind
from .validation import FinancialValidator

logger = logging.getLogger(__name__)


class FinancialIntelligenceEngine:
    """Extracts, normalizes, validates and explains financial values. All
    collaborators are injectable (requirement 11)."""

    def __init__(
        self,
        *,
        extractor: Optional[FieldExtractor] = None,
        calculator: Optional[Calculator] = None,
        validator: Optional[Validator] = None,
    ) -> None:
        self.extractor = extractor or RuleBasedFieldExtractor()
        self.calculator = calculator or DerivedCalculator()
        self.validator = validator or FinancialValidator()

    # -- public entry points ------------------------------------------------- #

    def analyze(
        self,
        clause_document: Any,
        *,
        document_type: str | None = None,
        reference: str | None = None,
    ) -> FinancialDocument:
        """Analyze a Clause Intelligence ``ClauseDocument`` into a ``FinancialDocument``."""
        try:
            ref = reference or getattr(clause_document, "document_reference", None) or "document"
            doc_type = document_type or getattr(clause_document, "document_type", None) or "UNKNOWN"
            views = self._views(clause_document, ref)
            return self._analyze_views(views, doc_type, ref)
        except Exception as exc:  # never crash the pipeline (requirement 13)
            logger.warning("Financial analysis failed for %s: %s", reference, exc)
            return FinancialDocument(reference or "document", document_type or "UNKNOWN", metadata={"error": str(exc)})

    def analyze_clauses(
        self,
        clauses: list[Any],
        *,
        document_type: str = "UNKNOWN",
        reference: str = "document",
    ) -> FinancialDocument:
        """Analyze a bare list of clauses (clause objects or ClauseViews)."""
        try:
            views = [c if isinstance(c, ClauseView) else self._view_of(c, reference) for c in clauses]
            views = [v for v in views if v is not None]
            return self._analyze_views(views, document_type, reference)
        except Exception as exc:
            logger.warning("Financial analysis (clauses) failed: %s", exc)
            return FinancialDocument(reference, document_type, metadata={"error": str(exc)})

    def compare(self, documents: list[FinancialDocument]) -> FinancialComparison:
        """Cross-document financial validation (requirement 6)."""
        refs = [d.document_reference for d in documents]
        findings: list[CrossDocFinancialFinding] = []
        try:
            findings.extend(self._inconsistencies(documents))
            findings.extend(self._missing_disclosures(documents))
        except Exception as exc:
            logger.warning("Financial comparison failed: %s", exc)
        return FinancialComparison(documents=refs, findings=findings)

    # -- core ---------------------------------------------------------------- #

    def _analyze_views(self, views: list[ClauseView], document_type: str, reference: str) -> FinancialDocument:
        fields: list[FinancialField] = []
        for view in views:
            fields.extend(self._safe(lambda v=view: self.extractor.extract(v), []))
        self._link_disclosed_in(fields, reference, document_type)        # req 7: disclosed_in
        derived = self._safe(lambda: self.calculator.derive(fields), [])  # req 9: derived_from / calculated_from
        fields.extend(derived)
        validations = self._safe(lambda: self.validator.validate(fields), [])
        self._link_relationships(fields, validations)                    # req 7: conflicts_with / validated_against
        return FinancialDocument(
            document_reference=reference,
            document_type=document_type,
            fields=fields,
            validations=validations,
            metadata={
                "extractor": getattr(self.extractor, "name", "rule_based"),
                "field_count": len(fields),
                "derived_count": sum(1 for f in fields if f.derived),
            },
        )

    def _views(self, clause_document: Any, reference: str) -> list[ClauseView]:
        views: list[ClauseView] = []
        for index, clause in enumerate(getattr(clause_document, "clauses", []) or []):
            view = self._view_of(clause, reference, index)
            if view is not None:
                views.append(view)
        return views

    @staticmethod
    def _view_of(clause: Any, reference: str, index: int = 0) -> ClauseView | None:
        text = (getattr(clause, "normalized_text", "") or getattr(clause, "original_text", "") or "").strip()
        if not text:
            return None
        clause_type = getattr(getattr(clause, "clause_type", None), "value", None) or str(getattr(clause, "clause_type", "UNKNOWN"))
        return ClauseView(
            clause_id=getattr(clause, "clause_id", f"clause-{index}"),
            clause_type=clause_type,
            text=text,
            source_page=getattr(clause, "source_page", None),
            confidence=float(getattr(clause, "confidence", 1.0) or 1.0),
            document_reference=getattr(clause, "document_reference", "") or reference,
            heading=getattr(clause, "heading", "") or "",
        )

    @staticmethod
    def _link_disclosed_in(fields: list[FinancialField], reference: str, document_type: str) -> None:
        """Each extracted (non-derived) value is disclosed in this document (req 7)."""
        for f in fields:
            if not f.derived:
                f.relationships.append(
                    FinancialRelationship(
                        FinancialRelationshipType.DISCLOSED_IN, reference,
                        f"disclosed in {document_type} document {reference}",
                    )
                )

    @staticmethod
    def _link_relationships(fields: list[FinancialField], validations) -> None:
        """Conflicting values → conflicts_with; duplicate disclosures → validated_against (req 7)."""
        by_id = {f.field_id: f for f in fields}
        kinds = {
            "conflicting_disclosure": FinancialRelationshipType.CONFLICTS_WITH,
            "duplicate": FinancialRelationshipType.VALIDATED_AGAINST,
        }
        for finding in validations:
            rel = kinds.get(finding.kind)
            if rel is None:
                continue
            ids = finding.field_ids
            for a in ids:
                for b in ids:
                    if a != b and a in by_id:
                        by_id[a].relationships.append(FinancialRelationship(rel, b, finding.detail))

    # -- cross-document ------------------------------------------------------ #

    def _inconsistencies(self, documents) -> list[CrossDocFinancialFinding]:
        index: dict[FinancialFieldType, list[tuple[str, float, float]]] = {}
        for doc in documents:
            best = self._best_by_type(doc.fields)
            for field_type, f in best.items():
                comparable = self._comparable(f)
                if comparable is not None:
                    index.setdefault(field_type, []).append((doc.document_reference, comparable, f.normalized_value))
        findings: list[CrossDocFinancialFinding] = []
        for field_type, entries in index.items():
            if len({cmp for _, cmp, _ in entries}) > 1:
                detail = f"{field_type.value} differs across documents: " + ", ".join(
                    f"{ref}={raw}" for ref, _, raw in entries
                )
                findings.append(CrossDocFinancialFinding("inconsistency", field_type, detail, [r for r, _, _ in entries]))
        return findings

    def _missing_disclosures(self, documents) -> list[CrossDocFinancialFinding]:
        """Mandatory-aware missing disclosures (audit M3).

        A field is reported missing only when it is mandatory for *that* document's
        own type (per the config-driven rules) AND disclosed elsewhere in the loan —
        never merely because another, incompatible document type contains it.
        """
        if len(documents) < 2:
            return []
        mandatory_by_doc_type = load_mandatory_disclosures()
        present_by_doc = {d.document_reference: {f.field_type for f in d.fields if not f.derived} for d in documents}
        disclosed_anywhere: set[FinancialFieldType] = set().union(*present_by_doc.values()) if present_by_doc else set()
        findings: list[CrossDocFinancialFinding] = []
        for doc in documents:
            mandatory = mandatory_by_doc_type.get((doc.document_type or "").upper(), ())
            present = present_by_doc.get(doc.document_reference, set())
            for field_type in mandatory:
                if field_type in present or field_type not in disclosed_anywhere:
                    continue
                detail = (
                    f"{field_type.value} is a mandatory disclosure for {doc.document_type} and is disclosed "
                    f"elsewhere in the loan, but absent in {doc.document_reference}"
                )
                findings.append(CrossDocFinancialFinding("missing_disclosure", field_type, detail, [doc.document_reference]))
        return findings

    @staticmethod
    def _best_by_type(fields: list[FinancialField]) -> dict[FinancialFieldType, FinancialField]:
        best: dict[FinancialFieldType, FinancialField] = {}
        for f in fields:
            if f.derived or f.field_type == FinancialFieldType.UNKNOWN:
                continue
            cur = best.get(f.field_type)
            if cur is None or f.confidence > cur.confidence:
                best[f.field_type] = f
        return best

    @staticmethod
    def _comparable(f: FinancialField) -> float | None:
        if f.value_kind == ValueKind.PERCENT and f.annualized_value is not None:
            return f.annualized_value
        return f.normalized_value

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default


# --------------------------------------------------------------------------- #
# Process-wide default engine (cached, thread-safe)
# --------------------------------------------------------------------------- #

_DEFAULT_ENGINE: Optional[FinancialIntelligenceEngine] = None
_DEFAULT_LOCK = threading.Lock()


def get_default_engine() -> FinancialIntelligenceEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_ENGINE is None:
                _DEFAULT_ENGINE = FinancialIntelligenceEngine()
    return _DEFAULT_ENGINE
