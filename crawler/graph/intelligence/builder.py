"""Default graph builder — one :class:`SourceDocument` → nodes + structural edges.

Creates the nodes (Document, optional DocumentVersion, Institution, Product, one per
clause / financial field / risk, Regulation, named entities) and the *intrinsic*
structural edges of a single document (issued_by / has_product / has_clause /
has_financial / has_risk / belongs_to / references / requires / mentions / contains
/ version_of / generated_from). Node typing and every edge's relationship type come
from the cached config (requirement 6) — there are no hardcoded relationship
literals in the traversal.

All mutable state is local to :meth:`build`, so the builder is reusable and safe to
call concurrently from many workers (requirement 5). Inter-entity relationships from
the upstream ``.relationships`` lists and all cross-document edges are added later by
the :class:`RelationshipResolver`, so this builder stays single-document.
"""

from __future__ import annotations

from typing import Optional

from .config import KIND_CLAUSE, KIND_FINANCIAL, KIND_RISK, GraphConfig, load_graph_config
from .identifiers import (
    canonical_institution,
    clause_node_id,
    document_node_id,
    financial_node_id,
    institution_node_id,
    normalize_key,
    product_node_id,
    regulation_node_id,
    risk_node_id,
    version_node_id,
)
from .interfaces import BuildResult, GraphBuilder, SourceDocument
from .models import Evidence, Node, Provenance, Relationship, new_node, new_relationship
from .taxonomy import NodeType, RelationshipType

_UNKNOWN_LABELS = {"", "unknown", "n/a", "none"}


