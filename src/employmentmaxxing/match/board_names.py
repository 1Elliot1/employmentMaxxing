"""Does a job board's name look like the company whose careers page linked to it? (PROBLEMS P-038)

Detection takes any supported board link it finds in a careers page's code, and a page can carry
another company's board (Peloton's linked a BambooHR board of an unrelated clinic). When neither the
board's slug nor its own name looks like the site's name (its domain, or its page title), the result
says so, the way the board finder marks a board it guessed. It is a hint, never a block: the names
are compared after dropping case, spaces and punctuation, allowing words such as "the", "inc", "hq"
or "health" around the name.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

# Words a company's name often gains or loses between its domain, its page title and its job board.
FILLER = frozenset(
    {
        "the",
        "inc",
        "co",
        "corp",
        "company",
        "llc",
        "ltd",
        "group",
        "global",
        "us",
        "usa",
        "hq",
        "app",
        "ai",
        "io",
        "labs",
        "lab",
        "tech",
        "technologies",
        "software",
        "systems",
        "studio",
        "studios",
        "media",
        "digital",
        "health",
        "security",
        "jobs",
        "job",
        "careers",
        "career",
        "team",
        "hiring",
        "join",
        "get",
        "try",
        "one",
        "official",
        "work",
        "at",
    }
)
_MULTI_PART_SUFFIXES = {"co", "com", "org", "net", "ac", "gov", "edu"}
# Title separators: | : · • en dash, em dash, hyphen, and the words "at" and "with".
_TITLE_SPLIT = re.compile(r"\s*(?:[|:\u00b7\u2022\u2013\u2014-]|\bat\b|\bwith\b)\s*", re.IGNORECASE)
_LONGEST_FILLER = max(len(word) for word in FILLER)


def squash(text: str) -> str:
    """Lowercase letters and digits only: "The Farmer's Dog" -> "thefarmersdog"."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _only_filler(rest: str) -> bool:
    """True when `rest` is empty or made only of filler words ("inc", "labshq")."""
    ok = [True] + [False] * len(rest)
    for end in range(1, len(rest) + 1):
        for start in range(max(0, end - _LONGEST_FILLER), end):
            if ok[start] and rest[start:end] in FILLER:
                ok[end] = True
                break
    return ok[len(rest)]


def cores(name: str) -> set[str]:
    """The name with any filler words around it taken off: "joinmidi" -> {"joinmidi", "midi"}."""
    found: set[str] = set()
    for start in range(len(name)):
        if not _only_filler(name[:start]):
            continue
        for end in range(len(name), start + 2, -1):
            if _only_filler(name[end:]):
                found.add(name[start:end])
    return found


def _close(a: str, b: str) -> bool:
    return bool(a and b and (a == b or cores(a) & cores(b)))


def site_names(page_url: str, title: str | None = None) -> set[str]:
    """The names a careers page goes by: its domain's name (with and without the suffix word, as in
    material.security) and each part of its page title that isn't only filler."""
    names: set[str] = set()
    host = (urlsplit(page_url).hostname or "").lower().removeprefix("www.")
    parts = [part for part in host.split(".") if part]
    if len(parts) >= 2:
        cut = 3 if len(parts) >= 3 and parts[-2] in _MULTI_PART_SUFFIXES else 2
        label = parts[-cut]
        names.update({squash(label), squash(label + parts[-1])})
    for segment in _TITLE_SPLIT.split(title or ""):
        name = squash(segment)
        if name and not _only_filler(name):
            names.add(name)
    return names


def slug_names(slug: str) -> list[str]:
    """The names in a board's slug: the company's part alone counts too, since Workday's is
    "globex/External" and Teamtailor's can be "globex.na" (P-165)."""
    return [slug, slug.split("/")[0].split(".")[0]]


def looks_like(board_names: Iterable[str | None], names: set[str]) -> bool:
    """True when any of the board's names (its slug, its own name) is close to one of the site's."""
    boards = {squash(name) for name in board_names if name}
    return any(_close(board, site) for board in boards for site in names)
