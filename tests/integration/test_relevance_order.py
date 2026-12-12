"""C3: relevance sorting reads the full-text index once and ranks only jobs that pass the filters,
with the same order as before (bm25, then newest, then id)."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.search.filters import parse_filters
from employmentmaxxing.search.query_parser import parse_query, quote
from employmentmaxxing.search.service import BM25, matching_ids, run_search

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
QUERIES = (
    "q=writer",
    "q=security&remote=remote",
    "q=engineer&min_score=35&posted_within=30d",
    'q="content writer"&salary_min=60000',
    "q=cloud -senior&sources=greenhouse,lever",
    "q=brand OR copy&verified_only=true",
    "q=data&hide_staffing=true&posted_within=14d",
    "q=title:engineer detection",
)


@pytest.fixture
def synthetic(ctx: AppContext) -> Iterator[Session]:
    """1,500 synthetic jobs from scripts/gen_synthetic.py (the perf data, smaller)."""
    spec = importlib.util.spec_from_file_location("gen_synthetic", ROOT / "scripts" / "gen_synthetic.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    module.generate(ctx, 1500, 11)
    with ctx.session_factory() as session:
        yield session


def _params(query: str, sort: str) -> dict[str, list[str]]:
    params: dict[str, list[str]] = {"sort": [sort]}
    for pair in query.split("&"):
        key, value = pair.split("=", 1)
        params[key] = [value]
    return params


def _bm25(session: Session, expression: str) -> dict[int, float]:
    """bm25 for every job matching an FTS5 expression, with the app's column weights."""
    assert BM25 == "bm25(job_fts, 10.0, 4.0, 1.0, 2.0)"
    ranked = text("SELECT rowid, bm25(job_fts, 10.0, 4.0, 1.0, 2.0) FROM job_fts WHERE job_fts MATCH :q")
    return {row[0]: row[1] for row in session.execute(ranked, {"q": expression})}


def _tie_broken(session: Session, ids: set[int]) -> list[int]:
    """Newest first, then the higher id: the order among equal ranks."""
    posted = {row[0]: row[1] for row in session.execute(text("SELECT id, best_posted_at FROM job"))}
    order = sorted(ids, reverse=True)  # Python's sort is stable: tie-breakers first, rank last
    order.sort(key=lambda i: (posted[i] is not None, str(posted[i] or "")), reverse=True)
    return order


def _reference(session: Session, query: str) -> list[int]:
    """The relevance order worked out the slow, obvious way: every match, ranked in Python."""
    filters = parse_filters(_params(query, "newest"))
    ranks = _bm25(session, parse_query(filters.q).include)
    order = _tie_broken(session, set(matching_ids(session, filters, now=NOW, tz=UTC)))
    order.sort(key=lambda i: ranks[i])
    return order


@pytest.mark.parametrize("query", QUERIES)
def test_C3_relevance_order_is_unchanged(synthetic: Session, query: str) -> None:
    """Same jobs, same order as ranking every match: bm25, then newest, then id."""
    expected = _reference(synthetic, query)
    assert expected, f"{query} should match some synthetic jobs"
    filters = parse_filters(_params(query, "relevance"))
    assert matching_ids(synthetic, filters, now=NOW, tz=UTC) == expected
    page = run_search(synthetic, filters, now=NOW, tz=UTC)
    assert page.total == len(expected)
    assert [job.id for job in page.jobs] == expected[: filters.page_size]


def test_C3_relevance_reads_the_index_once(synthetic: Session, ctx: AppContext) -> None:
    """The ranked query scans job_fts once, with no materialized ranks or automatic index."""
    seen: list[tuple[str, Any]] = []

    def capture(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, many: bool) -> None:
        seen.append((statement, parameters))

    event.listen(ctx.engine, "before_cursor_execute", capture)
    try:
        filters = parse_filters(_params("q=writer&remote=remote&min_score=35", "relevance"))
        run_search(synthetic, filters, now=NOW, tz=UTC)
    finally:
        event.remove(ctx.engine, "before_cursor_execute", capture)
    ranked = [(s, p) for s, p in seen if "bm25" in s and "LIMIT" in s]
    assert len(ranked) == 1
    statement, parameters = ranked[0]
    plan = [
        row[3]
        for row in synthetic.connection().exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", parameters)
    ]
    assert sum("job_fts VIRTUAL TABLE" in step for step in plan) == 1, plan
    assert not any("MATERIALIZE" in step or "AUTOMATIC" in step for step in plan), plan


def test_C3_relevance_with_profile_keywords(synthetic: Session, ctx: AppContext) -> None:
    """A search-box query plus a profile's keywords: half the keywords' bm25 is added to the query's."""
    ctx.paths.role_profiles_path.write_text(
        "version: 1\nprofiles:\n  - id: boosted\n    name: Boosted\n"
        "    keywords_any: [brand, cloud]\n    remote: any\n",
        encoding="utf-8",
    )
    profiles = load_profiles(ctx.paths)
    assert profiles.get("boosted") is not None
    newest = parse_filters(_params("q=writer&profile=boosted", "newest"))
    by_query = _bm25(synthetic, parse_query(newest.q).include)
    by_keywords = _bm25(synthetic, " OR ".join(quote(k) for k in ("brand", "cloud")))
    expected = _tie_broken(
        synthetic, set(matching_ids(synthetic, newest, now=NOW, tz=UTC, profiles=profiles))
    )
    expected.sort(key=lambda i: by_query[i] + by_keywords.get(i, 0.0) * 0.5)
    assert expected
    ranked = parse_filters(_params("q=writer&profile=boosted", "relevance"))
    assert matching_ids(synthetic, ranked, now=NOW, tz=UTC, profiles=profiles) == expected
    page = run_search(synthetic, ranked, now=NOW, tz=UTC, profiles=profiles)
    assert [job.id for job in page.jobs] == expected[: ranked.page_size]
