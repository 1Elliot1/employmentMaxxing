"""Seniority from the title and years of experience from the description (FR-402)."""

from __future__ import annotations

import re

from employmentmaxxing.domain import Seniority
from employmentmaxxing.normalize.titles import normalize_title

_INTERN = re.compile(r"\b(intern|interns|internship|co op|coop)\b")
_LEAD_PLUS = re.compile(
    r"\b(lead|principal|staff|head|director|vp|vice president|svp|evp|chief|cto|cmo|ciso|cco|cpo|ceo|cfo)\b"
)
# Titles where those words don't mean leadership: "Staff Writer", "Lead Generation Specialist".
_NOT_LEADERSHIP = re.compile(
    r"\bstaff (writer|editor|reporter|accountant|photographer|nurse|assistant|attorney)\b"
    r"|\blead (generation|gen)\b"
)
_SENIOR = re.compile(r"\b(senior)\b")
_ENTRY = re.compile(
    r"\b(junior|associate|assistant|coordinator|entry level|entry|new grad|graduate|trainee|apprentice)\b"
    r"|\b(i|level 1)$"
)

NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
}
_NUM = r"(\d{1,2}|" + "|".join(NUMBER_WORDS) + r")"
_YEARS = re.compile(
    r"(?P<pre>(?:minimum|min\.?|at least|no less than)(?:\s+of)?\s+)?"
    + _NUM.replace("(", "(?P<low>", 1)
    + r"(?:\s*\(\d{1,2}\))?"  # "five (5) years"
    + r"(?P<plus>\s*\+|\s*or more|\s*plus)?"
    + r"(?:\s*(?:-|\u2013|\u2014|to)\s*"
    + _NUM.replace("(", "(?P<high>", 1)
    + r")?"
    + r"(?P<plus2>\s*\+)?"
    + r"\s+(?:full[- ]time\s+)?(?:years?|yrs?)\b(?![- ]old)"
    + r"(?P<post>[^.;\n]{0,60})",
    re.IGNORECASE,
)
_EXPERIENCE_WORDS = re.compile(
    r"(?i)\b(experience|exp\b|background|working|work in|in a similar|professional)"
)
_MAX_YEARS = 30


def infer_seniority(title: str) -> Seniority:
    """intern > lead_plus > senior > entry > mid (the default)."""
    normalized = normalize_title(title)
    if _INTERN.search(normalized):
        return Seniority.INTERN
    if _LEAD_PLUS.search(normalized) and not _NOT_LEADERSHIP.search(normalized):
        return Seniority.LEAD_PLUS
    if _SENIOR.search(normalized):
        return Seniority.SENIOR
    if _ENTRY.search(normalized):
        return Seniority.ENTRY
    return Seniority.MID


def _number(token: str) -> int:
    return int(token) if token.isdigit() else NUMBER_WORDS[token.lower()]


def parse_years_required(text: str) -> int | None:
    """Smallest credible "N years" requirement in a description, or None.

    A mention counts when it is a range ("2-4 years"), has a plus ("3+ years"), follows
    "minimum of"/"at least", or is followed by experience wording. The smallest one wins, so a
    "5+ years preferred" line never hides a job whose stated requirement is lower.
    """
    found: list[int] = []
    for match in _YEARS.finditer(text):
        low = _number(match.group("low"))
        qualified = (
            match.group("high") is not None
            or match.group("plus") is not None
            or match.group("plus2") is not None
            or match.group("pre") is not None
            or bool(_EXPERIENCE_WORDS.search(match.group("post") or ""))
        )
        if qualified and 0 <= low <= _MAX_YEARS:
            found.append(low)
    return min(found) if found else None
