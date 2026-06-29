"""Configuration loading for the Financial Intelligence Engine (requirement 12).

Field rules live in ``data/financial_rules.json`` — not hardcoded — and are parsed
+ compiled once via ``lru_cache`` so thousands of documents reuse the same rules.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .taxonomy import FinancialFieldType, ValueKind

_DATA_DIR = Path(__file__).with_name("data")
FIELD_RULES_PATH = _DATA_DIR / "financial_rules.json"
MANDATORY_DISCLOSURES_PATH = _DATA_DIR / "mandatory_disclosures.json"


@dataclass(frozen=True)
class FieldRule:
    field_type: FinancialFieldType
    value_kinds: tuple[ValueKind, ...]
    clause_hints: frozenset[str]
    labels: tuple[re.Pattern[str], ...]


@lru_cache(maxsize=8)
def load_field_rules(path: str | None = None) -> tuple[FieldRule, ...]:
    target = Path(path) if path else FIELD_RULES_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    rules: list[FieldRule] = []
    for name, spec in (raw.get("fields") or {}).items():
        rules.append(
            FieldRule(
                field_type=FinancialFieldType.from_str(name),
                value_kinds=tuple(ValueKind(v) for v in spec.get("value_kinds", [])),
                clause_hints=frozenset(spec.get("clause_hints", [])),
                labels=tuple(re.compile(p, re.IGNORECASE) for p in spec.get("labels", [])),
            )
        )
    return tuple(rules)


@lru_cache(maxsize=8)
def load_mandatory_disclosures(path: str | None = None) -> dict[str, tuple[FinancialFieldType, ...]]:
    """Mandatory financial fields per document type (cached). Config-driven (M3)."""
    target = Path(path) if path else MANDATORY_DISCLOSURES_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    out: dict[str, tuple[FinancialFieldType, ...]] = {}
    for doc_type, names in (raw.get("mandatory_fields") or {}).items():
        out[doc_type.upper()] = tuple(FinancialFieldType.from_str(n) for n in names)
    return out
