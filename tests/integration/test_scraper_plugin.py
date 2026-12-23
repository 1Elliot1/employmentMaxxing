"""The JobSpy scraper plugin and its policy (SPEC section 11): AT-JSPY-01..06.

JobSpy itself is never imported here: a stand-in `jobspy` module records every `scrape_jobs`
call, so the tests check exactly what the adapter would send, and no request leaves the machine.
"""

from __future__ import annotations

import importlib.machinery
import random
import re
import sys
import types
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.config import ConfigError, Settings, parse_settings
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.connectors.plugins import scraper_policy
from employmentmaxxing.connectors.plugins.jobspy_adapter import (
    ALLOWED_ARGUMENTS,
    SCRAPER_CONNECTORS,
    IndeedConnector,
    LinkedInConnector,
    build_arguments,
    load_scrape_jobs,
    rows_and_errors,
)
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import Company, Job, Posting, Setting, SourceRun
from employmentmaxxing.errors import SourceError
from employmentmaxxing.ingest.cooldown import cooldown_until
from employmentmaxxing.ingest.orchestrator import set_source_enabled
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_response, run_refresh, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
SRC = Path(__file__).resolve().parents[2] / "src" / "employmentmaxxing"
FORBIDDEN = re.compile(
    r"(?i)proxy|proxies|cookie|session_token|password|passwd|credential|login|ca_cert|user_agent"
)
PROFILE = """\
version: 1
profiles:
  - id: copy
    name: Copy
    title_any: [copywriter, content writer]
    locations: [Remote (US), "Austin, TX"]
"""


class FakeFrame:
    """Just enough of a pandas DataFrame: `to_dict(orient="records")` and `attrs`."""

    def __init__(self, rows: list[dict[str, Any]], errors: dict[str, str] | None = None) -> None:
        self.rows = rows
        self.attrs = {"errors": errors or {}, "warnings": {}}

    def to_dict(self, orient: str) -> list[dict[str, Any]]:
        assert orient == "records"
        return [dict(row) for row in self.rows]


