"""Configuration loading for the Knowledge Graph (requirements 6, 12).

All graph policy — node typing, the relationship type of every structural edge, the
mapping of each upstream relationship to a graph edge type, cross-document edge types
and entity-resolution thresholds — lives in ``data/graph_rules.json``, never in
Python. The file is parsed once and memoised via ``lru_cache`` so building thousands
of documents reuses one immutable, shared :class:`GraphConfig` (requirement 12) and
no worker mutates it (requirement 5).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from .taxonomy import NodeType, RelationshipType

_DATA_DIR = Path(__file__).with_name("data")
GRAPH_RULES_PATH = _DATA_DIR / "graph_rules.json"

# Stable kinds used as keys into the node-type and relationship-map config. They
# match the identity scopes in :mod:`identifiers` for the three subtype-bearing
# entity families.
KIND_CLAUSE = "clause"
KIND_FINANCIAL = "financial"
KIND_RISK = "risk"

_DEFAULT_NODE_TYPE = {
    KIND_CLAUSE: NodeType.CLAUSE,
    KIND_FINANCIAL: NodeType.FINANCIAL_FIELD,
    KIND_RISK: NodeType.RISK,
}


@dataclass(frozen=True)
class NodeTypeRule:
    """How to type the nodes of one entity family (clause/financial/risk)."""

    default: NodeType
    by_subtype: dict[str, NodeType]

    def type_for(self, subtype: Optional[str]) -> NodeType:
        if subtype:
            specialised = self.by_subtype.get(subtype.strip().upper())
            if specialised is not None:
                return specialised
        return self.default


@dataclass(frozen=True)
class EntityResolutionConfig:
    institution_duplicate_similarity: float
    flag_near_duplicates: bool
    institution_aliases: dict[str, str]


@dataclass(frozen=True)
class GraphConfig:
    """Immutable, shared graph policy parsed from ``graph_rules.json``."""

    schema_version: str
    node_type_rules: dict[str, NodeTypeRule]
    structural: dict[str, RelationshipType]
    relationship_maps: dict[str, dict[str, RelationshipType]]
    cross_document: dict[str, Any]
    entity_resolution: EntityResolutionConfig

    # -- typed lookups (with safe fallbacks — never raise) ------------------- #

    def node_type_for(self, kind: str, subtype: Optional[str]) -> NodeType:
        rule = self.node_type_rules.get(kind)
        if rule is None:
            return _DEFAULT_NODE_TYPE.get(kind, NodeType.UNKNOWN)
        return rule.type_for(subtype)

    def structural_edge(self, key: str, default: RelationshipType = RelationshipType.RELATED_TO) -> RelationshipType:
        return self.structural.get(key, default)

    def mapped_edge(self, kind: str, upstream_type: Optional[str]) -> Optional[RelationshipType]:
        """Graph edge type for an upstream relationship, or ``None`` if unmapped."""
        if not upstream_type:
            return None
        return self.relationship_maps.get(kind, {}).get(upstream_type.strip().lower())

    def cross_edge(self, key: str, default: RelationshipType = RelationshipType.RELATED_TO) -> RelationshipType:
        raw = self.cross_document.get(key)
        return RelationshipType.from_str(raw) if raw is not None else default

    @property
    def link_duplicate_documents(self) -> bool:
        """When true, documents sharing a ``content_hash`` are *linked* with a
        ``duplicates`` edge. They are never merged into one node — different
        references stay distinct entities (requirement 2)."""
        return bool(self.cross_document.get("link_duplicate_documents", True))


def _node_type_rule(spec: dict) -> NodeTypeRule:
    by_subtype = {
        str(k).strip().upper(): NodeType.from_str(v)
        for k, v in (spec.get("by_subtype") or {}).items()
    }
    return NodeTypeRule(default=NodeType.from_str(spec.get("default")), by_subtype=by_subtype)


@lru_cache(maxsize=8)
def load_graph_config(path: str | None = None) -> GraphConfig:
    """Parse and cache the graph rules. Cached by *path*, so the default config is
    parsed exactly once per process (requirement 12)."""
    target = Path(path) if path else GRAPH_RULES_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))

    node_type_rules = {
        kind: _node_type_rule(spec) for kind, spec in (raw.get("node_types") or {}).items()
    }
    structural = {
        key: RelationshipType.from_str(value) for key, value in (raw.get("structural_relationships") or {}).items()
    }
    relationship_maps = {
        kind: {str(k).strip().lower(): RelationshipType.from_str(v) for k, v in (mapping or {}).items()}
        for kind, mapping in (raw.get("relationship_maps") or {}).items()
    }
    er = raw.get("entity_resolution") or {}
    entity_resolution = EntityResolutionConfig(
        institution_duplicate_similarity=float(er.get("institution_duplicate_similarity", 0.9)),
        flag_near_duplicates=bool(er.get("flag_near_duplicates", True)),
        institution_aliases=dict(er.get("institution_aliases") or {}),
    )
    return GraphConfig(
        schema_version=str(raw.get("schema_version", "1.0.0")),
        node_type_rules=node_type_rules,
        structural=structural,
        relationship_maps=relationship_maps,
        cross_document=dict(raw.get("cross_document") or {}),
        entity_resolution=entity_resolution,
    )
