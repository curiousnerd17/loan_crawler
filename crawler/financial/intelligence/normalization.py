"""Value normalization (requirement 2).

Parses the many ways loan documents express money, rates, counts and durations
into canonical numbers:

* ``₹10 lakh`` → 1_000_000 (INR)        * ``2% per month`` → 2.0 (+ annualized 24.0)
* ``Rs. 1,00,000`` → 100000 (INR)        * ``50 bps`` → 0.5 (%)
* ``ten lakh`` → 1_000_000               * ``1/2 %`` → 0.5 (%)
* ``$1,200`` → 1200 (USD)                * ``24 months`` → 24 (duration)

The extractor calls the focused parsers (:meth:`currency`, :meth:`percent`,
:meth:`count`, :meth:`duration`) on a text window anchored to a field label.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .taxonomy import Currency, RateBasis

# Indian + western magnitude words.
_MULTIPLIERS: dict[str, float] = {
    "k": 1e3, "thousand": 1e3,
    "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5,
    "crore": 1e7, "crores": 1e7, "cr": 1e7,
    "million": 1e6, "mn": 1e6,
    "billion": 1e9, "bn": 1e9,
}
_CURRENCY_SYMBOLS: list[tuple[str, Currency]] = [
    ("₹", Currency.INR), ("rs.", Currency.INR), ("rs", Currency.INR), ("inr", Currency.INR),
    ("$", Currency.USD), ("usd", Currency.USD),
    ("€", Currency.EUR), ("eur", Currency.EUR),
    ("£", Currency.GBP), ("gbp", Currency.GBP),
]

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


@dataclass
class ValueToken:
    value: float
    unit: str
    currency: Currency = Currency.UNKNOWN
    basis: RateBasis = RateBasis.UNSPECIFIED
    annualized: Optional[float] = None
    raw: str = ""


def _words_to_number(phrase: str) -> Optional[float]:
    words = re.split(r"[\s-]+", phrase.lower().strip())
    total, current, seen = 0.0, 0.0, False
    for w in words:
        if w in _UNITS:
            current += _UNITS[w]; seen = True
        elif w in _TENS:
            current += _TENS[w]; seen = True
        elif w == "hundred":
            current = (current or 1) * 100; seen = True
        elif not w:
            continue
        else:
            return None
    return (total + current) if seen else None


_MULT_RE = "|".join(sorted(_MULTIPLIERS, key=len, reverse=True))
# A magnitude word must be a *standalone* suffix — a trailing \b stops "cr" from
# matching inside "credit", "k" inside "kg"/"km", etc. (audit H1). A leading number
# may be adjacent ("5cr") or spaced ("5 cr"); only the trailing boundary is needed.
_DIGIT_MONEY = re.compile(
    r"(?P<cur>₹|rs\.?|inr|\$|usd|€|eur|£|gbp)?\s*"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?:(?P<mult>" + _MULT_RE + r")\b)?",
    re.IGNORECASE,
)
_WORD_MONEY = re.compile(
    r"(?P<cur>₹|rs\.?|inr|\$|usd|€|eur|£|gbp)?\s*"
    r"(?P<words>(?:[a-z]+[\s-]+){0,4}[a-z]+)\s+"
    r"(?:(?P<mult>" + _MULT_RE + r")\b)",
    re.IGNORECASE,
)
# A number that is immediately a percentage / duration / count is NOT a currency
# amount — used to stop currency extraction stealing those values (audit M1).
_NON_CURRENCY_TAIL = re.compile(
    r"\s*(?:%|per\s*cent|percent|bps|basis\s*points|months?|years?|yrs?|emis?|instal|days?)",
    re.IGNORECASE,
)
# A trailing currency *word* ("5000 rupees") also marks an amount as currency.
_CURRENCY_WORD = re.compile(r"\s*(rupees?|rs|inr|dollars?|usd|euros?|eur|pounds?|gbp)\b", re.IGNORECASE)
_PERCENT = re.compile(
    r"(?P<num>\d+(?:\.\d+)?|\d+\s*/\s*\d+)\s*(?P<unit>%|per\s*cent|percent|bps|basis\s*points)",
    re.IGNORECASE,
)
_PER_MONTH = re.compile(r"per\s*month|per\s*mensem|p\.?\s*m\.?\b|monthly", re.IGNORECASE)
_PER_ANNUM = re.compile(r"per\s*annum|per\s*year|yearly|annual(?:ly|i[sz]ed)?|p\.?\s*a\.?\b", re.IGNORECASE)
_DURATION = re.compile(r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>months?|years?|yrs?)", re.IGNORECASE)
_COUNT = re.compile(r"(?P<num>\d+)\s*(?P<unit>emis?|instal(?:l)?ments?|payments?)", re.IGNORECASE)


def _currency_of(symbol: str | None) -> Currency:
    if not symbol:
        return Currency.UNKNOWN
    s = symbol.lower().strip().rstrip(".")
    if s in ("₹", "rs", "inr", "rupee", "rupees"):
        return Currency.INR
    if s in ("$", "usd", "dollar", "dollars"):
        return Currency.USD
    if s in ("€", "eur", "euro", "euros"):
        return Currency.EUR
    if s in ("£", "gbp", "pound", "pounds"):
        return Currency.GBP
    return Currency.UNKNOWN


class ValueNormalizer:
    """Stateless parsers. Cheap to construct and safe to share across threads."""

    def currency(self, text: str, require_indicator: bool = True) -> Optional[ValueToken]:
        """Parse the first currency amount in *text*.

        A bare number becomes currency only when ``require_indicator`` is ``False``
        (the field accepts *only* currency). Otherwise a currency symbol, currency
        word, or magnitude suffix is required — so a percentage/count number is
        never misread as money (audit M1). Numbers that are immediately a
        percentage/duration/count are always rejected.
        """
        if not text:
            return None
        candidates: list[tuple[int, ValueToken]] = []

        for m in _DIGIT_MONEY.finditer(text):
            if not m.group("num"):
                continue
            tail = text[m.end():m.end() + 16]
            if _NON_CURRENCY_TAIL.match(tail):
                continue                                  # the number is a %, duration or count
            currency = _currency_of(m.group("cur"))
            mult = (m.group("mult") or "").lower()
            word = None
            if currency == Currency.UNKNOWN:
                word_match = _CURRENCY_WORD.match(tail)
                if word_match:
                    currency = _currency_of(word_match.group(1))
                    word = word_match.group(1)
            has_indicator = (m.group("cur") is not None) or bool(mult) or (word is not None)
            if require_indicator and not has_indicator:
                continue
            try:
                base = float(m.group("num").replace(",", ""))
            except ValueError:
                continue
            value = base * _MULTIPLIERS.get(mult, 1.0)
            candidates.append((m.start(), ValueToken(
                value=value, unit=currency.value if currency != Currency.UNKNOWN else "amount",
                currency=currency, raw=m.group(0).strip())))

        for m in _WORD_MONEY.finditer(text):              # "ten lakh" — magnitude present ⇒ indicator
            base = _words_to_number(m.group("words"))
            if base is None:
                continue
            if _NON_CURRENCY_TAIL.match(text[m.end():m.end() + 16]):
                continue
            currency = _currency_of(m.group("cur"))
            value = base * _MULTIPLIERS.get((m.group("mult") or "").lower(), 1.0)
            candidates.append((m.start(), ValueToken(
                value=value, unit=currency.value if currency != Currency.UNKNOWN else "amount",
                currency=currency, raw=m.group(0).strip())))

        if not candidates:
            return None
        candidates.sort(key=lambda c: c[0])
        return candidates[0][1]

    def percent(self, text: str) -> Optional[ValueToken]:
        if not text:
            return None
        m = _PERCENT.search(text)
        if not m:
            return None
        raw_num = m.group("num")
        if "/" in raw_num:
            a, b = raw_num.split("/")
            try:
                value = float(a) / float(b)
            except (ValueError, ZeroDivisionError):
                return None
        else:
            value = float(raw_num)
        unit = m.group("unit").lower()
        if "bps" in unit or "basis" in unit:
            value = value / 100.0           # 50 bps → 0.5 %
        basis = RateBasis.UNSPECIFIED
        if _PER_MONTH.search(text) and not _PER_ANNUM.search(text):
            basis = RateBasis.PER_MONTH
        elif _PER_ANNUM.search(text):
            basis = RateBasis.PER_ANNUM
        annualized = round(value * 12.0, 6) if basis == RateBasis.PER_MONTH else value
        return ValueToken(value=value, unit="%", basis=basis, annualized=annualized, raw=m.group(0).strip())

    def duration(self, text: str) -> Optional[ValueToken]:
        if not text:
            return None
        m = _DURATION.search(text)
        if not m:
            return None
        value = float(m.group("num"))
        if m.group("unit").lower().startswith(("year", "yr")):
            value *= 12
        return ValueToken(value=value, unit="months", raw=m.group(0).strip())

    def count(self, text: str) -> Optional[ValueToken]:
        if not text:
            return None
        m = _COUNT.search(text)
        if not m:
            return None
        return ValueToken(value=float(m.group("num")), unit="count", raw=m.group(0).strip())


def annualize(percent_value: float, basis: RateBasis) -> float:
    return round(percent_value * 12.0, 6) if basis == RateBasis.PER_MONTH else percent_value