class DefaultGraphBuilder(GraphBuilder):
    name = "rule_based"

    def __init__(self, *, config: Optional[GraphConfig] = None) -> None:
        self._config = config or load_graph_config()

    # -- public -------------------------------------------------------------- #

    def build(self, source: SourceDocument) -> BuildResult:
        cfg = self._config
        ref = source.reference or "document"
        nodes: list[Node] = []
        edges: list[Relationship] = []
        seen: set[str] = set()                       # dedup global nodes within this build

        def add_node(node: Node) -> str:
            if node.id not in seen:
                seen.add(node.id)
                nodes.append(node)
            return node.id

        def add_edge(key: str, src: str, tgt: str, evidence: list[Evidence]) -> None:
            edges.append(new_relationship(cfg.structural_edge(key), src, tgt, evidence))

        # -- Document (always) ---------------------------------------------- #
        doc_id = document_node_id(ref)
        doc_props = {"document_type": source.document_type, "language": source.language}
        if source.content_hash:
            doc_props["content_hash"] = source.content_hash
        add_node(new_node(
            doc_id, NodeType.DOCUMENT, ref, properties=doc_props,
            provenance=[Provenance("graph", ref, ref, "document_root", source.document_confidence,
                                   f"{source.document_type} document")],
            confidence=source.document_confidence, source_documents=[ref],
        ))

        # -- DocumentVersion (optional) ------------------------------------- #
        version_id: Optional[str] = None
        if source.version:
            version_id = version_node_id(ref, source.version)
            v_props = {"version": source.version, "document_type": source.document_type}
            if source.content_hash:
                v_props["content_hash"] = source.content_hash
            add_node(new_node(
                version_id, NodeType.DOCUMENT_VERSION, f"{ref}@{source.version}", properties=v_props,
                provenance=[Provenance("graph", ref, str(source.version), "version",
                                       source.document_confidence, f"version {source.version}")],
                confidence=source.document_confidence, source_documents=[ref],
            ))
            add_edge("version_of", version_id, doc_id,
                     [Evidence("versioning", str(source.version), f"version {source.version} of {ref}")])
            add_edge("document_version", doc_id, version_id,
                     [Evidence("versioning", str(source.version), f"{ref} contains version {source.version}")])

        # -- Institution (global) ------------------------------------------- #
        institution_id: Optional[str] = None
        if self._usable(source.institution):
            ckey = canonical_institution(source.institution, aliases=cfg.entity_resolution.institution_aliases)
            if ckey:
                institution_id = institution_node_id(ckey)
                add_node(new_node(
                    institution_id, NodeType.INSTITUTION, str(source.institution),
                    properties={"name": str(source.institution)},
                    provenance=[Provenance("classification", ref, str(source.institution), "classification",
                                           source.institution_confidence, "issuing institution")],
                    confidence=source.institution_confidence, aliases=[str(source.institution)],
                    source_documents=[ref],
                ))
                add_edge("document_institution", doc_id, institution_id,
                         [Evidence("classification", str(source.institution),
                                   f"{ref} issued by {source.institution}", source.institution_confidence)])

        # -- Product (global) ----------------------------------------------- #
        if self._usable(source.product):
            pkey = normalize_key(source.product)
            if pkey:
                product_id = product_node_id(pkey)
                add_node(new_node(
                    product_id, NodeType.PRODUCT, str(source.product),
                    properties={"name": str(source.product)},
                    provenance=[Provenance("classification", ref, str(source.product), "classification",
                                           source.product_confidence, "loan product")],
                    confidence=source.product_confidence, aliases=[str(source.product)], source_documents=[ref],
                ))
                add_edge("document_product", doc_id, product_id,
                         [Evidence("classification", str(source.product),
                                   f"{ref} concerns {source.product}", source.product_confidence)])
                if institution_id:
                    add_edge("product_institution", product_id, institution_id,
                             [Evidence("classification", str(source.product),
                                       f"{source.product} offered by {source.institution}")])

        # -- Clauses -------------------------------------------------------- #
        clause_ids: set[str] = set()
        for cv in source.clauses:
            cid = clause_node_id(ref, cv.clause_id)
            clause_ids.add(cid)
            ntype = cfg.node_type_for(KIND_CLAUSE, cv.clause_type)
            props = {"clause_type": cv.clause_type, "heading": cv.heading, "source_page": cv.source_page}
            if cv.text:
                props["text"] = cv.text
            if cv.extracted_values:
                props["extracted_values"] = dict(cv.extracted_values)
            add_node(new_node(
                cid, ntype, cv.heading or cv.clause_type, properties=props,
                provenance=[Provenance("clause", ref, cv.clause_id, "clause_extraction", cv.confidence,
                                       f"{cv.clause_type} clause")],
                confidence=cv.confidence, source_documents=[ref],
            ))
            add_edge("document_clause", doc_id, cid,
                     [Evidence("containment", cv.clause_id, f"{ref} has {cv.clause_type} clause", cv.confidence)])
            if version_id:
                add_edge("version_generated", cid, version_id,
                         [Evidence("versioning", str(source.version), f"clause from version {source.version}")])
            for rbi in cv.rbi_references:
                reg_id = self._regulation(rbi, ref, add_node)
                if reg_id:
                    add_edge("clause_regulation", cid, reg_id,
                             [Evidence("regulation", rbi, f"{cv.clause_type} clause references {rbi}")])

        # -- Financial fields ----------------------------------------------- #
        financial_ids: set[str] = set()
        for fv in source.financials:
            fid = financial_node_id(ref, fv.field_id)
            financial_ids.add(fid)
            ntype = cfg.node_type_for(KIND_FINANCIAL, fv.field_type)
            props = {"field_type": fv.field_type, "value": fv.value, "unit": fv.unit,
                     "currency": fv.currency, "derived": fv.derived}
            if fv.annualized is not None:
                props["annualized"] = fv.annualized
            label = f"{fv.field_type}={fv.value}{fv.unit}" if fv.value is not None else fv.field_type
            add_node(new_node(
                fid, ntype, label, properties=props,
                provenance=[Provenance("financial", ref, fv.field_id, "financial_extraction", fv.confidence,
                                       f"{fv.field_type} value")],
                confidence=fv.confidence, source_documents=[ref],
            ))
            add_edge("document_financial", doc_id, fid,
                     [Evidence("containment", fv.field_id, f"{ref} discloses {fv.field_type}", fv.confidence)])
            if version_id:
                add_edge("version_generated", fid, version_id,
                         [Evidence("versioning", str(source.version), f"value from version {source.version}")])
            if fv.source_clause:
                scid = clause_node_id(ref, fv.source_clause)
                if scid in clause_ids:
                    add_edge("financial_clause", fid, scid,
                             [Evidence("provenance", fv.source_clause,
                                       f"{fv.field_type} disclosed in clause {fv.source_clause}", fv.confidence)])

        # -- Risks ---------------------------------------------------------- #
        for rv in source.risks:
            rid = risk_node_id(ref, rv.risk_id)
            props = {"risk_type": rv.risk_type, "severity": rv.severity, "explanation": rv.explanation}
            add_node(new_node(
                rid, NodeType.RISK, rv.risk_type, properties=props,
                provenance=[Provenance("risk", ref, rv.risk_id, "risk_analysis", rv.confidence,
                                       f"{rv.risk_type} ({rv.severity})")],
                confidence=rv.confidence, source_documents=[ref],
            ))
            add_edge("document_risk", doc_id, rid,
                     [Evidence("containment", rv.risk_id, f"{ref} carries {rv.risk_type} risk", rv.confidence)])
            if version_id:
                add_edge("version_generated", rid, version_id,
                         [Evidence("versioning", str(source.version), f"risk from version {source.version}")])
            for mc in rv.matched_clauses:
                tcid = clause_node_id(ref, mc)
                if tcid in clause_ids:
                    add_edge("risk_clause", rid, tcid,
                             [Evidence("derivation", mc, f"{rv.risk_type} derived from clause {mc}", rv.confidence)])
            for mf in rv.matched_financials:
                tfid = financial_node_id(ref, mf)
                if tfid in financial_ids:
                    add_edge("risk_financial", rid, tfid,
                             [Evidence("derivation", mf, f"{rv.risk_type} derived from field {mf}", rv.confidence)])

        # -- Document-level regulations ------------------------------------- #
        for reg in source.regulations:
            reg_id = self._regulation(reg, ref, add_node)
            if reg_id:
                add_edge("document_regulation", doc_id, reg_id,
                         [Evidence("regulation", str(reg), f"{ref} references {reg}")])

        # -- Missing mandatory disclosures → required regulation ------------ #
        for missing in source.missing_mandatory:
            mkey = normalize_key(missing)
            if not mkey:
                continue
            reg_id = regulation_node_id(f"mandatory:{mkey}")
            add_node(new_node(
                reg_id, NodeType.REGULATION, f"Mandatory: {missing}",
                properties={"requirement": str(missing), "mandatory": True, "status": "missing"},
                provenance=[Provenance("clause", ref, str(missing), "mandatory_check", 0.9,
                                       f"{missing} is a mandatory disclosure")],
                confidence=0.9, source_documents=[ref],
            ))
            add_edge("document_mandatory", doc_id, reg_id,
                     [Evidence("validation", str(missing),
                               f"{ref} requires {missing} (mandatory, missing)", 0.9)])

        # -- Named entities (Person / Address / Date / Reference) ----------- #
        for ev in source.entities:
            etype = NodeType.from_str(ev.type)
            name = (ev.name or "").strip()
            if not name:
                continue
            eid = self._entity(etype, name, ev.properties, ev.confidence, ref, ev.source_id, add_node)
            add_edge("document_entity", doc_id, eid,
                     [Evidence("mention", ev.source_id or name, f"{ref} mentions {etype.value} {name}", ev.confidence)])

        return BuildResult(nodes=nodes, relationships=edges)

    # -- helpers ------------------------------------------------------------- #

    @staticmethod
    def _usable(value: object) -> bool:
        return bool(value) and str(value).strip().lower() not in _UNKNOWN_LABELS

    def _regulation(self, name: object, ref: str, add_node) -> Optional[str]:
        key = normalize_key(name)
        if not key:
            return None
        reg_id = regulation_node_id(key)
        add_node(new_node(
            reg_id, NodeType.REGULATION, str(name), properties={"name": str(name)},
            provenance=[Provenance("clause", ref, str(name), "regulation_mapping", 0.9, "regulatory reference")],
            confidence=0.9, aliases=[str(name)], source_documents=[ref],
        ))
        return reg_id

    def _entity(self, etype: NodeType, name: str, properties, confidence: float, ref: str,
                source_id: str, add_node) -> str:
        from .identifiers import entity_node_id

        eid = entity_node_id(etype.value, name)
        add_node(new_node(
            eid, etype, name, properties=dict(properties or {}),
            provenance=[Provenance("graph", ref, source_id or name, "structured_entity", confidence,
                                   f"{etype.value} entity")],
            confidence=confidence, aliases=[name], source_documents=[ref],
        ))
        return eid
