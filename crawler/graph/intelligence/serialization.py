"""Serializers for a built :class:`GraphDocument` (requirement 11).

Four formats ship, all behind the one :class:`GraphSerializer` interface so a new
target plugs in without touching the engine (requirement 8):

* **JSON** — the canonical, dependency-free dict (``graph.to_dict()``).
* **NetworkX** — a ``MultiDiGraph`` for in-memory analysis. NetworkX is imported
  *lazily* and is **not** a hard dependency of this package: the import happens only
  when this serializer runs, and a clear error is raised if it is absent.
* **Neo4j (Cypher)** — a deterministic ``MERGE`` script (text). No driver required,
  so importing/installing Neo4j is never forced on consumers.
* **GraphRAG** — a neutral ``{entities, relationships}`` document with human-readable
  descriptions, the shape GraphRAG-style retrievers ingest. This gives the *future*
  GraphRAG phase a stable contract today, so it can be added later without changing
  this engine's internals (requirements 11, 13).

None of these mutate the graph, so they are safe to call concurrently.
"""

from __future__ import annotations

import json
from typing import Any

from .interfaces import GraphSerializer
from .models import GraphDocument, Node, Relationship


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #


class JsonSerializer(GraphSerializer):
    name = "json"
    fmt = "json"

    def serialize(self, graph: GraphDocument) -> dict:
        return graph.to_dict()

    def to_json(self, graph: GraphDocument, *, indent: int | None = None, sort_keys: bool = False) -> str:
        return json.dumps(graph.to_dict(), indent=indent, sort_keys=sort_keys, ensure_ascii=False)


# --------------------------------------------------------------------------- #
# NetworkX (lazy, optional dependency)
# --------------------------------------------------------------------------- #


def _import_networkx():
    try:
        import networkx as nx  # noqa: PLC0415 (intentional lazy import)
    except Exception as exc:  # pragma: no cover - exercised only when networkx absent
        raise RuntimeError(
            "NetworkX export requires the optional 'networkx' package. Install it with "
            "`pip install networkx` — it is not a hard dependency of crawler.graph."
        ) from exc
    return nx


class NetworkXSerializer(GraphSerializer):
    name = "networkx"
    fmt = "networkx"

    def serialize(self, graph: GraphDocument):
        nx = _import_networkx()
        g = nx.MultiDiGraph()
        for node in graph.nodes:
            g.add_node(
                node.id,
                type=node.type.value,
                label=node.label,
                confidence=node.confidence,
                source_documents=list(node.source_documents),
                properties=dict(node.properties),
            )
        for rel in graph.relationships:
            g.add_edge(
                rel.source_id,
                rel.target_id,
                key=rel.id,
                type=rel.type.value,
                confidence=rel.confidence,
                directed=rel.directed,
                properties=dict(rel.properties),
            )
        return g


# --------------------------------------------------------------------------- #
# Neo4j (Cypher text — no driver dependency)
# --------------------------------------------------------------------------- #


class Neo4jSerializer(GraphSerializer):
    name = "neo4j"
    fmt = "cypher"

    def serialize(self, graph: GraphDocument) -> str:
        return "\n".join(self.statements(graph))

    def statements(self, graph: GraphDocument) -> list[str]:
        lines: list[str] = []
        for node in sorted(graph.nodes, key=lambda n: n.id):
            props = {"label": node.label, "type": node.type.value,
                     "confidence": round(node.confidence, 4), **node.properties}
            lines.append(
                f"MERGE (n:`{_safe_label(node.type.value)}` {{id: {_cypher(node.id)}}}) "
                f"SET n += {_cypher_map(props)};"
            )
        for rel in sorted(graph.relationships, key=lambda r: r.id):
            props = {"type": rel.type.value, "confidence": round(rel.confidence, 4),
                     "directed": rel.directed, **rel.properties}
            lines.append(
                f"MATCH (a {{id: {_cypher(rel.source_id)}}}), (b {{id: {_cypher(rel.target_id)}}}) "
                f"MERGE (a)-[r:`{_safe_label(rel.type.value.upper())}` {{id: {_cypher(rel.id)}}}]->(b) "
                f"SET r += {_cypher_map(props)};"
            )
        return lines


# --------------------------------------------------------------------------- #
# GraphRAG (future-compatible neutral document)
# --------------------------------------------------------------------------- #


class GraphRagSerializer(GraphSerializer):
    name = "graphrag"
    fmt = "graphrag"

    def serialize(self, graph: GraphDocument) -> dict:
        return {
            "schema_version": graph.schema_version,
            "entities": [self._entity(n) for n in graph.nodes],
            "relationships": [self._relationship(r) for r in graph.relationships],
        }

    @staticmethod
    def _entity(node: Node) -> dict:
        description = "; ".join(p.detail for p in node.provenance if p.detail) or node.label
        return {
            "id": node.id,
            "type": node.type.value,
            "name": node.label,
            "description": description,
            "properties": dict(node.properties),
            "source_documents": list(node.source_documents),
            "confidence": round(node.confidence, 4),
        }

    @staticmethod
    def _relationship(rel: Relationship) -> dict:
        description = "; ".join(e.detail for e in rel.evidence if e.detail) or rel.type.value
        return {
            "source": rel.source_id,
            "target": rel.target_id,
            "type": rel.type.value,
            "description": description,
            "weight": round(rel.confidence, 4),
            "directed": rel.directed,
        }


# --------------------------------------------------------------------------- #
# Cypher value helpers
# --------------------------------------------------------------------------- #


def _safe_label(value: str) -> str:
    return (value or "Unknown").replace("`", "")


def _cypher(value: Any) -> str:
    """Render one scalar/list as a Cypher literal; complex values become JSON strings."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        if all(v is None or isinstance(v, (str, int, float, bool)) for v in value):
            return "[" + ", ".join(_cypher(v) for v in value) + "]"
    # dicts / nested / mixed lists → embed as a JSON string (round-trippable).
    return json.dumps(json.dumps(value, sort_keys=True, ensure_ascii=False), ensure_ascii=False)


def _cypher_map(props: dict) -> str:
    items = ", ".join(f"`{str(k).replace('`', '')}`: {_cypher(v)}" for k, v in props.items())
    return "{" + items + "}"


# --------------------------------------------------------------------------- #
# Registry + convenience
# --------------------------------------------------------------------------- #


def default_serializers() -> list[GraphSerializer]:
    return [JsonSerializer(), NetworkXSerializer(), Neo4jSerializer(), GraphRagSerializer()]


def to_json(graph: GraphDocument, *, indent: int | None = None, sort_keys: bool = False) -> str:
    return JsonSerializer().to_json(graph, indent=indent, sort_keys=sort_keys)


def to_networkx(graph: GraphDocument):
    return NetworkXSerializer().serialize(graph)


def to_cypher(graph: GraphDocument) -> str:
    return Neo4jSerializer().serialize(graph)


def to_graphrag(graph: GraphDocument) -> dict:
    return GraphRagSerializer().serialize(graph)
