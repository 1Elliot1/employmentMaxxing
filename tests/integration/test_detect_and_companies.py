"""Detection from careers pages (AT-DET-02), add-company (AT-DET-03) and the company service."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import select

from employmentmaxxing.companies import add_company, list_companies, remove_company, update_company
from employmentmaxxing.db.models import Company
from employmentmaxxing.errors import NotFound
from employmentmaxxing.ingest.detect import Detection, detect
from employmentmaxxing.ingest.html_scan import (
    job_links,
    job_postings,
    registrable_domain,
    same_site,
    scan_page,
)
from employmentmaxxing.runtime import AppContext
from emx_testing import Router, fixture_body, fixture_response, make_http, public_resolver, status_response

PAGE = "https://acme.example.com/careers"


def _detect(router: Router, url: str = PAGE, resolver: Any = public_resolver) -> Detection:
    from datetime import UTC, datetime

    from employmentmaxxing.clock import FrozenClock

    async def go() -> Detection:
        http = make_http(router, FrozenClock(datetime(2026, 12, 9, tzinfo=UTC)))
        try:
            return await detect(url, http, resolver=resolver)
        finally:
            await http.aclose()

    return asyncio.run(go())


@pytest.mark.parametrize(
    ("case", "ats_type", "slug"),
    [
        ("greenhouse_iframe", "greenhouse", "acme"),
        ("lever_inline_config", "lever", "globex"),
        ("jsonld_only", "jsonld", PAGE),
        ("icims", "unsupported:icims", None),
        ("plain", "unknown", None),
    ],
)
def test_AT_DET_02_detection_from_page_content(case: str, ats_type: str, slug: str | None) -> None:
    """AT-DET-02: Greenhouse embed, JSON-LD only, iCIMS (unsupported) and a plain page."""
    result = _detect(Router().add(PAGE, fixture_response("detect", case)))
    assert (result.ats_type, result.slug) == (ats_type, slug)
    if ats_type == "jsonld":
        assert result.sample_job_count == 1 and result.meta == {"careers_url": PAGE}
    if ats_type == "unknown":
        assert "View all jobs" in result.message


def test_detection_problems_never_raise() -> None:
    assert _detect(Router(), "http://169.254.169.254/latest").ats_type == "unknown"
    blocked = _detect(Router(), "https://intranet.example/", resolver=lambda h, p: ["10.0.0.1"])
    assert blocked.ats_type == "unknown" and "private" in blocked.message
    errored = _detect(Router().add(PAGE, status_response(500)))
    assert errored.ats_type == "unknown" and "500" in errored.message
    direct = _detect(Router(), "boards.greenhouse.io/acme")
    assert (direct.ats_type, direct.confidence) == ("greenhouse", "url")
    assert direct.as_dict()["board_url"] == "https://boards.greenhouse.io/acme"


def _add(ctx: AppContext, router: Router, url: str) -> Any:
    async def go() -> Any:
        http = make_http(router, ctx.clock)
        try:
            return await add_company(ctx, url, http, resolver=public_resolver)
        finally:
            await http.aclose()

    return asyncio.run(go())


GH_API = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


def test_AT_DET_03_add_company_confirms_with_one_call_and_stores_the_count(ctx: AppContext) -> None:
    """AT-DET-03: one API call confirms the board; the job count is stored; the company is watched."""
    router = Router().add(GH_API, fixture_response("greenhouse", "board_basic"))
    result = _add(ctx, router, "https://boards.greenhouse.io/acme")
    assert result.ok and result.job_count == 4 and result.company_name == "Acme"
    assert router.count(GH_API) == 1
    with ctx.session_factory() as session:
        company = session.scalars(select(Company)).one()
    assert (company.ats_type, company.ats_slug, company.watched) == ("greenhouse", "acme", True)
    assert company.ats_meta["confirmed_job_count"] == 4
    again = _add(ctx, router, "https://job-boards.greenhouse.io/acme")
    assert again.ok and again.company_id == company.id  # the same board is not added twice


def test_AT_DET_03_unknown_slug_is_a_friendly_error_and_nothing_is_saved(ctx: AppContext) -> None:
    """AT-DET-03: a 404 slug gives a plain message and saves nothing."""
    router = Router().add(
        "https://boards-api.greenhouse.io/v1/boards/nope/jobs",
        fixture_response("greenhouse", "not_found_404"),
    )
    result = _add(ctx, router, "https://boards.greenhouse.io/nope")
    assert not result.ok and "no job board at that address" in result.message
    with ctx.session_factory() as session:
        assert session.scalars(select(Company)).all() == []
    unsupported = _add(ctx, Router(), "https://careers-acme.icims.com/jobs")
    assert not unsupported.ok and "isn't supported" in unsupported.message
    flaky = _add(ctx, Router().add(GH_API, status_response(503)), "https://boards.greenhouse.io/acme")
    assert not flaky.ok and "Couldn't reach" in flaky.message


def test_lever_eu_and_workday_and_smartrecruiters_add(ctx: AppContext) -> None:
    lever = Router().add(
        "https://api.eu.lever.co/v0/postings/globex", fixture_response("lever", "board_basic")
    )
    result = _add(ctx, lever, "https://jobs.eu.lever.co/globex")
    assert result.ok and result.detection.meta == {"region": "eu"}
    sr = Router().add(
        "https://api.smartrecruiters.com/v1/companies/Umbrella/postings",
        fixture_response("smartrecruiters", "paged_p1"),
    )
    result = _add(ctx, sr, "https://jobs.smartrecruiters.com/Umbrella")
    assert result.ok and result.job_count == 5  # the board's own total, not just the first page


def test_company_tabs_and_actions(ctx: AppContext) -> None:
    now = ctx.clock.now()
    with ctx.session_factory() as session, session.begin():
        session.add_all(
            [
                Company(
                    name="Acme",
                    company_key="acme",
                    ats_type="greenhouse",
                    ats_slug="acme",
                    watched=True,
                    created_at=now,
                ),
                Company(
                    name="Globex",
                    company_key="globex",
                    ats_type="lever",
                    ats_slug="globex",
                    discovered_via="jobspy",
                    created_at=now,
                ),
                Company(name="Umbrella", company_key="umbrella", ignored=True, created_at=now),
            ]
        )
    with ctx.session_factory() as session, session.begin():
        assert [r.company.name for r in list_companies(session, "watched")] == ["Acme"]
        assert [r.company.name for r in list_companies(session, "discovered")] == ["Globex"]
        assert [r.company.name for r in list_companies(session, "ignored")] == ["Umbrella"]
        globex = session.scalars(select(Company).where(Company.name == "Globex")).one()
        update_company(session, globex.id, "approve")
        assert globex.watched
        update_company(session, globex.id, "ignore")
        assert globex.ignored and not globex.watched
        update_company(session, globex.id, "unignore")
        update_company(session, globex.id, "watch")
        update_company(session, globex.id, "unwatch")
        assert not globex.watched
        remove_company(session, globex.id)
        assert globex.ignored
        with pytest.raises(ValueError, match="unknown action"):
            update_company(session, globex.id, "explode")
        with pytest.raises(NotFound):
            update_company(session, 999, "watch")
        with pytest.raises(NotFound):
            remove_company(session, 999)


def test_html_scan_helpers() -> None:
    html = fixture_body("jsonld", "careers_page")
    scan = scan_page(html, "https://careers.initech.example.com/")
    assert len(job_postings(scan)) == 1
    assert job_links(scan, "https://careers.initech.example.com/", 10) == [
        "https://careers.initech.example.com/jobs/senior-copywriter",
        "https://careers.initech.example.com/jobs/ux-writer",
    ]
    assert job_links(scan, "https://careers.initech.example.com/", 1) == [
        "https://careers.initech.example.com/jobs/senior-copywriter"
    ]
    assert registrable_domain("careers.acme.co.uk") == "acme.co.uk"
    assert registrable_domain("jobs.acme.com") == "acme.com"
    assert same_site("https://www.acme.com/x", "https://jobs.acme.com/")
    assert not same_site("https://acme.com.evil.example/x", "https://jobs.acme.com/")
    graph = scan_page(fixture_body("jsonld", "job_page_graph"), "https://x.example/")
    assert [p["title"] for p in job_postings(graph)] == ["UX Writer"]
