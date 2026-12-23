"""Title normalization (FR-401). The original title is kept separately for display."""

from __future__ import annotations

import re

from employmentmaxxing.normalize.geo import is_only_location, state_code

_BRACKETED = re.compile(r"\[[^\]]*\]|\{[^}]*\}")
_PAREN = re.compile(r"\(([^()]*)\)")
_REQ_CODES = re.compile(
    r"(?i)(?:\b(?:req(?:uisition)?|job)\s*(?:id|no\.?|number|#)?\s*[:#-]?\s*[a-z]{0,3}-?\d{3,}\b)"
    r"|(?:\b(?:jr|r)-?\d{4,}\b)"
    r"|(?:#\s*\d{3,})"
    r"|(?:\b\d{5,}\b)"
)
_SEPARATOR = re.compile(r"\s+[-\u2013\u2014|:]\s+|\s*,\s+|\s+[\u2013\u2014]\s*|\s*\|\s*")
_EMPLOYMENT_WORDS = re.compile(
    r"(?i)^\s*(?:\d+[- ]month\s+)?(?:contract(?:or)?|part[- ]time|full[- ]time|freelance|temporary|temp"
    r"|temp[- ]to[- ]hire|1099|w-?2|seasonal)(?:\s+(?:role|position|contract))?\s*$"
)
_CITY_STATE = re.compile(r"^[A-Z][A-Za-z.' -]+,\s*([A-Za-z .]+)$")
_ABBREVIATIONS = (
    (re.compile(r"\bsr\b\.?|\bsnr\b\.?"), "senior"),
    (re.compile(r"\bjr\b\.?"), "junior"),
    (re.compile(r"\bmgr\b\.?"), "manager"),
    (re.compile(r"&"), " and "),
)
_PUNCTUATION = re.compile(r"[^a-z0-9+#\s]")
_WHITESPACE = re.compile(r"\s+")


def _is_place(fragment: str) -> bool:
    if is_only_location(fragment):
        return True
    match = _CITY_STATE.match(fragment.strip())
    return bool(match and state_code(match.group(1)))


def _drop_parenthetical(match: re.Match[str]) -> str:
    content = match.group(1)
    if any(ch.isdigit() for ch in content) or _is_place(content) or _EMPLOYMENT_WORDS.match(content):
        return " "
    return f" {_strip_edge_segments(content, keep=0)} "


def _strip_edge_segments(title: str, keep: int = 1) -> str:
    """Remove trailing (and leading) " - Remote", ", New York, NY" style segments, but not the last
    `keep` that are left."""
    parts = [part for part in _SEPARATOR.split(title) if part.strip()]
    changed = True
    while len(parts) > keep and changed:
        changed = False
        if len(parts) > keep + 1 and _is_place(f"{parts[-2]}, {parts[-1]}"):
            del parts[-2:]  # "City, ST" arrives as two segments
            changed = True
        elif _is_place(parts[-1]):
            parts.pop()
            changed = True
    while len(parts) > keep and _is_place(parts[0]):
        parts.pop(0)
    return " ".join(parts)


def clean_title(raw: str) -> str:
    """Remove codes and location/work-mode suffixes, keeping the original casing."""
    title = _BRACKETED.sub(" ", raw)
    title = _REQ_CODES.sub(" ", title)
    previous = None
    while previous != title:  # nested parentheses peel from the inside out
        previous = title
        title = _PAREN.sub(_drop_parenthetical, title)
    title = _WHITESPACE.sub(" ", title).strip(" -\u2013\u2014|,:")
    return _strip_edge_segments(title).strip(" -\u2013\u2014|,:")


def normalize_title(raw: str) -> str:
    """FR-401: lowercase, expand abbreviations, strip codes and location suffixes, collapse spaces.

    `"Sr. Copywriter - Remote (US)"` -> `"senior copywriter"`.
    """
    title = clean_title(raw).lower()
    for pattern, replacement in _ABBREVIATIONS:
        title = pattern.sub(replacement, title)
    title = _PUNCTUATION.sub(" ", title)
    return _WHITESPACE.sub(" ", title).strip()


def has_term(normalized_title: str, term: str) -> bool:
    """Whole-word/phrase, case-insensitive match on a normalized title (profiles, FR-602 filters)."""
    needle = normalize_title(term) if term.strip() else ""
    if not needle:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", normalized_title) is not None
