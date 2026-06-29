"""Knowledge Graph layer (Phase 9).

A brand-new, purely additive package: it consumes the structured outputs of the
frozen Classification / OCR / Clause / Financial / Risk phases and produces a
serialisable knowledge graph. The implementation lives in the
:mod:`crawler.graph.intelligence` subpackage (mirroring the ``intelligence``
subpackage convention of the Clause / Financial / Risk layers); the most-used names
are re-exported here for convenience.
"""

from __future__ import annotations

from .intelligence import (
    GraphDocument,
    KnowledgeGraphEngine,
    NodeType,
    RelationshipType,
    get_default_engine,
)

__all__ = [
    "KnowledgeGraphEngine",
    "get_default_engine",
    "GraphDocument",
    "NodeType",
    "RelationshipType",
]
