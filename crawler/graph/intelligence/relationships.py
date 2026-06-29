"""Config-driven relationship resolver (requirements 3, 6, 9).

Adds the edges the single-document :class:`DefaultGraphBuilder` deliberately leaves
out because they need the *whole* node set:

* **Upstream-mapped inter-entity edges** — each clause/financial/risk ``.relationship``
  is translated to a graph edge type via the JSON ``relationship_maps`` (requirement
  6); a relationship type with no mapping is silently ignored rather than guessed.
* **Cross-document versioning** — ``supersedes`` chains across a document's versions,
  from explicit ``supersedes_reference`` and from grouping versioned documents by
  their version key (requirement 3).
* **Cross-document duplicates** — documents that share a ``content_hash`` are linked
  with a ``duplicates`` edge (requirement 9 / duplicate detection) — never merged.

Every target id is recomputed with the same deterministic helpers the builder used,
so an edge is emitted only when both endpoints already exist (no broken edges).
Stateless across calls (requirement 5).
"""

from __future__ import annotations

import re
from typing import Optional

from .config import KIND_CLAUSE, KIND_FINANCIAL, KIND_RISK, GraphConfig, load_graph_config
from .identifiers import (
    clause_node_id,
    document_node_id,
    financial_node_id,
    risk_node_id,
    version_node_id,
)
from .interfaces import RelationshipResolver, SourceDocument
from .models import Evidence, Node, Relationship, new_relationship
from .taxonomy import RelationshipType


