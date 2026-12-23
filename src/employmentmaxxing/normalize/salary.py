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
CODES = ("USD", "CAD", "GBP", "EUR", "AUD")
_DOLLARS = {"C": "CAD", "A": "AUD"}  # by the first letter of "CA$", "C$", "AU$", "A$"

# Every part has a small upper limit, so a long run of digits or spaces costs nothing (P-152).
_GAP = r"\s{0,3}"
_FIGURE = (  # "60,000.00", "60.000,00" (as in Germany), "60000.00"
    r"(?:\d{1,3}(?:,\d{3}){1,3}(?:\.\d{1,2})?|\d{1,3}(?:\.\d{3}){1,2}(?:,\d{2})?|\d{1,8}(?:\.\d{1,2})?)"
    r"(?![.,]?\d)"
)
_CODE = r"(?:USD|CAD|GBP|EUR|AUD)"
_MONEY = rf"(?:(?:US|C|CA|CAD|A|AU|AUD)?[$£€]|{_CODE}){_GAP}[$£€]?"
_UNIT = (
    rf"(?:{_GAP}(?:/|per|an|a){_GAP}(?:hour|hr|h|day|week|wk|month|mo|year|yr|annum)\b"
    rf"|{_GAP}(?:hourly|annually|yearly|monthly|weekly|daily)\b)"
)
_TO = rf"{_GAP}(?:-|\u2013|\u2014|(?:up{_GAP})?to\b|(?(between)and\b|(?!))){_GAP}"
_LOW = rf"(?P<a>{_FIGURE}){_GAP}(?P<ka>k\b)?"
_HIGH = rf"(?P<b>{_FIGURE}){_GAP}(?P<kb>k\b)?"
# "$60,000.00 USD per year - $75,000.00 USD per year", every part but the first figure optional.
_RANGE = re.compile(
    rf"(?P<between>\bbetween{_GAP})?(?<![A-Za-z])(?P<money>{_MONEY}){_GAP}{_LOW}"
    rf"(?P<code1>{_GAP}{_CODE}\b)?(?P<unit1>{_UNIT})?"
    rf"(?:{_TO}(?:{_MONEY})?{_GAP}{_HIGH})?"
    rf"(?P<code2>{_GAP}{_CODE}\b)?(?P<unit2>{_UNIT})?(?P<scale>{_GAP}(?:million|billion|mm|bn|[mb]\b))?",
    re.IGNORECASE,
)
# The same with only a currency code behind it: "80,000 - 95,000 USD", "90,000 USD".
_CODE_LAST = re.compile(
    rf"(?P<between>\bbetween{_GAP})?(?<![\d.,$£€])(?:{_LOW}(?:{_GAP}{_CODE}\b)?{_TO}{_HIGH}"
    rf"|(?P<single>\d{{1,3}}(?:,\d{{3}}){{1,3}}(?:\.\d\d)?)){_GAP}(?P<code>{_CODE})\b(?P<unit>{_UNIT})?"
)
MAX_TEXT = 200_000  # characters; far more than a description needs
MAX_YEARLY = 5_000_000  # above this it is a budget, a fund or a typo

# Money that isn't pay (P-149): "$20,000 signing bonus", "budgets of $250,000". A bonus on top of the
# pay ("$130,000 plus bonus", "$130,000, bonus eligible") doesn't count.
_OTHER = (
    r"(?:bonus(?:es)?(?![\s-]{0,3}eligible)|budgets?|insurance|stipends?|revenues?|allowances?|coverage"
    r"|reimbursements?|assistance|relocation|funding|funds?|portfolios?|quotas?|donations?|grants?|gift"
    r"|spend(?:ing)?|arr|credits?|deductible|(?<=\bin\s)(?:sales|equity)|sales (?:targets?|goals?|volume))\b"
)
# "$70,000 grant writer", "$90,000 insurance agent": the word belongs to the job.
_A_ROLE = (
    r"(?:[\s-]\w{1,20})?[\s-](?:analyst|agent|writer|manager|underwriter|accountant|specialist|coordinator"
    r"|officer|director|associate|advis[eo]r|broker|consultant|lead|role|position|job)s?\b"
)
_PAY = r"\b(?:salary|salaries|pay|paid|compensation|wages?|rates?|ote|earn|earnings|base|hiring range)\b"
_ON_TOP = r"(?:plus|and|with|or|base|salary|pay|compensation|depending|based|not|excluding|excludes)\b"
_OTHER_AFTER = re.compile(
    rf"[\s-]{{0,3}}(?:(?!{_ON_TOP})[\w'-]{{1,20}}[ \t]{{1,3}}){{0,3}}{_OTHER}(?!{_A_ROLE})", re.I
)
_TO_FIGURE = r"(?:of|is|up to|to|over|about|around|worth|from|a)[ \t]{1,3}"
_OTHER_BEFORE = re.compile(rf"\b(?:{_OTHER}|raised)[ \t:=-]{{0,3}}(?:{_TO_FIGURE}){{0,3}}$", re.I)
_PAY_LABEL = re.compile(rf"{_PAY}(?:\s(?:range|rate|band|scale))?(?:\s(?:is|of|from))?[\s:=-]{{0,4}}$", re.I)
_PAY_BEFORE = re.compile(rf"{_PAY}[^.!?\n]{{0,80}}$", re.I)
_PAY_AFTER = re.compile(rf"[^.!?,\n]{{0,25}}{_PAY}", re.I)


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
    if not low and not high:
        return None  # nothing stated, or "$0"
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
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d\d)?", text):
        value = float(text.replace(".", "").replace(",", "."))  # "€60.000", "€60.000,00"
    else:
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


