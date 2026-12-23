"""Matching rules (FR-407): AT-DEDUP-02 at the rule level, plus ATS URL parsing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from employmentmaxxing.domain import Location, RemoteType
from employmentmaxxing.match.ats_urls import AtsJobRef, parse_ats_job_url
from employmentmaxxing.match.dedup import (
    MatchCandidate,
    choose_match,
    is_fuzzy_match,
    locations_overlap,
    matches,
    role_nouns,
    roles_compatible,
    same_role,
    title_similarity,
)
from employmentmaxxing.normalize.locations import parse_locations, primary_location_key
from employmentmaxxing.normalize.titles import normalize_title

NOW = datetime(2026, 12, 9, tzinfo=UTC)


def _candidate(job_id: int, title: str, where: str, days_ago: int = 0) -> MatchCandidate:
    locations = parse_locations([where])
    return MatchCandidate(
        job_id=job_id,
        normalized_title=normalize_title(title),
        primary_location_key=primary_location_key(locations),
        locations=tuple(locations),
        best_posted_at=NOW - timedelta(days=days_ago),
    )


def test_AT_DEDUP_02_fuzzy_title_variants_merge() -> None:
    """AT-DEDUP-02: "Sr. Copywriter" vs "Senior Copywriter", both remote -> merged."""
    new = _candidate(0, "Sr. Copywriter", "Remote - US")
    assert choose_match(new, [_candidate(7, "Senior Copywriter", "Remote")]) == 7
    near = _candidate(0, "Senior Copywriter, Brand", "Remote - US")
    assert choose_match(near, [_candidate(8, "Senior Brand Copywriter", "Remote (US)")]) == 8


SAME_ROLE = [
    ("Sr. Copywriter", "Senior Copywriter"),
    ("Senior Copywriter, Brand", "Senior Brand Copywriter"),
    ("Communications Manager", "Communication Manager"),
    ("Sr Content Writer II", "Senior Content Writer"),
    ("Security Engineer (Remote)", "Security Engineer - NYC"),
]
OTHER_ROLE = [
    ("Security Engineer", "Senior Security Engineer"),
    ("Marketing Manager", "Product Marketing Manager"),
    ("Copywriter", "Brand Copywriter"),
    ("Junior Content Marketing Specialist", "Content Marketing Specialist"),
    ("Senior Application Security Engineer", "Staff Application Security Engineer"),
    ("Security Engineer II", "Security Engineer III"),
    ("Content Writer I", "Content Writer"),
    ("Technical Support Engineer Tier 1", "Technical Support Engineer Tier 2"),
    ("Software Engineer, Distributed Systems", "Software Engineer, Global Payments"),
    ("Security Engineer", "Security Engineer, Hybrid Cloud"),
    ("Account Executive, Enterprise East", "Account Executive, Enterprise West"),
    ("Writer", "Copywriter"),
]


@pytest.mark.parametrize(("a", "b"), SAME_ROLE)
def test_AT_DEDUP_02_titles_of_one_role(a: str, b: str) -> None:
    """AT-DEDUP-02: the same words in another order, or a letter's difference, are one role."""
    assert same_role(normalize_title(a), normalize_title(b))
    assert choose_match(_candidate(0, a, "Remote"), [_candidate(7, b, "Remote")]) == 7


@pytest.mark.parametrize(("a", "b"), OTHER_ROLE)
def test_AT_DEDUP_02_a_word_more_or_another_level_is_another_role(a: str, b: str) -> None:
    """AT-DEDUP-02 / P-142: token_set_ratio gave most of these 100, so one of the two was never seen."""
    for one, other in ((a, b), (b, a)):
        assert choose_match(_candidate(0, one, "Remote"), [_candidate(7, other, "Remote")]) is None


def test_matches_come_best_first() -> None:
    """FR-407: exact ones by date, then fuzzy ones by similarity; the caller may pass some over."""
    new = _candidate(0, "Senior Brand Copywriter", "Remote")
    found = matches(
        new,
        [
            _candidate(1, "Senior Brands Copywriter", "Remote"),
            _candidate(2, "Senior Brand Copywriter", "Remote", days_ago=9),
            _candidate(3, "Senior Copywriter, Brand", "Remote", days_ago=3),
            _candidate(4, "Senior Brand Copywriter", "Remote", days_ago=1),
            _candidate(5, "Copywriter", "Remote"),
        ],
    )
    assert list(found) == [4, 2, 3, 1]


