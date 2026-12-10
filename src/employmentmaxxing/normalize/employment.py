"""Employment type mapping (FR-404): structured fields first, keywords second."""

from __future__ import annotations

import re

from employmentmaxxing.domain import EmploymentType

_STRUCTURED: dict[str, EmploymentType] = {
    "fulltime": EmploymentType.FULL_TIME,
    "full": EmploymentType.FULL_TIME,
    "permanent": EmploymentType.FULL_TIME,
    "regular": EmploymentType.FULL_TIME,
    "employee": EmploymentType.FULL_TIME,
    "fulltimeemployee": EmploymentType.FULL_TIME,
    "parttime": EmploymentType.PART_TIME,
    "part": EmploymentType.PART_TIME,
    "contract": EmploymentType.CONTRACT,
    "contractor": EmploymentType.CONTRACT,
    "contracttohire": EmploymentType.CONTRACT,
    "fixedterm": EmploymentType.CONTRACT,
    "1099": EmploymentType.CONTRACT,
    "1099contract": EmploymentType.CONTRACT,
    "c2c": EmploymentType.CONTRACT,
    "temporary": EmploymentType.TEMPORARY,
    "temp": EmploymentType.TEMPORARY,
    "seasonal": EmploymentType.TEMPORARY,
    "intern": EmploymentType.INTERNSHIP,
    "internship": EmploymentType.INTERNSHIP,
    "freelance": EmploymentType.FREELANCE,
    "freelancer": EmploymentType.FREELANCE,
    "perdiem": EmploymentType.TEMPORARY,
}

# Checked in order: the first keyword family found wins.
_KEYWORDS: tuple[tuple[re.Pattern[str], EmploymentType], ...] = (
    (re.compile(r"\bfreelance(r)?\b"), EmploymentType.FREELANCE),
    (re.compile(r"\binternship\b|\bintern\b"), EmploymentType.INTERNSHIP),
    (re.compile(r"\bpart[-_ ]?time\b"), EmploymentType.PART_TIME),
    (
        re.compile(r"\b(1099|c2c|corp[- ]to[- ]corp|contract(or)?|contract[- ]to[- ]hire)\b"),
        EmploymentType.CONTRACT,
    ),
    (re.compile(r"\b(temporary|temp|seasonal)\b"), EmploymentType.TEMPORARY),
    (re.compile(r"\bfull[-_ ]?time\b|\bpermanent\b"), EmploymentType.FULL_TIME),
)


def from_structured(value: str | None) -> EmploymentType:
    """Map a source's employment-type field ("Full-time", "FullTime", "PART_TIME", "1099 Contract")."""
    if not value:
        return EmploymentType.UNKNOWN
    key = re.sub(r"[^a-z0-9]", "", value.lower())
    if key in _STRUCTURED:
        return _STRUCTURED[key]
    for part in re.split(r"[,;/|]", value):  # JSON-LD lists: "PART_TIME, CONTRACTOR"
        part_key = re.sub(r"[^a-z0-9]", "", part.lower())
        if part_key in _STRUCTURED:
            return _STRUCTURED[part_key]
    return from_keywords(value)


# Descriptions mention "contract management" or "our interns" in passing, so only explicit
# statements about the role itself count there.
_ROLE_NOUN = r"(role|position|job|opportunity|assignment|engagement|basis|gig|employment)"
_DESCRIPTION_KEYWORDS: tuple[tuple[re.Pattern[str], EmploymentType], ...] = (
    (re.compile(r"\bfreelance(r)?\b"), EmploymentType.FREELANCE),
    (re.compile(r"\b(paid |summer |this )?internship\b"), EmploymentType.INTERNSHIP),
    (re.compile(rf"\bpart[- ]?time {_ROLE_NOUN}\b|\bthis is a part[- ]?time\b"), EmploymentType.PART_TIME),
    (
        re.compile(rf"\b1099\b|\bc2c\b|\bcontract(-to-hire| to hire)?\s+{_ROLE_NOUN}\b|\bon a contract\b"),
        EmploymentType.CONTRACT,
    ),
    (re.compile(rf"\b(temporary|seasonal) {_ROLE_NOUN}\b"), EmploymentType.TEMPORARY),
    (re.compile(rf"\bfull[- ]?time {_ROLE_NOUN}\b|\bthis is a full[- ]?time\b"), EmploymentType.FULL_TIME),
)


def from_keywords(text: str, *, strict: bool = False) -> EmploymentType:
    """Keyword fallback. `strict` uses the description rules (explicit statements only)."""
    lowered = text.lower()
    for pattern, mapped in _DESCRIPTION_KEYWORDS if strict else _KEYWORDS:
        if pattern.search(lowered):
            return mapped
    return EmploymentType.UNKNOWN


def map_employment_type(structured: str | None, title: str = "", description: str = "") -> EmploymentType:
    """Structured field first, then title keywords, then explicit description statements."""
    candidates = (from_structured(structured), from_keywords(title), from_keywords(description, strict=True))
    for candidate in candidates:
        if candidate is not EmploymentType.UNKNOWN:
            return candidate
    return EmploymentType.UNKNOWN
