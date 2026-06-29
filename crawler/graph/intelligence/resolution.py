"""Default entity resolver (requirement 2).

Two kinds of resolution, both safe:

* **Exact merge** — nodes that share a deterministic ID *are* the same entity (the
  ID is a hash of normalised identity), so the same institution / regulation / named
  entity mentioned in many documents collapses to one node whose provenance, source
  documents and aliases are the union of its facets. This is what makes
  cross-document linking (requirement 9) automatic. Different entities have
  different identity → different IDs → are **never** merged.

* **Near-duplicate flagging** — institutions/products whose labels are highly
  similar but not identical (e.g. "HDFC Bank" vs "HDFC Bank Corp") are *linked* with
  a ``duplicates`` edge for a human to adjudicate. They are never auto-merged, so the
  resolver cannot silently fuse two genuinely different entities (requirement 2).

Stateless across calls; uses only the stdlib :mod:`difflib` for similarity so it
adds no dependency.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Optional

from .config import GraphConfig, load_graph_config
from .identifiers import normalize_key
from .interfaces import EntityResolver, ResolutionResult
from .models import Evidence, Node, Relationship, new_relationship
from .taxonomy import NodeType, RelationshipType

# Node types over which fuzzy near-duplicate flagging runs. Document-scoped nodes
# (clauses/fields/risks) are deliberately excluded — their identity is exact.
_FLAGGABLE = (NodeType.INSTITUTION, NodeType.PRODUCT)


class DefaultEntityResolver(EntityResolver):
    name = "deterministic"

    def __init__(self, *, config: Optional[GraphConfig] = None) -> None:
        self._config = config or load_graph_config()

    def resolve(self, nodes: list[Node]) -> ResolutionResult:
        merged: dict[str, Node] = {}
        order: list[str] = []
        merged_count = 0

        for node in nodes:
            existing = merged.get(node.id)
            if existing is None:
                merged[node.id] = node
                order.append(node.id)
            else:
                self._merge_into(existing, node)
                merged_count += 1

        resolved = [merged[i] for i in order]
        dup_edges: list[Relationship] = []
        er = self._config.entity_resolution
        if er.flag_near_duplicates:
            dup_edges = self._flag_near_duplicates(resolved, er.institution_duplicate_similarity)
        return ResolutionResult(nodes=resolved, duplicate_edges=dup_edges, merged_count=merged_count)

    # -- exact merge (true duplicates) -------------------------------------- #

    @staticmethod
    def _merge_into(primary: Node, other: Node) -> None:
        """Fold *other* into *primary* (same ID ⇒ same entity). Non-destructive: the
        primary's property values win; new keys and all provenance are accumulated so
        nothing is lost (requirement 4)."""
        for key, value in other.properties.items():
            primary.properties.setdefault(key, value)
        primary.provenance.extend(other.provenance)
        primary.source_documents = _dedup(primary.source_documents + other.source_documents)
        primary.aliases = _dedup(primary.aliases + other.aliases)
        primary.confidence = max(primary.confidence, other.confidence)

    # -- near-duplicate flagging (never merges) ----------------------------- #

    def _flag_near_duplicates(self, nodes: list[Node], threshold: float) -> list[Relationship]:
        edges: list[Relationship] = []
        for node_type in _FLAGGABLE:
            group = [n for n in nodes if n.type == node_type]
            for i, a in enumerate(group):
                a_key = normalize_key(a.label)
                for b in group[i + 1:]:
                    if a.id == b.id:
                        continue
                    similarity = SequenceMatcher(None, a_key, normalize_key(b.label)).ratio()
                    if similarity >= threshold:
                        # Deterministic endpoint order so the edge ID is stable.
                        src, tgt = sorted((a.id, b.id))
                        edges.append(new_relationship(
                            RelationshipType.DUPLICATES, src, tgt,
                            [Evidence("entity_resolution", b.label,
                                      f"'{a.label}' ~ '{b.label}' (similarity {similarity:.2f})", round(similarity, 4))],
                            properties={"similarity": round(similarity, 4)},
                        ))
        return edges


def _dedup(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))