class FakeJobSpy:
    """Records calls; answers with rows, a per-site error, or an exception."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.rows: dict[str, list[dict[str, Any]]] = {}
        self.errors: dict[str, str] = {}
        self.raise_for: dict[str, Exception] = {}

    def scrape_jobs(self, **kwargs: Any) -> FakeFrame:
        self.calls.append(kwargs)
        site = kwargs["site_name"][0]
        if site in self.raise_for:
            raise self.raise_for[site]
        wanted = kwargs["results_wanted"]
        rows = [dict(r, site=site) for r in self.rows.get(site, [])][:wanted]
        return FakeFrame(rows, {site: self.errors[site]} if site in self.errors else None)


def _row(n: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"li-{n}",
        "job_url": f"https://www.linkedin.com/jobs/view/{n}",
        "job_url_direct": None,
        "title": f"Copywriter {n}",
        "company": "Acme",
        "location": "Austin, TX, US",
        "date_posted": date(2026, 12, 8),
        "job_type": "fulltime",
        "interval": "yearly",
        "min_amount": 60000.0,
        "max_amount": float("nan"),
        "currency": "USD",
        "is_remote": False,
        "description": "<p>Write things.</p>",
    } | extra


@pytest.fixture
def jobspy(monkeypatch: pytest.MonkeyPatch) -> FakeJobSpy:
    """A stand-in `jobspy` module, so the plugin counts as installed."""
    fake = FakeJobSpy()
    module = types.ModuleType("jobspy")
    module.__spec__ = importlib.machinery.ModuleSpec("jobspy", None)
    module.scrape_jobs = fake.scrape_jobs  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "jobspy", module)
    return fake


@pytest.fixture
def plugin_ctx(ctx: AppContext) -> AppContext:
    """A data dir with one profile, the notice acknowledged and LinkedIn + Indeed on."""
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    with ctx.session_factory() as session, session.begin():
        scraper_policy.acknowledge(session, NOW - timedelta(days=1))
        for site in ("linkedin", "indeed"):
            set_source_enabled(session, site, True)
    return ctx


def _sites() -> dict[str, Any]:
    return {cls.id: cls for cls in SCRAPER_CONNECTORS}


def test_AT_JSPY_01_without_the_extra_everything_still_works(ctx: AppContext) -> None:
    """AT-JSPY-01: without `python-jobspy` the app starts, the plugin card says it isn't installed,
    and its sites are registered but off and never run."""
    assert not scraper_policy.installed()
    assert all(REGISTRY[cls.id] is cls and not cls.policy.default_enabled for cls in SCRAPER_CONNECTORS)
    with pytest.raises(SourceError, match="isn't installed"):
        load_scrape_jobs()
    with ctx.session_factory() as session:
        reason = scraper_policy.block_reason(session, "linkedin", ctx.settings, NOW)
    assert reason is not None and "uv sync --extra scrapers" in reason
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        page = client.get("/sources").text
        assert "Not installed" in page and scraper_policy.NOTICE.split(".")[0] in page
        setup = client.get("/setup").text
        assert re.search(r'name="scraper" value="on" disabled', setup)
    report = run_refresh(ctx, Router(), sources=list(_sites()))  # even when asked by name
    assert {run.status for run in report.runs} == {"skipped"}
    assert all("isn't installed" in (run.error or "") for run in report.runs)


def test_AT_JSPY_02_off_until_the_notice_is_acknowledged(ctx: AppContext, jobspy: FakeJobSpy) -> None:
    """AT-JSPY-02: an enabled site still doesn't run until the notice is acknowledged; the
    acknowledgment is stored with its time; "Disable all" withdraws it."""
    ctx.paths.role_profiles_path.write_text(PROFILE, encoding="utf-8")
    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "linkedin", True)
    report = run_refresh(ctx, Router(), connectors=_sites())
    assert [(r.source, r.status) for r in report.runs] == [("linkedin", "skipped")]
    assert "needs your OK" in (report.runs[0].error or "")
    assert jobspy.calls == []
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        unticked = client.post("/sources/plugin/on", data={"sites": ["linkedin"]}, headers=HTMX)
        assert "Tick the box" in unticked.text
        with ctx.session_factory() as session:
            assert scraper_policy.acknowledged_at(session) is None
        ticked = client.post(
            "/sources/plugin/on",
            data={"sites": ["linkedin", "glassdoor"], "acknowledge": "yes"},
            headers=HTMX,
        )
        assert "Disable all" in ticked.text and 'id="source-glassdoor"' in ticked.text
        with ctx.session_factory() as session:
            assert scraper_policy.acknowledged_at(session) == NOW
            enabled = {
                row.key.split(":", 1)[1]
                for row in session.scalars(select(Setting).where(Setting.key.like("source_enabled:%")))
                if row.value
            }
            assert enabled == {"linkedin", "glassdoor"}
        off = client.post("/sources/plugin/off", headers=HTMX)
        assert "The scraper plugin is off" in off.text
        with ctx.session_factory() as session:
            assert scraper_policy.acknowledged_at(session) is None
            assert not any(
                row.value
                for row in session.scalars(select(Setting).where(Setting.key.like("source_enabled:%")))
            )


def test_AT_JSPY_03_no_credentials_cookies_or_proxies(plugin_ctx: AppContext, jobspy: FakeJobSpy) -> None:
    """AT-JSPY-03: the mocked `scrape_jobs` only ever gets allowlisted arguments (nothing that could
    carry a login, cookie or proxy), and no setting for them exists anywhere."""
    jobspy.rows = {"linkedin": [_row(1)], "indeed": [_row(2, id="in-2")]}
    run_refresh(plugin_ctx, Router(), connectors=_sites())
    assert jobspy.calls
    for call in jobspy.calls:
        assert set(call) <= ALLOWED_ARGUMENTS
        assert not any(FORBIDDEN.search(key) for key in call)
        assert call["fetch_description"] is False
    settings_fields = {f for f in Settings.__dataclass_fields__}
    assert not any(FORBIDDEN.search(name) for name in settings_fields if name != "smtp_username")
    checked = [
        SRC / "config.py",
        SRC / "settings_store.py",
        SRC / "connectors" / "plugins" / "scraper_policy.py",
        *(SRC / "web" / "templates").rglob("*.html"),
    ]
    for path in checked:
        text = path.read_text(encoding="utf-8")
        assert not re.search(
            r'(?i)name="[^"]*(proxy|cookie|session_token|linkedin_pass|indeed_pass)', text
        ), path
        assert not re.search(
            r"(?im)^\s*(scraper_|linkedin_|indeed_)?(proxy|proxies|cookies?)\s*[=:]", text
        ), path
    adapter = (SRC / "connectors" / "plugins" / "jobspy_adapter.py").read_text(encoding="utf-8")
    assert "proxies=" not in adapter and '"proxies"' not in adapter and "ca_cert" not in adapter


def test_AT_JSPY_04_results_capped_and_runs_spaced(plugin_ctx: AppContext, jobspy: FakeJobSpy) -> None:
    """AT-JSPY-04: results_wanted <= 50 (and within the 200-a-day budget); a second run of the same
    site within 6 h is skipped; the interval can't go below 1 h."""
    clock = plugin_ctx.clock
    assert isinstance(clock, FrozenClock)
    jobspy.rows = {
        "linkedin": [_row(n) for n in range(10)],
        "indeed": [_row(n, id=f"in-{n}") for n in range(10)],
    }
    first = run_refresh(plugin_ctx, Router(), connectors=_sites())
    assert all(call["results_wanted"] <= 50 for call in jobspy.calls)
    calls_per_site = {
        site: [c for c in jobspy.calls if c["site_name"] == [site]] for site in ("linkedin", "indeed")
    }
    assert all(1 <= len(calls) <= 4 for calls in calls_per_site.values())
    assert {r.status for r in first.runs} == {"ok"}
    with plugin_ctx.session_factory() as session:
        fetched = session.scalars(select(SourceRun.fetched).where(SourceRun.source == "linkedin")).all()
        assert sum(fetched) <= 200
    clock.advance(timedelta(hours=5, minutes=59))
    before = len(jobspy.calls)
    second = run_refresh(plugin_ctx, Router(), connectors=_sites())
    assert len(jobspy.calls) == before
    assert {(r.source, r.status) for r in second.runs} == {("linkedin", "skipped"), ("indeed", "skipped")}
    assert all("waits between runs" in (r.error or "") for r in second.runs)
    clock.advance(timedelta(minutes=2))
    third = run_refresh(plugin_ctx, Router(), connectors=_sites())
    assert any(r.status == "ok" for r in third.runs)
    assert scraper_policy.min_interval(Settings(scraper_min_interval_hours=0)) == timedelta(hours=1)
    assert scraper_policy.min_interval(Settings(scraper_min_interval_hours=12)) == timedelta(hours=12)
    with pytest.raises(ConfigError):
        parse_settings({"scraper_min_interval_hours": 0})
    assert scraper_policy.clamp_results(500) == 50 and scraper_policy.clamp_results(-3) == 0