class ConfigRelationshipResolver(RelationshipResolver):
    name = "config_driven"

    def __init__(self, *, config: Optional[GraphConfig] = None) -> None:
        self._config = config or load_graph_config()

    def resolve(self, sources: list[SourceDocument], nodes_by_id: dict[str, Node]) -> list[Relationship]:
        edges: list[Relationship] = []
        edges.extend(self._inter_entity(sources, nodes_by_id))
        edges.extend(self._versioning(sources, nodes_by_id))
        edges.extend(self._duplicates(sources, nodes_by_id))
        return edges

    # -- upstream-mapped inter-entity edges --------------------------------- #

    def _inter_entity(self, sources: list[SourceDocument], nodes_by_id: dict[str, Node]) -> list[Relationship]:
        cfg = self._config
        edges: list[Relationship] = []
        for src in sources:
            ref = src.reference or "document"

            for cv in src.clauses:
                a = clause_node_id(ref, cv.clause_id)
                if a not in nodes_by_id:
                    continue
                for rel in cv.relationships:
                    rtype = cfg.mapped_edge(KIND_CLAUSE, rel.type)
                    b = clause_node_id(ref, rel.target)
                    if rtype is not None and b in nodes_by_id and a != b:
                        edges.append(self._edge(rtype, a, b, rel, cv.clause_type))

            for fv in src.financials:
                a = financial_node_id(ref, fv.field_id)
                if a not in nodes_by_id:
                    continue
                for rel in fv.relationships:
                    rtype = cfg.mapped_edge(KIND_FINANCIAL, rel.type)
                    if rtype is None:
                        continue
                    # A financial relationship may target another field or its clause.
                    b = financial_node_id(ref, rel.target)
                    if b not in nodes_by_id:
                        b = clause_node_id(ref, rel.target)
                    if b in nodes_by_id and a != b:
                        edges.append(self._edge(rtype, a, b, rel, fv.field_type))

            for rv in src.risks:
                a = risk_node_id(ref, rv.risk_id)
                if a not in nodes_by_id:
                    continue
                for rel in rv.relationships:
                    rtype = cfg.mapped_edge(KIND_RISK, rel.type)
                    b = risk_node_id(ref, rel.target)
                    if rtype is not None and b in nodes_by_id and a != b:
                        edges.append(self._edge(rtype, a, b, rel, rv.risk_type))
        return edges

    @staticmethod
    def _edge(rtype: RelationshipType, a: str, b: str, rel, subject: str) -> Relationship:
        detail = rel.reason or f"{subject} {rel.type} {rel.target}"
        return new_relationship(rtype, a, b, [Evidence("relationship", rel.target, detail)])

    # -- cross-document versioning (requirement 3) -------------------------- #

    def _versioning(self, sources: list[SourceDocument], nodes_by_id: dict[str, Node]) -> list[Relationship]:
        cfg = self._config
        supersedes = cfg.cross_edge("version_supersedes", RelationshipType.SUPERSEDES)
        edges: list[Relationship] = []
        by_reference = {s.reference: s for s in sources}

        # 1. Explicit predecessors.
        for src in sources:
            if not src.supersedes_reference:
                continue
            newer = self._anchor(src, nodes_by_id)
            older = self._anchor_for_reference(src.supersedes_reference, by_reference, nodes_by_id)
            if newer and older and newer != older:
                edges.append(new_relationship(
                    supersedes, newer, older,
                    [Evidence("versioning", src.supersedes_reference,
                              f"{src.reference} supersedes {src.supersedes_reference}")]))

        # 2. Versioned documents grouped by version key, chained oldest→newest.
        groups: dict[str, list[SourceDocument]] = {}
        for src in sources:
            if src.version:
                groups.setdefault(src.version_group or src.reference, []).append(src)
        for members in groups.values():
            if len(members) < 2:
                continue
            ordered = sorted(members, key=lambda s: (_version_sort_key(s.version), s.reference))
            for older, newer in zip(ordered, ordered[1:]):
                a, b = self._anchor(newer, nodes_by_id), self._anchor(older, nodes_by_id)
                if a and b and a != b:
                    edges.append(new_relationship(
                        supersedes, a, b,
                        [Evidence("versioning", str(older.version),
                                  f"version {newer.version} supersedes {older.version}")]))
        return edges

    @staticmethod
    def _anchor(src: SourceDocument, nodes_by_id: dict[str, Node]) -> Optional[str]:
        """The node a version edge attaches to: the DocumentVersion if versioned,
        else the Document."""
        ref = src.reference or "document"
        if src.version:
            vid = version_node_id(ref, src.version)
            if vid in nodes_by_id:
                return vid
        did = document_node_id(ref)
        return did if did in nodes_by_id else None

    @staticmethod
    def _anchor_for_reference(reference: str, by_reference, nodes_by_id) -> Optional[str]:
        src = by_reference.get(reference)
        if src is not None:
            return ConfigRelationshipResolver._anchor(src, nodes_by_id)
        did = document_node_id(reference)
        return did if did in nodes_by_id else None

    # -- cross-document duplicate detection (requirement 9) ----------------- #

    def _duplicates(self, sources: list[SourceDocument], nodes_by_id: dict[str, Node]) -> list[Relationship]:
        cfg = self._config
        if not cfg.link_duplicate_documents:
            return []
        dup_type = cfg.cross_edge("duplicate_document", RelationshipType.DUPLICATES)
        by_hash: dict[str, list[str]] = {}
        for src in sources:
            if not src.content_hash:
                continue
            doc_id = document_node_id(src.reference or "document")
            if doc_id in nodes_by_id:
                by_hash.setdefault(src.content_hash, [])
                if doc_id not in by_hash[src.content_hash]:
                    by_hash[src.content_hash].append(doc_id)

        edges: list[Relationship] = []
        for content_hash, doc_ids in by_hash.items():
            if len(doc_ids) < 2:
                continue
            ordered = sorted(doc_ids)
            for a, b in zip(ordered, ordered[1:]):
                edges.append(new_relationship(
                    dup_type, a, b,
                    [Evidence("cross_document", content_hash,
                              f"documents share content hash {content_hash[:12]}…")],
                    properties={"content_hash": content_hash}))
        return edges


def _version_sort_key(version: object) -> list[tuple[int, int, str]]:
    """Natural sort key so ``v2`` precedes ``v10`` (numeric chunks compared as ints)."""
    parts = re.findall(r"\d+|\D+", str(version or ""))
    key: list[tuple[int, int, str]] = []
    for part in parts:
        if part.isdigit():
            key.append((1, int(part), ""))
        else:
            key.append((0, 0, part.lower()))
    return key