def _currency(match: re.Match[str]) -> str:
    """The currency in front of the figure, or the code behind it: "$80,000 CAD" is Canadian."""
    front = "".join(match.group("money").upper().split())
    behind = (match.group("code1") or match.group("code2") or "").strip().upper()
    if "$" in front and behind:
        return behind
    if front[:3] in CODES:
        return front[:3]
    return _DOLLARS.get(front[0], _CURRENCY_SYMBOLS[front[-1]])


def _amounts(match: re.Match[str]) -> tuple[float, float | None]:
    thousands = match.group("ka")
    low = _number(match.group("a"), thousands)
    if not match.group("b"):
        return low, None
    high = _number(match.group("b"), match.group("kb") or thousands)
    if thousands is None and low < 1000 and (match.group("kb") or high >= 15_000):
        low *= 1000  # "$60-75k", "$120-150,000"
    return low, high


def _likelihood(text: str, start: int, end: int, stated: bool) -> int:
    """How likely an amount is to be the job's pay: -1 when it is a bonus, a budget and the like."""
    before, after = text[max(0, start - 100) : start], text[end : end + 100]
    if _PAY_LABEL.search(before) is None and (_OTHER_AFTER.match(after) or _OTHER_BEFORE.search(before)):
        return -1
    near = _PAY_BEFORE.search(before) or _PAY_AFTER.match(after)
    return (2 if near else 0) + (1 if stated else 0)


def _with_symbol(match: re.Match[str]) -> SalaryInfo | None:
    if match.group("scale"):
        return None  # "$5 million in funding"
    low, high = _amounts(match)
    explicit = parse_period(match.group("unit2") or match.group("unit1"))
    if explicit is None and high is None and low <= 300:
        return None  # a lone "$25" is a gift card or a fee far more often than a wage
    period = explicit or _guess_period(high if high is not None else low)
    if period is None or (period is SalaryPeriod.YEAR and (high or low) < 10_000):
        return None
    return _build(low, high, _currency(match), period, SalaryOrigin.PARSED)


def _with_code_last(match: re.Match[str]) -> SalaryInfo | None:
    low, high = (_number(match.group("single"), None), None) if match.group("single") else _amounts(match)
    period = parse_period(match.group("unit")) or _guess_period(high if high is not None else low)
    return _build(low, high, match.group("code"), period, SalaryOrigin.PARSED)


def parse_salary_text(text: str) -> SalaryInfo | None:
    """The pay in free text: "$60,000 - $75,000", "$60k-75k", "$28/hr", "USD 90,000".

    Of several amounts, one named as pay wins, then a range or one with a unit, then the first."""
    text = text[:MAX_TEXT]
    for pattern, read in ((_RANGE, _with_symbol), (_CODE_LAST, _with_code_last)):
        best: tuple[int, SalaryInfo] | None = None
        for match in pattern.finditer(text):
            info = read(match)
            if info is None or (info.annual_max or 0) > MAX_YEARLY:
                continue
            groups = match.groupdict()
            stated = bool(groups["b"] or groups.get("unit1") or groups.get("unit2") or groups.get("unit"))
            likely = _likelihood(text, match.start(), match.end(), stated)
            if likely >= 0 and (best is None or likely > best[0]):
                best = (likely, info)
        if best is not None:
            return best[1]
    return None
