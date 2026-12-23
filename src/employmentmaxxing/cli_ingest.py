"""CLI commands that fetch jobs: `refresh` (FR-207)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Annotated

import typer

from employmentmaxxing.cli import DataDirOption, app
from employmentmaxxing.config import user_agent
from employmentmaxxing.connectors.registry import connector_ids
from employmentmaxxing.errors import EmploymentMaxxingError
from employmentmaxxing.ingest.orchestrator import Orchestrator
from employmentmaxxing.ingest.runs import RefreshReport
from employmentmaxxing.notify.alerts import run_alerts
from employmentmaxxing.runtime import AppContext, open_context

_ALERTED = {
    "sent": "Alert sent: {}.",
    "empty": "No alert: {}.",
    "limit": "No alert: {}.",
    "not_configured": "Alert not sent: {}. See 'Daily email' in the README.",
    "failed": "Alert not sent: {}.",
}
_NOT_SENT = ("not_configured", "failed")


async def run_refresh(
    ctx: AppContext, sources: list[str] | None, company: str | None, profile: str | None = None
) -> RefreshReport:
    """One refresh with a fresh HTTP client."""
    orchestrator = Orchestrator(ctx)
    try:
        return await orchestrator.refresh(sources=sources, company=company, profile=profile)
    finally:
        await orchestrator.aclose()


@app.command()
def refresh(
    data_dir: DataDirOption = None,
    source: Annotated[
        list[str] | None, typer.Option("--source", help="Only this source (repeatable), e.g. greenhouse.")
    ] = None,
    company: Annotated[
        str | None, typer.Option("--company", help="Only this watched company (slug or name).")
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Only this role profile's searches (its id).")
    ] = None,
    alert: Annotated[
        bool, typer.Option("--alert", help="Then email new Strong matches (for scheduled tasks).")
    ] = False,
) -> None:
    """Fetch new jobs from every enabled source now."""
    unknown = sorted(set(source or []) - set(connector_ids()))
    if unknown:
        typer.echo(f"Unknown source(s): {', '.join(unknown)}. Known: {', '.join(connector_ids())}", err=True)
        raise typer.Exit(code=2)
    try:
        ctx = open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    try:
        report = asyncio.run(run_refresh(ctx, source or None, company, profile))
        alerted = run_alerts(ctx, ctx.clock.now()) if alert else None
    finally:
        ctx.close()
    if not report.runs:
        typer.echo("Nothing to refresh: no watched companies and no searches. Add companies or sources.")
    for run in report.runs:
        line = f"  {run.status.upper():12} {run.source:12} {run.target:30} fetched {run.fetched:4}"
        line += f"  new {run.new:4}"
        typer.echo(line + (f"  ({run.error})" if run.error else ""))
    if report.runs:
        counts = ", ".join(f"{count} {status}" for status, count in sorted(report.by_status().items()))
        typer.echo(f"\nDone: {counts}.")
    if alerted is not None:
        typer.echo(_ALERTED[alerted.status].format(alerted.detail), err=alerted.status in _NOT_SENT)
        if alerted.status in _NOT_SENT:
            raise typer.Exit(code=1)


@app.command()
def demo(
    data_dir: DataDirOption = None,
    remove: Annotated[
        bool, typer.Option("--remove", help="Remove the sample jobs instead (your own data stays).")
    ] = False,
) -> None:
    """Load made-up sample jobs so you can try EmploymentMaxxing offline (or remove them)."""
    from employmentmaxxing.demo import load_demo, remove_demo

    try:
        ctx = open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    try:
        if remove:
            removed = remove_demo(ctx)
            typer.echo(
                f"Removed {removed.jobs} sample jobs, {removed.applications} tracker entries, "
                f"{removed.saved_searches} saved search(es) and {removed.companies} made-up companies."
            )
            return
        summary = load_demo(ctx)
    finally:
        ctx.close()
    if summary.already_loaded:
        typer.echo(f"Sample data is already loaded ({summary.jobs} jobs).")
    else:
        typer.echo(
            f"Loaded {summary.jobs} sample jobs from {summary.sources} sources "
            f"and {summary.companies} made-up companies."
        )


@app.command()
def rescore(data_dir: DataDirOption = None) -> None:
    """Recompute the Real Job Score of every open job (run it after editing scoring.yaml)."""
    from employmentmaxxing.scoring.service import rescore_jobs
    from employmentmaxxing.scoring.weights import load_weights

    try:
        ctx = open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    try:
        weights = load_weights(ctx.paths)
        if weights.error:
            typer.echo(f"scoring.yaml was ignored ({weights.error}); using the default weights.", err=True)
        with ctx.session_factory() as session:
            stale_after = timedelta(days=ctx.settings.stale_after_days)
            stats = rescore_jobs(
                session,
                ctx.clock.now(),
                weights,
                tz=ctx.timezone(),
                stale_after=stale_after,
                in_steps=True,
            )
    finally:
        ctx.close()
    typer.echo(f"Rescored {stats.scored} jobs; {stats.events} moved by 10 points or more.")


@app.command()
def detect(
    url: Annotated[str, typer.Argument(help="A company's website, careers page or job board.")],
) -> None:
    """Find which job board a company uses (Greenhouse, Lever, Workday, ...) and count its jobs."""
    from employmentmaxxing.clock import SystemClock
    from employmentmaxxing.ingest.detect import confirm
    from employmentmaxxing.ingest.detect import detect as run_detect
    from employmentmaxxing.ingest.http import HttpClient

    async def go() -> None:
        async with HttpClient(user_agent=user_agent(None), clock=SystemClock()) as http:
            found = await run_detect(url, http)
            typer.echo(f"ats_type:   {found.ats_type}")
            typer.echo(f"slug:       {found.slug or '-'}")
            typer.echo(f"board_url:  {found.board_url or '-'}")
            typer.echo(f"confidence: {found.confidence}")
            if found.found_on:
                typer.echo(f"found on:   {found.found_on}")
            if found.message:
                typer.echo(found.message)
            if found.supported:
                try:
                    count, name = await confirm(found, http, SystemClock())
                except EmploymentMaxxingError as exc:
                    typer.echo(f"Couldn't confirm the board: {exc}", err=True)
                    raise typer.Exit(code=1) from exc
                typer.echo(f"jobs:       {count}" + (f"  ({name})" if name else ""))

    asyncio.run(go())


@app.command("add-company")
def add_company_command(
    urls: Annotated[
        list[str] | None, typer.Argument(help="One or more company websites, careers pages or job boards.")
    ] = None,
    file: Annotated[
        Path | None, typer.Option("--file", help="A text file with one address per line (# = comment).")
    ] = None,
    data_dir: DataDirOption = None,
) -> None:
    """Detect companies' job boards, confirm them, and watch them (one or many at once)."""
    from employmentmaxxing.bulk_add import add_one, parse_links
    from employmentmaxxing.companies import add_company

    text = "\n".join(urls or [])
    if file is not None:
        try:
            text += "\n" + file.read_text(encoding="utf-8")
        except OSError as exc:
            typer.echo(f"Could not read {file}: {exc.strerror or exc}", err=True)
            raise typer.Exit(code=1) from exc
    parsed = parse_links(text)
    for problem in parsed.problems:
        typer.echo(problem, err=True)
    if not parsed.urls:
        typer.echo("Give at least one website, careers page or job board address (or --file).", err=True)
        raise typer.Exit(code=1)
    try:
        ctx = open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    async def one() -> bool:
        from employmentmaxxing.ingest.http import HttpClient

        async with HttpClient(user_agent=ctx.user_agent, clock=ctx.clock) as http:
            result = await add_company(ctx, parsed.urls[0], http)
        typer.echo(result.message)
        if result.refused:
            typer.echo(f"Its jobs are on {result.detection.board_url}")
        if result.name_warning:
            typer.echo(f"Check this: {result.name_warning}")
        return result.ok

    async def many() -> bool:
        from employmentmaxxing.ingest.http import HttpClient

        counts: dict[str, int] = {}
        async with HttpClient(user_agent=ctx.user_agent, clock=ctx.clock) as http:
            for url in parsed.urls:
                item = await add_one(ctx, url, http)
                counts[item.status] = counts.get(item.status, 0) + 1
                typer.echo(f"  {item.label:18} {url}\n  {'':18} {item.message}")
                if item.warning:
                    typer.echo(f"  {'':18} Check this: {item.warning}")
        typer.echo(
            f"\nDone: {counts.get('added', 0)} now watched, {counts.get('already', 0)} already watched, "
            f"{counts.get('unsupported', 0)} not supported yet, {counts.get('failed', 0)} not added."
        )
        return not (counts.get("failed") or counts.get("unsupported"))

    try:
        ok = asyncio.run(one() if len(parsed.urls) == 1 and file is None else many())
    finally:
        ctx.close()
    if not ok:
        raise typer.Exit(code=1)
