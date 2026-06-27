import re
from typing import Dict, List

# Each detector returns list of matches: (field_name, value, unit, confidence, matched_text)

# Numeric pattern: supports 1000, 1,000 and decimals
_NUM_RE = r"(?:[0-9]{1,3}(?:[,\s][0-9]{3})+|[0-9]+(?:\.[0-9]+)?)"
# Capture currency (optional) and amount as named groups
_MONEY_RE = r"(?P<cur>Rs\.?|INR|USD|EUR|€|£|GBP|\$|₹)?\s*(?P<amt>" + _NUM_RE + r")"
# Percent with textual variants and optional p.a. suffixes
_PERCENT_RE = r"(?P<val>[0-9]{1,3}(?:\.[0-9]+)?)\s*(?:%|percent|per\s+cent)(?:\s*(?:p\.a\.|per annum|pa))?"


def _clean_num(s: str) -> str:
    return s.replace(',', '').replace(' ', '').strip()


def _parse_numeric(s: str):
    """Parse numeric strings like '1,000' or '1000.50' to float. Returns None on failure."""
    try:
        return float(_clean_num(s))
    except Exception:
        return None


def _map_currency_symbol(cur: str):
    if not cur:
        return None
    c = cur.strip().lower()
    if c in {'rs', 'rs.' , '₹', 'inr'}:
        return 'INR'
    if c in {'$', 'usd'}:
        return 'USD'
    if c in {'€', 'eur'}:
        return 'EUR'
    if c in {'£', 'gbp'}:
        return 'GBP'
    return None


def detect_interest(text: str) -> List[Dict]:
    patterns = [
        r"\binterest\s+rate(?:\s+of)?[:\s]*" + _PERCENT_RE,
        r"\brate\s+of\s+interest(?:\s+of)?[:\s]*" + _PERCENT_RE,
        r"\broi(?:[:\s]+|\s+of\s+)" + _PERCENT_RE,
    ]
    return _find_percent_patterns(text, patterns, 'interest_rate')


def detect_apr(text: str) -> List[Dict]:
    patterns = [r"\bapr(?:[:\s]+|\s+of\s+)" + _PERCENT_RE, r"\bannual\s+percentage\s+rate(?:[:\s]+|\s+of\s+)" + _PERCENT_RE]
    return _find_percent_patterns(text, patterns, 'apr')


def detect_processing_fee(text: str) -> List[Dict]:
    patterns = [r"\bprocessing\s+fee(?:\s+of)?[:\s]*" + _MONEY_RE, r"\bprocessing\s+charges?(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'processing_fee')


def detect_foreclosure_charge(text: str) -> List[Dict]:
    patterns = [r"\bforeclosure(?:\s+(?:charge|fee|penalty))?(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'foreclosure_charge')


def detect_prepayment_charge(text: str) -> List[Dict]:
    patterns = [r"\bpre-?payment(?:\s+(?:charge|fee|penalty))?(?:\s+of)?[:\s]*" + _MONEY_RE, r"\bprepay(?:ment)?\s+penalty(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'prepayment_charge')


def detect_penal_interest(text: str) -> List[Dict]:
    patterns = [r"\bpenal\s+interest(?:[:\s]+|\s+of\s+)" + _PERCENT_RE, r"\bpenalty\s+interest(?:[:\s]+|\s+of\s+)" + _PERCENT_RE]
    return _find_percent_patterns(text, patterns, 'penal_interest')


def detect_bounce_charge(text: str) -> List[Dict]:
    patterns = [r"\bbounce(?:\s+(?:charge|fee|penalty))?(?:\s+of)?[:\s]*" + _MONEY_RE, r"\bdishonor(?:ed)?\s+fee(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'bounce_charge')


def detect_late_payment_fee(text: str) -> List[Dict]:
    patterns = [r"\blate\s+payment(?:\s+(?:fee|charge|penalty))?(?:\s+of)?[:\s]*" + _MONEY_RE, r"\blate\s+fee(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'late_payment_fee')


def detect_gst(text: str) -> List[Dict]:
    patterns = [r"\bgst(?:[:\s]+|\s+of\s+)" + _PERCENT_RE, r"\bgoods\s+and\s+services\s+tax(?:[:\s]+|\s+of\s+)" + _PERCENT_RE]
    return _find_percent_patterns(text, patterns, 'gst')


def detect_insurance(text: str) -> List[Dict]:
    patterns = [r"\binsurance\s+premium(?:\s+of)?[:\s]*" + _MONEY_RE, r"\binsurance(?:\s+premium)?(?:\s+(?:charge|premium))?(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'insurance_premium')


def _find_percent_patterns(text: str, patterns: List[str], field_name: str) -> List[Dict]:
    out = []
    for p in patterns:
        for m in re.finditer(p, text, flags=re.I):
            val = None
            if m.groupdict().get('val'):
                val = m.group('val')
            else:
                # fallback to first capture
                try:
                    val = m.group(1)
                except Exception:
                    val = None
            num = None
            conf = 0.5
            if val:
                parsed = _parse_numeric(val)
                if parsed is not None:
                    num = parsed
                    conf = 0.9
            out.append({
                'field_name': field_name,
                'value': num,
                'unit': '%',
                'confidence': conf,
                'matched_text': m.group(0),
            })
    return out


def _find_money_patterns(text: str, patterns: List[str], field_name: str) -> List[Dict]:
    out = []
    for p in patterns:
        for m in re.finditer(p, text, flags=re.I):
            amt = None
            cur = None
            gd = m.groupdict()
            if gd.get('amt'):
                amt = gd.get('amt')
            else:
                try:
                    amt = m.group(1)
                except Exception:
                    amt = None
            if gd.get('cur'):
                cur = gd.get('cur')
            else:
                # try simple heuristics in matched text
                txt = m.group(0)
                cur_match = re.search(r"(rs\.?|inr|\$|usd|€|eur|£|gbp|₹)", txt, flags=re.I)
                cur = cur_match.group(1) if cur_match else None

            num = None
            conf = 0.5
            if amt:
                parsed = _parse_numeric(amt)
                if parsed is not None:
                    num = parsed
                    conf = 0.9

            unit = _map_currency_symbol(cur)

            out.append({
                'field_name': field_name,
                'value': num,
                'unit': unit,
                'confidence': conf,
                'matched_text': m.group(0),
            })
    return out


DETECTORS = [
    detect_interest,
    detect_apr,
    detect_processing_fee,
    detect_foreclosure_charge,
    detect_prepayment_charge,
    detect_penal_interest,
    detect_bounce_charge,
    detect_late_payment_fee,
    detect_gst,
    detect_insurance,
]


def run_all_detectors(text: str) -> List[Dict]:
    results = []
    for d in DETECTORS:
        results.extend(d(text))
    return results
