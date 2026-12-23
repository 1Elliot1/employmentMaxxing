"""Patch round 8 (docs/PROBLEMS.md): refreshes that respect a source that's off, scores for a newly
watched company, saved searches whose profile is gone, Tracker edits, and pages from outside."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from employmentmaxxing.connectors.ats.greenhouse import GreenhouseConnector
from employmentmaxxing.connectors.ats.jsonld import JsonLdConnector
from employmentmaxxing.connectors.base import RawPosting
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.data_admin import SETUP_FORMAT, import_setup
from employmentmaxxing.db.models import Application, Company, Job, Posting, Setting, SourceRun
from employmentmaxxing.errors import InvalidInput
from employmentmaxxing.ingest.detect import detect
from employmentmaxxing.ingest.orchestrator import set_source_enabled
from employmentmaxxing.ingest.refresh_manager import RefreshManager
from employmentmaxxing.maintenance import NIGHTLY_KEY
from employmentmaxxing.notify.digest import build_digest
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved, list_saved, searches_by_profile
from employmentmaxxing.tracker.service import (
    ApplicationInput,
    TrackerConfig,
    create_application,
    input_from_application,
    track_job,
    update_application,
)
from employmentmaxxing.triage import unseen_ids
from emx_testing import (
    GH,
    Router,
    fixture_response,
    insert_job,
    make_http,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
REMOTE_OK = "https://remoteok.com/api"
GLOBEX = "https://boards-api.greenhouse.io/v1/boards/globex/jobs"
LONG = "; ".join(f"Springfield Number {n}, NY" for n in range(22))


# ---------------------------------------------------------------- P-062: boards of a source that's off


def _finds_globex(request: httpx.Request) -> httpx.Response:
    item = {
        "id": "li-1",
        "position": "Copywriter",
        "company": "Globex",
        "url": "https://boards.greenhouse.io/globex/jobs/42",
        "apply_url": "https://boards.greenhouse.io/globex/jobs/42",
        "date": NOW.isoformat(),
        "description": "Write things.",
        "location": "Remote",
    }
    return httpx.Response(200, content=json.dumps([{"legal": "x"}, item]).encode(), request=request)


def _refresh_finding_globex(ctx: AppContext, router: Router) -> list[tuple[str, str]]:
    connectors = {"remoteok": REGISTRY["remoteok"], "greenhouse": GreenhouseConnector}
    report = run_refresh(ctx, router, connectors=connectors)
    with ctx.session_factory() as session:
        company = session.scalars(select(Company).where(Company.ats_slug == "globex")).one()
        assert company.watched  # it's followed either way, and read once the source is back
    return [(run.source, run.status) for run in report.runs]


def test_P062_a_board_found_elsewhere_is_left_alone_while_its_source_is_off(ctx: AppContext) -> None:
    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "greenhouse", False)
    router = Router().add(REMOTE_OK, _finds_globex)
    assert _refresh_finding_globex(ctx, router) == [("remoteok", "ok")]
    assert "boards-api.greenhouse.io" not in router.hosts()


def test_P062_or_while_its_source_asked_us_to_wait(ctx: AppContext) -> None:
    watch(ctx, "greenhouse", "acme", "Acme")
    busy = status_response(429, headers={"retry-after": "18000"})
    run_refresh(ctx, Router().add(GH, busy), connectors={"greenhouse": GreenhouseConnector})
    router = Router().add(REMOTE_OK, _finds_globex)
    assert _refresh_finding_globex(ctx, router) == [("greenhouse", "skipped"), ("remoteok", "ok")]
    assert router.hosts() == {"remoteok.com"}


# ------------------------------------------------- P-073, P-079: a newly watched company's own fetch


def test_P073_a_newly_watched_companys_jobs_are_scored_at_once(ctx: AppContext) -> None:
    """No nightly pass, though: that one also checks saved links on the network."""
    watch(ctx, "greenhouse", "acme", "Acme")
    router = Router().add(GH, fixture_response("greenhouse", "board_basic"))
    manager = RefreshManager(ctx, lambda: make_http(router, ctx.clock))
    assert manager.fetch_companies([1]) and manager.wait(30)
    assert manager.snapshot().error is None
    with ctx.session_factory() as session:
        jobs = session.scalars(select(Job)).all()
        assert len(jobs) == 4 and all(job.score is not None for job in jobs)
        assert session.get(Setting, NIGHTLY_KEY) is None


def test_P079_a_company_fetched_afterwards_doesnt_hide_what_went_wrong(ctx: AppContext) -> None:
    manager = RefreshManager(ctx, lambda: make_http(Router(), ctx.clock))
    release = threading.Event()

    async def refresh(sources: Any, company_ids: tuple[int, ...]) -> None:
        if not company_ids:
            await asyncio.to_thread(release.wait, 10)
            raise RuntimeError("boom")

    manager._refresh = refresh  # type: ignore[method-assign]
    assert manager.start() and manager.fetch_companies([3]) is False
    release.set()
    assert manager.wait(10)
    state = manager.snapshot()
    assert state.fetching == (3,) and state.error is not None and "RuntimeError" in state.error
    release.clear()
    assert manager.fetch_companies([4]) and manager.wait(10)
    assert manager.snapshot().error is None  # a run of its own starts clean


# ---------------------------------------------------------------- P-103: the profile is gone


def _profiles(ctx: AppContext, *ids: str) -> None:
    text = "profiles:\n" + "".join(f"  - id: {i}\n    name: {i}\n    title_any: [{i}]\n" for i in ids)
    ctx.paths.role_profiles_path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("gone", ["deleted", "unreadable"])
def test_P103_a_saved_search_without_its_profile_finds_nothing(ctx: AppContext, gone: str) -> None:
    """It used to match every job, in Triage, the daily email and alerts too."""
    _profiles(ctx, "writer", "editor")
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        for title in ("Writer", "Dentist", "Plumber"):
            insert_job(session, source="greenhouse", posted=now, now=now, title=title)
        saved = create_saved(session, "Mine", "profile=writer", now - timedelta(days=2), notify=True)
        session.commit()
        args: dict[str, Any] = {"now": now, "tz": UTC}

        def found() -> tuple[int, int, bool]:
            profiles = load_profiles(ctx.paths)
            (row,) = list_saved(session, profiles=profiles, **args)
            queue = unseen_ids(session, saved, profiles=profiles, **args)
            return row.new_count, len(queue), row.profile_missing

        assert found() == (1, 1, False)
        if gone == "deleted":
            _profiles(ctx, "editor")
        else:
            ctx.paths.role_profiles_path.write_text("profiles: {oops: 1}\n", encoding="utf-8")
        assert found() == (0, 0, True)
        for job in session.scalars(select(Job)):
            job.score = 95
        digest = build_digest(session, ctx.settings, profiles=load_profiles(ctx.paths), **args)
        assert [section.jobs for section in digest.sections] == [()]


def test_P103_searches_by_profile(ctx: AppContext) -> None:
    with ctx.session_factory() as session:
        create_saved(session, "B", "profile=writer", NOW)
        create_saved(session, "A", "profile=writer&remote=remote", NOW)
        create_saved(session, "No profile", "q=title:writer", NOW)
        session.flush()
        assert searches_by_profile(session) == {"writer": ["A", "B"]}


# ---------------------------------------------------------------- P-107, P-108: Tracker edits


def _edit(ctx: AppContext, app_id: int, **changes: Any) -> Application:
    config = TrackerConfig()
    with ctx.session_factory() as session, session.begin():
        app = session.get(Application, app_id)
        assert app is not None
        data = input_from_application(app, config)
        for name, value in changes.items():
            setattr(data, name, value)
        update_application(session, app, data, NOW + timedelta(hours=1), config)
    with ctx.session_factory() as session:
        app = session.get(Application, app_id)
        assert app is not None
        return app


def test_P107_clearing_applied_on_undoes_a_mistaken_mark_applied(ctx: AppContext) -> None:
    with ctx.session_factory() as session, session.begin():
        data = ApplicationInput(title="Writer", company="Acme", applied_on=date(2026, 12, 8))
        app_id = create_application(session, data, NOW, TrackerConfig()).id
    with pytest.raises(InvalidInput, match="set the status back to Saved") as refused:
        _edit(ctx, app_id, applied_on=None)  # still Applied: say so, don't just keep the date
    assert refused.value.field == "applied_on"
    assert _edit(ctx, app_id, notes="Kept").applied_at is not None
    back = _edit(ctx, app_id, status="saved", applied_on=None)
    assert (back.status, back.applied_at) == ("saved", None)
    again = _edit(ctx, app_id, status="applied")  # an empty date is filled in on the way to Applied
    assert again.applied_at == NOW + timedelta(hours=1)


def test_P107_an_imported_application_without_a_date_can_still_be_edited(ctx: AppContext) -> None:
    with ctx.session_factory() as session, session.begin():
        app = create_application(session, ApplicationInput(title="Writer"), NOW, TrackerConfig())
        app.applied_at, app_id = None, app.id
    assert _edit(ctx, app_id, notes="Called them").notes == "Called them"


def test_P108_a_job_in_many_cities_can_be_edited(ctx: AppContext) -> None:
    """The list of places the app wrote is longer than a person may type, and stays as it is."""
    with ctx.session_factory() as session:
        job = insert_job(session, source="lever", posted=NOW, now=NOW)
        app = track_job(session, job.id, "saved", NOW, TrackerConfig())
        app.snapshot = {**app.snapshot, "location": LONG, "title": "Writer " * 60}
        session.commit()
        app_id = app.id
    assert len(LONG) > 300
    edited = _edit(ctx, app_id, notes="Nice team", title="  " + "Writer " * 60, salary="$90k")
    assert (edited.notes, edited.snapshot["location"]) == ("Nice team", LONG)
    assert edited.snapshot["title"] == "Writer " * 60 and edited.snapshot["salary"] == "$90k"
    assert edited.snapshot["typed"] == ["salary"]  # only what the user changed counts as theirs
    with pytest.raises(InvalidInput, match="Location is too long"):
        _edit(ctx, app_id, location=LONG + "; Shelbyville, NY")
    assert _edit(ctx, app_id, location="Remote").snapshot["location"] == "Remote"
    assert _edit(ctx, app_id, location=None).snapshot["location"] is None


# ---------------------------------------------------------------- pages and files from outside


@pytest.mark.parametrize(
    ("ats", "slug", "meta", "host"),
    [
        ("oracle", "globex", {"host": "192.168.1.1", "site": "CX", "lang": "en"}, "192.168.1.1"),
        ("oracle", "globex", {"host": "router.example", "site": "CX", "lang": "en"}, "router.example"),
        ("workday", "globex", {"tenant": "evil.example/x?", "wd_host": "wd5", "site": "C"}, "evil.example"),
    ],
)
def test_P090_a_setup_file_cant_send_a_refresh_elsewhere(
    ctx: AppContext, ats: str, slug: str, meta: dict[str, str], host: str
) -> None:
    """AT-SEC-04: a company in an imported file names its own server, and the source refuses it."""
    company = {"name": "Globex", "ats_type": ats, "ats_slug": slug, "ats_meta": meta, "watched": True}
    with ctx.session_factory() as session, session.begin():
        import_setup(session, ctx, {"format": SETUP_FORMAT, "version": 1, "companies": [company]})
    router = Router()
    report = run_refresh(ctx, router)
    assert [(run.source, run.status) for run in report.runs] == [(ats, "failed")]
    assert router.requests == []
    with ctx.session_factory() as session:
        error = session.scalars(select(SourceRun.error)).one()
        assert error is not None and f"{host} isn't an address of" in error


def test_P168_absurdly_deep_data_fails_only_that_board(ctx: AppContext) -> None:
    def deep(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"[" * 200_000, request=request)

    watch(ctx, "greenhouse", "acme", "Acme")
    connectors = {"remoteok": REGISTRY["remoteok"], "greenhouse": GreenhouseConnector}
    router = Router().add(REMOTE_OK, deep).add(GH, fixture_response("greenhouse", "board_basic"))
    runs = {run.source: run for run in run_refresh(ctx, router, connectors=connectors).runs}
    assert (runs["remoteok"].status, runs["greenhouse"].status) == ("failed", "ok")
    assert runs["remoteok"].error == "remoteok: response was not valid JSON"


def _page_of(posting: dict[str, Any]) -> RawPosting:
    data = {"@type": "JobPosting", "title": "Writer", "datePosted": "2026-12-01", **posting}
    return RawPosting(data={**data, "_page_url": "https://acme.example/careers/", "_site": "acme.example"})


@pytest.mark.parametrize(
    ("link", "kept"),
    [
        ("/jobs/7", "https://acme.example/jobs/7"),
        ("7.html", "https://acme.example/careers/7.html"),
        ("https://acme.example/jobs/7", "https://acme.example/jobs/7"),
        ("javascript:alert(1)", "https://acme.example/careers/"),
        ("data:text/html,x", "https://acme.example/careers/"),
        ("https://[broken", "https://acme.example/careers/"),
        ("", "https://acme.example/careers/"),
    ],
)
def test_P170_a_careers_pages_own_links(link: str, kept: str) -> None:
    assert JsonLdConnector().normalize(_page_of({"url": link}), NOW).url == kept


def test_P170_a_listing_link_that_isnt_a_web_address_is_never_stored(ctx: AppContext) -> None:
    def feed(request: httpx.Request) -> httpx.Response:
        body = json.loads(_finds_globex(request).content)
        body[1] |= {"url": "javascript:alert(1)", "apply_url": "JAVASCRIPT:alert(1)"}
        return httpx.Response(200, content=json.dumps(body).encode(), request=request)

    run_refresh(ctx, Router().add(REMOTE_OK, feed), connectors={"remoteok": REGISTRY["remoteok"]})
    with ctx.session_factory() as session:
        for posting in session.scalars(select(Posting)):
            assert "script" not in f"{posting.url} {posting.apply_url} {posting.direct_url}".lower()


def test_P127_a_huge_page_doesnt_hold_up_the_rest_of_the_app(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pages are searched for a board on another thread, so everything else keeps answering."""
    from employmentmaxxing.ingest import detect as module

    look = module._look

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.4)
        return look(*args, **kwargs)

    monkeypatch.setattr(module, "_look", slow)
    router = Router().add("https://globex.example/careers", _plain_page)

    async def go() -> int:
        http = make_http(router, ctx.clock)
        task = asyncio.create_task(detect("https://globex.example/careers", http, resolver=public_resolver))
        beats = 0
        while not task.done():
            await asyncio.sleep(0.01)
            beats += 1
        await http.aclose()
        return beats

    assert asyncio.run(go()) >= 10


def _plain_page(request: httpx.Request) -> httpx.Response:
    page = b"<html><title>Globex</title><p>No jobs here.</p></html>"
    return httpx.Response(200, headers={"content-type": "text/html"}, content=page, request=request)
