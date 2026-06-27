"""Document Classification Engine.

The classification engine is the gateway of the intelligence pipeline: it decides
*what a document is* (document type), *who issued it* (institution), and *what
product it concerns* (product) before any OCR, clause, financial or risk module
runs.

Design goals
------------
* **Multi-signal** — never trust a single signal. Filename, URL, title, headings,
  metadata, repeated phrases and the institution profile each vote independently.
* **Explainable** — every prediction carries its confidence, the concrete evidence
  that produced it, and a human-readable reasoning string.
* **Extensible** — :class:`ClassifierInterface` is the plug point. A future LLM
  classifier implements the same ``classify(signals) -> ClassificationResult``
  contract and is registered with :class:`ClassificationEngine`; downstream code
  (the pipeline) keeps calling ``engine.classify(...)`` unchanged.
* **Batchable** — :meth:`ClassificationEngine.classify_batch` processes thousands
  of documents without per-document setup cost.

This package never modifies the frozen Discovery / Downloader / Analytics layers.
It *reuses* the existing rule tables in :mod:`crawler.document_detector` and
:mod:`crawler.classifier` as its baseline so there is a single source of truth for
the document/product vocabularies that already shipped.
"""

from __future__ import annotations

from .base import ClassifierInterface
from .engine import ClassificationEngine, get_default_engine
from .result import ClassificationResult, ClassPrediction, Evidence
from .rule_based import RuleBasedClassifier
from .signals import DocumentSignals
from .version import RULESET_VERSION, SCHEMA_VERSION

__all__ = [
    "ClassifierInterface",
    "ClassificationEngine",
    "ClassificationResult",
    "ClassPrediction",
    "Evidence",
    "RuleBasedClassifier",
    "DocumentSignals",
    "get_default_engine",
    "SCHEMA_VERSION",
    "RULESET_VERSION",
]