def test_daily_cap_of_200_results(plugin_ctx: AppContext, jobspy: FakeJobSpy) -> None:
    """Rule 6: at most 200 results per site per day; then the site waits for tomorrow."""
    clock = plugin_ctx.clock
    assert isinstance(clock, FrozenClock)
    clock.set(datetime(2026, 12, 9, 1, 0, tzinfo=UTC))
    jobspy.rows = {"linkedin": [_row(n) for n in range(60)]}
    with plugin_ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "indeed", False)
    for _ in range(3):  # 4 queries x 50 = 200 on the first run; later runs that day get nothing
        run_refresh(plugin_ctx, Router(), connectors=_sites())
        clock.advance(timedelta(hours=7))
    with plugin_ctx.session_factory() as session:
        runs = session.scalars(select(SourceRun).where(SourceRun.source == "linkedin")).all()
    day_one = [r for r in runs if r.started_at.date() == date(2026, 12, 9)]
    assert sum(r.fetched for r in day_one) == 200
    assert any(r.status == "skipped" and "200 results a day" in (r.error or "") for r in day_one)


def test_AT_JSPY_05_block_cools_the_site_down_for_a_day(plugin_ctx: AppContext, jobspy: FakeJobSpy) -> None:
    """AT-JSPY-05: a 429 or block -> that site pauses for 24 h; other sites and sources carry on."""
    jobspy.raise_for = {"linkedin": RuntimeError("429 Client Error: Too Many Requests")}
    jobspy.rows = {"indeed": [_row(1, id="in-1")]}
    router = Router().add(
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs", fixture_response("greenhouse", "board_basic")
    )
    watch(plugin_ctx, "greenhouse", "acme", "Acme")
    connectors = {**_sites(), "greenhouse": REGISTRY["greenhouse"]}
    report = run_refresh(plugin_ctx, router, connectors=connectors)
    statuses = {(r.source, r.status) for r in report.runs}
    assert ("linkedin", "rate_limited") in statuses
    assert ("indeed", "ok") in statuses and ("greenhouse", "ok") in statuses
    linkedin_calls = [c for c in jobspy.calls if c["site_name"] == ["linkedin"]]
    assert len(linkedin_calls) == 1  # the other LinkedIn queries in this refresh were not tried
    with plugin_ctx.session_factory() as session:
        until = cooldown_until(session, "linkedin")
        assert until == NOW + timedelta(hours=24)
        assert cooldown_until(session, "indeed") is None
    jobspy.raise_for = {}
    jobspy.errors = {"indeed": "Indeed responded with status code: 429 (blocked)"}
    clock = plugin_ctx.clock
    assert isinstance(clock, FrozenClock)
    clock.advance(timedelta(hours=7))
    later = run_refresh(plugin_ctx, Router(), connectors=_sites())
    assert ("linkedin", "skipped") in {(r.source, r.status) for r in later.runs}
    assert ("indeed", "rate_limited") in {(r.source, r.status) for r in later.runs}


