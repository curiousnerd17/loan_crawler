"""Knowledge Graph orchestrator (requirements 1, 5, 7, 8, 11, 12).

Consumes ONLY the structured outputs of the frozen phases — ``ClassificationResult``,
``OcrDocument``, ``ClauseDocument``, ``FinancialDocument``, ``RiskDocument`` — all
duck-typed. It never parses PDFs, OCRs, classifies, extracts clauses/financials or
scores risk; those phases are complete. All upstream coupling lives in
:meth:`_distill`, which turns any subset of the five documents into the neutral
:class:`SourceDocument`; the injectable strategies (builder / resolver / relationship
resolver / validator / serializers) see only that neutral view (requirement 8).

The pipeline is: build per-document nodes + structural edges → resolve entities
(merge true duplicates, requirement 2) → add mapped + cross-document edges
(requirements 3, 9) → dedup edges → validate (requirement 10) → assemble a
serialisable :class:`GraphDocument` (requirement 11). Every public method is
defensive: malformed / ``None`` / empty input yields a degraded ``GraphDocument``
with the error in metadata — it never raises (requirement 7). The engine holds only
immutable config and stateless strategies, and each call uses local state only, so it
is safe for concurrent workers (requirement 5).
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Optional

from .builder import DefaultGraphBuilder
from .config import GraphConfig, load_graph_config
from .identifiers import normalize_key
from .interfaces import (
    BuildResult,
    ClauseView,
    EntityView,
    FinancialView,
    GraphBuilder,
    GraphSerializer,
    GraphValidator,
    RelationshipResolver,
    RelationView,
    ResolutionResult,
    RiskView,
    SourceDocument,
    EntityResolver,
)
from .models import GraphDocument, Relationship
from .relationships import ConfigRelationshipResolver
from .resolution import DefaultEntityResolver
from .serialization import default_serializers
from .validation import DefaultGraphValidator

logger = logging.getLogger(__name__)

_UNKNOWN = {"", "unknown", "n/a", "none"}
_TEXT_LIMIT = 280

# Keys accepted per item by :meth:`build_documents` (also the kwargs of :meth:`build`).
_DISTILL_KEYS = frozenset({
    "classification", "ocr", "clause", "financial", "risk",
    "reference", "document_type", "version", "version_group", "supersedes",
    "content_hash", "institution", "product", "entities",
})


class KnowledgeGraphEngine:
    """Builds a :class:`GraphDocument` from structured intelligence. All
    collaborators are injectable (requirement 8)."""

    def __init__(
        self,
        *,
        builder: Optional[GraphBuilder] = None,
        resolver: Optional[EntityResolver] = None,
        relationship_resolver: Optional[RelationshipResolver] = None,
        validator: Optional[GraphValidator] = None,
        serializers: Optional[list[GraphSerializer]] = None,
        config: Optional[GraphConfig] = None,
    ) -> None:
        self._config = config or load_graph_config()
        self.builder = builder or DefaultGraphBuilder(config=self._config)
        self.resolver = resolver or DefaultEntityResolver(config=self._config)
        self.relationship_resolver = relationship_resolver or ConfigRelationshipResolver(config=self._config)
        self.validator = validator or DefaultGraphValidator()
        self._serializers = {s.fmt: s for s in (serializers or default_serializers())}

    # -- public entry points ------------------------------------------------- #

    def build(
        self,
        *,
        classification: Any = None,
        ocr: Any = None,
        clause: Any = None,
        financial: Any = None,
        risk: Any = None,
        reference: Optional[str] = None,
        document_type: Optional[str] = None,
        version: Optional[str] = None,
        version_group: Optional[str] = None,
        supersedes: Optional[str] = None,
        content_hash: Optional[str] = None,
        institution: Optional[str] = None,
        product: Optional[str] = None,
        entities: Any = None,
    ) -> GraphDocument:
        """Build a graph for a single document from any subset of the five inputs."""
        try:
            source = self._distill(
                classification=classification, ocr=ocr, clause=clause, financial=financial, risk=risk,
                reference=reference, document_type=document_type, version=version,
                version_group=version_group, supersedes=supersedes, content_hash=content_hash,
                institution=institution, product=product, entities=entities,
            )
            return self._assemble([source])
        except Exception as exc:  # never crash (requirement 7)
            logger.warning("Graph build failed for %s: %s", reference, exc)
            return self._degraded(str(exc))

    def build_documents(self, items: list[Any]) -> GraphDocument:
        """Build one cross-linked graph over many documents (requirement 9).

        Each item is either a :class:`SourceDocument` or a mapping of the same kwargs
        accepted by :meth:`build`."""
        try:
            sources: list[SourceDocument] = []
            for item in (items or []):
                source = self._distill_item(item)
                if source is not None:
                    sources.append(source)
            return self._assemble(sources)
        except Exception as exc:  # never crash (requirement 7)
            logger.warning("Multi-document graph build failed: %s", exc)
            return self._degraded(str(exc))

    # -- serialization ------------------------------------------------------- #

    def serialize(self, graph: GraphDocument, fmt: str = "json") -> Any:
        serializer = self._serializers.get(fmt)
        if serializer is None:
            raise KeyError(f"no serializer for format {fmt!r}; available: {sorted(self._serializers)}")
        return serializer.serialize(graph)

    def register_serializer(self, serializer: GraphSerializer) -> None:
        self._serializers[serializer.fmt] = serializer

    @property
    def formats(self) -> list[str]:
        return sorted(self._serializers)

    # -- assembly ------------------------------------------------------------ #

    def _assemble(self, sources: list[SourceDocument]) -> GraphDocument:
        raw_nodes = []
        raw_edges: list[Relationship] = []
        for source in sources:
            result = self._safe(lambda s=source: self.builder.build(s))
            if isinstance(result, BuildResult):
                raw_nodes.extend(result.nodes)
                raw_edges.extend(result.relationships)

        resolution = self._safe(lambda: self.resolver.resolve(raw_nodes))
        if not isinstance(resolution, ResolutionResult):
            resolution = ResolutionResult(nodes=raw_nodes, duplicate_edges=[], merged_count=0)
        nodes = resolution.nodes
        nodes_by_id = {n.id: n for n in nodes}

        mapped = self._safe(lambda: self.relationship_resolver.resolve(sources, nodes_by_id)) or []
        edges = self._dedup_edges(list(raw_edges) + list(mapped) + list(resolution.duplicate_edges))

        validations = self._safe(lambda: self.validator.validate(nodes, edges)) or []

        graph = GraphDocument(
            nodes=nodes,
            relationships=edges,
            validations=validations,
            metadata={
                "builder": getattr(self.builder, "name", "rule_based"),
                "resolver": getattr(self.resolver, "name", "deterministic"),
                "relationship_resolver": getattr(self.relationship_resolver, "name", "config_driven"),
                "validator": getattr(self.validator, "name", "default"),
                "config_schema_version": self._config.schema_version,
                "documents": [s.reference for s in sources],
            },
        )
        graph.recompute_statistics(
            document_count=len({s.reference for s in sources}),
            merged_node_count=resolution.merged_count,
        )
        return graph

    def _degraded(self, error: str) -> GraphDocument:
        graph = GraphDocument(metadata={"error": error})
        graph.recompute_statistics(document_count=0, merged_node_count=0)
        return graph

    def _dedup_edges(self, edges: list[Relationship]) -> list[Relationship]:
        """Collapse edges that share an ID (same type+endpoints), unioning evidence
        and keeping the highest confidence. Deterministic first-seen ordering."""
        merged: dict[str, Relationship] = {}
        order: list[str] = []
        for edge in edges:
            current = merged.get(edge.id)
            if current is None:
                merged[edge.id] = edge
                order.append(edge.id)
                continue
            seen = {(e.kind, e.reference, e.detail) for e in current.evidence}
            for e in edge.evidence:
                signature = (e.kind, e.reference, e.detail)
                if signature not in seen:
                    current.evidence.append(e)
                    seen.add(signature)
            current.confidence = max(current.confidence, edge.confidence)
            for key, value in edge.properties.items():
                current.properties.setdefault(key, value)
        return [merged[i] for i in order]

    # -- distillation (the only place that touches the frozen documents) ----- #

    def _distill_item(self, item: Any) -> Optional[SourceDocument]:
        if isinstance(item, SourceDocument):
            return item
        if isinstance(item, dict):
            kwargs = {k: v for k, v in item.items() if k in _DISTILL_KEYS}
            return self._distill(**kwargs)
        # Unknown item shape — skip rather than crash (requirement 7).
        logger.warning("Skipping unsupported graph build item of type %s", type(item).__name__)
        return None

    def _distill(
        self,
        *,
        classification: Any = None,
        ocr: Any = None,
        clause: Any = None,
        financial: Any = None,
        risk: Any = None,
        reference: Optional[str] = None,
        document_type: Optional[str] = None,
        version: Optional[str] = None,
        version_group: Optional[str] = None,
        supersedes: Optional[str] = None,
        content_hash: Optional[str] = None,
        institution: Optional[str] = None,
        product: Optional[str] = None,
        entities: Any = None,
    ) -> SourceDocument:
        ref = (reference or _attr(clause, "document_reference") or _attr(financial, "document_reference")
               or _attr(risk, "document_reference") or _meta(ocr, "source") or "document")
        doc_type = (document_type or _pred_label(classification, "document_type")
                    or _attr(clause, "document_type") or _attr(financial, "document_type")
                    or _attr(risk, "document_type") or "UNKNOWN")
        language = _attr(ocr, "language") or _attr(clause, "language") or "en"

        inst = institution if _usable(institution) else _pred_label(classification, "institution")
        prod = product if _usable(product) else _pred_label(classification, "product")

        return SourceDocument(
            reference=str(ref),
            document_type=str(doc_type),
            language=str(language),
            institution=inst,
            institution_confidence=_pred_conf(classification, "institution"),
            product=prod,
            product_confidence=_pred_conf(classification, "product"),
            version=version,
            version_group=version_group,
            supersedes_reference=supersedes,
            content_hash=content_hash or _meta(ocr, "content_hash") or _meta(ocr, "sha256") or _fingerprint(ocr),
            clauses=self._clause_views(clause),
            financials=self._financial_views(financial),
            risks=self._risk_views(risk),
            regulations=self._regulations(clause),
            missing_mandatory=self._missing(clause),
            entities=self._entity_views(entities, ocr),
            document_confidence=_pred_conf(classification, "document_type") if classification is not None else 1.0,
            metadata={
                "has_classification": classification is not None,
                "has_ocr": ocr is not None,
                "has_clause": clause is not None,
                "has_financial": financial is not None,
                "has_risk": risk is not None,
            },
        )

    @staticmethod
    def _clause_views(clause_doc: Any) -> list[ClauseView]:
        views: list[ClauseView] = []
        for c in _iter(clause_doc, "clauses"):
            rels = tuple(
                RelationView(_enum(getattr(r, "type", None)), str(getattr(r, "target_clause_id", "")),
                             str(getattr(r, "reason", "") or ""))
                for r in (getattr(c, "relationships", []) or []) if getattr(r, "target_clause_id", None)
            )
            text = (getattr(c, "normalized_text", "") or getattr(c, "original_text", "") or "")[:_TEXT_LIMIT]
            views.append(ClauseView(
                clause_id=str(getattr(c, "clause_id", "")),
                clause_type=_enum(getattr(c, "clause_type", None), "UNKNOWN"),
                confidence=_float(getattr(c, "confidence", 1.0)),
                heading=str(getattr(c, "heading", "") or ""),
                source_page=getattr(c, "source_page", None),
                text=text,
                rbi_references=tuple(str(x) for x in (getattr(c, "rbi_references", []) or []) if x),
                relationships=rels,
                extracted_values=dict(getattr(c, "extracted_values", {}) or {}),
            ))
        return views

    @staticmethod
    def _financial_views(fin_doc: Any) -> list[FinancialView]:
        views: list[FinancialView] = []
        for f in _iter(fin_doc, "fields"):
            rels = tuple(
                RelationView(_enum(getattr(r, "type", None)), str(getattr(r, "target_field_id", "")),
                             str(getattr(r, "reason", "") or ""))
                for r in (getattr(f, "relationships", []) or []) if getattr(r, "target_field_id", None)
            )
            views.append(FinancialView(
                field_id=str(getattr(f, "field_id", "")),
                field_type=_enum(getattr(f, "field_type", None), "UNKNOWN"),
                value=getattr(f, "normalized_value", None),
                annualized=getattr(f, "annualized_value", None),
                unit=str(getattr(f, "unit", "") or ""),
                currency=_enum(getattr(f, "currency", None), ""),
                source_clause=str(getattr(f, "source_clause", "") or ""),
                confidence=_float(getattr(f, "confidence", 1.0)),
                derived=bool(getattr(f, "derived", False)),
                relationships=rels,
            ))
        return views

    @staticmethod
    def _risk_views(risk_doc: Any) -> list[RiskView]:
        views: list[RiskView] = []
        for r in _iter(risk_doc, "risks"):
            rels = tuple(
                RelationView(_enum(getattr(x, "type", None)), str(getattr(x, "target_risk_id", "")),
                             str(getattr(x, "reason", "") or ""))
                for x in (getattr(r, "relationships", []) or []) if getattr(x, "target_risk_id", None)
            )
            views.append(RiskView(
                risk_id=str(getattr(r, "risk_id", "")),
                risk_type=_enum(getattr(r, "risk_type", None), "UNKNOWN"),
                severity=_enum(getattr(r, "severity", None), ""),
                confidence=_float(getattr(r, "confidence", 1.0)),
                explanation=str(getattr(r, "explanation", "") or "")[:_TEXT_LIMIT],
                matched_clauses=tuple(str(x) for x in (getattr(r, "matched_clauses", []) or []) if x),
                matched_financials=tuple(str(x) for x in (getattr(r, "matched_financials", []) or []) if x),
                relationships=rels,
            ))
        return views

    @staticmethod
    def _regulations(clause_doc: Any) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for c in _iter(clause_doc, "clauses"):
            for ref in (getattr(c, "rbi_references", []) or []):
                key = normalize_key(ref)
                if key and key not in seen:
                    seen.add(key)
                    out.append(str(ref))
        return out

    @staticmethod
    def _missing(clause_doc: Any) -> list[str]:
        out: list[str] = []
        for m in (getattr(clause_doc, "missing_mandatory", []) or []) if clause_doc is not None else []:
            value = _enum(getattr(m, "clause_type", None), "")
            if value:
                out.append(value)
        return out

    @staticmethod
    def _entity_views(entities: Any, ocr: Any) -> list[EntityView]:
        views: list[EntityView] = []
        for e in (entities or []):
            if isinstance(e, EntityView):
                if e.name and str(e.name).strip():
                    views.append(e)
            elif isinstance(e, dict):
                name = str(e.get("name", "")).strip()
                if name:
                    views.append(EntityView(
                        type=str(e.get("type", "Reference")),
                        name=name,
                        source_id=str(e.get("source_id", "")),
                        confidence=_float(e.get("confidence", 1.0)),
                        properties=dict(e.get("properties", {}) or {}),
                    ))
        # A document date is a *structured* signal from OCR metadata — not NER.
        date = _meta(ocr, "creation_date") or _meta(ocr, "date")
        if date:
            views.append(EntityView(type="Date", name=str(date), source_id="ocr.metadata",
                                    properties={"role": "document_date"}))
        return views

    # -- internals ----------------------------------------------------------- #

    @staticmethod
    def _safe(fn):
        try:
            return fn()
        except Exception as exc:  # never let a strategy crash the build (requirement 7)
            logger.debug("graph strategy step failed: %s", exc)
            return None


# --------------------------------------------------------------------------- #
# Duck-typing helpers (module-level, pure)
# --------------------------------------------------------------------------- #


def _attr(obj: Any, name: str) -> Any:
    return getattr(obj, name, None) if obj is not None else None


def _meta(obj: Any, key: str) -> Any:
    meta = getattr(obj, "metadata", None) if obj is not None else None
    return meta.get(key) if isinstance(meta, dict) else None


def _enum(obj: Any, default: str = "") -> str:
    if obj is None:
        return default
    value = getattr(obj, "value", None)
    if value is not None:
        return str(value)
    text = str(obj)
    return text if text else default


def _float(value: Any, default: float = 1.0) -> float:
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _usable(value: Any) -> bool:
    return bool(value) and str(value).strip().lower() not in _UNKNOWN


def _pred_label(classification: Any, attr: str) -> Optional[str]:
    if classification is None:
        return None
    pred = getattr(classification, attr, None)
    label = getattr(pred, "label", None)
    return str(label) if _usable(label) else None


def _pred_conf(classification: Any, attr: str) -> float:
    if classification is None:
        return 1.0
    pred = getattr(classification, attr, None)
    return _float(getattr(pred, "confidence", 1.0))


def _iter(doc: Any, attr: str) -> list:
    if doc is None:
        return []
    items = getattr(doc, attr, None)
    return list(items) if isinstance(items, (list, tuple)) else []


def _fingerprint(ocr: Any) -> Optional[str]:
    """A content fingerprint from already-extracted OCR text (a frozen public util).
    This hashes text the OCR phase produced — it does not parse the PDF."""
    if ocr is None:
        return None
    try:
        from crawler.fingerprint import text_fingerprint

        text = getattr(ocr, "full_text", None)
        if isinstance(text, str) and text.strip():
            return text_fingerprint(text)
    except Exception:  # pragma: no cover - defensive
        return None
    return None


# --------------------------------------------------------------------------- #
# Process-wide default engine (cached, thread-safe — requirement 5)
# --------------------------------------------------------------------------- #

_DEFAULT_ENGINE: Optional[KnowledgeGraphEngine] = None
_DEFAULT_LOCK = threading.Lock()


def get_default_engine() -> KnowledgeGraphEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_ENGINE is None:
                _DEFAULT_ENGINE = KnowledgeGraphEngine()
    return _DEFAULT_ENGINE
