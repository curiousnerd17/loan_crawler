from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

try:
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
            window = max(len(left) * 3, len(left) + 25)
            best = 0.0
            for idx in range(0, max(len(right) - len(left), 1), max(len(left), 1)):
                candidate = right[idx : idx + window]
                best = max(best, SequenceMatcher(None, left, candidate).ratio() * 100)
            return best

    fuzz = _FallbackFuzz()


@dataclass(frozen=True)
class DocumentDetection:
    document_type: str | None
    confidence: float
    matched_terms: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "document_type": self.document_type,
            "confidence": round(self.confidence, 4),
            "matched_terms": list(self.matched_terms),
        }


DOCUMENT_RULES: dict[str, dict[str, Iterable[str]]] = {
    "KFS": {
        "keywords": (
            "key fact statement",
            "key facts statement",
            "key fact sheet",
            "key facts sheet",
            "kfs",
        ),
        "patterns": (r"\bkey\s+facts?\s+(?:statement|sheet)\b", r"\bkfs\b"),
    },
    "MITC": {
        "keywords": (
            "mitc",
            "most important terms",
            "most important terms and conditions",
        ),
        "patterns": (r"\bmitc\b", r"\bmost\s+important\s+terms(?:\s+and\s+conditions)?\b"),
    },
    "LOAN_AGREEMENT": {
        "keywords": (
            "loan agreement",
            "facility agreement",
            "credit facility agreement",
            "loan document",
            "loan terms",
        ),
        "patterns": (r"\b(?:loan|facility|credit facility)\s+agreement\b",),
    },
    "SCHEDULE_OF_CHARGES": {
        "keywords": (
            "schedule of charges",
            "fees and charges",
            "charges schedule",
            "service charges",
            "tariff sheet",
        ),
        "patterns": (r"\bschedule\s+of\s+charges\b", r"\bfees?\s+and\s+charges\b"),
    },
    "FAIR_PRACTICES_CODE": {
        "keywords": (
            "fair practices code",
            "fair practice code",
            "fpc",
        ),
        "patterns": (r"\bfair\s+practices?\s+code\b", r"\bfpc\b"),
    },
    "RECOVERY_POLICY": {
        "keywords": (
            "recovery policy",
            "collection policy",
            "debt recovery policy",
            "recovery agents",
        ),
        "patterns": (r"\b(?:debt\s+)?recovery\s+policy\b", r"\bcollection\s+policy\b"),
    },
    "DIGITAL_LENDING_DISCLOSURE": {
        "keywords": (
            "digital lending disclosure",
            "digital lending guidelines",
            "dlp disclosure",
            "lsp disclosure",
            "regulated entity disclosure",
        ),
        "patterns": (r"\bdigital\s+lending\s+(?:disclosure|guidelines?)\b",),
    },
    "GRIEVANCE_REDRESSAL_POLICY": {
        "keywords": (
            "grievance redressal policy",
            "grievance redressal mechanism",
            "complaint redressal",
            "ombudsman",
        ),
        "patterns": (r"\bgrievance\s+redressal\s+(?:policy|mechanism)\b",),
    },
    "PRIVACY_POLICY": {
        "keywords": (
            "privacy policy",
            "data privacy policy",
            "personal information policy",
        ),
        "patterns": (r"\bprivacy\s+policy\b",),
    },
    "TERMS_AND_CONDITIONS": {
        "keywords": (
            "terms and conditions",
            "terms & conditions",
            "general terms",
            "standard terms",
        ),
        "patterns": (r"\bterms\s+(?:and|&)\s+conditions\b",),
    },
}


def _compact_text(*parts: str | None) -> str:
    text = " ".join(part or "" for part in parts)
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.lower().strip()


def detect_document_with_confidence(
    text: str | None,
    url: str | None = None,
    title: str | None = None,
    min_confidence: float = 0.58,
) -> DocumentDetection:
    """Return the best document type and confidence using regex, exact, and fuzzy rules."""
    haystack = _compact_text(url, title, text)
    if not haystack:
        return DocumentDetection(None, 0.0)

    haystack_for_fuzzy = haystack[:75000]
    best = DocumentDetection(None, 0.0)

    for doc_type, rules in DOCUMENT_RULES.items():
        matched_terms: list[str] = []
        score = 0.0

        for pattern in rules["patterns"]:
            if re.search(pattern, haystack):
                matched_terms.append(pattern)
                score = max(score, 0.96)

        for keyword in rules["keywords"]:
            normalized_keyword = _compact_text(keyword)
            if re.search(rf"\b{re.escape(normalized_keyword)}\b", haystack):
                matched_terms.append(keyword)
                keyword_score = 0.9 if len(normalized_keyword) > 4 else 0.78
                score = max(score, keyword_score)
            else:
                fuzzy_score = fuzz.partial_ratio(normalized_keyword, haystack_for_fuzzy) / 100.0
                if fuzzy_score >= 0.86:
                    matched_terms.append(keyword)
                    score = max(score, fuzzy_score * 0.84)

        if score > best.confidence:
            best = DocumentDetection(doc_type, score, tuple(dict.fromkeys(matched_terms)))

    if best.confidence < min_confidence:
        return DocumentDetection(None, best.confidence, best.matched_terms)
    return best


def detect_document(text: str | None, url: str | None = None) -> str | None:
    """Backward-compatible helper returning only the document type."""
    return detect_document_with_confidence(text=text, url=url).document_type
