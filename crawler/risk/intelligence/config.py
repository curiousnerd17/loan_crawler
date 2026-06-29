"""Configuration loading for the Risk Intelligence Engine (requirements 5, 12).

Rules, weights and thresholds live in JSON under ``data/`` — not hardcoded — and
are parsed once via ``lru_cache`` so thousands of documents reuse them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from .taxonomy import RiskLevel, RiskType

_DATA_DIR = Path(__file__).with_name("data")
RISK_RULES_PATH = _DATA_DIR / "risk_rules.json"
RISK_WEIGHTS_PATH = _DATA_DIR / "risk_weights.json"


@dataclass(frozen=True)
class RiskRule:
    id: str
    risk_type: RiskType
    severity: RiskLevel
    weight: float
    explanation: str
    when: dict[str, Any]


@dataclass(frozen=True)
class RiskWeights:
    severity_points: dict[str, float]
    category_weights: dict[str, float]
    level_thresholds: dict[str, float]
    critical_floor: RiskLevel
    max_score: float

    def points(self, severity: RiskLevel) -> float:
        return float(self.severity_points.get(severity.value, 0.0))

    def category_weight(self, risk_type: RiskType) -> float:
        return float(self.category_weights.get(risk_type.value, 1.0))

    def level_for(self, score: float) -> RiskLevel:
        for level in ("critical", "high", "medium", "low"):
            if score >= self.level_thresholds.get(level, float("inf")):
                return RiskLevel(level)
        return RiskLevel.SAFE


@lru_cache(maxsize=8)
def load_risk_rules(path: str | None = None) -> tuple[RiskRule, ...]:
    target = Path(path) if path else RISK_RULES_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    rules: list[RiskRule] = []
    for spec in raw.get("rules", []):
        rules.append(
            RiskRule(
                id=spec.get("id", ""),
                risk_type=RiskType.from_str(spec.get("risk_type")),
                severity=RiskLevel.from_str(spec.get("severity")),
                weight=float(spec.get("weight", 1.0)),
                explanation=spec.get("explanation", ""),
                when=dict(spec.get("when", {})),
            )
        )
    return tuple(rules)


@lru_cache(maxsize=8)
def load_risk_weights(path: str | None = None) -> RiskWeights:
    target = Path(path) if path else RISK_WEIGHTS_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    return RiskWeights(
        severity_points=dict(raw.get("severity_points", {})),
        category_weights=dict(raw.get("category_weights", {})),
        level_thresholds=dict(raw.get("level_thresholds", {})),
        critical_floor=RiskLevel.from_str(raw.get("critical_floor", "high")),
        max_score=float(raw.get("max_score", 100)),
    )
