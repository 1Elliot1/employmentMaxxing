"""`employmentmaxxing find-board`: try the Claude board finder on careers pages (D-094).

Normal detection runs first; Claude is asked only where it finds nothing. It prints each result
and what it cost, and saves no companies, so it doubles as the way to measure the finder on a
list of real careers pages (docs/BOARD_FINDER.md, "Trying it on real pages").
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from employmentmaxxing.cli import DataDirOption, app
from employmentmaxxing.errors import EmploymentMaxxingError


@app.command("find-board")
def find_board_command(
    urls: Annotated[list[str] | None, typer.Argument(help="One or more careers page addresses.")] = None,
    file: Annotated[
        Path | None, typer.Option("--file", help="A text file with one address per line (# = comment).")
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", help="Don't ask before spending money.")] = False,
    steps: Annotated[bool, typer.Option("--steps", help="Also print what Claude did on each page.")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Ask Claude to find the job board behind careers pages where detection finds none (paid)."""
    from employmentmaxxing.agent import manager
    from employmentmaxxing.agent.manager import finder_ready, limits_for, run_once
    from employmentmaxxing.agent.pricing import MODELS, dollars
    from employmentmaxxing.agent.spend import month_spent_micro_usd
    from employmentmaxxing.bulk_add import parse_links
    from employmentmaxxing.companies import check_company
    from employmentmaxxing.ingest.detect import UNKNOWN_HINT
    from employmentmaxxing.ingest.http import HttpClient
    from employmentmaxxing.runtime import open_context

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
        typer.echo("Give at least one careers page address (or --file).", err=True)
        raise typer.Exit(code=1)
    try:
        ctx = open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    try:
        if not finder_ready(ctx):
            typer.echo(
                "The Claude board finder is off or has no API key. Turn it on and save a key in "
                "Settings first (see docs/BOARD_FINDER.md).",
                err=True,
            )
            raise typer.Exit(code=1)
        limits = limits_for(ctx)
        spent = month_spent_micro_usd(ctx)
        typer.echo(
            f"Model: {MODELS.get(ctx.settings.board_finder_model, ctx.settings.board_finder_model)}. "
            f"Limits: {dollars(limits.run_cap_micro_usd)} per company, "
            f"{dollars(limits.month_cap_micro_usd)} a month ({dollars(spent)} spent so far)."
        )
        if not yes and not typer.confirm(
            f"This can spend money on your Anthropic account for up to {len(parsed.urls)} page(s). Go ahead?"
        ):
            raise typer.Exit(code=1)

        async def go() -> dict[str, int]:
            counts = {"detected": 0, "found": 0, "not_found": 0, "skipped": 0, "stopped": 0, "cost": 0}
            async with HttpClient(user_agent=ctx.user_agent, clock=ctx.clock) as http:
                for url in parsed.urls:
                    typer.echo(f"\n{url}")
                    check = await check_company(ctx, url, http)
                    if check.ok:
                        counts["detected"] += 1
                        typer.echo(f"  detected without Claude: {check.message}")
                        continue
                    if check.detection.message != UNKNOWN_HINT:
                        counts["skipped"] += 1
                        typer.echo(f"  skipped: {check.message}")
                        continue
                    result = await run_once(ctx, url, http=http, client_factory=manager.make_client)
                    counts["cost"] += result.usage.cost_micro_usd
                    cost = f"{dollars(result.usage.cost_micro_usd)}, {result.calls} call(s)"
                    if result.board is not None:
                        counts["found"] += 1
                        board = result.board
                        seen = "seen on the company's pages" if board.seen_on_page else "GUESSED: check it"
                        name = board.board_name or "no name given"
                        typer.echo(
                            f"  found: {board.system} {board.detection.board_url} "
                            f"({name}, {board.job_count} jobs; {seen}) [{cost}]"
                        )
                    elif result.outcome == "not_found":
                        counts["not_found"] += 1
                        typer.echo(f"  {result.message} [{cost}]")
                    else:
                        counts["stopped"] += 1
                        typer.echo(f"  {result.message} [{cost}]")
                    if result.evidence:
                        typer.echo(f"  Claude's note: {result.evidence}")
                    if steps:
                        for line in result.steps:
                            typer.echo(f"    - {line}")
                    if result.outcome == "month_cap":
                        typer.echo("\nStopping: this month's limit is reached.")
                        break
            return counts

        counts = asyncio.run(go())
        asked = counts["found"] + counts["not_found"] + counts["stopped"]
        typer.echo(
            f"\nDone: {counts['detected']} detected without Claude, {counts['found']} of {asked} found by "
            f"Claude, {counts['skipped']} skipped. Claude cost {dollars(counts['cost'])} in all."
        )
    finally:
        ctx.close()
