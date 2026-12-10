"""Staffing-agency detection (FR-305): a bundled name list plus wording heuristics."""

from __future__ import annotations

import re
from functools import cache

from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.resources import bundled_config_path

_NAME_WORDS = re.compile(r"(?i)\b(staffing|recruiting|recruitment|talent partners|employment agency)\b")
_DESCRIPTION_PHRASES = re.compile(
    r"(?i)\b(on behalf of (our|a) client|our client,? (a|an|is)|our client's|for (our|a) client|"
    r"staffing (agency|firm)|recruiting agency|recruitment agency)\b"
)


@cache
def agency_keys() -> frozenset[str]:
    """Company keys from the bundled `config/staffing_agencies.txt`."""
    path = bundled_config_path("staffing_agencies.txt")
    names = (line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines())
    return frozenset(company_key(name) for name in names if name)


def is_staffing(company_name: str, description_text: str = "") -> bool:
    """True for known agencies, agency-like names, or descriptions written for a client."""
    key = company_key(company_name)
    if key in agency_keys() or _NAME_WORDS.search(company_name):
        return True
    # "Robert Half International" is Robert Half; single words ("Hays", "Volt") must match exactly.
    if any(" " in agency and key.startswith(agency + " ") for agency in agency_keys()):
        return True
    return bool(_DESCRIPTION_PHRASES.search(description_text[:4000]))
