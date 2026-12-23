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
    + r"\s+(?:full[- ]time\s+)?(?:years?|yrs?)\b"
    + r"(?P<post>[^.;\n]{0,60})",
    re.IGNORECASE,
)
_EXPERIENCE_WORDS = re.compile(
    r"(?i)\b(experience|exp\b|background|working|work in|in a similar|professional)"
)
# "18 years of age", "25+ years in business", "10+ years ago": never a requirement (P-145).
_NOT_WORK = re.compile(
    r"(?i)[\s,-]*(?:of\s+age|of\s+combined|old|or\s+older|in\s+(?:business|operation|existence|a\s+row)"
    r"|in\s+the\s+(?:business|making)|ago|and\s+counting|strong|running)\b"
)
# Not a requirement either, unless experience is mentioned: "5+ years of service desk experience".
_NOT_WORK_ALONE = re.compile(
    r"(?i)\s+of\s+(?:[\w-]+\s+)?(?:service|history|heritage|tradition|innovation|excellence|success|growth"
    r"|trust|leadership|serving|helping)\b"
)
_AGE_BEFORE = re.compile(r"(?i)\b(?:be|aged?)(?:\s+over)?\s+$")  # "must be at least 18 years"
_YOUNGEST = 14
_MAX_YEARS = 30
_MAX_PLAIN_YEARS = 15  # more than this needs experience wording beside it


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
    "5+ years preferred" line never hides a job whose stated requirement is lower. An age, or how
    long the company has been around, isn't experience (P-145).
    """
    found: list[int] = []
    match = _YEARS.search(text)
    while match is not None:
        low, post = _number(match.group("low")), match.group("post")
        experience = bool(_EXPERIENCE_WORDS.search(post))
        an_age = low >= _YOUNGEST and _AGE_BEFORE.search(text[max(0, match.start() - 20) : match.start()])
        if an_age or _NOT_WORK.match(post):
            match = _YEARS.search(text, match.start("post"))  # the rest of the line may say more
            continue
        named = any(match.group(part) is not None for part in ("high", "plus", "plus2", "pre"))
        plain = named and low <= _MAX_PLAIN_YEARS and not _NOT_WORK_ALONE.match(post)
        if (experience or plain) and low <= _MAX_YEARS:
            found.append(low)
        match = _YEARS.search(text, match.end())
    return min(found) if found else None
