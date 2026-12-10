"""Salary: structured fields first, then ranges parsed from text (FR-405).

Annualized: hourly x 2080, daily x 260, weekly x 52, monthly x 12.
"""

from __future__ import annotations

import re

from employmentmaxxing.domain import SalaryInfo, SalaryOrigin, SalaryPeriod

ANNUAL_FACTOR: dict[SalaryPeriod, float] = {
    SalaryPeriod.HOUR: 2080,
    SalaryPeriod.DAY: 260,
    SalaryPeriod.WEEK: 52,
    SalaryPeriod.MONTH: 12,
    SalaryPeriod.YEAR: 1,
}

_PERIOD_WORDS: tuple[tuple[re.Pattern[str], SalaryPeriod], ...] = (
    (re.compile(r"(?i)hour|hourly|\bhr\b|\bh\b|per-hour|wage"), SalaryPeriod.HOUR),
    (re.compile(r"(?i)\bday\b|daily|per-day"), SalaryPeriod.DAY),
    (re.compile(r"(?i)\bweek|weekly|\bwk\b"), SalaryPeriod.WEEK),
    (re.compile(r"(?i)month|monthly|\bmo\b"), SalaryPeriod.MONTH),
    (re.compile(r"(?i)year|yearly|annual|annually|\byr\b|\bpa\b|per annum|salary"), SalaryPeriod.YEAR),
)

_CURRENCY_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR"}
_CURRENCY_CODES = ("USD", "CAD", "GBP", "EUR", "AUD")

_AMOUNT = r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*([kK])?"
_SYMBOL = r"(?:(?P<sym{n}>[$£€])|(?P<code{n}>USD|CAD|GBP|EUR|AUD)\s*)"
_RANGE = re.compile(
    _SYMBOL.format(n=1)
    + r"\s*(?P<a>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?P<ka>[kK])?"
    + r"(?:\s*(?:-|to|\u2013|\u2014)\s*"
    + r"(?:"
    + _SYMBOL.format(n=2)
    + r")?\s*(?P<b>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?P<kb>[kK])?)?"
    + r"(?P<trail>\s*(?:USD|CAD|GBP|EUR|AUD))?"
    + r"(?P<period>\s*(?:/|per|an|a)\s*(?:hour|hr|h|day|week|wk|month|mo|year|yr|annum)\b|\s*(?:hourly|annually|yearly|monthly|weekly|daily)\b)?"  # noqa: E501
    + r"(?P<scale>\s*(?:million|billion|mm|bn|[mb]\b))?",
    re.IGNORECASE,
)
_TRAILING_CODE = re.compile(
    r"(?P<a>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?P<ka>[kK])?\s*(?:-|to|\u2013)\s*"
    r"(?P<b>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?P<kb>[kK])?\s*(?P<code>USD|CAD|GBP|EUR|AUD)\b"
    r"|(?P<single>\d{1,3}(?:,\d{3})+)\s*(?P<code1>USD|CAD|GBP|EUR|AUD)\b"
)


def parse_period(raw: str | None) -> SalaryPeriod | None:
    """'per-year-salary', '1 YEAR', 'HOUR', 'hourly', 'PA' -> SalaryPeriod."""
    if not raw:
        return None
    for pattern, period in _PERIOD_WORDS:
        if pattern.search(raw):
            return period
    return None


def annualize(value: float | None, period: SalaryPeriod | None) -> float | None:
    """Convert to a yearly amount, or None when either part is unknown."""
    if value is None or period is None:
        return None
    return round(value * ANNUAL_FACTOR[period], 2)


def _build(
    low: float | None,
    high: float | None,
    currency: str | None,
    period: SalaryPeriod | None,
    origin: SalaryOrigin,
) -> SalaryInfo | None:
    if low is None and high is None:
        return None
    if low is not None and high is not None and low > high:
        low, high = high, low
    low = low if low is not None else high
    high = high if high is not None else low
    return SalaryInfo(
        min=low,
        max=high,
        currency=currency,
        period=period,
        origin=origin,
        annual_min=annualize(low, period),
        annual_max=annualize(high, period),
    )


def from_structured(
    low: float | None,
    high: float | None,
    currency: str | None,
    period_raw: str | None,
    *,
    predicted: bool = False,
) -> SalaryInfo | None:
    """Salary from a source's own fields. `predicted` marks estimates (Adzuna)."""
    period = parse_period(period_raw) or _guess_period(high if high is not None else low)
    origin = SalaryOrigin.PREDICTED if predicted else SalaryOrigin.STRUCTURED
    return _build(low, high, (currency or "USD").upper() if (low or high) else currency, period, origin)


def _number(text: str, thousands: str | None) -> float:
    value = float(text.replace(",", ""))
    return value * 1000 if thousands else value


def _guess_period(value: float | None) -> SalaryPeriod | None:
    """No unit given: small numbers are hourly, big ones yearly; in between is ambiguous."""
    if value is None:
        return None
    if value <= 300:
        return SalaryPeriod.HOUR
    if value >= 15_000:
        return SalaryPeriod.YEAR
    return None


def parse_salary_text(text: str) -> SalaryInfo | None:
    """First plausible salary in free text: "$60,000 - $75,000", "$60k-75k", "$28/hr", "USD 90,000"."""
    for match in _RANGE.finditer(text):
        if match.group("scale"):
            continue  # "$5 million in funding"
        thousands_a = match.group("ka")
        low = _number(match.group("a"), thousands_a)
        high = None
        if match.group("b"):
            high = _number(match.group("b"), match.group("kb") or thousands_a)
            if thousands_a is None and match.group("kb") and low < 1000:
                low *= 1000  # "$60-75k"
        symbol = match.group("sym1")
        currency = _CURRENCY_SYMBOLS[symbol] if symbol else (match.group("code1") or "").upper()
        trail = (match.group("trail") or "").strip().upper()
        if symbol == "$" and trail in _CURRENCY_CODES:
            currency = trail
        explicit = parse_period(match.group("period"))
        if explicit is None and high is None and low <= 300:
            continue  # a lone "$25" is a gift card or a fee far more often than a wage
        period = explicit or _guess_period(high if high is not None else low)
        if period is None or (period is SalaryPeriod.YEAR and (high or low) < 10_000):
            continue
        return _build(low, high, currency, period, SalaryOrigin.PARSED)
    trailing = _TRAILING_CODE.search(text)
    if trailing is None:
        return None
    if trailing.group("single"):
        value = _number(trailing.group("single"), None)
        return _build(value, value, trailing.group("code1"), _guess_period(value), SalaryOrigin.PARSED)
    low = _number(trailing.group("a"), trailing.group("ka"))
    high = _number(trailing.group("b"), trailing.group("kb"))
    return _build(low, high, trailing.group("code"), _guess_period(high), SalaryOrigin.PARSED)
