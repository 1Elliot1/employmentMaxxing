"""Discovery and targeted verification (AT-DISC-01..03, AT-DEDUP-01, FR-303/304)."""

from __future__ import annotations

import copy
import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import select

from employmentmaxxing.companies import list_companies
from employmentmaxxing.connectors.ats.greenhouse import GreenhouseConnector
from employmentmaxxing.connectors.base import (
    BaseConnector,
    ConnectorPolicy,
    FetchContext,
    FetchTarget,
    NormalizedPosting,
    RawPosting,
)
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.profiles import RoleProfile
from employmentmaxxing.runtime import AppContext
from emx_testing import Router, fixture_body, run_refresh

SCRAPER_URL = "https://scraper.example/search"
GLOBEX_API = "https://boards-api.greenhouse.io/v1/boards/globex/jobs"


class FakeScraper(BaseConnector):
    """Stands in for the JobSpy plugin: one query, listings with employer links."""

    id = "jobspy"
    kind = "scraper"
    tier = 4
    policy = ConnectorPolicy(
        display_name="Job board (test)", attribution_url="https://scraper.example", hosts=("scraper.example",)
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        return [FetchTarget.for_query("copywriter")]

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        for item in await ctx.http.get_json(SCRAPER_URL):
            yield RawPosting(item)

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        item = raw.data
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item["id"]),
            title=str(item["title"]),
            company_name=str(item["company"]),
            url=f"https://scraper.example/view/{item['id']}",
            direct_url=item.get("direct"),
            locations_raw=("Remote - US",),
        )


def _listing(job_id: str, title: str, company: str, direct: str) -> dict[str, Any]:
    return {"id": job_id, "title": title, "company": company, "direct": direct}


def _board_with_job_42() -> dict[str, Any]:
    body = copy.deepcopy(fixture_body("greenhouse", "board_basic"))
    job = body["jobs"][0]
    job.update(
        id=42,
        title="Copywriter",
        company_name="Globex",
        absolute_url="https://boards.greenhouse.io/globex/jobs/42",
        location={"name": "Remote - US"},
        metadata=[],
    )
    body["jobs"] = [job, body["jobs"][1]]
    return body


def _json(body: Any):  # type: ignore[no-untyped-def]
    return lambda request: httpx.Response(200, content=json.dumps(body).encode(), request=request)


CONNECTORS = {"jobspy": FakeScraper, "greenhouse": GreenhouseConnector}


def test_AT_DISC_01_discovered_board_is_fetched_and_verifies_the_listing(ctx: AppContext) -> None:
    """AT-DISC-01: a listing linking to boards.greenhouse.io/globex/jobs/42 creates and watches globex,
    the board is fetched in the same refresh, and the result is one verified job with 2 postings."""
    listing = _listing(
        "li-1", "Copywriting Role (Remote)", "Globex", "https://boards.greenhouse.io/globex/jobs/42"
    )
    router = Router().add(SCRAPER_URL, _json([listing])).add(GLOBEX_API, _json(_board_with_job_42()))
    report = run_refresh(ctx, router, connectors=CONNECTORS)
    assert {(run.source, run.target, run.status) for run in report.runs} == {
        ("jobspy", "copywriter", "ok"),
        ("greenhouse", "globex", "ok"),
    }
    with ctx.session_factory() as session:
        company = session.scalars(select(Company).where(Company.ats_slug == "globex")).one()
        assert (company.ats_type, company.discovered_via, company.watched) == ("greenhouse", "jobspy", True)
        scraped = session.scalars(select(Posting).where(Posting.source_job_id == "li-1")).one()
        ats = session.scalars(select(Posting).where(Posting.source_job_id == "42")).one()
        assert scraped.job_id == ats.job_id  # AT-DEDUP-01: the ATS URL tied them together
        job = session.get(Job, ats.job_id)
        assert job is not None and job.verified
        assert len(session.scalars(select(Posting).where(Posting.job_id == job.id)).all()) == 2
        assert job.title == "Copywriter"  # canonical fields come from the ATS (tier 1)


