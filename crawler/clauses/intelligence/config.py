"""Configuration loading for the Clause Intelligence Engine (requirements 6, 14).

Clause normalization rules and the RBI mandatory-clause policy live in JSON under
``data/`` — not hardcoded in Python — mirroring the project's existing
registry-style configuration (:mod:`crawler.config`). Loads are ``lru_cache``-d so
the (compiled) rules are parsed once and reused across thousands of documents.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .taxonomy import ClauseType

_DATA_DIR = Path(__file__).with_name("data")
CLAUSE_RULES_PATH = _DATA_DIR / "clause_rules.json"
RBI_RULES_PATH = _DATA_DIR / "rbi_rules.json"


@dataclass(frozen=True)
class CompiledClauseRule:
    clause_type: ClauseType
    synonyms: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...]
    weight: float


@dataclass(frozen=True)
class RbiConfig:
    framework: str
    references: dict          # clause-type name -> human-readable RBI reference
    mandatory_clauses: dict   # document-type name -> [clause-type names]

    def reference_for(self, clause_type: ClauseType) -> str:
        return self.references.get(clause_type.value, "")

    def mandatory_for(self, document_type: str | None) -> list[ClauseType]:
        names = self.mandatory_clauses.get((document_type or "").upper(), [])
        return [ClauseType.from_str(n) for n in names]


@lru_cache(maxsize=8)
def load_clause_rules(path: str | None = None) -> tuple[CompiledClauseRule, ...]:
    """Load and compile clause rules (cached per path)."""
    target = Path(path) if path else CLAUSE_RULES_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    rules: list[CompiledClauseRule] = []
    for name, spec in (raw.get("clause_types") or {}).items():
        clause_type = ClauseType.from_str(name)
        patterns = tuple(re.compile(p, re.IGNORECASE) for p in spec.get("patterns", []))
        rules.append(
            CompiledClauseRule(
                clause_type=clause_type,
                synonyms=tuple(s.lower() for s in spec.get("synonyms", [])),
                patterns=patterns,
                weight=float(spec.get("weight", 0.8)),
            )
        )
    return tuple(rules)


@lru_cache(maxsize=8)
def load_rbi_rules(path: str | None = None) -> RbiConfig:
    """Load the RBI mandatory-clause policy (cached per path)."""
    target = Path(path) if path else RBI_RULES_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    return RbiConfig(
        framework=raw.get("framework", ""),
        references=dict(raw.get("references", {})),
        mandatory_clauses=dict(raw.get("mandatory_clauses", {})),
    )
