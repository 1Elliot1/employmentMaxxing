"""Deciding whether a new posting is a job we already have (FR-407).

Order: ATS URL match (done by the caller, see `match.ats_urls`), then the exact key
`(company_key, normalized_title, primary_location_key)`, then fuzzy matching. Never across
companies (callers only pass same-company candidates), role nouns or levels of seniority. Whether two
ids on one board are the same opening is decided in `ingest.openings`.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

from rapidfuzz import fuzz

from employmentmaxxing.domain import Location, RemoteType
from employmentmaxxing.normalize.seniority import infer_seniority

FUZZY_THRESHOLD = 92.0
FUZZY_WINDOW = timedelta(days=45)

# The noun that says what the job *is*. Seniority words (associate, lead, senior) are not here.
ROLE_NOUNS = frozenset(
    {
        "accountant",
        "administrator",
        "advisor",
        "agent",
        "analyst",
        "architect",
        "artist",
        "attorney",
        "auditor",
        "consultant",
        "coordinator",
        "copywriter",
        "counsel",
        "designer",
        "developer",
        "director",
        "editor",
        "engineer",
        "executive",
        "illustrator",
        "intern",
        "journalist",
        "lawyer",
        "manager",
        "marketer",
        "nurse",
        "officer",
        "operator",
        "photographer",
        "planner",
        "producer",
        "programmer",
        "proofreader",
        "recruiter",
        "reporter",
        "representative",
        "researcher",
        "scientist",
        "specialist",
        "strategist",
        "technician",
        "translator",
        "writer",
    }
)
_LEVELS = frozenset({"i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "5"})  # "Engineer II", "Tier 1"


@dataclass(frozen=True)
class MatchCandidate:
    """The fields of an existing job that matching needs."""

    job_id: int
    normalized_title: str
    primary_location_key: str
    locations: tuple[Location, ...]
    best_posted_at: datetime


@lru_cache(maxsize=8192)  # a board's titles are compared with each other many times over
def role_nouns(normalized_title: str) -> frozenset[str]:
    """Role nouns in a normalized title: "copy editor" -> {"editor"}."""
    return frozenset(word for word in normalized_title.split() if word in ROLE_NOUNS)


def roles_compatible(title_a: str, title_b: str) -> bool:
    """False when both titles name roles and share none ("copywriter" vs "copy editor")."""
    a, b = role_nouns(title_a), role_nouns(title_b)
    return not (a and b and a.isdisjoint(b))


def title_similarity(title_a: str, title_b: str) -> float:
    """rapidfuzz token_sort_ratio of two normalized titles (0-100): word order doesn't matter, but
    every word counts. With token_set_ratio "marketing manager" was "product marketing manager"."""
    return float(fuzz.token_sort_ratio(title_a, title_b))


@lru_cache(maxsize=8192)
def _seniority(normalized_title: str) -> tuple[str, frozenset[str]]:
    return infer_seniority(normalized_title).value, _LEVELS.intersection(normalized_title.split())


def same_seniority(title_a: str, title_b: str) -> bool:
    """False for "engineer" vs "senior engineer", and for "engineer ii" vs "engineer iii"."""
    (rank_a, levels_a), (rank_b, levels_b) = _seniority(title_a), _seniority(title_b)
    return rank_a == rank_b and (not levels_a or not levels_b or levels_a == levels_b)


def same_role(title_a: str, title_b: str) -> bool:
    """The title part of FR-407 rule 3 (an equal title is always the same role)."""
    return title_a == title_b or (
        roles_compatible(title_a, title_b)
        and title_similarity(title_a, title_b) >= FUZZY_THRESHOLD
        and same_seniority(title_a, title_b)
    )


def _any_remote(locations: Iterable[Location]) -> bool:
    return any(loc.remote_type is RemoteType.REMOTE for loc in locations)


def locations_overlap(a: Sequence[Location], b: Sequence[Location]) -> bool:
    """Both remote, or at least one shared place (same city and compatible state/country)."""
    if _any_remote(a) and _any_remote(b):
        return True
    if not a and not b:
        return True
    for left in a:
        for right in b:
            if left.remote_type is RemoteType.REMOTE or right.remote_type is RemoteType.REMOTE:
                continue
            if left.city and right.city:
                same_region = not (left.state and right.state) or left.state == right.state
                if left.city.lower() == right.city.lower() and same_region:
                    return True
            elif left.key() == right.key():
                return True
    return False


def is_exact_match(new: MatchCandidate, existing: MatchCandidate) -> bool:
    """Same normalized title and primary location key (company is already the same)."""
    return (
        new.normalized_title == existing.normalized_title
        and new.primary_location_key == existing.primary_location_key
        and roles_compatible(new.normalized_title, existing.normalized_title)
    )


def is_fuzzy_match(new: MatchCandidate, existing: MatchCandidate) -> bool:
    """FR-407 rule 3: similar title, overlapping location, posted within 45 days, same role noun
    and seniority."""
    return (
        same_role(new.normalized_title, existing.normalized_title)
        and locations_overlap(new.locations, existing.locations)
        and abs(new.best_posted_at - existing.best_posted_at) <= FUZZY_WINDOW
    )


def matches(new: MatchCandidate, candidates: Sequence[MatchCandidate]) -> Iterator[int]:
    """The job ids `new` may belong to, best first: exact matches, then fuzzy ones by similarity;
    the latest posted wins a tie."""
    exact = [c for c in candidates if is_exact_match(new, c)]
    for found in sorted(exact, key=lambda c: c.best_posted_at, reverse=True):
        yield found.job_id
    taken = {c.job_id for c in exact}
    fuzzy = [c for c in candidates if c.job_id not in taken and is_fuzzy_match(new, c)]
    similarity = {c.job_id: title_similarity(new.normalized_title, c.normalized_title) for c in fuzzy}
    for found in sorted(fuzzy, key=lambda c: (similarity[c.job_id], c.best_posted_at), reverse=True):
        yield found.job_id


def choose_match(new: MatchCandidate, candidates: Sequence[MatchCandidate]) -> int | None:
    """The job id `new` most likely belongs to, if any."""
    return next(matches(new, candidates), None)
