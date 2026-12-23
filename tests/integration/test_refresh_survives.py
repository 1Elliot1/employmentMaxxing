"""One odd answer never stops a refresh (P-057), and a big board doesn't lock the database (P-070)."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import event, select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.ats.greenhouse import GreenhouseConnector
from employmentmaxxing.db.models import Company, Job, Posting, SourceBudget, SourceRun
from employmentmaxxing.domain import NormalizedPosting
from employmentmaxxing.ingest import runs, store
from employmentmaxxing.ingest.cooldown import MAX_COOLDOWN, cooldown_until
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.refresh_manager import RefreshManager
from employmentmaxxing.ingest.store import Ingestor
from employmentmaxxing.maintenance import run_nightly
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import Scheduler, last_full_refresh
from emx_testing import (
    GH,
    FakeTime,
    Router,
    fixture_body,
    fixture_response,
    insert_job,
    make_http,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

WORKABLE = "https://www.workable.com/api/accounts/globex"
SMART = "https://api.smartrecruiters.com/v1/companies/globex/postings"
WORKDAY = "https://globex.wd5.myworkdayjobs.com/wday/cxs/globex/Careers/jobs"
LEVER = "https://api.lever.co/v0/postings/globex"


def _page(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"<!doctype html><h1>Back soon</h1>", request=request)


def _damaged(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"not gzip", request=request)


def _finished_with(ctx: AppContext, report: Any, source: str, status: str) -> SourceRun:
    """Greenhouse still did its work, the odd source has its own row, and the refresh ended normally."""
    assert {run.source: run.status for run in report.runs} == {"greenhouse": "ok", source: status}
    with ctx.session_factory() as session:
        rows = {row.source: row for row in session.scalars(select(SourceRun))}
        assert {name: row.status for name, row in rows.items()} == {"greenhouse": "ok", source: status}
        assert last_full_refresh(session) == ctx.clock.now()
        assert {"greenhouse", source} <= {b.source for b in session.scalars(select(SourceBudget))}
        jobs = session.scalars(select(Job).where(Job.company_name == "Acme")).all()
        assert len(jobs) == 4 and all(job.score is not None for job in jobs)
        return rows[source]


@pytest.mark.parametrize(
    ("ats", "url", "method", "meta"),
    [
        ("workable", WORKABLE, "GET", {}),
        ("smartrecruiters", SMART, "GET", {}),
        ("workday", WORKDAY, "POST", {"tenant": "globex", "wd_host": "wd5", "site": "Careers"}),
    ],
)
def test_AT_SRC_03_a_web_page_instead_of_json_fails_only_that_board(
    ctx: AppContext, ats: str, url: str, method: str, meta: dict[str, str]
) -> None:
    """AT-SRC-03 / P-057: HTTP 200 with a web page is that board's failed run, in plain words."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, ats, "globex", "Globex", meta=meta)
    router = Router().add(GH, fixture_response("greenhouse", "board_basic")).add(url, _page, method=method)
    row = _finished_with(ctx, run_refresh(ctx, router), ats, "failed")
    assert row.error == f"{ats}: response was not valid JSON"


def test_AT_SRC_03_an_error_nobody_planned_for_fails_only_that_board(
    ctx: AppContext, caplog: pytest.LogCaptureFixture
) -> None:
    """AT-SRC-03 / P-057: a damaged compressed answer isn't an app error; it's logged with its details."""
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "lever", "globex", "Globex")
    router = Router().add(GH, fixture_response("greenhouse", "board_basic")).add(LEVER, _damaged)
    with caplog.at_level(logging.ERROR):
        report = run_refresh(ctx, router)
    row = _finished_with(ctx, report, "lever", "failed")
    assert row.error == "unexpected problem (DecodingError); the details are in the log"
    (record,) = [r for r in caplog.records if r.message == "source failed"]
    assert record.exc_info is not None and record.source == "lever"  # type: ignore[attr-defined]


