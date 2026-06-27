from __future__ import annotations

import re
from typing import Dict, List
from collections import Counter

PRODUCT_KEYWORDS = {
    "Personal Loan": ["personal loan", "personal finance", "consumer loan"],
    "Home Loan": ["home loan", "mortgage", "housing loan"],
    "Vehicle Loan": ["vehicle loan", "car loan", "auto loan", "two wheeler loan"],
    "Education Loan": ["education loan", "student loan"],
    "Gold Loan": ["gold loan", "loan against gold", "gold jewellery"],
    "Business Loan": ["business loan", "business credit", "working capital loan"],
    "MSME Loan": ["msme", "m s m e", "micro small medium enterprise"],
    "Agriculture Loan": ["agriculture loan", "farm loan", "crop loan", "kisan credit"],
    "Loan Against Property": ["loan against property", "lap"],
    "Credit Card": ["credit card", "card limit", "cardmember"],
    "BNPL": ["buy now pay later", "bnpl"],
    "Debt Consolidation Loan": ["debt consolidation"],
    "Hire Purchase": ["hire purchase"],
    "Green Loan": ["green loan", "solar loan", "ev loan", "energy efficient"],
    "Trade Finance": ["trade finance", "letter of credit", "bank guarantee", "export finance"],
}


def classify_document(text: str) -> List[Dict]:
    if not text:
        return []
    lower = re.sub(r"\s+", " ", text.lower())
    counts = Counter()
    for cat, kws in PRODUCT_KEYWORDS.items():
        for kw in kws:
            matches = len(re.findall(rf"\b{re.escape(kw.lower())}\b", lower))
            if matches:
                counts[cat] += matches * max(1, min(3, len(kw.split())))

    if not counts:
        return []

    total = sum(counts.values())
    results = []
    for cat, cnt in counts.most_common():
        results.append({"product": cat, "confidence": cnt / total})

    return results


def classify_primary_product(text: str) -> Dict | None:
    classifications = classify_document(text)
    return classifications[0] if classifications else None
