"""Sources page, Run now and the refresh widget over HTTP (FR-1101, FR-204, FR-207)."""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import Setting, SourceBudget
from employmentmaxxing.ingest.budget import Budget, save_budget
from employmentmaxxing.ingest.refresh_manager import RefreshManager, SourceProgress
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.sources_status import aggregate_status
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_response, make_http, public_resolver, status_response, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
GH_API = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


@pytest.fixture
def router() -> Router:
    # First refresh: 500 on every try (1 + 3 retries); "Run now" afterwards gets the board.
    return Router().add(GH_API, *([status_response(500)] * 4), fixture_response("greenhouse", "board_basic"))


@pytest.fixture
def app_client(ctx: AppContext, router: Router) -> Iterator[TestClient]:
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")  # boards only
    watch(ctx, "greenhouse", "acme", "Acme")
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as test_client:
        yield test_client


def form_headers(client: TestClient) -> dict[str, str]:
    """Headers for a plain (non-HTMX) form post: same origin plus the page's CSRF token."""
    token = re.search(r'"X-CSRF-Token": "([^"]+)"', client.get("/sources").text)
    assert token
    return {"Origin": ORIGIN, "X-CSRF-Token": token.group(1)}


def manager(client: TestClient) -> RefreshManager:
    found: RefreshManager = client.app.state.refresh_manager  # type: ignore[attr-defined]
    return found


def card(page: str, source: str) -> str:
    match = re.search(rf'<article id="source-{source}".*?</article>', page, re.S)
    assert match, source
    return html.unescape(match.group(0))


def test_sources_page_lists_every_connector(app_client: TestClient) -> None:
    """FR-1101: a card per connector with attribution, blurb, status and actions; keys explained."""
    page = app_client.get("/sources").text
    assert "<h1>Sources</h1>" in page and 'aria-current="page">Sources' in page
    for cls in REGISTRY.values():
        if cls.kind == "scraper":  # shown in the plugin section, as cards only once it's turned on
            assert f'id="source-{cls.id}"' not in page
            continue
        assert f'id="source-{cls.id}"' in page and cls.policy.display_name in page
    assert 'id="scraper-plugin"' in page and "Not installed" in page
    remotive = card(page, "remotive")
    assert "https://remotive.com" in remotive and "Not run yet" in remotive and "Run now" in remotive
    assert "4 of 4 today" in remotive
    adzuna = card(page, "adzuna")
    assert "Needs Adzuna app id and Adzuna app key" in adzuna and "/setup#sources" in adzuna
    assert "https://developer.adzuna.com/signup" in adzuna
    assert 'action="/sources/adzuna/run"' not in adzuna  # P-029: no Run now until it's set up
    assert "Company job boards" in page and "Job feeds" in page
    assert 'id="refresh-status"' in page and "Not refreshed yet" in page


def test_toggle_a_source(app_client: TestClient, ctx: AppContext) -> None:
    off = app_client.post("/sources/remotive/enabled", data={"enabled": ""}, headers=HTMX)
    assert off.status_code == 200 and "Turn on" in off.text and ">Off<" in off.text
    with ctx.session_factory() as session:
        assert session.get(Setting, "source_enabled:remotive").value is False  # type: ignore[union-attr]
    on = app_client.post("/sources/remotive/enabled", data={"enabled": "on"}, headers=HTMX)
    assert "Turn off" in on.text
    plain = app_client.post(
        "/sources/remotive/enabled",
        data={"enabled": ""},
        headers=form_headers(app_client),
        follow_redirects=False,
    )
    assert plain.status_code == 303
    assert app_client.post("/sources/monster/enabled", headers=HTMX).status_code == 404


def test_E2E_05_failing_source_then_run_now_retries(app_client: TestClient, router: Router) -> None:
    """E2E-05 (HTTP level): a failing source shows Failed with expandable details; Run now fixes it."""
    started = app_client.post("/sources/greenhouse/run", headers=HTMX)
    assert started.status_code == 200 and 'hx-trigger="every 2s"' in started.text
    assert manager(app_client).wait(30)
    page = app_client.get("/sources").text
    greenhouse = card(page, "greenhouse")
    assert "Failed" in greenhouse and "<details" in greenhouse and "HTTP 500 after 4 tries" in greenhouse
    assert router.count(GH_API) == 4
    assert app_client.get("/sources/list", headers=HTMX).status_code == 286  # idle: stop polling
    app_client.post("/sources/greenhouse/run", headers=HTMX)
    assert manager(app_client).wait(30)
    greenhouse = card(app_client.get("/sources").text, "greenhouse")
    assert "Working" in greenhouse and "4 new" in greenhouse and "<details" not in greenhouse


def test_refresh_button_and_status_polling(app_client: TestClient) -> None:
    """FR-207: the header button starts a refresh; the status endpoint answers 286 once it's over."""
    assert app_client.get("/refresh/status", headers=HTMX).status_code == 286
    response = app_client.post("/refresh", headers=HTMX)
    assert response.status_code == 200 and 'id="refresh-status"' in response.text
    assert manager(app_client).wait(30)
    done = app_client.get("/refresh/status", headers=HTMX)
    assert done.status_code == 286 and "Last refresh" in done.text and "Failed" in done.text
    redirect = app_client.post("/refresh", headers=form_headers(app_client), follow_redirects=False)
    assert redirect.status_code == 303 and redirect.headers["location"] == "/sources"
    assert manager(app_client).wait(30)


