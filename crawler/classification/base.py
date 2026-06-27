"""The stable classifier contract.

Requirement: *maintain a stable interface so future ML or LLM classifiers can
replace the rule engine without requiring downstream code changes.*

Any classifier — the shipped :class:`~crawler.classification.rule_based.RuleBasedClassifier`,
a future fine-tuned model, or an LLM-backed classifier — implements
:class:`ClassifierInterface`. The :class:`~crawler.classification.engine.ClassificationEngine`
and the pipeline depend only on this contract, never on a concrete classifier, so
swapping or ensembling implementations requires no change to calling code.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from .result import ClassificationResult
from .signals import DocumentSignals


class ClassifierInterface(ABC):
    """Abstract base every classifier must implement.

    Subclasses set :attr:`name` and :attr:`version` (used for provenance/versioning
    of results) and implement :meth:`classify`. :meth:`classify_batch` has a safe
    default that simply maps :meth:`classify`; high-throughput implementations
    (e.g. a batched model) may override it.
    """

    #: Stable identifier for this classifier, recorded on every result.
    name: str = "classifier"
    #: Version of this classifier's logic/model, recorded for backward compat.
    version: str = "0"

    @abstractmethod
    def classify(self, signals: DocumentSignals) -> ClassificationResult:
        """Classify a single document from its multi-signal input."""

    def classify_batch(
        self, signals_list: Sequence[DocumentSignals]
    ) -> list[ClassificationResult]:
        """Classify many documents. Override for batched model inference."""
        return [self.classify(signals) for signals in signals_list]
