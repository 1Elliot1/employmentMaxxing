"""Scoring in the running app: overrides + rescore (AT-SCORE-03), nightly aging (AT-SCORE-04),
breakdown rendering (AT-SCORE-05), and scores after a refresh."""

from __future__ import annotations

import asyncio
import html
import re
from datetime import timedelta
from functools import partial

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from employmentmaxxing import cli, cli_ingest
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Job, JobEvent
from employmentmaxxing.maintenance import after_refresh, nightly_due, run_nightly
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_response, insert_job, make_http, run_refresh, watch

runner = CliRunner()
GH = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
ORIGIN = "http://127.0.0.1:8765"


def scores(ctx: AppContext) -> dict[int, int | None]:
    with ctx.session_factory() as session:
        return {job.id: job.score for job in session.scalars(select(Job))}


def test_refresh_scores_what_it_fetched(ctx: AppContext) -> None:
    """FR-505: jobs are scored as soon as a refresh stores them; ATS jobs are verified (V1)."""
    watch(ctx, "greenhouse", "acme", "Acme")
    run_refresh(ctx, Router().add(GH, fixture_response("greenhouse", "board_basic")))
    with ctx.session_factory() as session:
        jobs = list(session.scalars(select(Job)))
        assert jobs and all(job.score is not None for job in jobs)
        assert all("V1" in {line["signal_id"] for line in job.score_breakdown} for job in jobs)


def test_AT_SCORE_03_override_then_rescore(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """AT-SCORE-03: scoring.yaml changes scores after `rescore`; an invalid file -> defaults + banner."""
    watch(ctx, "greenhouse", "acme", "Acme")
    run_refresh(ctx, Router().add(GH, fixture_response("greenhouse", "board_basic")))
    data_dir = str(ctx.paths.data_dir)
    # The command opens the data folder itself: on the test's date, so the board was just read.
    monkeypatch.setattr(cli_ingest, "open_context", partial(open_context, clock=ctx.clock))
    first = runner.invoke(cli.app, ["rescore", "--data-dir", data_dir])
    assert first.exit_code == 0 and "Rescored 4 jobs" in first.output
    baseline = scores(ctx)
    override = ctx.paths.data_dir / "scoring.yaml"
    override.write_text("verification:\n  V1_verified: 30\n", encoding="utf-8")
    second = runner.invoke(cli.app, ["rescore", "--data-dir", data_dir])
    assert second.exit_code == 0
    assert scores(ctx) == {job_id: min((score or 0) + 10, 100) for job_id, score in baseline.items()}
    override.write_text("verification:\n  V1_verified: plenty\n", encoding="utf-8")
    third = runner.invoke(cli.app, ["rescore", "--data-dir", data_dir])
    assert third.exit_code == 0 and "scoring.yaml was ignored" in third.output
    assert scores(ctx) == baseline
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        page = html.unescape(client.get("/search").text)
    assert "Your scoring.yaml has a problem" in page and "verification.V1_verified must be a number" in page


def test_AT_SCORE_04_nightly_rescore_ages_jobs(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SCORE-04: 3 days later F2 -> F3 (5 points, no event) and F4 -> F5 (10 points, an event)."""
    now = frozen_clock.now()
    with ctx.session_factory() as session:
        recent = insert_job(session, source="greenhouse", posted=now - timedelta(days=5), now=now).id
        older = insert_job(
            session, source="greenhouse", posted=now - timedelta(days=28), now=now, title="Editor"
        ).id

    async def nightly() -> None:
        http = make_http(Router(), ctx.clock)
        try:
            await run_nightly(ctx, http)
        finally:
            await http.aclose()

    asyncio.run(nightly())
    assert scores(ctx) == {recent: 80, older: 70}  # 50 + F2 10 + V1 20; 50 + F4 0 + V1 20
    with ctx.session_factory() as session:
        assert not nightly_due(session, frozen_clock.now())
    frozen_clock.advance(timedelta(days=3))
    with ctx.session_factory() as session:
        assert nightly_due(session, frozen_clock.now())
    asyncio.run(nightly())
    assert scores(ctx) == {recent: 75, older: 60}
    with ctx.session_factory() as session:
        events = list(session.scalars(select(JobEvent).where(JobEvent.kind == "score_changed")))
        assert [(e.job_id, e.detail) for e in events] == [(older, {"from": 70, "to": 60})]
        aged = session.get(Job, recent)
        assert aged is not None and "F3" in {line["signal_id"] for line in aged.score_breakdown}


def test_AT_SCORE_05_breakdown_on_card_and_detail(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    """AT-SCORE-05: the card tooltip lists the top 3 signals by size; the job page lists all of them."""
    now = frozen_clock.now()
    with ctx.session_factory() as session:
        job = insert_job(
            session,
            source="greenhouse",
            posted=now - timedelta(days=5),
            now=now,
            salary_origin="parsed",
            repost_count=3,
            description="This is a current vacancy. We intend to fill this position by January 31, 2027. "
            * 6,
        )
        job_id = job.id
    after_refresh(ctx, [job_id])
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        results = html.unescape(client.get("/search", params={"posted_within": "any"}).text)
        detail = html.unescape(client.get(f"/jobs/{job_id}").text)
    card = re.search(rf'<article[^>]*id="job-{job_id}".*?</article>', results, re.S)
    assert card
    chip = re.search(r'<li class="score score--strong" title="([^"]+)"', card.group(0))
    assert chip
    assert chip.group(1) == (
        "Real Job Score 77 (Strong): +20 Live on the employer's own site · -16 Reposted"
        " · +10 Posted 4-7 days ago"
    )
    assert "Score 77 · Strong" in card.group(0)
    for label, evidence in [
        ("Live on the employer's own site", "listed on Greenhouse"),
        ("Reposted", "reposted 3 times"),
        ("Posted 4-7 days ago", "(exact) on Greenhouse"),
        ("Salary disclosed", "70,000-90,000 USD per year (parsed)"),
        ("Says when it will be filled", "intends to fill by 2027-01-31"),
    ]:
        assert label in detail and evidence in detail
    assert "Score 77 · Strong" in detail and "Recent, verified, transparent." in detail