def test_AT_SRC_03_a_huge_retry_after_is_a_rate_limit(ctx: AppContext) -> None:
    """AT-SRC-03 / P-057: "wait 3 million years" pauses the source for a month, not the app for good."""
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "lever", "globex", "Globex")
    huge = status_response(429, headers={"retry-after": "99999999999999"})
    router = Router().add(GH, fixture_response("greenhouse", "board_basic")).add(LEVER, huge)
    _finished_with(ctx, run_refresh(ctx, router), "lever", "rate_limited")
    with ctx.session_factory() as session:
        assert cooldown_until(session, "lever") == ctx.clock.now() + MAX_COOLDOWN


def test_half_an_emoji_in_a_title_is_repaired(ctx: AppContext) -> None:
    """P-057: a title cut in the middle of an emoji can't be stored as it is; the board still is."""
    watch(ctx, "greenhouse", "acme", "Acme")
    body = fixture_body("greenhouse", "board_basic")
    body["jobs"][0].update(title="Copywriter \ud83d", content="<p>Write \ude00 things</p>")
    report = run_refresh(ctx, Router().add(GH, status_response(200, body=body)))
    assert [(run.status, run.new) for run in report.runs] == [("ok", 4)]
    with ctx.session_factory() as session:
        job = session.scalars(
            select(Job).join(Posting, Posting.job_id == Job.id).order_by(Posting.id)
        ).first()
        assert job is not None
        assert (job.title, job.description_text) == ("Copywriter \ufffd", "Write \ufffd things")


