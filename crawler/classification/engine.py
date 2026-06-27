"""The classification engine — the single entry point for the pipeline.

The engine owns an ordered list of :class:`ClassifierInterface` implementations and
exposes ``classify`` / ``classify_batch``. Today it runs the
:class:`RuleBasedClassifier`; tomorrow an ML or LLM classifier can be added to the
list and the engine fuses their verdicts. Downstream code only ever calls the
engine, so adding/replacing a classifier requires no change anywhere else
(requirement: stable interface, pluggable future models).

Fusion policy
-------------
When more than one classifier runs, each taxonomy (document type / institution /
product) is taken from whichever classifier produced the highest-confidence primary
prediction for that taxonomy. This lets a more capable model override the rule
engine per-field while preserving the rule engine's output where the model is
unsure. With a single classifier (the default) the result is returned verbatim.
"""

from __future__ import annotations

from typing import Sequence

from .base import ClassifierInterface
from .result import ClassificationResult
from .rule_based import RuleBasedClassifier
from .signals import DocumentSignals


class ClassificationEngine:
    """Orchestrates one or more classifiers behind the stable interface."""

    def __init__(self, classifiers: Sequence[ClassifierInterface] | None = None) -> None:
        # ``None`` -> default rule-based engine; an explicit empty sequence is an
        # error (the caller asked for an engine with no classifiers).
        if classifiers is None:
            self._classifiers: list[ClassifierInterface] = [RuleBasedClassifier()]
        else:
            self._classifiers = list(classifiers)
        if not self._classifiers:
            raise ValueError("ClassificationEngine requires at least one classifier")

    @property
    def classifiers(self) -> tuple[ClassifierInterface, ...]:
        return tuple(self._classifiers)

    def classify(self, signals: DocumentSignals) -> ClassificationResult:
        results = [clf.classify(signals) for clf in self._classifiers]
        if len(results) == 1:
            return results[0]
        return self._fuse(results)

    def classify_batch(
        self, signals_list: Sequence[DocumentSignals]
    ) -> list[ClassificationResult]:
        """Classify many documents efficiently.

        Each classifier's own (possibly batched) :meth:`classify_batch` is used,
        then results are fused per-document. This keeps batched-model classifiers
        efficient while preserving the single-document fusion semantics.
        """
        if not signals_list:
            return []
        per_classifier = [clf.classify_batch(signals_list) for clf in self._classifiers]
        if len(per_classifier) == 1:
            return per_classifier[0]
        return [self._fuse(list(group)) for group in zip(*per_classifier)]

    @staticmethod
    def _fuse(results: list[ClassificationResult]) -> ClassificationResult:
        def best(selector) -> tuple:
            ranked = sorted(
                results,
                key=lambda r: selector(r)[0].confidence if selector(r) else 0.0,
                reverse=True,
            )
            return selector(ranked[0])

        return ClassificationResult(
            document_types=best(lambda r: r.document_types),
            institutions=best(lambda r: r.institutions),
            products=best(lambda r: r.products),
            classifier="ensemble(" + ",".join(r.classifier for r in results) + ")",
        )


_DEFAULT_ENGINE: ClassificationEngine | None = None


def get_default_engine() -> ClassificationEngine:
    """Return a process-wide default engine (rule-based).

    Cached so the pipeline pays no per-document construction cost during batch
    crawls. Tests and callers that need a custom classifier set should construct
    :class:`ClassificationEngine` directly.
    """
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        _DEFAULT_ENGINE = ClassificationEngine()
    return _DEFAULT_ENGINE
