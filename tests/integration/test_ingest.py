"""Ingest across sources: dedupe, canonical tier priority, dates and reposts (frozen clock)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Company, Job, JobEvent, Posting
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence
from employmentmaxxing.ingest.store import Ingestor, content_hash, truncate_raw
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.runtime import AppContext


def _posting(source: str, job_id: str, **overrides: Any) -> NormalizedPosting:
    values: dict[str, Any] = {
        "source": source,
        "source_job_id": job_id,
        "title": "Senior Copywriter",
        "company_name": "Globex",
        "url": f"https://example.com/{source}/{job_id}",
        "locations_raw": ("Remote - US",),
        "description_html": f"<p>Description from {source}.</p>",
    }
    values.update(overrides)
    return NormalizedPosting(**values)


def _ingest(ctx: AppContext, source: str, *postings: NormalizedPosting, company: str | None = None) -> Any:
    with ctx.session_factory() as session, session.begin():
        row = None
        if company:
            row = session.scalar(select(Company).where(Company.company_key == company_key(company)))
            if row is None:
                row = Company(
                    name=company,
                    company_key=company_key(company),
                    ats_type=source,
                    ats_slug="globex",
                    watched=True,
                    created_at=ctx.clock.now(),
                )
                session.add(row)
                session.flush()
        return Ingestor(session, ctx.clock.now()).ingest(source, row, list(postings))


def _jobs(ctx: AppContext) -> list[Job]:
    with ctx.session_factory() as session:
        return list(session.scalars(select(Job).order_by(Job.id)))


def test_AT_DEDUP_02_fuzzy_merge_through_ingest(ctx: AppContext) -> None:
    """AT-DEDUP-02: "Sr. Copywriter" and "Senior Copywriter" at one company, both remote -> one job."""
    _ingest(ctx, "jobspy", _posting("jobspy", "a", title="Sr. Copywriter"))
    _ingest(ctx, "remotive", _posting("remotive", "b", title="Senior Copywriter (Remote)"))
    _ingest(ctx, "jobspy", _posting("jobspy", "c", title="Copy Editor"))
    _ingest(ctx, "jobspy", _posting("jobspy", "d", title="Senior Copywriter", company_name="Initech"))
    _ingest(ctx, "jobspy", _posting("jobspy", "e", title="Senior Copywriter", locations_raw=("Chicago, IL",)))
    _ingest(
        ctx, "jobspy", _posting("jobspy", "f", title="Senior Copywriter", locations_raw=("New York, NY",))
    )
    jobs = _jobs(ctx)
    assert len(jobs) == 5  # a+b merged; editor, other company, Chicago and NYC stay separate
    with ctx.session_factory() as session:
        merged = session.scalars(select(Posting.job_id).where(Posting.source_job_id.in_(["a", "b"]))).all()
    assert len(set(merged)) == 1


def test_AT_DEDUP_03_canonical_fields_from_highest_tier_any_order(ctx: AppContext) -> None:
    """AT-DEDUP-03: ATS (tier 1) beats scraper (tier 4) whichever arrives first."""
    scraper = _posting("jobspy", "s1", title="Sr Copywriter", description_html="<p>Scraped snippet.</p>")
    ats = _posting(
        "greenhouse",
        "42",
        url="https://boards.greenhouse.io/globex/jobs/42",
        description_html="<p>Full description from the employer.</p>",
    )
    _ingest(ctx, "jobspy", scraper)
    _ingest(ctx, "greenhouse", ats, company="Globex")
    (job,) = _jobs(ctx)
    assert job.description_text == "Full description from the employer."
    assert job.title == "Senior Copywriter"
    assert job.verified

    # Reverse order in a fresh company: the scraper must not overwrite the ATS fields.
    _ingest(
        ctx,
        "greenhouse",
        _posting("greenhouse", "43", company_name="Umbrella", title="Editor"),
        company="Umbrella",
    )
    _ingest(
        ctx,
        "jobspy",
        _posting("jobspy", "s2", company_name="Umbrella", title="Editor", description_html="<p>Scraped.</p>"),
    )
    umbrella = [j for j in _jobs(ctx) if j.company_name == "Umbrella"]
    assert len(umbrella) == 1
    assert umbrella[0].description_text == "Description from greenhouse."


def test_AT_DEDUP_01_ats_url_match_merges_scraper_posting(ctx: AppContext) -> None:
    """AT-DEDUP-01: a scraper posting whose direct URL is the ATS job joins that job (titles may differ)."""
    _ingest(ctx, "greenhouse", _posting("greenhouse", "42", title="Copywriter II"), company="Globex")
    _ingest(
        ctx,
        "jobspy",
        _posting(
            "jobspy",
            "li-9",
            title="Copywriting Lead (Contract)",
            direct_url="https://boards.greenhouse.io/globex/jobs/42",
        ),
    )
    (job,) = _jobs(ctx)
    with ctx.session_factory() as session:
        assert session.scalar(select(Posting).where(Posting.source_job_id == "li-9")).job_id == job.id  # type: ignore[union-attr]


def test_AT_DATE_01_ats_date_wins_over_scraper_through_ingest(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """AT-DATE-01: best_posted_at is the ATS first-published date with exact confidence."""
    now = frozen_clock.now()
    _ingest(
        ctx,
        "jobspy",
        _posting(
            "jobspy", "s1", posted_claim_at=now - timedelta(days=7), posted_confidence=PostedConfidence.APPROX
        ),
    )
    _ingest(
        ctx,
        "greenhouse",
        _posting(
            "greenhouse",
            "42",
            posted_claim_at=now - timedelta(days=5),
            posted_confidence=PostedConfidence.EXACT,
        ),
        company="Globex",
    )
    (job,) = _jobs(ctx)
    assert (job.best_posted_at, job.posted_confidence) == (now - timedelta(days=5), "exact")
    assert {claim["source"] for claim in job.posted_claims} == {"jobspy", "greenhouse"}


def test_AT_DATE_02_board_refresh_through_ingest(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-DATE-02: first seen 23 days ago, the board now claims 1 day ago -> keep 23 days, flag refreshed."""
    start = frozen_clock.now()
    _ingest(ctx, "jobspy", _posting("jobspy", "s1"))
    frozen_clock.advance(timedelta(days=23))
    later = frozen_clock.now()
    _ingest(
        ctx,
        "jobspy",
        _posting(
            "jobspy",
            "s1",
            posted_claim_at=later - timedelta(days=1),
            posted_confidence=PostedConfidence.APPROX,
            posted_claim_text="1 day ago",
        ),
    )
    (job,) = _jobs(ctx)
    assert (job.best_posted_at, job.posted_confidence, job.date_refreshed) == (start, "lower_bound", True)
    with ctx.session_factory() as session:
        kinds = set(session.scalars(select(JobEvent.kind).where(JobEvent.job_id == job.id)))
    assert {"created", "date_refreshed"} <= kinds


