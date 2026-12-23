"""What a first install runs into (docs/PROBLEMS.md P-171, P-172, P-174; D-120): no refresh before Setup
is saved, saving while a refresh writes, and what a source sent before it asked us to stop."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.maintenance import after_refresh, nightly_due, run_nightly
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import Scheduler, record_full_refresh
from employmentmaxxing.scoring import service
from employmentmaxxing.web.app import create_app
from emx_testing import (
    FakeTime,
    Router,
    fixture_body,
    fixture_response,
    insert_job,
    job_by_posting,
    make_http,
    public_resolver,
    run_refresh,
    status_response,
    watch,
)

ORIGIN = "http://127.0.0.1:8765"
WD_META = {"tenant": "acme", "wd_host": "wd5", "site": "AcmeCareers"}
WD_ROOT = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers"


class Runner:
    """Stands in for the RefreshManager: counts the refreshes it was asked for."""

    def __init__(self) -> None:
        self.starts = 0

    def start(self) -> bool:
        self.starts += 1
        return True

    def is_running(self) -> bool:
        return False

    def failed_at(self) -> None:
        return None


# ---------------------------------------------------------------- P-171: Setup comes first


def test_P171_no_refresh_until_setup_is_saved(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """A new install waits for the wizard, however long that takes; the next tick after it refreshes."""
    runner = Runner()
    scheduler = Scheduler(ctx, runner)
    for _ in range(3):
        assert scheduler.tick().refresh == "setup"
        frozen_clock.advance(timedelta(minutes=10))
    assert runner.starts == 0
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        form = {"profiles": ["copywriting-content"], "sources": ["wwr"], "refresh_interval_hours": "6"}
        saved = client.post("/setup", data=form, headers={"HX-Request": "true", "Origin": ORIGIN})
        assert saved.status_code == 204
    assert scheduler.tick().refresh == "started" and runner.starts == 1


def test_P171_a_profiles_file_or_a_refresh_by_hand_is_enough(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """Someone who skips the wizard: their own profiles file counts, and so does "Refresh now"."""
    runner = Runner()
    with ctx.session_factory() as session, session.begin():
        record_full_refresh(session, frozen_clock.now())
    assert Scheduler(ctx, runner).tick().refresh == "not_due"
    frozen_clock.advance(timedelta(hours=6))
    assert Scheduler(ctx, runner).tick().refresh == "started"


def test_P171_own_profiles_file(ctx: AppContext) -> None:
    """A profiles file put in place by hand (or restored) says what to look for."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    assert Scheduler(ctx, Runner()).tick().refresh == "started"


def test_P171_sources_page_promises_no_refresh_before_setup(ctx: AppContext) -> None:
    """The cards' "Next run" follows the scheduler (P-053)."""
    with TestClient(create_app(ctx, scheduler=True), base_url=ORIGIN) as client:
        before = client.get("/sources").text
        ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
        after = client.get("/sources").text
    assert "When you refresh" in before
    assert "When you refresh" not in after


# ---------------------------------------------------------------- P-172: saving during a refresh


def _seven_jobs(ctx: AppContext) -> set[int]:
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        jobs = [
            insert_job(session, source="lever", posted=now - timedelta(hours=n), now=now, title=f"Writer {n}")
            for n in range(7)
        ]
        ids = {job.id for job in jobs}
        for job in jobs:
            job.score = None
        session.commit()
    return ids


def _write_during_scoring(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch, fail_at: int | None = None
) -> list[int]:
    """Another connection writes, without waiting at all, each time a job's score is worked out."""
    monkeypatch.setattr(service, "STEP", 3)
    real = service.compute_score
    turns: list[int] = []

    def scoring(*args: Any) -> Any:
        if len(turns) == fail_at:
            raise RuntimeError("the computer went to sleep")
        other = sqlite3.connect(ctx.paths.db_path, timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")  # raises "database is locked" if scoring holds it
            other.execute("ROLLBACK")
        finally:
            other.close()
        turns.append(1)
        return real(*args)

    monkeypatch.setattr(service, "compute_score", scoring)
    return turns


def test_P172_scoring_leaves_the_database_free(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """Scoring after a refresh saves a few jobs at a time and works them out with nothing locked."""
    ids = _seven_jobs(ctx)
    turns = _write_during_scoring(ctx, monkeypatch)
    report = after_refresh(ctx, ids)
    assert report.rescored == len(turns) == 7
    with ctx.session_factory() as session:
        assert all(score is not None for score in session.scalars(select(Job.score)))


def test_P172_nightly_scoring_leaves_the_database_free(
    ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The nightly pass too; it counts as done only once every job is scored."""

    async def nightly() -> int:
        http = make_http(Router(), ctx.clock)
        try:
            return (await run_nightly(ctx, http, public_resolver)).rescored
        finally:
            await http.aclose()

    _seven_jobs(ctx)
    broken = _write_during_scoring(ctx, monkeypatch, fail_at=4)
    with pytest.raises(RuntimeError):
        asyncio.run(nightly())
    with ctx.session_factory() as session:
        scored = [score for score in session.scalars(select(Job.score)) if score is not None]
        assert len(broken) == 4 and len(scored) == 3  # the first step is kept
        assert nightly_due(session, ctx.clock.now())
    monkeypatch.undo()
    turns = _write_during_scoring(ctx, monkeypatch)
    assert asyncio.run(nightly()) == len(turns) == 7
    with ctx.session_factory() as session:
        assert not nightly_due(session, ctx.clock.now())


# ---------------------------------------------------------------- P-174: cut short


def test_P174_what_was_read_before_a_rate_limit_is_kept(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """Workday often answers 429 at a job's details. The jobs read before it are stored, the source
    rests, and a job that wasn't reached doesn't count as gone."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    watch(ctx, "workday", "acme/AcmeCareers", "Acme", meta=WD_META)
    first, second = (p["externalPath"] for p in fixture_body("workday", "paged_p2")["jobPostings"])
    good = fixture_response("workday", "job_detail")
    listed = fixture_response("workday", "paged_p2")
    limited = Router().add(f"{WD_ROOT}/jobs", listed, method="POST").add(f"{WD_ROOT}{first}", good)
    limited.add(f"{WD_ROOT}{second}", status_response(429, {"Retry-After": "7200"}))
    (run,) = run_refresh(ctx, limited, FakeTime()).runs
    assert (run.status, run.fetched, run.new) == ("rate_limited", 1, 1)
    job, _ = job_by_posting(ctx, f"acme:{first}")
    assert job.status == "open" and job.score is not None

    frozen_clock.advance(timedelta(hours=3))
    whole = Router().add(f"{WD_ROOT}/jobs", listed, method="POST")
    whole.add(f"{WD_ROOT}{first}", good).add(f"{WD_ROOT}{second}", good)
    assert run_refresh(ctx, whole, FakeTime()).runs[0].new == 1
    for _ in range(3):
        frozen_clock.advance(timedelta(hours=3))
        assert run_refresh(ctx, limited, FakeTime()).runs[0].status == "rate_limited"
    with ctx.session_factory() as session:
        rows = list(session.scalars(select(Posting)))
        assert len(rows) == 2 and all(p.closed_at is None and p.missing_count == 0 for p in rows)
