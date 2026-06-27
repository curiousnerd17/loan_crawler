from typing import Dict, List, Optional
from . import detectors
import re


class FinancialExtractor:
    """Rule-based Financial Extraction Engine V1.

    - Page-aware: prefer per-page detections and attach `source_page` when available.
    - Modular: detectors are in `detectors.py` and can be extended.
    - Confidence: detectors attach heuristic confidences; engine may boost when multiple signals.
    """

    def __init__(self):
        self.detectors = detectors.DETECTORS

    def extract_from_pages(self, pages: List[Dict]) -> List[Dict]:
        """pages: list of {page_number: int, text: str}

        Returns list of structured detections with keys: field_name, value, unit, confidence, source_page, matched_text
        """
        all_results = []

        # Per-page detections
        for p in pages:
            text = p.get('text', '') or ''
            page_no = p.get('page_number')
            # normalize soft-hyphens
            text = text.replace('\u00AD', '')
            page_results = detectors.run_all_detectors(text)
            for r in page_results:
                r['source_page'] = page_no
                all_results.append(r)

        # Full-text detections to catch cross-page items
        fulltext = '\n'.join((p.get('text') or '') for p in pages)
        # normalize soft-hyphens and hyphenation across page breaks (e.g., 'pre-\npayment' -> 'prepayment')
        fulltext = fulltext.replace('\u00AD', '')
        fulltext = re.sub(r"-\s*\n\s*", "", fulltext)
        full_results = detectors.run_all_detectors(fulltext)
        for r in full_results:
            # try to map to a page by locating matched_text (exact), then by numeric equality,
            # and lastly by currency presence. Prefer numeric+context over currency-only.
            snippet = r.get('matched_text') or ''
            assigned = False
            if snippet:
                for p in pages:
                    if snippet in (p.get('text') or ''):
                        r['source_page'] = p.get('page_number')
                        assigned = True
                        break

                # numeric-based mapping: extract a number from the snippet and compare numerically
                if not assigned:
                    numm = re.search(r"(?P<num>" + detectors._NUM_RE + r")", snippet)
                    if numm:
                        try:
                            numval = detectors._parse_numeric(numm.group('num'))
                        except Exception:
                            numval = None
                        if numval is not None:
                            for p in pages:
                                pt = p.get('text') or ''
                                for m2 in re.finditer(detectors._NUM_RE, pt):
                                    pnum = detectors._parse_numeric(m2.group(0))
                                    if pnum is not None and abs(pnum - numval) < 1e-6:
                                        r['source_page'] = p.get('page_number')
                                        assigned = True
                                        break
                                if assigned:
                                    break

                # currency+numeric fallback: find currency symbol in snippet and locate page with same symbol and a number
                if not assigned:
                    cur_match = re.search(r"(rs\.?|inr|\$|usd|€|eur|£|gbp|₹)", snippet, flags=re.I)
                    if cur_match:
                        cur_sym = cur_match.group(1)
                        for p in pages:
                            pt = p.get('text') or ''
                            if re.search(re.escape(cur_sym), pt, flags=re.I) and re.search(detectors._NUM_RE, pt):
                                r['source_page'] = p.get('page_number')
                                assigned = True
                                break

            if not assigned:
                r['source_page'] = None
            all_results.append(r)

        merged = self._merge_and_dedupe(all_results)

        # post-process confidence: if same field appears multiple times, boost confidence slightly
        counts = {}
        for m in merged:
            counts[m['field_name']] = counts.get(m['field_name'], 0) + 1
        for m in merged:
            if counts.get(m['field_name'], 0) > 1:
                m['confidence'] = min(0.99, (m.get('confidence') or 0) + 0.05)

        return merged

    def _merge_and_dedupe(self, results: List[Dict]) -> List[Dict]:
        # Keep the highest-confidence detection per (field_name, normalized value)
        out = {}

        def norm_value(v):
            if v is None:
                return None
            if isinstance(v, float) or isinstance(v, int):
                return round(float(v), 6)
            s = str(v).lower().strip()
            s = re.sub(r"\s+", " ", s)
            return s

        for r in results:
            key = (r.get('field_name'), norm_value(r.get('value')))
            cur = out.get(key)
            if cur is None or (r.get('confidence') or 0) > (cur.get('confidence') or 0):
                out[key] = r.copy()

        return list(out.values())
