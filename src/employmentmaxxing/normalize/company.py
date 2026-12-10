"""Company name keys used to match the same employer across sources (FR-407)."""

from __future__ import annotations

import re
import unicodedata

_SUFFIXES = frozenset(
    {
        "inc",
        "incorporated",
        "llc",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "co",
        "company",
        "the",
        "plc",
        "gmbh",
    }
)
_NON_WORD = re.compile(r"[^a-z0-9]+")


def company_key(name: str) -> str:
    """Lower-case, accent-free, punctuation-free name without legal suffixes or "the".

    "The Acme Co., Inc." -> "acme"; "Globex Corporation" -> "globex".
    """
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    words = [w for w in _NON_WORD.split(ascii_name.lower().replace("&", " and ")) if w]
    kept = [w for w in words if w not in _SUFFIXES]
    return " ".join(kept or words)
