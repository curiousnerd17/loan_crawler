"""Deterministic, explainable rule-based classifier.

Scoring model
-------------
Each input signal becomes a *weighted source*. Every rule is scanned against every
source; a match contributes ``term_strength * signal_weight``. A rule's score is
the strongest single contribution, with a small **multi-signal boost** when two or
more independent signals agree — directly implementing the requirement to never
rely on one signal. Confidence is bounded to ``[0, 0.99]``.

Outputs are multi-label: for document types and products, *every* rule scoring at
or above its threshold is returned (ranked); institutions fuse textual evidence
with the institution-profile prior. When nothing clears the threshold a well-formed
``UNKNOWN`` prediction is returned with reasoning explaining the closest miss.

The classifier depends only on the rule tables and the signal struct — it has no
knowledge of OCR, clause, financial or risk modules.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import NamedTuple

from .base import ClassifierInterface
from .result import (
    UNKNOWN_DOCUMENT,
    UNKNOWN_INSTITUTION,
    UNKNOWN_PRODUCT,
    ClassificationResult,
    ClassPrediction,
    Evidence,
)
from .rules import (
    DOC_TYPE_RULES,
    INSTITUTION_RULES,
    PRODUCT_RULES,
    PROFILE_INSTITUTION_MAP,
    SPECIALIZED_INSTITUTIONS,
    TypeRule,
)
from .signals import DocumentSignals, normalize_text

try:  # Reuse the same fuzzy backend as document_detector (optional dependency).
    from rapidfuzz import fuzz
except Exception:  # pragma: no cover - exercised only when optional dep is absent.
    from difflib import SequenceMatcher

    class _FallbackFuzz:
        @staticmethod
        def partial_ratio(left: str, right: str) -> float:
            if not left or not right:
                return 0.0
            if left in right:
                return 100.0
            return SequenceMatcher(None, left, right).ratio() * 100

    fuzz = _FallbackFuzz()


# Per-signal weights. Strong, low-noise signals (filename/title) outweigh body text.
_SIGNAL_WEIGHTS: dict[str, float] = {
    "filename": 0.92,
    "title": 0.92,
    "headings": 0.85,
    "url": 0.82,
    "repeated_phrases": 0.80,
    "text": 0.70,
    "metadata": 0.60,
}

# Term strengths.
_PATTERN_STRENGTH = 0.95
_URL_HINT_STRENGTH = 0.90
_KEYWORD_STRENGTH_LONG = 0.88
_KEYWORD_STRENGTH_SHORT = 0.72
_FUZZY_FLOOR = 0.90  # min ratio to accept a fuzzy keyword match
_FUZZY_DISCOUNT = 0.80

# Confidence thresholds below which a taxonomy is reported as UNKNOWN.
_DOC_MIN_CONFIDENCE = 0.50
_INSTITUTION_MIN_CONFIDENCE = 0.45
_PRODUCT_MIN_CONFIDENCE = 0.45

_PROFILE_PRIOR = 0.80
_MULTI_SIGNAL_BOOST = 0.05
_MAX_CONFIDENCE = 0.99
_TEXT_SCAN_CAP = 75_000  # chars scanned for body text / fuzzy matching
_FUZZY_SIGNALS = frozenset({"text", "headings"})


class _Source(NamedTuple):
    name: str
    norm: str  # normalized text for pattern/keyword matching
    raw: str  # raw lowercased text for url_hint substring matching
    weight: float


def _clip(value: str, limit: int = 80) -> str:
    value = value.strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _repeated_phrases(text: str, *, top: int = 15, min_count: int = 2) -> str:
    """Return the most frequently repeated 2–3 word phrases as one string.

    Repeated phrases are a strong, cheap document-structure signal (e.g. a KFS
    repeats "annual percentage rate"; a demand notice repeats "demand notice").
    """
    words = re.findall(r"[a-z0-9]+", text.lower())[:5000]
    counts: Counter[str] = Counter()
    for n in (2, 3):
        for i in range(len(words) - n + 1):
            counts[" ".join(words[i : i + n])] += 1
    phrases = [phrase for phrase, count in counts.most_common(top) if count >= min_count]
    return " ".join(phrases)


class RuleBasedClassifier(ClassifierInterface):
    """The shipped classifier. Pure-Python, deterministic, fully explainable."""

    name = "rule_based"
    version = "1.0.0"

    def classify(self, signals: DocumentSignals) -> ClassificationResult:
        sources = self._build_sources(signals)
        return ClassificationResult(
            document_types=self._classify_taxonomy(
                DOC_TYPE_RULES, sources, _DOC_MIN_CONFIDENCE, UNKNOWN_DOCUMENT, "document type"
            ),
            institutions=self._classify_institution(signals, sources),
            products=self._classify_taxonomy(
                PRODUCT_RULES, sources, _PRODUCT_MIN_CONFIDENCE, UNKNOWN_PRODUCT, "product"
            ),
            classifier=self.name,
        )

    # -- signal construction ------------------------------------------------- #

    def _build_sources(self, signals: DocumentSignals) -> list[_Source]:
        body = (signals.text or "")[:_TEXT_SCAN_CAP]
        filename = signals.effective_filename()
        candidates = [
            ("filename", normalize_text(filename), filename.lower()),
            ("title", normalize_text(signals.title), (signals.title or "").lower()),
            ("headings", normalize_text(*signals.headings), " ".join(signals.headings).lower()),
            ("url", normalize_text(signals.url_locator()), (signals.url or "").lower()),
            ("metadata", normalize_text(signals.metadata_text()), signals.metadata_text().lower()),
            ("text", normalize_text(body), body.lower()),
            ("repeated_phrases", _repeated_phrases(body), ""),
        ]
        sources: list[_Source] = []
        for name, norm, raw in candidates:
            if norm or raw:
                sources.append(_Source(name, norm, raw, _SIGNAL_WEIGHTS[name]))
        return sources

    # -- generic scanning ---------------------------------------------------- #

    def _scan_rule(self, rule: TypeRule, sources: list[_Source]):
        """Return (score, evidence, n_signals) for a single rule."""
        per_signal: dict[str, float] = {}
        evidence: list[Evidence] = []

        for src in sources:
            strength = 0.0

            if src.name in ("url", "filename"):
                for hint in rule.url_hints:
                    if hint and hint in src.raw:
                        strength = max(strength, _URL_HINT_STRENGTH)
                        evidence.append(Evidence(src.name, f"url_hint:{hint}", hint))

            for pattern in rule.patterns:
                match = pattern.search(src.norm)
                if match:
                    strength = max(strength, _PATTERN_STRENGTH)
                    evidence.append(
                        Evidence(src.name, f"pattern:{pattern.pattern}", _clip(match.group(0)))
                    )

            for original, nkw in rule.keywords:
                if nkw and re.search(rf"\b{re.escape(nkw)}\b", src.norm):
                    kw_strength = (
                        _KEYWORD_STRENGTH_LONG if len(nkw) > 4 else _KEYWORD_STRENGTH_SHORT
                    )
                    strength = max(strength, kw_strength)
                    evidence.append(Evidence(src.name, f"keyword:{original}", original))
                elif src.name in _FUZZY_SIGNALS and len(nkw) >= 6:
                    ratio = fuzz.partial_ratio(nkw, src.norm) / 100.0
                    if ratio >= _FUZZY_FLOOR:
                        strength = max(strength, ratio * _FUZZY_DISCOUNT)
                        evidence.append(Evidence(src.name, f"fuzzy:{original}", original))

            if strength > 0:
                per_signal[src.name] = max(per_signal.get(src.name, 0.0), strength * src.weight)

        if not per_signal:
            return 0.0, (), 0

        best = max(per_signal.values())
        n = len(per_signal)
        score = best + _MULTI_SIGNAL_BOOST * (n - 1) if n >= 2 else best
        return min(_MAX_CONFIDENCE, score), tuple(evidence), n

    def _classify_taxonomy(
        self,
        rules: dict[str, TypeRule],
        sources: list[_Source],
        threshold: float,
        unknown_label: str,
        taxonomy: str,
    ) -> tuple[ClassPrediction, ...]:
        scored: list[tuple[float, str, tuple[Evidence, ...], int]] = []
        best_miss: tuple[float, str] = (0.0, "")
        for key, rule in rules.items():
            score, evidence, n = self._scan_rule(rule, sources)
            if score <= 0:
                continue
            if score >= threshold:
                scored.append((score, key, evidence, n))
            elif score > best_miss[0]:
                best_miss = (score, rule.label)

        if not scored:
            reason = (
                f"No {taxonomy} rule reached confidence {threshold:.2f}"
                + (f" (closest: {best_miss[1]} at {best_miss[0]:.2f})" if best_miss[1] else "")
            )
            return (ClassPrediction(unknown_label, 0.0, (), reason),)

        scored.sort(key=lambda row: row[0], reverse=True)
        predictions = []
        for score, key, evidence, n in scored:
            predictions.append(
                ClassPrediction(
                    label=key,
                    confidence=score,
                    evidence=evidence,
                    reasoning=self._reason(rules[key].label, score, evidence, n),
                )
            )
        return tuple(predictions)

    # -- institution (text + profile prior) ---------------------------------- #

    def _classify_institution(
        self, signals: DocumentSignals, sources: list[_Source]
    ) -> tuple[ClassPrediction, ...]:
        candidates: dict[str, ClassPrediction] = {}

        # Textual evidence.
        for key, rule in INSTITUTION_RULES.items():
            score, evidence, n = self._scan_rule(rule, sources)
            if score >= _INSTITUTION_MIN_CONFIDENCE:
                candidates[key] = ClassPrediction(
                    label=key,
                    confidence=score,
                    evidence=evidence,
                    reasoning=self._reason(rule.label, score, evidence, n),
                )

        # Institution-profile prior from the registry.
        profile_label = PROFILE_INSTITUTION_MAP.get((signals.institution_type or "").lower())
        if profile_label:
            ev = (
                Evidence(
                    "institution_profile",
                    f"profile:{signals.institution_type}",
                    str(signals.institution_type),
                ),
            )
            prior = ClassPrediction(
                label=profile_label,
                confidence=_PROFILE_PRIOR,
                evidence=ev,
                reasoning=(
                    f"Institution profile prior: registry classifies the issuer as "
                    f"'{signals.institution_type}' → {profile_label} (conf {_PROFILE_PRIOR:.2f})"
                ),
            )
            existing = candidates.get(profile_label)
            if existing is None:
                candidates[profile_label] = prior
            else:
                # Agreement between text and profile: keep richer evidence, boost.
                boosted = min(_MAX_CONFIDENCE, max(existing.confidence, _PROFILE_PRIOR) + _MULTI_SIGNAL_BOOST)
                candidates[profile_label] = ClassPrediction(
                    label=profile_label,
                    confidence=boosted,
                    evidence=existing.evidence + ev,
                    reasoning=existing.reasoning + " | reinforced by institution profile",
                )

        if not candidates:
            return (
                ClassPrediction(
                    UNKNOWN_INSTITUTION,
                    0.0,
                    (),
                    "No institution evidence in text and no registry profile available",
                ),
            )

        ordered = sorted(candidates.values(), key=lambda p: p.confidence, reverse=True)

        # Specialization override: a clearly-detected RBI/NHB/Insurance issuer
        # should lead even if a generic Bank/NBFC profile prior scored higher.
        specialized = [
            p
            for p in ordered
            if p.label in SPECIALIZED_INSTITUTIONS and p.confidence >= 0.55
        ]
        if specialized:
            lead = max(specialized, key=lambda p: p.confidence)
            ordered = [lead] + [p for p in ordered if p.label != lead.label]
        return tuple(ordered)

    # -- reasoning ----------------------------------------------------------- #

    @staticmethod
    def _reason(label: str, score: float, evidence: tuple[Evidence, ...], n_signals: int) -> str:
        signals = ", ".join(dict.fromkeys(e.signal for e in evidence)) or "none"
        # Deduplicate the displayed sample by (signal, matched_text) so the same
        # token matched by several rule kinds is shown once.
        seen: set[tuple[str, str]] = set()
        sample_parts: list[str] = []
        for e in evidence:
            key = (e.signal, e.matched_text)
            if key in seen:
                continue
            seen.add(key)
            sample_parts.append(f"{e.signal}:'{e.matched_text}'")
            if len(sample_parts) >= 3:
                break
        plural = "s" if n_signals != 1 else ""
        return (
            f"Predicted {label} (confidence {score:.2f}) from {n_signals} signal{plural} "
            f"[{signals}]: {'; '.join(sample_parts)}"
        )
