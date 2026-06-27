from __future__ import annotations

import re
from typing import Dict, List

try:
    from rapidfuzz import fuzz
except Exception:  # pragma: no cover - optional dependency fallback.
    from difflib import SequenceMatcher

    class _FallbackFuzz:
        @staticmethod
        def partial_ratio(left: str, right: str) -> float:
            if left in right:
                return 100.0
            return SequenceMatcher(None, left, right[: max(len(left) * 6, 200)]).ratio() * 100

    fuzz = _FallbackFuzz()

# Simple rule-based clause detectors. Each detector returns matches with confidence.

CLAUSE_PATTERNS = {
    "INTEREST_RATE": [r"interest\s+rate", r"annual(?:ized)?\s+rate", r"\bapr\b", r"rate\s+of\s+interest"],
    "FLOATING_INTEREST": [r"floating\s+(?:rate|interest)", r"benchmark\s+rate", r"repo\s+rate", r"external\s+benchmark"],
    "PENAL_INTEREST": [r"penal\s+(?:interest|charges?)", r"penalty\s+interest", r"late\s+payment\s+charges?"],
    "EMI_RESET": [r"emi\s+reset", r"equated\s+monthly\s+instal(?:l)?ment\s+reset", r"reset\s+of\s+emi"],
    "FORECLOSURE": [r"foreclosure", r"foreclose", r"premature\s+closure"],
    "PREPAYMENT": [r"pre[\s-]?payment", r"part[\s-]?payment", r"pre[\s-]?closure"],
    "RECOVERY": [r"\brecovery\b", r"collection\s+process", r"debt\s+collection"],
    "ASSET_SEIZURE": [r"seiz(?:e|ure)\s+(?:the\s+)?(?:asset|vehicle|property)", r"repossess(?:ion)?", r"take\s+possession"],
    "AUCTION": [r"\bauction\b", r"sale\s+of\s+(?:the\s+)?secured\s+asset", r"sell\s+(?:the\s+)?collateral"],
    "ARBITRATION": [r"arbitrat", r"dispute\s+resolution", r"sole\s+arbitrator"],
    "DATA_SHARING": [r"data\s+sharing", r"share\s+(?:your\s+)?data", r"credit\s+bureau", r"cibil", r"information\s+companies"],
    "CONSENT": [r"\bconsent\b", r"authori[sz]e\s+(?:us|the lender)", r"i/we\s+agree"],
    "INSURANCE": [r"insurance\s+(?:premium|cover|policy)", r"credit\s+life\s+insurance"],
    "CREDIT_REPORTING": [r"credit\s+reporting", r"credit\s+information\s+compan(?:y|ies)", r"report\s+to\s+credit\s+bureau"],
    "CROSS_DEFAULT": [r"cross\s+default", r"default\s+under\s+any\s+other", r"event\s+of\s+default"],
    "MARGIN_CALL": [r"margin\s+call", r"maintain\s+margin", r"shortfall\s+in\s+margin"],
    "LOAN_RECALL": [r"recall\s+the\s+loan", r"demand\s+repayment\s+forthwith", r"accelerate\s+repayment"],
    "RECOVERY_AGENT": [r"recovery\s+agents?", r"collection\s+agents?", r"outsourced\s+collection"],
    "HARASSMENT_PREVENTION": [r"no\s+harassment", r"harassment\s+prevention", r"respectful\s+collection", r"fair\s+collection"],
    "GRIEVANCE_REDRESSAL": [r"grievance\s+redressal", r"complaint\s+redressal", r"\bombudsman\b", r"nodal\s+officer"],
}


def _snippet(text: str, start: int, end: int, radius: int = 220) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    snippet = re.sub(r"\s+", " ", text[left:right]).strip()
    return snippet


def detect_clauses(text: str) -> List[Dict]:
    results = []
    if not text:
        return results
    # Normalize common hyphenation that occurs at line/page breaks (e.g. "pre-\npayment" -> "prepayment")
    # Also strip soft-hyphen characters.
    text = text.replace("\u00AD", "")
    # remove hyphen followed by optional spaces and a newline and optional spaces between letters
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    lower = text.lower()
    for clause_type, patterns in CLAUSE_PATTERNS.items():
        for p in patterns:
            m = re.search(p, lower, flags=re.IGNORECASE)
            if m:
                results.append(
                    {
                        "type": clause_type,
                        "text": _snippet(text, m.start(), m.end()),
                        # Lower base confidence to reduce false positives for short regex matches
                        "confidence": 0.85,
                        "match": m.group(0),
                    }
                )
                break
        else:
            for p in patterns:
                # derive a literal phrase from the regex by extracting alphabetic words
                words = re.findall(r"[a-zA-Z]{3,}", p)
                phrase = " ".join(words).strip().lower()
                if not phrase or len(phrase.split()) < 1:
                    continue
                score = fuzz.partial_ratio(phrase, lower[:75000])
                # require a stronger fuzzy match to reduce false positives
                if score > 90:
                    results.append({"type": clause_type, "text": phrase, "confidence": score / 100.0, "match": phrase})
                    break

    return results
