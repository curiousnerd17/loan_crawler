"""Clause Intelligence orchestrator (requirements 11–15).

Wires the segmenter, classifier and analyzers behind constructor injection
(requirement 13) and produces the structured :class:`ClauseDocument`. It consumes
the **frozen OCR output model** by duck-typing (``pages → reading_order → blocks``),
so it neither imports nor couples to OCR internals (and never pulls OpenCV). Every
public method is defensive — malformed/empty input yields an empty result, never a
crash (requirement 15).
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional

from .analysis import (
    ContradictionDetector,
    DuplicateMerger,
    RbiMapper,
    RelationshipDetector,
    ValueExtractor,
    annualize_percent,
)
from .classifier import RuleBasedClauseClassifier
from .interfaces import ClauseClassifier, ClauseSegment, ClauseSegmenter, SourceLine
from .models import (
    Clause,
    ClauseComparison,
    ClauseDocument,
    ClauseRelationship,
    CrossDocumentFinding,
)
from .normalization import normalize_text
from .segmentation import StructuralSegmenter
from .taxonomy import ClauseType, RelationshipType

logger = logging.getLogger(__name__)

_PAGE_FURNITURE = {"header", "footer", "page_number"}


class ClauseIntelligenceEngine:
    """Understands a loan document's clauses. All collaborators are injectable."""

    def __init__(
        self,
        *,
        segmenter: Optional[ClauseSegmenter] = None,
        classifier: Optional[ClauseClassifier] = None,
        value_extractor: Optional[ValueExtractor] = None,
        duplicate_merger: Optional[DuplicateMerger] = None,
        contradiction_detector: Optional[ContradictionDetector] = None,
        relationship_detector: Optional[RelationshipDetector] = None,
        rbi_mapper: Optional[RbiMapper] = None,
        rules_path: str | None = None,
        rbi_rules_path: str | None = None,
    ) -> None:
        self.segmenter = segmenter or StructuralSegmenter()
        self.classifier = classifier or RuleBasedClauseClassifier(rules_path=rules_path)
        self.value_extractor = value_extractor or ValueExtractor()
        self.duplicate_merger = duplicate_merger or DuplicateMerger()
        self.contradiction_detector = contradiction_detector or ContradictionDetector()
        self.relationship_detector = relationship_detector or RelationshipDetector()
        self.rbi_mapper = rbi_mapper or RbiMapper(rules_path=rbi_rules_path)

    # -- public entry points ------------------------------------------------- #

    def analyze(
        self,
        ocr_document: Any,
        *,
        document_type: str | None = None,
        reference: str | None = None,
    ) -> ClauseDocument:
        """Analyze a (frozen) OCR document into a structured :class:`ClauseDocument`."""
        try:
            segments = self._segments_from_ocr(ocr_document)
            meta = getattr(ocr_document, "metadata", {}) or {}
            doc_type = document_type or meta.get("document_type") or "UNKNOWN"
            ref = reference or meta.get("source") or "document"
            language = getattr(ocr_document, "language", "en") or "en"
            return self._analyze_segments(segments, doc_type, ref, language)
        except Exception as exc:  # never crash the pipeline (requirement 15)
            logger.warning("Clause analysis failed for %s: %s", reference, exc)
            return ClauseDocument(reference or "document", document_type or "UNKNOWN", metadata={"error": str(exc)})

    def analyze_text(
        self,
        text: str,
        *,
        document_type: str = "UNKNOWN",
        reference: str = "document",
        language: str = "en",
    ) -> ClauseDocument:
        """Analyze raw text directly (single page) — convenient for tests/tools."""
        try:
            lines = [SourceLine(ln, 1) for ln in (text or "").splitlines() if ln.strip()]
            return self._analyze_lines(lines, document_type, reference, language)
        except Exception as exc:
            logger.warning("Clause analysis (text) failed for %s: %s", reference, exc)
            return ClauseDocument(reference, document_type, metadata={"error": str(exc)})

    def compare(self, documents: list[ClauseDocument]) -> ClauseComparison:
        """Compare multiple documents of one loan for inconsistencies (requirement 11)."""
        refs = [d.document_reference for d in documents]
        findings: list[CrossDocumentFinding] = []
        try:
            findings.extend(self._value_inconsistencies(documents))
            findings.extend(self._missing_disclosures(documents))
        except Exception as exc:  # never crash
            logger.warning("Clause comparison failed: %s", exc)
        return ClauseComparison(documents=refs, findings=findings)

    # -- core pipeline ------------------------------------------------------- #

    def _analyze_lines(self, lines, document_type, reference, language) -> ClauseDocument:
        segments = self._safe(lambda: self.segmenter.segment(lines), [])
        return self._analyze_segments(segments, document_type, reference, language)

    def _analyze_segments(self, segments, document_type, reference, language) -> ClauseDocument:
        clauses: list[Clause] = []
        for segment in segments:
            classification = self._safe(lambda s=segment: self.classifier.classify(s), None)
            if classification is None:
                continue
            clause = Clause(
                clause_id=segment.segment_id,
                clause_type=classification.clause_type,
                confidence=classification.confidence,
                source_page=segment.source_page,
                heading=segment.heading,
                original_text=segment.text,
                normalized_text=normalize_text(segment.text),
                reasoning=classification.reasoning,
                evidence=classification.evidence,
                document_reference=reference,
                source_pages=list(segment.source_pages),
                path=segment.path,
            )
            clause.extracted_values = self._safe(lambda c=clause: self.value_extractor.extract(c), {})
            clauses.append(clause)

        clauses = self._safe(lambda: self.duplicate_merger.merge(clauses), clauses)  # req 8
        self._safe(lambda: self.relationship_detector.detect(clauses), None)         # req 7
        self._safe(lambda: self.rbi_mapper.annotate(clauses), None)                  # req 6
        present = {c.clause_type for c in clauses}
        missing = self._safe(lambda: self.rbi_mapper.missing_mandatory(document_type, present), [])  # req 9
        contradictions = self._safe(lambda: self.contradiction_detector.detect(clauses), [])         # req 10
        self._link_contradictions(clauses, contradictions)

        return ClauseDocument(
            document_reference=reference,
            document_type=document_type,
            clauses=clauses,
            missing_mandatory=missing,
            contradictions=contradictions,
            language=language,
            metadata={
                "classifier": getattr(self.classifier, "name", "rule_based"),
                "segment_count": len(segments),
                "clause_count": len(clauses),
            },
        )

    def _segments_from_ocr(self, ocr_document: Any) -> list[ClauseSegment]:
        """Build clause segments from the OCR output model (duck-typed).

        Prose blocks are routed through the segmenter; structured **tables** (KFS
        fee tables, Schedule of Charges) are turned into one segment per row at
        their reading-order position (audit M2). Header/footer/page-number blocks
        are skipped. A run of prose that spans a page break is segmented together,
        so multi-page clauses are preserved; tables interrupt that run at their
        position so the table appears where it physically sits.
        """
        stream = self._ordered_ocr_items(ocr_document)
        segments: list[ClauseSegment] = []
        buffer: list[SourceLine] = []
        counter = 0

        def flush_prose() -> None:
            nonlocal counter
            if not buffer:
                return
            for seg in self._safe(lambda: self.segmenter.segment(list(buffer)), []):
                counter += 1
                seg.segment_id = f"seg-{counter}"
                segments.append(seg)
            buffer.clear()

        for kind, obj, page_number in stream:
            if kind == "text":
                buffer.append(SourceLine(obj, page_number))
            else:  # table interrupts the prose run, preserving its position
                flush_prose()
                for seg in self._table_segments(obj, page_number):
                    counter += 1
                    seg.segment_id = f"seg-{counter}"
                    segments.append(seg)
        flush_prose()
        return segments

    @staticmethod
    def _ordered_ocr_items(ocr_document: Any) -> list[tuple[str, Any, Any]]:
        """Reading-ordered (kind, payload, page) items: text blocks + tables."""
        items: list[tuple[str, Any, Any]] = []
        for page in getattr(ocr_document, "pages", []) or []:
            page_number = getattr(page, "page_number", None)
            page_items: list[tuple[float, str, Any]] = []
            blocks = getattr(page, "reading_order", None)
            if blocks is None:
                blocks = getattr(page, "text_blocks", []) or []
            for block in blocks:
                role = getattr(getattr(block, "role", None), "value", "body")
                if role in _PAGE_FURNITURE:
                    continue
                text = (getattr(block, "text", "") or "").strip()
                if text:
                    order = getattr(block, "reading_order", 0)
                    page_items.append((order if order is not None and order >= 0 else 1e9, "text", text))
            for table in getattr(page, "tables", []) or []:
                order = getattr(table, "reading_order", -1)
                page_items.append((order if order is not None and order >= 0 else 1e9, "table", table))
            page_items.sort(key=lambda it: it[0])
            for _order, kind, payload in page_items:
                items.append((kind, payload, page_number))
        return items

    @staticmethod
    def _table_segments(table: Any, default_page: Any) -> list[ClauseSegment]:
        """Convert a structured OCR table into one clause segment per data row."""
        rows = getattr(table, "rows", None) or []
        if not rows:
            return []
        page = getattr(table, "page_number", default_page)
        pages = [page] if page is not None else []

        caption = ""
        data_rows = rows
        first = [c for c in rows[0] if (c or "").strip()]
        # A first row of short, digit-free cells is a header (column labels).
        if len(rows) > 1 and first and all(
            len(cell.split()) <= 3 and not any(ch.isdigit() for ch in cell) for cell in first
        ):
            caption = " / ".join(first)
            data_rows = rows[1:]

        segments: list[ClauseSegment] = []
        for index, row in enumerate(data_rows):
            cells = [(c or "").strip() for c in row if (c or "").strip()]
            if not cells:
                continue
            segments.append(
                ClauseSegment(
                    segment_id="",
                    heading=caption,
                    text=" ".join(cells),
                    source_pages=list(pages),
                    path=f"table:{index}",
                    marker="",
                    depth=0,
                )
            )
        return segments

    @staticmethod
    def _link_contradictions(clauses: list[Clause], contradictions) -> None:
        by_id = {c.clause_id: c for c in clauses}
        for con in contradictions:
            a, b = by_id.get(con.clause_id_a), by_id.get(con.clause_id_b)
            if a is not None and b is not None:
                a.relationships.append(ClauseRelationship(RelationshipType.CONTRADICTS, b.clause_id, con.detail))
                b.relationships.append(ClauseRelationship(RelationshipType.CONTRADICTS, a.clause_id, con.detail))

    # -- multi-document ------------------------------------------------------ #

    def _value_inconsistencies(self, documents) -> list[CrossDocumentFinding]:
        # (ref, raw value, comparable value) — percentages compared annualized (M1).
        index: dict[tuple[ClauseType, str], list[tuple[str, float, float]]] = {}
        for doc in documents:
            for clause in doc.clauses:
                for field, value in clause.extracted_values.items():
                    comparable = annualize_percent(value, clause.normalized_text) if field == "percent" else value
                    index.setdefault((clause.clause_type, field), []).append(
                        (doc.document_reference, value, comparable)
                    )
        findings: list[CrossDocumentFinding] = []
        for (clause_type, field), entries in index.items():
            if len({cmp for _, _, cmp in entries}) > 1:
                detail = f"{clause_type.value} {field} differs across documents: " + ", ".join(
                    f"{ref}={raw}" for ref, raw, _ in entries
                )
                findings.append(
                    CrossDocumentFinding("inconsistency", clause_type, detail, [ref for ref, _, _ in entries])
                )
        return findings

    def _missing_disclosures(self, documents) -> list[CrossDocumentFinding]:
        """A mandatory clause (per the document's own RBI rules) that is absent here
        but disclosed elsewhere in the loan. Mandatory requirements are never
        compared across incompatible document types — each document is judged only
        against the RBI policy for *its* type (audit M3)."""
        if not documents:
            return []
        disclosed_anywhere: set[ClauseType] = set().union(*[d.clause_types for d in documents])
        findings: list[CrossDocumentFinding] = []
        for doc in documents:
            mandatory = set(self.rbi_mapper.config.mandatory_for(doc.document_type))
            for clause_type in mandatory:
                if clause_type in doc.clause_types:
                    continue
                if clause_type not in disclosed_anywhere:
                    continue  # not disclosed anywhere → cannot assert it as a cross-doc gap
                detail = (
                    f"{clause_type.value} is mandatory for {doc.document_type} and disclosed elsewhere "
                    f"in the loan, but absent in {doc.document_reference}"
                )
                findings.append(CrossDocumentFinding("missing_disclosure", clause_type, detail, [doc.document_reference]))
        return findings

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default


# --------------------------------------------------------------------------- #
# Process-wide default engine (cached, thread-safe)
# --------------------------------------------------------------------------- #

_DEFAULT_ENGINE: Optional[ClauseIntelligenceEngine] = None
_DEFAULT_LOCK = threading.Lock()


def get_default_engine() -> ClauseIntelligenceEngine:
    """Return a cached default engine (collaborators are stateless and reusable)."""
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_ENGINE is None:
                _DEFAULT_ENGINE = ClauseIntelligenceEngine()
    return _DEFAULT_ENGINE
