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


# Descriptions mention "contract management", "our internship program" or "freelance testers" in
# passing, so only explicit statements about the role itself count there (P-144).
_ROLE_NOUN = r"(?:role|position|job|opportunity|assignment|engagement|basis|gig|employment)"
_WORDS = rf"(?:(?!{_ROLE_NOUN}\b)[\w-]+,? ){{0,3}}"  # "this is a [paid, remote, 12-week] internship"
_NOT_PERMANENT = r"(?:contract|temporary|temp|seasonal|freelance|internship|1099|c2c|fixed[- ]term)"
_LABEL = re.compile(  # "Employment type: Full-time"
    r"\b(?:employment|job|position|role|work|engagement|contract)[ -](?:type|status|basis)\s*[:\u2013\u2014-]"
    r"\s*([^\n.;]{1,40})"
)
_FULL_TIME = re.compile(
    rf"\bfull[- ]?time {_ROLE_NOUN}\b"
    rf"|\bthis is a full[- ]?time\b(?![\s,/-]+(?:[\w-]+[\s,/-]+)?{_NOT_PERMANENT}\b)"
)
# "May become a full-time position" is said of a job that isn't one.
_NOT_YET = re.compile(
    r"\b(?:becom\w+|possibly|possibility|eventual\w*|potential(?:ly)? (?:to|for|of)"
    r"|(?:convert\w*|conversion|leads?|leading|transition\w*|turn) (?:in)?to)\b[^.;!?\n]{0,60}$"
    r"|\b(?:not|isn['\u2019]t) (?:an? )?$"
)
_DESCRIPTION_KEYWORDS: tuple[tuple[re.Pattern[str], EmploymentType], ...] = (
    (
        re.compile(
            rf"\bfreelance {_ROLE_NOUN}\b|\bthis is an? {_WORDS}freelance\b|\bas a freelancer\b"
            r"|\b(?:looking for|seeking|hiring|need) an? "
            r"(?:(?!(?:of|to|and|with|for)\b)[\w-]+ ){0,2}freelance"
        ),
        EmploymentType.FREELANCE,
    ),
    (
        re.compile(
            rf"\bthis (?:is an? )?{_WORDS}internship\b|\binternship {_ROLE_NOUN}\b"
            rf"|\bas an? {_WORDS}intern,? you\b"
        ),
        EmploymentType.INTERNSHIP,
    ),
    (re.compile(rf"\bpart[- ]?time {_ROLE_NOUN}\b|\bthis is a part[- ]?time\b"), EmploymentType.PART_TIME),
    (
        re.compile(
            rf"\b(?:1099|c2c)(?: contract(?:or)?)? {_ROLE_NOUN}\b|\b(?:is|on|as) an? (?:1099|c2c)\b"
            rf"|\bcontract(?:-to-hire| to hire)?\s+{_ROLE_NOUN}\b|\bon a contract\b"
        ),
        EmploymentType.CONTRACT,
    ),
    (re.compile(rf"\b(?:temporary|seasonal) {_ROLE_NOUN}\b"), EmploymentType.TEMPORARY),
)


def from_keywords(text: str) -> EmploymentType:
    """The first type named in a title or a source's own field."""
    lowered = text.lower()
    for pattern, mapped in _KEYWORDS:
        if pattern.search(lowered):
            return mapped
    return EmploymentType.UNKNOWN


def from_description(text: str) -> EmploymentType:
    """What a description says about the role itself: a labelled type, then a full-time statement,
    then the other kinds. Interns or freelancers it only mentions don't count (P-144)."""
    lowered = text.lower()
    for label in _LABEL.finditer(lowered):
        labelled = from_keywords(label.group(1))
        if labelled is not EmploymentType.UNKNOWN:
            return labelled
    for match in _FULL_TIME.finditer(lowered):
        if not _NOT_YET.search(lowered[max(0, match.start() - 80) : match.start()]):
            return EmploymentType.FULL_TIME
    for pattern, mapped in _DESCRIPTION_KEYWORDS:
        if pattern.search(lowered):
            return mapped
    return EmploymentType.UNKNOWN


def map_employment_type(structured: str | None, title: str = "", description: str = "") -> EmploymentType:
    """Structured field first, then title keywords, then explicit description statements."""
    candidates = (from_structured(structured), from_keywords(title), from_description(description))
    for candidate in candidates:
        if candidate is not EmploymentType.UNKNOWN:
            return candidate
    return EmploymentType.UNKNOWN