def _valid(site: str, args: dict[str, Any]) -> bool:
    """JobSpy's documented parameter conflicts (docs/SOURCES.md)."""
    if site == "indeed" and args.get("hours_old") and ("job_type" in args or "is_remote" in args):
        return False
    if "easy_apply" in args:
        return False
    return set(args) <= ALLOWED_ARGUMENTS and args["results_wanted"] <= 50


def test_AT_JSPY_06_never_an_invalid_parameter_combination() -> None:
    """AT-JSPY-06: over 2,000 random filter combinations the adapter never sends a combination
    JobSpy rejects (Indeed: hours_old excludes job_type/is_remote; nobody gets easy_apply)."""
    rng = random.Random(20261210)
    sites = ["linkedin", "indeed", "zip_recruiter", "glassdoor", "google"]
    for _ in range(2000):
        site = rng.choice(sites)
        args = build_arguments(
            site,
            query=rng.choice(["copywriter", "content writer", "security engineer"]),
            location=rng.choice([None, "Austin, TX", "New York, NY"]),
            remote=rng.random() < 0.5,
            job_type=rng.choice([None, "fulltime", "contract", "bogus"]),
            hours_old=rng.choice([None, 0, 24, 336]),
            results_wanted=rng.randint(-10, 500),
        )
        assert _valid(site, args), (site, args)
        assert args["site_name"] == [site]
        if site == "google":
            assert args["google_search_term"].startswith(args["search_term"])
    indeed = build_arguments("indeed", query="x", remote=True, job_type="fulltime", hours_old=None)
    assert indeed["is_remote"] is True and indeed["job_type"] == "fulltime"


def test_rows_are_normalized_and_linked_to_employer_boards(
    plugin_ctx: AppContext, jobspy: FakeJobSpy
) -> None:
    """Scraped rows become approx-dated postings; a direct ATS link discovers the employer's board."""
    direct = "https://boards.greenhouse.io/globex/jobs/4012345"
    jobspy.rows = {"linkedin": [_row(7, job_url_direct=direct, is_remote=True, location="United States")]}
    with plugin_ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "indeed", False)
    router = Router().add(
        "https://boards-api.greenhouse.io/v1/boards/globex/jobs",
        fixture_response("greenhouse", "board_basic"),
    )
    run_refresh(plugin_ctx, router, connectors={**_sites(), "greenhouse": REGISTRY["greenhouse"]})
    with plugin_ctx.session_factory() as session:
        posting = session.scalars(select(Posting).where(Posting.source == "linkedin")).first()
        assert posting is not None
        assert posting.direct_url == direct and posting.posted_claim_at == datetime(2026, 12, 8, tzinfo=UTC)
        assert posting.raw["max_amount"] is None and posting.raw["date_posted"] == "2026-12-08"
        job = session.get(Job, posting.job_id)
        assert job is not None and job.remote_type == "remote" and job.posted_confidence == "approx"
        assert job.salary_min == 60000.0
        company = session.scalars(select(Company).where(Company.ats_slug == "globex")).first()
        assert company is not None and company.discovered_via == "linkedin"


def test_adapter_helpers() -> None:
    rows, errors = rows_and_errors(FakeFrame([_row(1)], {"linkedin": "boom"}))
    assert (
        rows[0]["max_amount"] is None
        and rows[0]["date_posted"] == "2026-12-08"
        and errors == {"linkedin": "boom"}
    )
    assert rows_and_errors([{"a": 1}]) == ([{"a": 1}], {})
    connector = LinkedInConnector()
    posting = connector.normalize(RawPosting(data={**rows[0], "id": None, "company": None}), NOW)
    assert posting.company_name == "Unknown (LinkedIn)" and len(posting.source_job_id) == 20
    assert posting.salary_period == "year" and posting.salary_origin is not None
    assert IndeedConnector.policy.max_calls_per_day == 200 and not IndeedConnector.policy.budget_adjustable


def test_other_failures_fail_only_that_site(plugin_ctx: AppContext, jobspy: FakeJobSpy) -> None:
    """A JobSpy error that isn't a block fails that query with a readable message; nothing else."""
    jobspy.raise_for = {"indeed": ValueError("Invalid location: 'Mars'")}
    jobspy.rows = {"linkedin": [_row(1)]}
    report = run_refresh(plugin_ctx, Router(), connectors=_sites())
    indeed = [r for r in report.runs if r.source == "indeed"]
    assert indeed and all(r.status == "failed" and "Invalid location" in (r.error or "") for r in indeed)
    assert any(r.source == "linkedin" and r.status == "ok" for r in report.runs)
