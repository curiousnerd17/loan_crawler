"""Default graph validator (requirement 10).

Detects, without ever raising, the structural defects a graph can develop:

* **duplicate_id**     — two nodes sharing an ID (a resolver bug).
* **missing_provenance** — a node with no provenance (violates requirement 4).
* **broken_edge**      — an edge whose source or target node is absent.
* **invalid_reference** — a self-loop on a non-symmetric edge, or an edge carrying no
  evidence (violates requirement 4).
* **orphan_node**      — a node touched by no relationship.
* **illegal_cycle**    — a directed cycle over the *acyclic* edge types
  (``version_of`` / ``supersedes`` / ``derived_from`` / ``generated_from`` /
  ``belongs_to``); symmetric edges (``related_to`` / ``contradicts`` / ``duplicates``)
  are excluded so a legitimate two-way link is not misreported.

Findings are returned sorted for deterministic output. Cycle detection is an
iterative (stack-based) DFS so a pathological graph cannot blow the recursion limit.
"""

from __future__ import annotations

from .interfaces import GraphValidator
from .models import GraphValidationFinding, Node, Relationship
from .taxonomy import ACYCLIC, SYMMETRIC


class DefaultGraphValidator(GraphValidator):
    name = "default"

    def validate(self, nodes: list[Node], relationships: list[Relationship]) -> list[GraphValidationFinding]:
        findings: list[GraphValidationFinding] = []

        # -- duplicate ids + node id set ------------------------------------ #
        counts: dict[str, int] = {}
        for node in nodes:
            counts[node.id] = counts.get(node.id, 0) + 1
        node_ids = set(counts)
        for node_id, count in sorted(counts.items()):
            if count > 1:
                findings.append(GraphValidationFinding(
                    "error", "duplicate_id", f"node id '{node_id}' appears {count} times", [node_id]))

        # -- missing provenance --------------------------------------------- #
        for node in nodes:
            if not node.provenance:
                findings.append(GraphValidationFinding(
                    "error", "missing_provenance",
                    f"node '{node.id}' ({node.type.value}) has no provenance", [node.id]))

        # -- edges: broken / self-loop / missing evidence + referenced set -- #
        referenced: set[str] = set()
        for rel in relationships:
            if rel.source_id in node_ids:
                referenced.add(rel.source_id)
            if rel.target_id in node_ids:
                referenced.add(rel.target_id)

            if rel.source_id not in node_ids:
                findings.append(GraphValidationFinding(
                    "error", "broken_edge",
                    f"edge '{rel.id}' ({rel.type.value}) has unknown source '{rel.source_id}'",
                    [rel.id, rel.source_id]))
            if rel.target_id not in node_ids:
                findings.append(GraphValidationFinding(
                    "error", "broken_edge",
                    f"edge '{rel.id}' ({rel.type.value}) has unknown target '{rel.target_id}'",
                    [rel.id, rel.target_id]))
            if rel.source_id == rel.target_id and rel.type not in SYMMETRIC:
                findings.append(GraphValidationFinding(
                    "error", "invalid_reference",
                    f"edge '{rel.id}' ({rel.type.value}) is a self-loop", [rel.id, rel.source_id]))
            if not rel.evidence:
                findings.append(GraphValidationFinding(
                    "warning", "invalid_reference",
                    f"edge '{rel.id}' ({rel.type.value}) has no evidence", [rel.id]))

        # -- orphan nodes --------------------------------------------------- #
        for node in nodes:
            if node.id not in referenced:
                findings.append(GraphValidationFinding(
                    "warning", "orphan_node",
                    f"node '{node.id}' ({node.type.value}) participates in no relationship", [node.id]))

        # -- illegal cycles over acyclic edge types ------------------------- #
        findings.extend(self._detect_cycles(node_ids, relationships))
        return findings

    # -- cycle detection ----------------------------------------------------- #

    @staticmethod
    def _detect_cycles(node_ids: set[str], relationships: list[Relationship]) -> list[GraphValidationFinding]:
        # Adjacency over only the acyclic, non-symmetric, in-graph edges.
        adjacency: dict[str, list[str]] = {}
        for rel in relationships:
            if rel.type in ACYCLIC and rel.type not in SYMMETRIC:
                if rel.source_id in node_ids and rel.target_id in node_ids:
                    adjacency.setdefault(rel.source_id, []).append(rel.target_id)

        WHITE, GRAY, BLACK = 0, 1, 2
        color: dict[str, int] = {}
        findings: list[GraphValidationFinding] = []
        reported: set[frozenset] = set()

        for start in sorted(adjacency):
            if color.get(start, WHITE) != WHITE:
                continue
            # Iterative DFS carrying the active path for cycle reconstruction.
            stack: list[tuple[str, int]] = [(start, 0)]
            path: list[str] = []
            on_path: set[str] = set()
            while stack:
                node, idx = stack[-1]
                if idx == 0:
                    color[node] = GRAY
                    path.append(node)
                    on_path.add(node)
                neighbors = adjacency.get(node, ())
                if idx < len(neighbors):
                    stack[-1] = (node, idx + 1)
                    nxt = neighbors[idx]
                    if color.get(nxt, WHITE) == GRAY and nxt in on_path:
                        cycle = path[path.index(nxt):] + [nxt]
                        signature = frozenset(cycle)
                        if signature not in reported:
                            reported.add(signature)
                            findings.append(GraphValidationFinding(
                                "error", "illegal_cycle",
                                "illegal cycle over acyclic edge type(s): " + " → ".join(cycle),
                                list(dict.fromkeys(cycle))))
                    elif color.get(nxt, WHITE) == WHITE:
                        stack.append((nxt, 0))
                else:
                    color[node] = BLACK
                    on_path.discard(node)
                    if path and path[-1] == node:
                        path.pop()
                    stack.pop()
        return findings
