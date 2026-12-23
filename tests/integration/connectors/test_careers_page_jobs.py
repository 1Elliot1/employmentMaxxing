"""Jobs read from companies' own careers pages: whose job is it, and how gently are they read?"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from sqlalchemy import select, text

from employmentmaxxing.connectors.ats.jsonld import JsonLdConnector
from employmentmaxxing.db.migrate import downgrade_to, upgrade_to_head
from employmentmaxxing.db.models import Company, Posting
from employmentmaxxing.ingest.detect import Detection, confirm
from employmentmaxxing.runtime import AppContext
from emx_testing import (
    FakeTime,
    Responder,
    Router,
    make_http,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

ACME, GLOBEX = "https://www.acme.com/careers", "https://jobs.globex.com/"
APPLY = "https://apply.globex.com/1001"  # a job's own link can be on another host than the careers page


def page(*links: str, jobs: list[dict[str, Any]] | None = None) -> Responder:
    data = "".join(
        f'<script type="application/ld+json">{json.dumps({"@type": "JobPosting", **job})}</script>'
        for job in jobs or []
    )
    body = data + "".join(f'<a href="{address}">A job</a>' for address in links)
    return lambda request: httpx.Response(200, text=body, request=request)


def job(number: int, title: str, company: str) -> dict[str, Any]:
    return {
        "title": title,
        "identifier": {"value": number},
        "hiringOrganization": {"name": company},
        "description": f"<p>{title} at {company}.</p>",
    }


def own_page(ctx: AppContext, address: str, name: str) -> None:
    watch(ctx, "jsonld", address, name, meta={"careers_url": address})


def two_companies() -> Router:
    return (
        Router()
        .add(ACME, page(jobs=[job(1001, "Editor", "Acme")]))
        .add(GLOBEX, page(jobs=[job(1001, "Security Engineer", "Globex") | {"url": APPLY}]))
    )


def ids(ctx: AppContext) -> dict[str, str]:
    with ctx.session_factory() as session:
        return {p.source_job_id: str(p.title) for p in session.scalars(select(Posting))}


def test_two_companies_with_the_same_job_number(ctx: AppContext) -> None:
    """P-063: Acme's job 1001 and Globex's job 1001 became one job, filed under the wrong company."""
    own_page(ctx, ACME, "Acme")
    own_page(ctx, GLOBEX, "Globex")
    for new in (2, 0):
        runs = run_refresh(ctx, two_companies(), resolver=public_resolver).runs
        assert sum(run.new for run in runs) == new
        assert ids(ctx) == {"acme.com:1001": "Editor", "jobs.globex.com:1001": "Security Engineer"}


def test_the_same_job_on_two_pages_of_one_site(ctx: AppContext) -> None:
    """The careers page's host goes in front, not each job page's: one job stays one job."""
    own_page(ctx, ACME, "Acme")
    router = Router().add(ACME, page("https://apply.acme.com/jobs/1001", jobs=[job(1001, "Editor", "Acme")]))
    router.add("https://apply.acme.com/jobs/1001", page(jobs=[job(1001, "Editor", "Acme")]))
    run_refresh(ctx, router, resolver=public_resolver)
    router = Router().add(ACME, page("https://apply.acme.com/jobs/1001"))  # now only on its own page
    router.add("https://apply.acme.com/jobs/1001", page(jobs=[job(1001, "Editor", "Acme")]))
    run_refresh(ctx, router, resolver=public_resolver)
    assert ids(ctx) == {"acme.com:1001": "Editor"}


def test_updating_the_app_keeps_the_jobs_already_there(ctx: AppContext) -> None:
    """Migration 0007 gives stored jobs the new kind of id, so none looks new at the next refresh."""
    own_page(ctx, ACME, "Acme")
    own_page(ctx, GLOBEX, "Globex")
    run_refresh(ctx, two_companies(), resolver=public_resolver)
    with ctx.session_factory() as session, session.begin():
        now = ctx.clock.now()
        moved = Company(
            name="Initech", company_key="initech", ats_type="lever", ats_slug="initech", created_at=now
        )
        session.add(moved)
        session.flush()
        acme = session.scalars(select(Posting).where(Posting.source_job_id == "acme.com:1001")).one()
        for source, key in (("jsonld", "careers.initech.com:7"), ("lever", "1001")):
            session.add(
                Posting(
                    source=source,
                    source_job_id=key,
                    job_id=acme.job_id,
                    company_id=moved.id,
                    url="https://careers.initech.com/jobs/7",
                    title="Writer",
                    content_hash="x",
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
    before = ids(ctx)
    ctx.engine.dispose()
    downgrade_to(ctx.db_url, "0006")

    def stored() -> list[str]:
        with ctx.engine.connect() as con:
            return sorted(con.execute(text("SELECT source_job_id FROM posting")).scalars())

    # Two companies share 1001, and the old kind of id can't hold both: the second keeps its host.
    assert stored() == ["1001", "1001", "7", "jobs.globex.com:1001"]
    with ctx.engine.begin() as con:
        con.execute(text("UPDATE posting SET source_job_id = '2002' WHERE source_job_id LIKE 'jobs.globex%'"))
    ctx.engine.dispose()
    upgrade_to_head(ctx.db_url)
    after = ids(ctx)
    assert after.pop("jobs.globex.com:2002") == before.pop("jobs.globex.com:1001") == "Security Engineer"
    assert after == before
    router = Router().add(ACME, page(jobs=[job(1001, "Editor", "Acme")]))
    router.add(GLOBEX, page(jobs=[job(2002, "Security Engineer", "Globex")]))
    assert [run.new for run in run_refresh(ctx, router, resolver=public_resolver).runs] == [0, 0]


def test_counting_the_jobs_reads_only_the_careers_page(ctx: AppContext) -> None:
    """P-077: checking a company opened up to 50 job pages, a second apart."""
    links = [f"/careers/{n}" for n in range(160)]

    async def count(router: Router, timer: FakeTime) -> int:
        detection = Detection("jsonld", ACME, ACME, "jsonld", {"careers_url": ACME})
        async with make_http(router, ctx.clock, timer) as http:
            return (await confirm(detection, http, ctx.clock, resolver=public_resolver))[0]

    timer = FakeTime()
    router = Router().add(ACME, page(*links, jobs=[job(1, "Editor", "Acme")]))
    assert asyncio.run(count(router, timer)) == 160
    assert len(router.requests) == 1 and timer.sleeps == []
    listed = [job(n, f"Editor {n}", "Acme") for n in range(3)]
    assert asyncio.run(count(Router().add(ACME, page("/careers/0", jobs=listed)), timer)) == 3


def test_job_pages_are_read_a_second_apart_and_one_bad_page_is_skipped(ctx: AppContext) -> None:
    """P-068: the wait between requests and the count of calls, seen from a refresh."""
    own_page(ctx, ACME, "Acme")
    router = Router().add(ACME, page("/careers/1", "/careers/2", "/careers/3", "/careers/4"))
    router.add("https://www.acme.com/careers/1", status_response(302, {"Location": "http://[oops"}))
    router.add("https://www.acme.com/careers/2", status_response(302, {"Location": "http://10.0.0.7/"}))
    router.add("https://www.acme.com/careers/3", status_response(500))
    router.add("https://www.acme.com/careers/4", page(jobs=[job(4, "Editor", "Acme")]))
    timer = FakeTime()
    (run,) = run_refresh(ctx, router, timer, resolver=public_resolver).runs
    assert (run.status, run.fetched, run.http_calls) == ("ok", 1, 5)
    assert timer.sleeps == [1.0] * 4
    assert ids(ctx) == {"acme.com:4": "Editor"}


def test_jobs_are_opened_before_lists_of_jobs(ctx: AppContext) -> None:
    """P-166: at most 50 pages are opened, and links that only filter the list used up eight of them."""
    own_page(ctx, ACME, "Acme")
    filters = [f"/careers/jobs?team={n}" for n in range(8)]
    router = Router().add(ACME, page(*filters, *(f"/careers/{n}" for n in range(60))))
    for n in range(60):
        router.add(f"https://www.acme.com/careers/{n}", page(jobs=[job(n, f"Editor {n}", "Acme")]))
    (run,) = run_refresh(ctx, router, resolver=public_resolver).runs
    assert (run.fetched, run.http_calls) == (50, 51)
    # With room left, the lists are read too: some sites keep their job data there.
    router = Router().add(ACME, page("/careers/jobs", "/careers/1"))
    router.add("https://www.acme.com/careers/1", page(jobs=[job(1, "Editor 1", "Acme")]))
    router.add("https://www.acme.com/careers/jobs", page(jobs=[job(77, "Writer", "Acme")]))
    run_refresh(ctx, router, resolver=public_resolver)
    assert ids(ctx)["acme.com:77"] == "Writer"


def test_a_posting_without_the_careers_page_uses_its_own_address() -> None:
    from datetime import UTC, datetime

    from employmentmaxxing.connectors.base import RawPosting

    raw = RawPosting({**job(9, "Editor", "Acme"), "_page_url": "https://www.acme.com/careers/9"})
    assert JsonLdConnector().normalize(raw, datetime(2026, 12, 9, tzinfo=UTC)).source_job_id == "acme.com:9"
