"""Search and filters against the deterministic seed (AT-SEARCH-01..11, FR-601/602, SPEC §10)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.config import Paths
from employmentmaxxing.normalize.seniority import infer_seniority
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.search.filters import SearchFilters, parse_filters
from employmentmaxxing.search.service import SearchResult, run_search
from emx_testing import insert_seed

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
EASTERN = ZoneInfo("America/New_York")


@pytest.fixture
def seeded(ctx: AppContext) -> Iterator[tuple[Session, list[dict[str, Any]]]]:
    with ctx.session_factory() as session:
        rows = insert_seed(session, NOW)
        yield session, rows


def _search(session: Session, query: str = "", tz: tzinfo = UTC, paths: Paths | None = None) -> SearchResult:
    params: dict[str, list[str]] = {}
    for part in filter(None, query.split("&")):
        key, _, value = part.partition("=")
        params.setdefault(key, []).append(value)
    params.setdefault("page_size", ["100"])
    profiles = load_profiles(paths) if paths else None
    return run_search(session, parse_filters(params), now=NOW, tz=tz, profiles=profiles)


def _ids(result: SearchResult) -> set[int]:
    return {job.id for job in result.jobs}


def _all_ids(session: Session, query: str, **kwargs: Any) -> set[int]:
    """Every matching id, across all pages."""
    ids: set[int] = set()
    page = 1
    while True:
        result = _search(session, f"{query}&page={page}", **kwargs)
        ids |= _ids(result)
        if page >= result.pages:
            assert len(ids) == result.total
            return ids
        page += 1


def oracle(rows: list[dict[str, Any]], tz: tzinfo = UTC, **f: Any) -> set[int]:
    """An independent, straightforward reading of the FR-602 rules over the seed rows."""
    status = f.get("status", ("open",))
    hide = f.get("hide", ("dismissed", "applied"))
    days = {"1d": 1, "3d": 3, "7d": 7, "14d": 14, "30d": 30, "any": None}[f.get("posted_within", "14d")]
    out = set()
    for r in rows:
        posted = NOW - timedelta(hours=r["hours_ago"])
        remotes = [loc for loc in r["locations"] if loc["remote_type"] == "remote"]
        salary = r["salary"]
        checks = [
            r["status"] in status,
            f.get("include_estimated_dates", True) or r["confidence"] == "exact",
            not f.get("remote") or any(loc["remote_type"] in f["remote"] for loc in r["locations"]),
            f.get("remote_scope", "any") != "us"
            or any(not loc["remote_scope"].startswith("country:") for loc in remotes),
            f.get("remote_scope", "any") != "worldwide"
            or any(loc["remote_scope"] == "worldwide" for loc in remotes),
            not f.get("verified_only") or r["verified"],
            f.get("min_score", 0) == 0 or (r["score"] is not None and r["score"] >= f["min_score"]),
            not f.get("sources") or bool(set(r["sources"]) & set(f["sources"])),
            not f.get("employment_type") or r["employment_type"] in f["employment_type"],
            not f.get("seniority") or infer_seniority(r["title"]).value in f["seniority"],
            f.get("max_years") is None or r["min_years"] is None or r["min_years"] <= f["max_years"],
            not f.get("hide_staffing") or not r["is_staffing"],
            not ("applied" in hide and r["applied"]),
            not (r["state"] and r["state"] in hide),
        ]
        if "posted_from" in f:
            local = posted.astimezone(tz).date()
            checks.append(f["posted_from"] <= local <= f["posted_to"])
        elif days is not None:
            checks.append(posted >= NOW - timedelta(days=days))
        if f.get("salary_min") is not None:
            known = salary is not None and salary["currency"] == "USD"
            meets = known and salary["annual_max"] >= f["salary_min"]
            checks.append(meets or (f.get("include_unknown_salary", True) and not known))
        if all(checks):
            out.add(r["id"])
    return out


def test_seed_has_at_least_120_jobs(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    _, rows = seeded
    assert len(rows) >= 120


def test_AT_SEARCH_01_posted_within_and_exact_only(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    """AT-SEARCH-01: posted_within=7d returns exactly the jobs posted in the last 7 days; exact-only too."""
    session, rows = seeded
    seven = _all_ids(session, "posted_within=7d")
    assert seven == oracle(rows, posted_within="7d")
    assert 39 not in seven and 40 not in seven  # 9.5 and 8.4 days old
    exact = _all_ids(session, "posted_within=7d&include_estimated_dates=false")
    assert exact == oracle(rows, posted_within="7d", include_estimated_dates=False)
    assert exact < seven
    for window in ("1d", "3d", "14d", "30d", "any"):
        assert _all_ids(session, f"posted_within={window}") == oracle(rows, posted_within=window), window


def test_AT_SEARCH_02_posted_range_is_inclusive_in_user_time_zone(
    seeded: tuple[Session, list[dict[str, Any]]],
) -> None:
    """AT-SEARCH-02: posted_from/posted_to are inclusive and read in the user's time zone."""
    session, rows = seeded
    # Job 40 was posted 2026-12-01 04:30 UTC, which is still Nov 30 in New York.
    nov30 = _all_ids(session, "posted_from=2026-11-30&posted_to=2026-11-30", tz=EASTERN)
    dec1 = _all_ids(session, "posted_from=2026-12-01&posted_to=2026-12-01", tz=EASTERN)
    assert 40 in nov30 and 40 not in dec1
    assert 40 in _all_ids(session, "posted_from=2026-12-01&posted_to=2026-12-01", tz=UTC)
    week = _all_ids(session, "posted_from=2026-12-02&posted_to=2026-12-08&posted_within=1d", tz=EASTERN)
    assert week == oracle(rows, EASTERN, posted_from=date(2026, 12, 2), posted_to=date(2026, 12, 8))
    reversed_range = _all_ids(session, "posted_from=2026-12-08&posted_to=2026-12-02", tz=EASTERN)
    assert reversed_range == week


