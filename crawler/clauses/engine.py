from __future__ import annotations

from typing import List, Dict, Optional
import re

from crawler.clauses.detectors import detect_clauses
from crawler.risk.engine import CLAUSE_RISK_MAPPING


class ClauseExtractor:
    """Rule-based clause extractor.

    Usage:
        extractor = ClauseExtractor()
        clauses = extractor.extract_from_pages(pages)

    Each returned clause dict contains at least:
      - clause_type (str): canonical clause type
      - confidence (float)
      - matched_text (str)
      - source_page (int | None)
      - risk_level (str)

    For backward compatibility with existing code, legacy keys are also provided:
      - type, text, page
    """

    def __init__(self):
        pass

    def _clause_risk_for_type(self, clause_type: str, confidence: float) -> Dict[str, Optional[float]]:
        mapping = CLAUSE_RISK_MAPPING.get(clause_type)
        if mapping:
            level, base = mapping
            score = base * (confidence or 0.0)
            return {"risk_level": level, "risk_score": score}
        return {"risk_level": "UNKNOWN", "risk_score": 0.0}

    def extract_from_pages(self, pages: List[dict]) -> List[Dict]:
        results: List[Dict] = []
        if not pages:
            return results
        # Prepare cleaned page texts and detect repeating header/footer lines
        page_texts: List[str] = [page.get("text") or "" for page in pages]

        # Split lines and collect candidate repeating lines (likely headers/footers)
        lines_per_page: List[List[str]] = []
        for t in page_texts:
            lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
            lines_per_page.append(lines)

        from collections import Counter

        line_counter: Counter = Counter()
        for lines in lines_per_page:
            # count unique lines per page to avoid inflating counts
            uniq = {ln for ln in lines if len(ln) > 10}
            line_counter.update(uniq)

        repeated_lines = {ln for ln, cnt in line_counter.items() if cnt > max(1, len(pages) // 2)}

        cleaned_pages: List[str] = []
        for lines in lines_per_page:
            cleaned = "\n".join([ln for ln in lines if ln not in repeated_lines])
            cleaned_pages.append(cleaned)

        page_detections: List[Dict] = []
        for idx, cleaned_text in enumerate(cleaned_pages):
            page_num = pages[idx].get("page_number")
            if not cleaned_text.strip():
                continue
            detections = detect_clauses(cleaned_text)
            for d in detections:
                ctype = d.get("type")
                conf = float(d.get("confidence", 0.0) or 0.0)
                matched = d.get("text") or d.get("match") or ""
                risk = self._clause_risk_for_type(ctype, conf)
                out = {
                    "clause_type": ctype,
                    "confidence": conf,
                    "matched_text": matched,
                    "source_page": page_num,
                    "risk_level": risk.get("risk_level"),
                    "risk_score": risk.get("risk_score"),
                    "type": ctype,
                    "text": matched,
                    "page": page_num,
                }
                page_detections.append(out)

        # Also detect on full document text to catch cross-page/hyphenated cases
        full_text = "\n".join(cleaned_pages)
        text_detections: List[Dict] = []
        if full_text.strip():
            td = detect_clauses(full_text)
            for d in td:
                ctype = d.get("type")
                conf = float(d.get("confidence", 0.0) or 0.0)
                matched = d.get("text") or d.get("match") or ""
                # try to map to a source page by searching cleaned_pages
                mapped_page = None
                mlow = matched.strip().lower()
                if mlow:
                    for idx, cp in enumerate(cleaned_pages):
                        if mlow in (cp or "").lower():
                            mapped_page = pages[idx].get("page_number")
                            break
                risk = self._clause_risk_for_type(ctype, conf)
                out = {
                    "clause_type": ctype,
                    "confidence": conf,
                    "matched_text": matched,
                    "source_page": mapped_page,
                    "risk_level": risk.get("risk_level"),
                    "risk_score": risk.get("risk_score"),
                    "type": ctype,
                    "text": matched,
                    "page": mapped_page,
                }
                text_detections.append(out)

        # Merge page-level and full-text detections, dedupe by (type, normalized text)
        # Deduplicate by clause type to avoid storing many near-duplicate occurrences.
        merged: List[Dict] = []
        seen_types = set()
        for c in page_detections + text_detections:
            ctype = (c.get("type") or c.get("clause_type") or "").strip()
            if ctype in seen_types:
                continue
            seen_types.add(ctype)
            merged.append(c)

        return merged

    def extract_from_text(self, text: str) -> List[Dict]:
        results: List[Dict] = []
        if not text:
            return results
        detections = detect_clauses(text)
        for d in detections:
            ctype = d.get("type")
            conf = float(d.get("confidence", 0.0) or 0.0)
            matched = d.get("text") or d.get("match") or ""
            risk = self._clause_risk_for_type(ctype, conf)
            out = {
                "clause_type": ctype,
                "confidence": conf,
                "matched_text": matched,
                "source_page": None,
                "risk_level": risk.get("risk_level"),
                "risk_score": risk.get("risk_score"),
                # legacy fields
                "type": ctype,
                "text": matched,
                "page": None,
            }
            results.append(out)
        return results


# convenience function
def extract_clauses(text: Optional[str] = None, pages: Optional[List[dict]] = None) -> List[Dict]:
    extractor = ClauseExtractor()
    if pages:
        return extractor.extract_from_pages(pages)
    if text:
        return extractor.extract_from_text(text)
    return []
