"""Refresh orchestration across sources and the `refresh` CLI (FR-201, FR-202, FR-207)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from employmentmaxxing import cli, cli_ingest
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.connectors.registry import ats_connector_ids, connector_ids, get_connector, tier_of
from employmentmaxxing.db.models import SourceBudget, SourceRun
from employmentmaxxing.errors import NotFound
from employmentmaxxing.ingest.cooldown import cooldown_until
from employmentmaxxing.ingest.orchestrator import RefreshReport, RunResult, set_source_enabled
from employmentmaxxing.runtime import AppContext
from emx_testing import FakeTime, Router, fixture_response, run_refresh, status_response, watch

GH = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
LEVER = "https://api.lever.co/v0/postings/globex"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/initech"


def _three_sources(ctx: AppContext) -> None:
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "lever", "globex", "Globex")
    watch(ctx, "ashby", "initech", "Initech")


def test_AT_SRC_03_one_source_failing_never_stops_the_others(ctx: AppContext) -> None:
    """AT-SRC-03 / FR-202: Lever is down; Greenhouse and Ashby still complete and every run is recorded."""
    _three_sources(ctx)
    router = (
        Router()
        .add(GH, fixture_response("greenhouse", "board_basic"))
        .add(LEVER, status_response(500))
        .add(ASHBY, fixture_response("ashby", "board_basic"))
    )
    report = run_refresh(ctx, router, FakeTime())
    assert {run.source: run.status for run in report.runs} == {
        "greenhouse": "ok",
        "lever": "failed",
        "ashby": "ok",
    }
    assert report.by_status() == {"ok": 2, "failed": 1}
    with ctx.session_factory() as session:
        rows = session.scalars(select(SourceRun)).all()
        assert {(r.source, r.status) for r in rows} == {
            ("greenhouse", "ok"),
            ("lever", "failed"),
            ("ashby", "ok"),
        }
        greenhouse = next(r for r in rows if r.source == "greenhouse")
        assert (greenhouse.fetched, greenhouse.new, greenhouse.http_calls) == (4, 4, 1)
        assert greenhouse.finished_at is not None
        assert {"greenhouse", "lever", "ashby"} <= {b.source for b in session.scalars(select(SourceBudget))}


def test_only_enabled_sources_and_hosts_are_contacted(ctx: AppContext) -> None:
    """A disabled source makes no requests; only the enabled sources' hosts are contacted."""
    _three_sources(ctx)
    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, "lever", False)
        set_source_enabled(session, "lever", False)
    router = (
        Router()
        .add(GH, fixture_response("greenhouse", "board_basic"))
        .add(ASHBY, fixture_response("ashby", "board_basic"))
    )
    report = run_refresh(ctx, router)
    assert {run.source for run in report.runs} == {"greenhouse", "ashby"}
    assert router.hosts() == {"boards-api.greenhouse.io", "api.ashbyhq.com"}
    # Naming a disabled source explicitly still runs it (the CLI's --source).
    router.add(LEVER, fixture_response("lever", "board_basic"))
    assert {run.source for run in run_refresh(ctx, router, sources=["lever"]).runs} == {"lever"}


def test_company_filter_and_unwatched_companies(ctx: AppContext) -> None:
    _three_sources(ctx)
    watch(ctx, "greenhouse", "umbrella", "Umbrella", watched=False)
    router = Router().add(GH, fixture_response("greenhouse", "board_basic"))
    report = run_refresh(ctx, router, company="ACME")
    assert [(run.source, run.target) for run in report.runs] == [("greenhouse", "acme")]


def test_rate_limit_stops_the_rest_of_that_source(ctx: AppContext, frozen_clock: FrozenClock) -> None:
    watch(ctx, "greenhouse", "acme", "Acme")
    watch(ctx, "greenhouse", "globex", "Globex")
    router = (
        Router()
        .add(GH, status_response(429, {"Retry-After": "7200"}))
        .add(
            "https://boards-api.greenhouse.io/v1/boards/globex/jobs",
            fixture_response("greenhouse", "board_basic"),
        )
    )
    report = run_refresh(ctx, router)
    statuses = sorted(run.status for run in report.runs)
    assert "rate_limited" in statuses
    with ctx.session_factory() as session:
        until = cooldown_until(session, "greenhouse")
    assert until == frozen_clock.now() + timedelta(hours=2)


def test_registry_helpers() -> None:
    ats = [
        "greenhouse",
        "lever",
        "ashby",
        "smartrecruiters",
        "workable",
        "workday",
        "oracle",
        "bamboohr",
        "teamtailor",
        "jobvite",
        "jsonld",
    ]
    assert connector_ids()[: len(ats)] == ats
    assert ats_connector_ids() == ats
    assert tier_of("greenhouse") == 1
    assert tier_of("jobspy") == 4
    assert get_connector("lever").id == "lever"
    with pytest.raises(NotFound):
        get_connector("nope")


def test_report_counts() -> None:
    report = RefreshReport(started_at=datetime(2026, 12, 9, tzinfo=UTC))
    report.runs = [RunResult("a", "x", "ok"), RunResult("a", "y", "ok"), RunResult("b", "z", "failed")]
    assert report.by_status() == {"ok": 2, "failed": 1}


runner = CliRunner()


def test_refresh_cli_runs_and_summarizes(ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-207: `employmentmaxxing refresh` prints one line per run and a summary."""
    watch(ctx, "greenhouse", "acme", "Acme")
    router = Router().add(GH, fixture_response("greenhouse", "board_basic"))

    async def fake_run(
        context: AppContext, sources: list[str] | None, company: str | None, profile: str | None = None
    ) -> RefreshReport:
        from employmentmaxxing.ingest.orchestrator import Orchestrator
        from emx_testing import ats_connectors, make_http

        http = make_http(router, context.clock)
        try:
            orchestrator = Orchestrator(context, http, connectors=ats_connectors())
            return await orchestrator.refresh(sources=sources, company=company, profile=profile)
        finally:
            await http.aclose()

    monkeypatch.setattr(cli_ingest, "run_refresh", fake_run)
    result = runner.invoke(cli.app, ["refresh", "--data-dir", str(ctx.paths.data_dir)])
    assert result.exit_code == 0, result.output
    assert "OK" in result.output and "greenhouse" in result.output and "acme" in result.output
    assert "Done: 1 ok." in result.output


def test_refresh_cli_with_nothing_to_do_and_bad_source(data_dir: object) -> None:
    from pathlib import Path

    folder = Path(str(data_dir))
    folder.mkdir(parents=True)
    (folder / "role_profiles.yaml").write_text("profiles: []\n", encoding="utf-8")  # no searches
    result = runner.invoke(cli.app, ["refresh"])
    assert result.exit_code == 0
    assert "no watched companies" in result.output
    bad = runner.invoke(cli.app, ["refresh", "--source", "monster"])
    assert bad.exit_code == 2
    assert "Unknown source" in bad.output


def test_refresh_cli_bad_settings(data_dir: object) -> None:
    from pathlib import Path

    folder = Path(str(data_dir))
    folder.mkdir(parents=True)
    (folder / "config.toml").write_text("theme = 'neon'\n", encoding="utf-8")
    result = runner.invoke(cli.app, ["refresh"])
    assert result.exit_code == 1
    assert "Could not start" in result.output
