"""Patch round 5 (docs/PROBLEMS.md P-042 to P-044): what a click-through of a fresh copywriter install
turned up once Superpath's employer links started feeding discovery."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.feeds.superpath import UNKNOWN_COMPANY, split_title
from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.ingest.orchestrator import Orchestrator, RunResult
from employmentmaxxing.jobs import JobDetail
from employmentmaxxing.normalize.company import is_placeholder
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_body, fixture_response, make_http, run_refresh

FEED = "https://jobs.superpath.co/api/rss.xml"
LATER = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)  # after every publish time in the fixture
ORIGIN = "http://127.0.0.1:8765"
PROFILE = """
profiles:
  - id: writing
    name: Writing
    title_any: [content writer, content lead, storyteller, social media editor]
    sources:
      superpath: true
"""


class AnyBoard(Router):
    """The feed from its fixture; every board discovery fetches answers 404."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        if f"{request.method} {request.url.copy_with(query=None)}" in self.routes:
            return super().handler(request)
        self.requests.append(request)
        return httpx.Response(404, request=request)


class Progress:
    """Records the refresh's planned and finished checks, like the status bar's manager."""

    def __init__(self) -> None:
        self.planned_count: Counter[str] = Counter()
        self.done: Counter[str] = Counter()
        self.ahead: list[str] = []

    def planned(self, source: str, targets: int) -> None:
        self.planned_count[source] += targets

    def finished(self, run: RunResult) -> None:
        self.done[run.source] += 1
        if self.done[run.source] > self.planned_count[run.source]:
            self.ahead.append(run.source)


@pytest.fixture
def superpath(ctx: AppContext, frozen_clock: FrozenClock) -> AppContext:
    frozen_clock.set(LATER)
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    return ctx


def test_P042_discovered_boards_count_in_the_refresh_status(superpath: AppContext) -> None:
    """Boards found mid-refresh are planned before they're checked, so the status never says
    "39 of 39 checks done" while dozens more are still running."""
    router = AnyBoard().add(FEED, fixture_response("superpath", "feed_basic"))
    progress = Progress()

    async def go() -> None:
        http = make_http(router, superpath.clock)
        try:
            await Orchestrator(superpath, http, listener=progress).refresh(sources=["superpath"])
        finally:
            await http.aclose()

    asyncio.run(go())
    assert progress.ahead == []
    assert {"greenhouse", "ashby"} <= set(progress.done)  # the fixture's links were checked
    assert progress.planned_count == progress.done


@pytest.fixture
def web(superpath: AppContext) -> Iterator[TestClient]:
    superpath.settings = replace(superpath.settings, auto_watch_discovered=False)
    run_refresh(
        superpath, Router().add(FEED, fixture_response("superpath", "feed_basic")), sources=["superpath"]
    )
    with TestClient(create_app(superpath), base_url=ORIGIN) as client:
        yield client


def _job_id(ctx: AppContext, title: str, company: str) -> int:
    with ctx.session_factory() as session:
        job = session.scalar(select(Job).where(Job.title == title, Job.company_name == company))
        assert job is not None
        return job.id


def test_P043_apply_button_says_where_it_goes(superpath: AppContext, web: TestClient) -> None:
    """A link to Superpath's own page says "Open on Superpath"; a link to the employer's board says
    "Apply on company site"."""
    board_only = web.get(f"/jobs/{_job_id(superpath, 'Content & Media Lead', 'Globex')}").text
    assert "Open on Superpath" in board_only and "Apply on company site" not in board_only
    employer = web.get(f"/jobs/{_job_id(superpath, 'Senior Content Writer', 'Acme Inc')}").text
    assert "Apply on company site" in employer and "Open on Superpath" not in employer


def _via(*postings: Posting) -> str | None:
    detail = JobDetail(Job(), None, list(postings), [], "new", None, 0)
    return detail.apply_via


def test_P043_apply_via_by_source_and_link() -> None:
    """A job board's own page names the board; its link out to the employer, and any company
    board system, are the company site."""
    page = "https://himalayas.app/companies/acme/jobs/content-writer"
    assert _via(Posting(source="himalayas", url=page, apply_url=page)) == "Himalayas"
    employer = "https://acme.example/careers/42"
    assert _via(Posting(source="himalayas", url=page, apply_url=employer)) is None
    redirect = "https://www.adzuna.com/land/ad/123"
    assert _via(Posting(source="adzuna", url=redirect, apply_url=redirect)) == "Adzuna"
    linkedin = "https://www.linkedin.com/jobs/view/1"
    assert _via(Posting(source="linkedin", url=linkedin)) == "LinkedIn"
    board = "https://job-boards.greenhouse.io/acme/jobs/1"
    assert _via(Posting(source="greenhouse", url=board), Posting(source="himalayas", url=page)) is None
    assert _via() is None


@pytest.mark.parametrize(
    ("name", "placeholder"),
    [
        ("<UNKNOWN>", True),
        ("[Stealth Mode Startup]", True),
        ("Stealth Startup", True),
        ("Unknown (undisclosed in listing)", True),
        (UNKNOWN_COMPANY, True),
        ("Confidential", True),
        ("N/A", True),
        ("", True),
        ("Acme Inc", False),
        ("Stealth Health Partners Inc", False),
        ("BGBx (BGB Group)", False),
    ],
)
def test_P044_placeholder_names(name: str, placeholder: bool) -> None:
    assert is_placeholder(name) is placeholder


def test_P044_superpath_brackets_and_unknown() -> None:
    assert split_title("Lead @ <UNKNOWN>") == ("Lead", UNKNOWN_COMPANY)
    assert split_title("Lead @ [Stealth Mode Startup]") == ("Lead", "Stealth Mode Startup")
    assert split_title("Lead @ BGBx (BGB Group)") == ("Lead", "BGBx (BGB Group)")


def test_P044_discovered_board_named_after_itself(superpath: AppContext) -> None:
    """A job from an undisclosed employer names the board it links to after the board's own address,
    not "Unknown" or "Stealth Mode Startup"."""
    body = str(fixture_body("superpath", "feed_basic"))
    for old, new in (
        ("Senior Content Writer @ Acme Inc</title>", "Senior Content Writer @ &lt;UNKNOWN&gt;</title>"),
        ("Brand Storyteller @ Umbrella</title>", "Brand Storyteller @ [Stealth Mode Startup]</title>"),
    ):
        assert old in body
        body = body.replace(old, new)

    def feed(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, content=body.encode(), request=request
        )

    superpath.settings = replace(superpath.settings, auto_watch_discovered=False)
    run_refresh(superpath, Router().add(FEED, feed), sources=["superpath"])
    with superpath.session_factory() as session:
        boards = {
            (c.ats_type, c.ats_slug): c.name
            for c in session.scalars(select(Company).where(Company.ats_type.is_not(None)))
        }
        jobs = {job.title: job.company_name for job in session.scalars(select(Job))}
    assert boards[("greenhouse", "acme")] == "Acme Inc"  # the fixture's other Acme job names it
    assert boards[("ashby", "umbrella")] == "Umbrella"
    assert not any(is_placeholder(name) for name in boards.values())
    assert jobs["Brand Storyteller"] == "Stealth Mode Startup"
