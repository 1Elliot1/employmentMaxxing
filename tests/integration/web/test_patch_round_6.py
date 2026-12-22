"""Patch round 6 (docs/PROBLEMS.md P-046 and P-049): what a click-through as the security engineer
turned up. A newly watched company's jobs waited for the next scheduled refresh without saying so,
and the Companies list didn't show a finished bulk add until the page was reloaded."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from employmentmaxxing.bulk_add import BulkAddManager, parse_links
from employmentmaxxing.db.models import Company, Job
from employmentmaxxing.ingest.refresh_manager import RefreshManager, RefreshState
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import last_full_refresh
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_response, make_http, public_resolver, run_refresh, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
GH = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"
STOP_POLLING = 286


def _router() -> Router:
    router = Router()
    for slug in ("acme", "globex"):
        router.add(GH.format(slug), fixture_response("greenhouse", "board_basic"))
    return router


def _jobs_at(ctx: AppContext, name: str) -> int:
    with ctx.session_factory() as session:
        return int(session.scalar(select(func.count(Job.id)).where(Job.company_name == name)) or 0)


def _company_id(ctx: AppContext, slug: str) -> int:
    with ctx.session_factory() as session:
        return int(session.scalar(select(Company.id).where(Company.ats_slug == slug)) or 0)


class Held:
    """Stands in for a refresh's network work: the first run waits until `release` is set."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, ...]] = []
        self.release = threading.Event()

    async def __call__(self, sources: object, company_ids: tuple[int, ...]) -> None:
        self.calls.append(company_ids)
        if len(self.calls) == 1:
            await asyncio.to_thread(self.release.wait, 10)


@pytest.fixture
def router() -> Router:
    return _router()


@pytest.fixture
def web(ctx: AppContext, router: Router) -> Iterator[TestClient]:
    app = create_app(ctx, http_factory=lambda: make_http(router, ctx.clock), resolver=public_resolver)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client
        assert app.state.bulk_manager.wait(timeout=30)
        assert app.state.refresh_manager.wait(timeout=30)


def test_P046_only_the_named_companies_boards_are_fetched(ctx: AppContext, router: Router) -> None:
    """A fetch for newly watched companies reads just their boards: no other board, no aggregator
    search, and it doesn't count as the scheduled refresh."""
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "greenhouse", "globex", "Globex")
    report = run_refresh(ctx, router, company_ids=[_company_id(ctx, "acme")], maintenance=False)
    assert [(run.source, run.target, run.status) for run in report.runs] == [("greenhouse", "acme", "ok")]
    assert router.count(GH.format("acme")) == 1 and router.count(GH.format("globex")) == 0
    assert _jobs_at(ctx, "Acme") > 0 and _jobs_at(ctx, "Globex") == 0
    with ctx.session_factory() as session:
        assert last_full_refresh(session) is None  # the scheduler still runs its refresh on time