def test_AT_DATE_04_no_date_means_first_seen_lower_bound(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-DATE-04: no claimed date -> best_posted_at = first_seen_at, lower_bound."""
    _ingest(ctx, "jobspy", _posting("jobspy", "s1"))
    (job,) = _jobs(ctx)
    assert (job.best_posted_at, job.posted_confidence) == (frozen_clock.now(), "lower_bound")


def test_closed_job_is_reopened_as_a_repost(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """FR-409 groundwork: a new posting matching a recently closed job reopens it."""
    _ingest(ctx, "greenhouse", _posting("greenhouse", "100"), company="Globex")
    with ctx.session_factory() as session, session.begin():
        job = session.scalars(select(Job)).one()
        job.status, job.closed_at = "closed", frozen_clock.now()
    frozen_clock.advance(timedelta(days=10))
    _ingest(ctx, "greenhouse", _posting("greenhouse", "200"), company="Globex")
    (job,) = _jobs(ctx)
    assert (job.status, job.repost_count, job.closed_at) == ("open", 1, None)


def test_updated_posting_updates_job_and_hash(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    _ingest(ctx, "greenhouse", _posting("greenhouse", "42"), company="Globex")
    frozen_clock.advance(timedelta(hours=1))
    stats = _ingest(
        ctx, "greenhouse", _posting("greenhouse", "42", title="Senior Copywriter, Brand"), company="Globex"
    )
    assert (stats.new_postings, stats.updated_postings, stats.unchanged_postings) == (0, 1, 0)
    (job,) = _jobs(ctx)
    assert job.title == "Senior Copywriter, Brand"
    assert job.updated_at == frozen_clock.now()


def test_duplicate_ids_in_one_batch_count_once(ctx: AppContext) -> None:
    stats = _ingest(ctx, "jobspy", _posting("jobspy", "x"), _posting("jobspy", "x"))
    assert (stats.fetched, stats.new_postings, stats.new_jobs) == (2, 1, 1)


def test_content_hash_ignores_raw_noise() -> None:
    a = _posting("greenhouse", "1", raw={"updated_at": "2026-12-01"})
    b = _posting("greenhouse", "1", raw={"updated_at": "2026-12-09"})
    assert content_hash(a) == content_hash(b)
    assert content_hash(a) != content_hash(_posting("greenhouse", "1", title="Other"))


def test_truncate_raw_keeps_json_small() -> None:
    small = {"a": 1}
    assert truncate_raw(small) == small
    big = {"content": "x" * 300_000, "id": 5}
    shortened = truncate_raw(big)
    assert shortened["_truncated"] is True
    assert len(shortened["content"]) < 2100
    assert shortened["id"] == 5
    huge = {f"k{i}": ["y" * 1900] * 10 for i in range(30)}
    assert truncate_raw(huge) == {"_truncated": True, "_note": "raw item too large to keep"}
    assert truncate_raw(["not", "a", "dict"]) == {"value": ["not", "a", "dict"]}