def test_run_now_while_running_and_unknown(app_client: TestClient) -> None:
    mgr = manager(app_client)
    with mgr._lock:  # simulate a refresh in progress
        mgr._state.running = True
        mgr._state.sources["greenhouse"] = SourceProgress("greenhouse", planned=2, done=1, new=3)
    busy = app_client.post("/sources/remotive/run", headers=HTMX)
    assert "already running" in busy.text and "1 of 2 checks done" in card(busy.text, "greenhouse")
    assert "Refreshing: 1 of 2" in app_client.get("/refresh/status", headers=HTMX).text
    assert app_client.get("/sources/list", headers=HTMX).status_code == 200  # keep polling
    with mgr._lock:
        mgr._state.running = False
    assert app_client.post("/sources/monster/run", headers=HTMX).status_code == 404
    plain = app_client.post("/sources/remotive/run", headers=form_headers(app_client), follow_redirects=False)
    assert plain.status_code == 303
    assert mgr.wait(30)


def test_AT_SRC_08_sources_page_shows_zero_remaining(app_client: TestClient, ctx: AppContext) -> None:
    """AT-SRC-08: a spent Adzuna budget of 3/day shows 0 remaining."""
    ctx.settings = replace(ctx.settings, budgets={"adzuna_per_day": 3})
    with ctx.session_factory() as session, session.begin():
        save_budget(
            session, Budget("adzuna", per_day=3, per_month=200, used_day=3, used_month=3), ctx.clock.now()
        )
    adzuna = card(app_client.get("/sources").text, "adzuna")
    assert "0 of 3 today" in adzuna and "197 of 200 this month" in adzuna
    with ctx.session_factory() as session:
        assert session.scalars(select(SourceBudget)).all()


def test_refresh_errors_are_reported(ctx: AppContext) -> None:
    """A crash inside the refresh thread is reported, never left 'running' forever."""

    def broken() -> object:
        raise RuntimeError("no network stack")

    mgr = RefreshManager(ctx, broken)  # type: ignore[arg-type]
    assert mgr.start()
    assert mgr.wait(30)
    state = mgr.snapshot()
    assert not state.running and state.error and "RuntimeError" in state.error


def test_status_aggregation() -> None:
    assert aggregate_status(["ok", "ok"]) == "ok"
    assert aggregate_status(["ok", "partial"]) == "partial"
    assert aggregate_status(["ok", "failed"]) == "partial"
    assert aggregate_status(["failed", "skipped"]) == "failed"
    assert aggregate_status(["skipped"]) == "skipped" and aggregate_status([]) == "skipped"
    assert aggregate_status(["ok", "rate_limited"]) == "rate_limited"
    progress = SourceProgress("x", planned=2, done=2, ok=1, failed=1)
    assert progress.status == "partial"
    assert SourceProgress("x", planned=1, done=1, failed=1).status == "failed"
    assert SourceProgress("x", planned=1, done=1, skipped=1).status == "skipped"
    assert SourceProgress("x", planned=2, done=1).status == "running"


@pytest.mark.parametrize(
    ("source", "url", "fixture", "case", "name"),
    [
        ("remotive", "https://remotive.com/api/remote-jobs", "remotive", "search_basic", "Remotive"),
        ("himalayas", "https://himalayas.app/jobs/api/search", "himalayas", "search_basic", "Himalayas"),
        ("remoteok", "https://remoteok.com/api", "remoteok", "feed_basic", "Remote OK"),
        (
            "wwr",
            "https://weworkremotely.com/categories/remote-sales-and-marketing-jobs.rss",
            "wwr",
            "feed_sales_marketing",
            "We Work Remotely",
        ),
    ],
)
def test_AT_SRC_12_attribution_on_card_and_detail(
    ctx: AppContext, source: str, url: str, fixture: str, case: str, name: str
) -> None:
    """AT-SRC-12: every posting names its source and links back to the listing, on cards and job pages."""
    from datetime import UTC, datetime

    from employmentmaxxing.db.models import Job, Posting
    from emx_testing import run_refresh

    ctx.clock.set(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))  # type: ignore[attr-defined]
    ctx.paths.role_profiles_path.write_text(
        "profiles:\n  - id: w\n    name: W\n    title_any: [writer]\n    remote_scope: us\n"
        "    sources: {remotive_categories: [writing], himalayas_queries: [copywriter],"
        " wwr_categories: [sales-and-marketing]}\n",
        encoding="utf-8",
    )
    (run,) = run_refresh(ctx, Router().add(url, fixture_response(fixture, case)), sources=[source]).runs
    assert run.status == "ok" and run.new > 0
    with ctx.session_factory() as session:
        postings = session.execute(select(Posting.job_id, Posting.url).where(Posting.source == source)).all()
        total = session.scalar(select(__import__("sqlalchemy").func.count(Job.id)))
    assert len(postings) == run.new == total
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        results = html.unescape(client.get("/search", params={"page_size": 100, "hide": ""}).text)
        for job_id, listing in postings:
            article = re.search(rf'<article[^>]*id="job-{job_id}".*?</article>', results, re.S)
            assert article, job_id
            assert f'Source: <a href="{listing}"' in article.group(0) and f">{name}</a>" in article.group(0)
            detail = html.unescape(client.get(f"/jobs/{job_id}").text)
            assert f'<a href="{listing}"' in detail and f">{name}</a>" in detail