def test_AT_DEDUP_02_different_role_nouns_never_merge() -> None:
    """AT-DEDUP-02: "Copywriter" vs "Copy Editor" -> not merged; engineer vs analyst -> not merged."""
    assert (
        choose_match(_candidate(0, "Copywriter", "Remote"), [_candidate(7, "Copy Editor", "Remote")]) is None
    )
    assert not roles_compatible("security engineer", "security analyst")
    assert roles_compatible("writer editor", "editor")
    assert roles_compatible("content strategy", "copywriter")  # no role noun on one side
    assert role_nouns("senior copy editor") == {"editor"}


def test_AT_DEDUP_02_same_title_different_city_onsite_not_merged() -> None:
    """AT-DEDUP-02: same company and title, NYC vs Chicago onsite -> not merged."""
    new = _candidate(0, "Copywriter", "New York, NY")
    assert choose_match(new, [_candidate(7, "Copywriter", "Chicago, IL")]) is None
    assert choose_match(new, [_candidate(8, "Copywriter", "New York, NY")]) == 8


def test_fuzzy_needs_dates_within_45_days() -> None:
    new = _candidate(0, "Senior Content Writer", "Remote")
    assert is_fuzzy_match(new, _candidate(1, "Sr Content Writer II", "Remote", days_ago=30))
    assert not is_fuzzy_match(new, _candidate(2, "Sr Content Writer II", "Remote", days_ago=60))


def test_exact_match_preferred_over_fuzzy_and_latest_wins() -> None:
    new = _candidate(0, "Copywriter", "Remote - US")
    candidates = [
        _candidate(1, "Copywriter", "Remote - US", days_ago=10),
        _candidate(2, "Copywriter", "Remote - US", days_ago=1),
        _candidate(3, "Senior Copywriter", "Remote - US"),
    ]
    assert choose_match(new, candidates) == 2
    assert choose_match(new, []) is None


def test_locations_overlap_rules() -> None:
    remote = parse_locations(["Remote - US"])
    nyc = parse_locations(["New York, NY"])
    assert locations_overlap(remote, parse_locations(["Remote"]))
    assert locations_overlap([], [])
    assert not locations_overlap(remote, nyc)
    assert locations_overlap(nyc, [Location(city="new york")])
    assert not locations_overlap(nyc, [Location(city="New York", state="NE")])
    assert locations_overlap([Location(country="US")], [Location(country="US")])
    assert not locations_overlap([Location(country="US")], [Location(country="GB")])
    assert locations_overlap(nyc + remote, parse_locations(["Remote (US)"]))
    assert title_similarity("senior copywriter", "copywriter senior") == 100
    assert RemoteType.REMOTE in {loc.remote_type for loc in remote}


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://boards.greenhouse.io/globex/jobs/42", AtsJobRef("greenhouse", "globex", "42")),
        ("https://job-boards.greenhouse.io/globex/jobs/42?gh_src=x", AtsJobRef("greenhouse", "globex", "42")),
        (
            "https://boards.greenhouse.io/embed/job_app?for=globex&token=42",
            AtsJobRef("greenhouse", "globex", "42"),
        ),
        (
            "https://careers.acme.com/positions/8365363?gh_jid=8365363",
            AtsJobRef("greenhouse", None, "8365363"),
        ),
        (
            "https://jobs.lever.co/acme/6ed76ce8-4156-4b60-b120-403538bd66cd/apply",
            AtsJobRef("lever", "acme", "6ed76ce8-4156-4b60-b120-403538bd66cd"),
        ),
        (
            "https://jobs.eu.lever.co/acme/6ED76CE8-4156-4B60-B120-403538BD66CD",
            AtsJobRef("lever", "acme", "6ed76ce8-4156-4b60-b120-403538bd66cd"),
        ),
        (
            "https://jobs.ashbyhq.com/acme/34413f8d-26bf-4bbc-8ade-eb309a0e2245/application",
            AtsJobRef("ashby", "acme", "34413f8d-26bf-4bbc-8ade-eb309a0e2245"),
        ),
        ("https://jobs.lever.co/acme", None),
        ("https://www.linkedin.com/jobs/view/123", None),
        ("http://[::1", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_ats_job_url(url: str | None, expected: AtsJobRef | None) -> None:
    assert parse_ats_job_url(url) == expected