def test_AT_DEDUP_01_ats_first_then_listing(ctx: AppContext) -> None:
    """AT-DEDUP-01 in the other order: the board is already known; the listing joins its job."""
    from emx_testing import watch

    watch(ctx, "greenhouse", "globex", "Globex")
    listing = _listing(
        "li-2", "Some Other Title Entirely", "Globex Corp", "https://boards.greenhouse.io/globex/jobs/42"
    )
    router = Router().add(SCRAPER_URL, _json([listing])).add(GLOBEX_API, _json(_board_with_job_42()))
    run_refresh(ctx, router, connectors={"greenhouse": GreenhouseConnector})
    run_refresh(ctx, router, connectors={"jobspy": FakeScraper})
    with ctx.session_factory() as session:
        scraped = session.scalars(select(Posting).where(Posting.source_job_id == "li-2")).one()
        ats = session.scalars(select(Posting).where(Posting.source_job_id == "42")).one()
        assert scraped.job_id == ats.job_id
        assert scraped.ats_ref == ats.ats_ref == "greenhouse:42"


def test_AT_DISC_02_watch_cap_leaves_new_companies_unwatched(ctx: AppContext) -> None:
    """AT-DISC-02: max_watched_companies=2 -> a 3rd discovered company is unwatched, under Discovered."""
    from emx_testing import watch

    ctx.settings = replace(ctx.settings, max_watched_companies=2)
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "lever", "umbrella", "Umbrella")
    listing = _listing(
        "li-3",
        "Copywriter",
        "Initech",
        "https://jobs.ashbyhq.com/initech/34413f8d-26bf-4bbc-8ade-eb309a0e2245",
    )
    router = Router().add(SCRAPER_URL, _json([listing]))
    report = run_refresh(ctx, router, connectors={"jobspy": FakeScraper})
    assert [run.source for run in report.runs] == ["jobspy"]  # no board fetch for an unwatched company
    with ctx.session_factory() as session:
        initech = session.scalars(select(Company).where(Company.ats_slug == "initech")).one()
        assert (initech.ats_type, initech.watched, initech.discovered_via) == ("ashby", False, "jobspy")
        assert [row.company.name for row in list_companies(session, "discovered")] == ["Initech"]


def test_AT_DISC_03_ignored_company_is_never_auto_watched_again(ctx: AppContext) -> None:
    """AT-DISC-03: once ignored, discovery never watches the company again."""
    listing = _listing("li-4", "Copywriter", "Globex", "https://boards.greenhouse.io/globex/jobs/42")
    router = Router().add(SCRAPER_URL, _json([listing])).add(GLOBEX_API, _json(_board_with_job_42()))
    run_refresh(ctx, router, connectors=CONNECTORS)
    with ctx.session_factory() as session, session.begin():
        globex = session.scalars(select(Company).where(Company.ats_slug == "globex")).one()
        globex.watched, globex.ignored = False, True
    second = Router().add(
        SCRAPER_URL,
        _json([_listing("li-5", "Editor", "Globex", "https://boards.greenhouse.io/globex/jobs/77")]),
    )
    report = run_refresh(ctx, second, connectors=CONNECTORS)
    assert [run.source for run in report.runs] == ["jobspy"]
    with ctx.session_factory() as session:
        globex = session.scalars(select(Company).where(Company.ats_slug == "globex")).one()
        assert (globex.watched, globex.ignored) == (False, True)


def test_ignored_company_without_ats_blocks_discovery(ctx: AppContext) -> None:
    """A company the user ignored before it had a board stays ignored when a board shows up."""
    with ctx.session_factory() as session, session.begin():
        session.add(
            Company(name="Umbrella", company_key="umbrella", ignored=True, created_at=ctx.clock.now())
        )
    listing = _listing(
        "li-6",
        "Copywriter",
        "Umbrella",
        "https://jobs.lever.co/umbrella/6ed76ce8-4156-4b60-b120-403538bd66cd",
    )
    report = run_refresh(ctx, Router().add(SCRAPER_URL, _json([listing])), connectors={"jobspy": FakeScraper})
    assert [run.source for run in report.runs] == ["jobspy"]
    with ctx.session_factory() as session:
        umbrella = session.scalars(select(Company).where(Company.company_key == "umbrella")).one()
        assert umbrella.watched is False and umbrella.ats_type is None


def test_discovery_respects_auto_watch_setting(ctx: AppContext) -> None:
    ctx.settings = replace(ctx.settings, auto_watch_discovered=False)
    listing = _listing("li-7", "Copywriter", "Globex", "https://boards.greenhouse.io/globex/jobs/42")
    report = run_refresh(ctx, Router().add(SCRAPER_URL, _json([listing])), connectors=CONNECTORS)
    assert [run.source for run in report.runs] == ["jobspy"]
    with ctx.session_factory() as session:
        globex = session.scalars(select(Company).where(Company.ats_slug == "globex")).one()
        assert globex.watched is False and globex.discovered_via == "jobspy"