def test_P046_watching_a_company_gets_its_jobs_at_once(ctx: AppContext, web: TestClient) -> None:
    """Watch: the jobs arrive without "Refresh now", and the page says they're on their way."""
    added = web.post("/companies/add", data={"url": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    company_id = _company_id(ctx, "acme")
    assert added.status_code == 204
    assert added.headers["hx-redirect"] == f"/companies?tab=watched&added={company_id}"
    assert web.app.state.refresh_manager.wait(timeout=30)  # type: ignore[attr-defined]
    assert _jobs_at(ctx, "Acme") == 4
    page = web.get(added.headers["hx-redirect"]).text
    assert "Watching Acme. Getting its 4 jobs now; this list updates when that's done" in page
    assert "not fetched yet" not in page and "on the board" not in page
    done = web.get("/refresh/status", headers=HTMX)
    assert done.status_code == STOP_POLLING
    assert json.loads(done.headers["HX-Trigger"]) == {"refresh-finished": {"new": 4}, "companies-changed": ""}
    assert "HX-Trigger" not in web.get("/refresh/status?idle=1", headers=HTMX).headers


def test_P046_a_company_watched_mid_refresh_is_fetched_right_after(ctx: AppContext) -> None:
    """The running refresh planned its boards before the company was watched, so the manager fetches
    it as soon as that refresh ends, once, however often it was asked."""
    manager = RefreshManager(ctx, lambda: make_http(_router(), ctx.clock))
    held = Held()
    manager._refresh = held  # type: ignore[method-assign]
    assert manager.start()
    assert manager.fetch_companies([7, 3]) is False and manager.fetch_companies([3]) is False
    assert manager.pending() == (3, 7)
    held.release.set()
    assert manager.wait(timeout=10)
    assert held.calls == [(), (3, 7)] and manager.pending() == ()
    assert manager.snapshot().fetching == (3, 7)
    assert manager.fetch_companies([]) is True and len(held.calls) == 2  # nothing to fetch


def test_P046_the_page_says_when_the_jobs_wait_for_a_running_refresh(
    ctx: AppContext, web: TestClient
) -> None:
    manager = web.app.state.refresh_manager  # type: ignore[attr-defined]
    held = Held()
    manager._refresh = held
    assert manager.start()
    added = web.post("/companies/add", data={"url": "https://boards.greenhouse.io/acme"}, headers=HTMX)
    company_id = _company_id(ctx, "acme")
    assert added.headers["hx-redirect"] == f"/companies?tab=watched&added={company_id}&queued=1"
    page = web.get(added.headers["hx-redirect"]).text
    assert "A refresh is running, so its 4 jobs will be fetched as soon as it finishes." in page
    assert "(getting 4 from the board&hellip;)" in page
    held.release.set()
    assert manager.wait(timeout=10) and held.calls == [(), (company_id,)]


def test_P046_watching_a_discovered_company_fetches_it_too(ctx: AppContext, web: TestClient) -> None:
    watch(ctx, "greenhouse", "acme", "Acme", watched=False)
    company_id = _company_id(ctx, "acme")
    assert web.post(f"/companies/{company_id}/approve", headers=HTMX).status_code == 204
    assert web.app.state.refresh_manager.wait(timeout=30)  # type: ignore[attr-defined]
    assert _jobs_at(ctx, "Acme") == 4


def test_P046_a_board_whose_jobs_never_came_in_says_so(ctx: AppContext, web: TestClient) -> None:
    """Watched before this fix, or its fetch failed: the count on the board says it isn't fetched."""
    watch(ctx, "greenhouse", "acme", "Acme", meta={"confirmed_job_count": 4})
    page = web.get("/companies").text
    assert "(4 on the board, not fetched yet)" in page


def test_P049_a_finished_bulk_add_updates_the_list_and_fetches_the_jobs(
    ctx: AppContext, web: TestClient, router: Router
) -> None:
    links = "https://boards.greenhouse.io/acme\nhttps://boards.greenhouse.io/globex"
    page = web.get("/companies").text
    assert 'hx-get="/companies/list?tab=watched" hx-trigger="companies-changed from:body"' in page
    web.post("/companies/bulk", data={"links": links}, headers=HTMX)
    assert web.app.state.bulk_manager.wait(timeout=30)  # type: ignore[attr-defined]
    done = web.get("/companies/bulk/status", headers=HTMX)
    assert done.status_code == STOP_POLLING
    assert done.headers["HX-Trigger"] == "companies-changed, refresh-started"
    assert "Done: 2 now watched. Getting their jobs now; the list below updates when they're in." in (
        done.text.replace("&#39;", "'")
    )
    assert web.app.state.refresh_manager.wait(timeout=30)  # type: ignore[attr-defined]
    listed = web.get("/companies/list?tab=watched", headers=HTMX).text
    assert 'id="company-list"' in listed
    assert "Watched (2)" in listed and "<h1>" not in listed  # just the tabs and the table
    assert _jobs_at(ctx, "Acme") == 4  # both fixture boards name their company "Acme", so they merge
    # Each board: one request to confirm it, one for its jobs.
    assert router.count(GH.format("acme")) == 2 and router.count(GH.format("globex")) == 2


def test_P049_a_list_with_nothing_new_triggers_nothing(ctx: AppContext) -> None:
    calls: list[list[int]] = []

    def on_added(ids: object) -> bool:
        calls.append(list(ids))  # type: ignore[call-overload]
        return True

    router = Router().add(GH.format("nope"), fixture_response("greenhouse", "not_found_404"))
    manager = BulkAddManager(ctx, lambda: make_http(router, ctx.clock), public_resolver, on_added=on_added)
    assert manager.start(parse_links("https://boards.greenhouse.io/nope"))
    assert manager.wait(timeout=30)
    assert calls == [] and manager.snapshot().fetch is None


def test_P049_a_bulk_add_survives_a_failed_fetch_request(ctx: AppContext) -> None:
    def on_added(ids: object) -> bool:
        raise RuntimeError("no refresh today")

    manager = BulkAddManager(ctx, lambda: make_http(_router(), ctx.clock), public_resolver, on_added=on_added)
    assert manager.start(parse_links("https://boards.greenhouse.io/acme"))
    assert manager.wait(timeout=30)
    state = manager.snapshot()
    assert state.count("added") == 1 and state.fetch is None and state.error is None


def test_P049_the_header_says_starting_before_any_check_is_planned(web: TestClient) -> None:
    manager = web.app.state.refresh_manager  # type: ignore[attr-defined]
    held = Held()
    manager._refresh = held
    assert manager.start()
    status = web.get("/refresh/status", headers=HTMX).text
    assert "Starting the refresh&hellip;" in status and "0 of 0" not in status
    held.release.set()
    assert manager.wait(timeout=10)


@pytest.mark.parametrize(
    ("path", "shown"),
    [
        ("/companies", "(getting its jobs"),
        ("/search?welcome=1", "Your first refresh is fetching jobs now"),
        ("/sources", "A refresh is running."),
    ],
)
def test_P161_a_refresh_that_ends_while_a_page_is_made(
    ctx: AppContext, web: TestClient, monkeypatch: pytest.MonkeyPatch, path: str, shown: str
) -> None:
    """P-161: the page and its header agree on whether a refresh is running. When only the page said
    so, the header didn't poll, and nothing ever told the page that the refresh had ended."""
    watch(ctx, "greenhouse", "acme", "Acme")
    run_refresh(ctx, _router())
    done = RefreshState(finished_at=ctx.clock.now(), fetching=(_company_id(ctx, "acme"),))
    states = [replace(done, running=True, finished_at=None)]

    def ending(self: RefreshManager) -> RefreshState:
        return states.pop() if states else done

    monkeypatch.setattr(RefreshManager, "snapshot", ending)
    monkeypatch.setattr(RefreshManager, "is_running", lambda self: ending(self).running)
    page = web.get(path).text
    header = page[page.index('id="refresh-status"') :][:300]
    assert shown in page
    assert "every 2s" in header
