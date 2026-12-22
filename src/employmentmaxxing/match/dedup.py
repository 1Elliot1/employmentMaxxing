"""Deciding whether a new posting is a job we already have (FR-407).

Order: ATS URL match (done by the caller, see `match.ats_urls`), then the exact key
`(company_key, normalized_title, primary_location_key)`, then fuzzy matching. Never across
companies (callers only pass same-company candidates) and never across role nouns.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

from rapidfuzz import fuzz

from employmentmaxxing.domain import Location, RemoteType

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
    """rapidfuzz token_set_ratio of two normalized titles (0-100)."""
    return float(fuzz.token_set_ratio(title_a, title_b))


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
    """FR-407 rule 3: similar title, overlapping location, posted within 45 days, same role noun."""
    return (
        roles_compatible(new.normalized_title, existing.normalized_title)
        and title_similarity(new.normalized_title, existing.normalized_title) >= FUZZY_THRESHOLD
        and locations_overlap(new.locations, existing.locations)
        and abs(new.best_posted_at - existing.best_posted_at) <= FUZZY_WINDOW
    )


def choose_match(new: MatchCandidate, candidates: Sequence[MatchCandidate]) -> int | None:
    """The job id `new` belongs to: an exact match first, else the most similar fuzzy match."""
    exact = [c for c in candidates if is_exact_match(new, c)]
    if exact:
        return max(exact, key=lambda c: c.best_posted_at).job_id
    fuzzy = [c for c in candidates if is_fuzzy_match(new, c)]
    if not fuzzy:
        return None
    best = max(
        fuzzy, key=lambda c: (title_similarity(new.normalized_title, c.normalized_title), c.best_posted_at)
    )
    return best.job_id
