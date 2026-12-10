"""Vacancy disclosure detector (FR-506, SCORING.md §2).

- `not_current_vacancy`: "not for a current vacancy", or "no expectation" near "fill"/"filled".
- `fill_by`: "current vacancy" plus "intends to fill this position by <DATE>" or "no sooner than
  <DATE>". With both dates, the by-date wins.

Matching ignores case and treats any run of whitespace (line breaks included) as one space.
Dates: US numeric (12/31/2026, 12-31-26), ISO (2026-12-31) and "Month D, YYYY" (also "Jan. 31 2027",
"31 January 2027").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

NONE, NOT_CURRENT, FILL_BY = "none", "not_current_vacancy", "fill_by"

_MONTHS = {
    name: index
    for index, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sept", "sep"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_MONTH = "(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_DATE = (
    r"(?P<date>\d{4}-\d{1,2}-\d{1,2}"  # ISO
    r"|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"  # US numeric
    rf"|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"  # January 31, 2027
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH},?\s+\d{{4}})"  # 31 January 2027
)
_NOT_CURRENT = re.compile(
    r"not for an? current vacancy"
    r"|no expectation\b.{0,80}?\bfill(?:ed)?\b"
    r"|\bfill(?:ed)?\b.{0,80}?no expectation\b"
)
_CURRENT = re.compile(r"\bcurrent vacancy\b")
_BY = re.compile(r"intends? to fill (?:this|the) (?:position|role|vacancy) by:?\s+(?:on\s+)?" + _DATE)
_NO_SOONER = re.compile(r"no sooner than:?\s+" + _DATE)


@dataclass(frozen=True)
class Disclosure:
    """What a posting says about its own vacancy."""

    kind: str = NONE
    fill_by_date: date | None = None
    evidence: str = ""


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower()


def parse_date(text: str) -> date | None:
    """One date in any of the supported formats, or None if it isn't a real date."""
    value = text.strip().rstrip(".,")
    try:
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", value):
            year, month, day = (int(p) for p in value.split("-"))
            return date(year, month, day)
        numeric = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", value)
        if numeric:
            month, day, year = (int(p) for p in numeric.groups())
            return date(year + 2000 if year < 100 else year, month, day)
        words = re.sub(r"(?<=\d)(st|nd|rd|th)\b|[.,]", "", value).split()
        if len(words) == 3:
            first, second, year_text = words
            if first in _MONTHS:
                return date(int(year_text), _MONTHS[first], int(second))
            return date(int(year_text), _MONTHS[second], int(first))
    except (ValueError, KeyError):
        return None
    return None


def detect_disclosure(text: str) -> Disclosure:
    """Classify a posting's own words (title + description)."""
    cleaned = _clean(text)
    not_current = _NOT_CURRENT.search(cleaned)
    if not_current:
        return Disclosure(NOT_CURRENT, None, not_current.group(0))
    if not _CURRENT.search(cleaned):
        return Disclosure()
    for pattern in (_BY, _NO_SOONER):
        for match in pattern.finditer(cleaned):
            when = parse_date(match.group("date"))
            if when is not None:
                return Disclosure(FILL_BY, when, match.group(0))
    return Disclosure()