def test_an_item_in_an_unexpected_shape_is_skipped(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """P-057: an item that breaks the reader in any way costs that item, not the board."""
    watch(ctx, "greenhouse", "acme", "Acme")
    normalize = GreenhouseConnector.normalize

    def picky(self: GreenhouseConnector, raw: Any, fetched_at: Any) -> NormalizedPosting:
        if raw.data["id"] == fixture_body("greenhouse", "board_basic")["jobs"][0]["id"]:
            raise AttributeError("'str' object has no attribute 'get'")
        return normalize(self, raw, fetched_at)

    monkeypatch.setattr(GreenhouseConnector, "normalize", picky)
    (run,) = run_refresh(ctx, Router().add(GH, fixture_response("greenhouse", "board_basic"))).runs
    assert (run.status, run.new, run.error) == ("partial", 3, "1 item(s) could not be read")


def test_a_board_that_cannot_be_stored_is_a_failed_run(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-057: nothing of a batch that fails halfway is kept, and the other boards go on."""
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "lever", "globex", "Globex")
    ingest = Ingestor.ingest

    def broken(self: Ingestor, source: str, *args: Any, **kwargs: Any) -> Any:
        stats = ingest(self, source, *args, **kwargs)
        if source == "lever":
            raise RuntimeError("boom")
        return stats

    monkeypatch.setattr(Ingestor, "ingest", broken)
    router = (
        Router()
        .add(GH, fixture_response("greenhouse", "board_basic"))
        .add(LEVER, fixture_response("lever", "board_basic"))
    )
    report = run_refresh(ctx, router)
    row = _finished_with(ctx, report, "lever", "failed")
    assert row.error == "unexpected problem (RuntimeError); the details are in the log"
    assert row.fetched > 0 and (row.new, row.http_calls) == (0, 1)
    with ctx.session_factory() as session:
        assert session.scalars(select(Posting).where(Posting.source == "lever")).all() == []
        globex = session.scalars(select(Company).where(Company.name == "Globex")).one()
        assert globex.last_check_status == "failed"


def test_a_run_that_cannot_even_be_recorded_does_not_stop_the_rest(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-057: the row is written at the end instead, with the budgets."""
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "lever", "globex", "Globex")
    from employmentmaxxing.ingest import orchestrator

    def broken(ctx_: AppContext, target: Any, result: Any, *args: Any, **kwargs: Any) -> None:
        if result.source == "lever":
            raise RuntimeError("boom")
        runs.store_run(ctx_, target, result, *args, **kwargs)

    monkeypatch.setattr(orchestrator, "store_run", broken)
    router = (
        Router()
        .add(GH, fixture_response("greenhouse", "board_basic"))
        .add(LEVER, fixture_response("lever", "board_basic"))
    )
    _finished_with(ctx, run_refresh(ctx, router), "lever", "failed")


def test_one_odd_job_page_does_not_stop_the_nightly_check(ctx: AppContext) -> None:
    """P-057 / FR-504: a damaged page or address leaves that job as it is; the others are checked."""
    now = ctx.clock.now()
    urls = {
        "damaged": "https://jobs.example.com/damaged",
        "malformed": "http://[oops/jobs/1",
        "redirected": "https://jobs.example.com/redirected",
        "gone": "https://jobs.example.com/gone",
    }
    with ctx.session_factory() as session:
        ids = {
            name: insert_job(
                session, source="remotive", posted=now, now=now, title=name, url=url, state="saved"
            ).id
            for name, url in urls.items()
        }

    def oddly_redirected(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://[oops"}, request=request)

    router = (
        Router()
        .add(urls["damaged"], _damaged)
        .add(urls["redirected"], oddly_redirected)
        .add(urls["gone"], status_response(404))
    )

    async def nightly() -> None:
        http = make_http(router, ctx.clock, FakeTime())
        try:
            await run_nightly(ctx, http, public_resolver)
        finally:
            await http.aclose()

    asyncio.run(nightly())
    with ctx.session_factory() as session:
        status = {name: session.get(Job, job_id).status for name, job_id in ids.items()}  # type: ignore[union-attr]
    assert status == {"damaged": "open", "malformed": "open", "redirected": "open", "gone": "closed"}


def test_AT_SCHED_01_waits_after_a_refresh_that_stopped_early(
    ctx: AppContext, frozen_clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AT-SCHED-01 / P-057: with a real manager, a refresh that fails isn't started again each minute."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    broken = True

    def http() -> HttpClient:
        if broken:
            raise RuntimeError("boom")
        return make_http(Router(), ctx.clock)

    manager = RefreshManager(ctx, http)
    scheduler = Scheduler(ctx, manager)
    assert scheduler.tick().refresh == "started" and manager.wait(10)
    failed = frozen_clock.now()
    assert manager.failed_at() == failed and manager.snapshot().error is not None
    frozen_clock.advance(timedelta(minutes=1))
    waiting = scheduler.tick()
    assert (waiting.refresh, waiting.next_refresh_at) == ("not_due", failed + timedelta(minutes=15))
    assert manager.fetch_companies([1]) and manager.wait(10)  # a newly watched company: not a full refresh
    assert manager.failed_at() == failed
    frozen_clock.advance(timedelta(minutes=14))
    broken = False
    for connector in ("remoteok", "wwr", "problogger", "superpath", "himalayas", "jobicy", "remotive"):
        _turn_off(ctx, connector)
    assert scheduler.tick().refresh == "started" and manager.wait(10)
    assert manager.failed_at() is None and manager.snapshot().error is None
    frozen_clock.advance(timedelta(minutes=16))
    assert scheduler.tick().next_refresh_at == failed + timedelta(hours=6, minutes=15)


def _turn_off(ctx: AppContext, source: str) -> None:
    from employmentmaxxing.ingest.orchestrator import set_source_enabled

    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, source, False)


# ---------------------------------------------------------------- P-070: a big board's first read


def _big_board(count: int) -> list[NormalizedPosting]:
    roles = ("Engineer", "Designer", "Copywriter", "Analyst", "Recruiter", "Editor", "Counsel", "Nurse")
    teams = ("Atlas", "Birch", "Cobalt", "Delta", "Ember", "Falcon", "Granite", "Harbor")
    return [
        NormalizedPosting(
            source="greenhouse",
            source_job_id=str(i),
            title=f"{teams[i // 8]} {roles[i % 8]}",
            company_name="Acme",
            url=f"https://boards.greenhouse.io/acme/jobs/{i}",
            locations_raw=("New York, NY",),
            description_html=f"<p>Job {i} at Acme.</p>",
            raw={"id": i},
        )
        for i in range(count)
    ]


def test_a_big_board_is_worked_out_before_the_database_is_locked(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-070: every posting is read and parsed before the first write, and the company's jobs are
    loaded once for the batch, not again for each posting."""
    watch(ctx, "greenhouse", "acme", "Acme")
    order: list[str] = []
    derive = store.derive_fields

    def derived(posting: NormalizedPosting) -> Any:
        order.append("derive")
        return derive(posting)

    monkeypatch.setattr(store, "derive_fields", derived)

    def statement(_conn: Any, _cursor: Any, sql: str, *_rest: Any) -> None:
        text = " ".join(sql.split())
        if text.startswith(("INSERT", "UPDATE", "DELETE")):
            order.append("write")
        elif "FROM job WHERE job.company_id IN" in text:
            order.append("load jobs")

    with ctx.session_factory() as session, session.begin():
        company = session.scalars(select(Company)).one()
        event.listen(ctx.engine, "before_cursor_execute", statement)
        stats = Ingestor(session, ctx.clock.now()).ingest("greenhouse", company, _big_board(60))
        event.remove(ctx.engine, "before_cursor_execute", statement)
    assert stats.new_jobs == 60
    assert order.count("derive") == 60 and order.count("load jobs") == 1
    assert "derive" not in order[order.index("write") :]


def test_postings_of_one_batch_match_the_jobs_just_added(ctx: AppContext) -> None:
    """P-070 / FR-407: the list loaded once is kept current, so later postings of the batch still find
    a job that an earlier one added or renamed, whichever company row they come in under."""
    now = ctx.clock.now()

    def one(job_id: str, title: str, company: str = "Globex", **more: Any) -> NormalizedPosting:
        return NormalizedPosting(
            source="remotive",
            source_job_id=job_id,
            title=title,
            company_name=company,
            url=f"https://example.com/{job_id}",
            locations_raw=("Remote - US",),
            **more,
        )

    with ctx.session_factory() as session, session.begin():
        Ingestor(session, now).ingest("remotive", None, [one("a", "Copywriter")])
    with ctx.session_factory() as session, session.begin():
        stats = Ingestor(session, now + timedelta(hours=2)).ingest(
            "remotive",
            None,
            [
                one("b", "Data Engineer"),  # loads Globex's jobs, then adds one
                one("a", "Brand Strategist"),  # renames the stored one
                one("c", "Data Engineer", "Globex Inc."),  # the job b just added
                one("d", "Brand Strategist"),  # the job a was renamed to
                one("e", "Copywriter"),  # nothing is called that any more
            ],
        )
    assert (stats.new_jobs, stats.new_postings, stats.updated_postings) == (2, 4, 1)
    with ctx.session_factory() as session:
        job_of = dict(session.execute(select(Posting.source_job_id, Posting.job_id)).all())
    assert job_of["b"] == job_of["c"] and job_of["a"] == job_of["d"]
    assert len(set(job_of.values())) == 3


def test_others_can_write_while_a_big_board_is_worked_out(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-070: another write (saving a job, say) gets in while the postings are being parsed."""
    watch(ctx, "greenhouse", "acme", "Acme")
    parsing, saved = threading.Event(), threading.Event()
    derive = store.derive_fields

    def slowly(posting: NormalizedPosting) -> Any:
        parsing.set()
        assert saved.wait(10), "the other write was locked out"
        return derive(posting)

    monkeypatch.setattr(store, "derive_fields", slowly)

    def save() -> None:
        assert parsing.wait(10)
        _turn_off(ctx, "remotive")
        saved.set()

    other = threading.Thread(target=save)
    other.start()
    with ctx.session_factory() as session, session.begin():
        company = session.scalars(select(Company)).one()
        stats = Ingestor(session, ctx.clock.now()).ingest("greenhouse", company, _big_board(3))
    other.join(10)
    assert stats.new_jobs == 3 and saved.is_set()