def _fts_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _fts_oracle(rows: list[dict[str, Any]], predicate: Any) -> set[int]:
    base = oracle(rows)
    return {r["id"] for r in rows if r["id"] in base and predicate(r)}


def _has(text: str, phrase: str) -> bool:
    tokens, words = _fts_tokens(text), _fts_tokens(phrase)
    return any(tokens[i : i + len(words)] == words for i in range(len(tokens)))


def _everything(r: dict[str, Any]) -> str:
    return " ".join([r["title"], r["company"], r["description"], r["location_text"]])


def test_AT_SEARCH_03_query_language_against_the_seed(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    """AT-SEARCH-03: OR/phrase/exclusion, field prefixes, prefix match and desc phrases."""
    session, rows = seeded
    got = _ids(_search(session, 'q=copywriter OR "content writer" -senior'))
    expected = _fts_oracle(
        rows,
        lambda r: (
            (_has(_everything(r), "copywriter") or _has(_everything(r), "content writer"))
            and not _has(_everything(r), "senior")
        ),
    )
    assert got == expected
    assert {5, 6} <= got and 1 not in got
    got = _ids(_search(session, "q=title:copywriter company:acme"))
    assert got == _fts_oracle(rows, lambda r: _has(r["title"], "copywriter") and _has(r["company"], "acme"))
    assert {1, 5} <= got
    got = _ids(_search(session, "q=copywrit*"))
    assert got == _fts_oracle(
        rows, lambda r: any(t.startswith("copywrit") for t in _fts_tokens(_everything(r)))
    )
    assert 8 in got  # "Copywriting Specialist"
    got = _ids(_search(session, 'q=desc:"brand voice"'))
    assert got == _fts_oracle(rows, lambda r: _has(r["description"], "brand voice"))
    assert {1, 5} <= got


@pytest.mark.parametrize("bad", ['"unclosed', "OR OR", "-", "title:"])
def test_AT_SEARCH_03_malformed_queries_never_error(
    seeded: tuple[Session, list[dict[str, Any]]], bad: str
) -> None:
    """AT-SEARCH-03: malformed input returns plain-term results plus a hint."""
    session, _ = seeded
    result = _search(session, f"q={bad}")
    assert result.hint is not None
    assert result.total >= 0


def test_AT_SEARCH_04_title_exclude_is_whole_word(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    """AT-SEARCH-04: senior,lead excludes "Senior Copywriter" and "Lead Writer", not "Seniority Analyst"."""
    session, _ = seeded
    got = _all_ids(session, "posted_within=any&title_exclude=senior,lead")
    assert 1 not in got and 2 not in got
    assert 3 in got and 4 in got
    include = _all_ids(session, "posted_within=any&title_include=senior")
    assert 1 in include and 3 not in include


def test_AT_SEARCH_05_remote_filters_on_multi_location_jobs(
    seeded: tuple[Session, list[dict[str, Any]]],
) -> None:
    """AT-SEARCH-05: a job matches if any of its locations matches."""
    session, rows = seeded
    for query, kwargs in [
        ("remote=remote", {"remote": ("remote",)}),
        ("remote=hybrid", {"remote": ("hybrid",)}),
        ("remote=onsite", {"remote": ("onsite",)}),
        ("remote=remote,hybrid", {"remote": ("remote", "hybrid")}),
        ("remote_scope=us", {"remote_scope": "us"}),
        ("remote_scope=worldwide", {"remote_scope": "worldwide"}),
        ("remote=any", {}),
    ]:
        assert _all_ids(session, f"posted_within=any&{query}") == oracle(
            rows, posted_within="any", **kwargs
        ), query
    remote = _all_ids(session, "posted_within=any&remote=remote")
    onsite = _all_ids(session, "posted_within=any&remote=onsite")
    assert 11 in remote and 11 in onsite  # "New York, NY or Remote (US)"
    assert 12 in _all_ids(session, "posted_within=any&remote=hybrid")
    us_scope = _all_ids(session, "posted_within=any&remote_scope=us")
    assert 13 not in us_scope and 14 in us_scope and 11 in us_scope
    assert _all_ids(session, "posted_within=any&remote_scope=worldwide") & {11, 13, 14} == {14}


def test_location_filter_metros_cities_and_states(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    session, _ = seeded
    nyc = _all_ids(session, "posted_within=any&location=New York, NY")
    assert {11, 33} <= nyc  # Brooklyn is in the NYC metro
    assert 12 in _all_ids(session, "posted_within=any&location=Boston, MA")
    assert 12 in _all_ids(session, "posted_within=any&location=MA")
    assert 15 in _all_ids(session, "posted_within=any&location=chicago")
    assert 36 in _all_ids(session, "posted_within=any&location=Washington, DC")
    remote_us = _all_ids(session, "posted_within=any&location=Remote (US)")
    assert 14 in remote_us and 13 not in remote_us
    assert 13 not in _all_ids(session, "posted_within=any&location=CA")  # "CA" is California, not Canada
    assert _all_ids(session, "posted_within=any&location=London, United Kingdom") == set()


def test_AT_SEARCH_06_salary_threshold_and_unknowns(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    """AT-SEARCH-06: salary_min excludes nulls (when asked) and predicted salaries below the threshold."""
    session, rows = seeded
    strict = _all_ids(session, "salary_min=60000&include_unknown_salary=false")
    assert strict == oracle(rows, salary_min=60000, include_unknown_salary=False)
    assert {18, 19, 20} <= strict
    assert not strict & {16, 17, 21}
    loose = _all_ids(session, "salary_min=60000")
    assert loose == oracle(rows, salary_min=60000)
    assert 16 in loose and 17 not in loose and 21 not in loose


SINGLE_FILTERS = [
    ("verified_only=true", {"verified_only": True}),
    ("min_score=55", {"min_score": 55}),
    ("sources=linkedin", {"sources": ("linkedin",)}),
    ("sources=remotive,wwr", {"sources": ("remotive", "wwr")}),
    ("employment_type=contract", {"employment_type": ("contract",)}),
    ("employment_type=part_time,freelance", {"employment_type": ("part_time", "freelance")}),
    ("seniority=senior", {"seniority": ("senior",)}),
    ("seniority=entry,intern", {"seniority": ("entry", "intern")}),
    ("max_years_required=3", {"max_years": 3}),
    ("hide_staffing=true", {"hide_staffing": True}),
    ("status=stale", {"status": ("stale",)}),
    ("status=open,closed", {"status": ("open", "closed")}),
    ("hide=seen,dismissed", {"hide": ("seen", "dismissed")}),
    ("hide=saved", {"hide": ("saved",)}),
]


@pytest.mark.parametrize(("query", "kwargs"), SINGLE_FILTERS)
def test_AT_SEARCH_07_filters_in_isolation(
    seeded: tuple[Session, list[dict[str, Any]]], query: str, kwargs: dict[str, Any]
) -> None:
    """AT-SEARCH-07: each filter on its own matches the oracle."""
    session, rows = seeded
    assert _all_ids(session, f"posted_within=any&{query}") == oracle(rows, posted_within="any", **kwargs)


def test_AT_SEARCH_07_four_filter_combination(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    """AT-SEARCH-07: verified_only + employment_type + max_years_required + min_score together."""
    session, rows = seeded
    query = "posted_within=30d&verified_only=true&employment_type=full_time&max_years_required=5&min_score=50"
    expected = oracle(
        rows,
        posted_within="30d",
        verified_only=True,
        employment_type=("full_time",),
        max_years=5,
        min_score=50,
    )
    assert expected  # the combination isn't vacuous
    assert _all_ids(session, query) == expected


def test_AT_SEARCH_08_copywriting_profile(
    seeded: tuple[Session, list[dict[str, Any]]], ctx: AppContext
) -> None:
    """AT-SEARCH-08: profile=copywriting-content applies the SPEC section 10 rules."""
    session, _ = seeded
    got = _ids(_search(session, "profile=copywriting-content", paths=ctx.paths))
    special = {i for i in got if i <= 40}
    assert special == {1, 4, 5, 6, 7, 8, 9, 10, 11, 14, 21, 23, 24, 26, 29, 32, 35, 38, 39, 40}
    for job_id in (2, 3, 12, 13, 15, 30, 31, 33, 34):
        assert job_id not in got


def test_unknown_profile_matches_nothing_with_a_notice(
    seeded: tuple[Session, list[dict[str, Any]]], ctx: AppContext
) -> None:
    """P-103: without its profile, the search would match every job."""
    session, _ = seeded
    result = _search(session, "profile=nope", paths=ctx.paths)
    assert any("nope" in notice and "nothing matches" in notice for notice in result.notices)
    assert (result.jobs, result.total) == ([], 0)


def test_AT_SEARCH_09_sorts(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    """AT-SEARCH-09: newest, score, relevance (title beats description) and salary orders."""
    session, _ = seeded
    newest = _search(session, "posted_within=any&sort=newest").jobs
    keys = [(j.best_posted_at, j.score or -1) for j in newest]
    assert keys == sorted(keys, reverse=True)
    by_score = _search(session, "posted_within=any&sort=score").jobs
    scores = [j.score for j in by_score]
    scored = [s for s in scores if s is not None]
    assert scored == sorted(scored, reverse=True)
    assert scores.index(None) > len(scored) - 1 if None in scores else True
    relevance = [j.id for j in _search(session, "posted_within=any&sort=relevance&q=zephyrword").jobs]
    assert relevance[:2] == [9, 10]  # title match first, description-only match second
    salary = [j.salary_annual_max for j in _search(session, "posted_within=any&sort=salary").jobs]
    known = [s for s in salary if s is not None]
    assert known == sorted(known, reverse=True)
    assert salary[: len(known)] == known  # nulls last
    fallback = _search(session, "posted_within=any&sort=relevance").jobs
    assert [j.id for j in fallback] == [j.id for j in newest]


def test_relevance_with_profile_keywords(
    seeded: tuple[Session, list[dict[str, Any]]], ctx: AppContext
) -> None:
    session, _ = seeded
    result = _search(session, "posted_within=any&sort=relevance&profile=copywriting-content", paths=ctx.paths)
    assert result.total > 0
    first = result.jobs[0]
    assert any(
        word in first.description_text.lower() for word in ("brand voice", "campaigns", "copy", "email")
    )


def test_AT_SEARCH_10_filters_round_trip_through_the_url() -> None:
    """AT-SEARCH-10 (parser level): filters -> query string -> filters is the identity."""
    filters = parse_filters(
        {
            "q": ["copywriter -senior"],
            "posted_within": ["3d"],
            "include_estimated_dates": ["false"],
            "remote": ["remote", "hybrid"],
            "remote_scope": ["us"],
            "salary_min": ["60000"],
            "include_unknown_salary": ["false"],
            "hide": [""],
            "status": ["open,stale"],
            "title_exclude": ["senior,lead"],
            "location": ["New York, NY"],
            "posted_from": ["2026-12-01"],
            "posted_to": ["2026-12-05"],
            "sort": ["score"],
            "page": ["2"],
        }
    )
    again = parse_filters({k: [v] for k, v in filters.to_params()})
    assert again == filters
    assert SearchFilters().is_default()
    assert "page=3" in filters.query_string(page=3)


def test_AT_SEARCH_11_dismissed_hidden_by_default(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    """AT-SEARCH-11: dismissed (and applied) jobs are hidden by default and visible with hide= (empty)."""
    session, _ = seeded
    default = _all_ids(session, "")
    assert 22 not in default and 25 not in default
    shown = _all_ids(session, "hide=")
    assert {22, 25} <= shown


def test_pagination_and_bad_params(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    session, rows = seeded
    first = _search(session, "posted_within=any&page_size=10")
    second = _search(session, "posted_within=any&page_size=10&page=2")
    assert first.total == second.total == len(oracle(rows, posted_within="any"))
    assert len(first.jobs) == 10 and not ({j.id for j in first.jobs} & {j.id for j in second.jobs})
    assert first.pages == -(-first.total // 10)
    weird = _search(
        session, "posted_within=99d&sort=random&remote=moon&page_size=500&min_score=x&posted_from=nope"
    )
    assert weird.filters.posted_within == "14d"
    assert weird.filters.page_size == 100
    assert len(weird.notices) >= 4
    empty_status = _search(session, "status=")
    assert empty_status.total == 0


def test_results_carry_postings_and_states(seeded: tuple[Session, list[dict[str, Any]]]) -> None:
    session, _ = seeded
    result = _search(session, "posted_within=any&hide=")
    assert {p.source for p in result.postings[38]} == {"greenhouse", "linkedin", "indeed"}
    assert result.states[22] == "dismissed"
    assert result.states[23] == "saved"


def test_company_include_exclude_and_blocklist(
    seeded: tuple[Session, list[dict[str, Any]]], frozen_clock: FrozenClock
) -> None:
    session, _ = seeded
    globex = _all_ids(session, "posted_within=any&company_include=globex")
    assert globex and all(i in globex for i in (2, 6, 7))
    no_globex = _all_ids(session, "posted_within=any&company_exclude=globex")
    assert not (no_globex & {2, 6, 7})
    blocked = run_search(
        session,
        parse_filters({"posted_within": ["any"], "page_size": ["100"]}),
        now=NOW,
        tz=UTC,
        blocklist=("Lumen",),
    )
    assert not ({j.id for j in blocked.jobs} & {21, 23, 24})
