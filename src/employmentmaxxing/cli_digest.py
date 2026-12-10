"""`employmentmaxxing digest [--send]` (FR-802): preview or send the daily email digest.

Useful with an OS scheduler (Task Scheduler, cron, launchd) when the app isn't left running.
Without `--send` it only shows what would be sent.
"""

from __future__ import annotations

from typing import Annotated

import typer

from employmentmaxxing.cli import DataDirOption, app
from employmentmaxxing.errors import EmploymentMaxxingError
from employmentmaxxing.notify.digest import render_text, run_digest
from employmentmaxxing.runtime import open_context


@app.command()
def digest(
    send: Annotated[bool, typer.Option("--send", help="Send it now (otherwise just show it).")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Show (or with --send, email) today's digest: new jobs from saved searches and due follow-ups."""
    try:
        ctx = open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    try:
        outcome = run_digest(ctx, ctx.clock.now(), send=send)
    finally:
        ctx.close()
    if not send:
        if outcome.digest is None or outcome.digest.empty:
            typer.echo("Nothing new: no digest would be sent.")
        else:
            typer.echo(outcome.detail)
            typer.echo("")
            typer.echo(render_text(outcome.digest, "http://127.0.0.1:8765"))
        return
    messages = {
        "sent": f"Sent: {outcome.detail}.",
        "empty": "Nothing new, so nothing was sent.",
        "not_configured": f"Not sent: {outcome.detail}. See 'Daily email' in the README.",
        "failed": f"Not sent: {outcome.detail}.",
    }
    typer.echo(
        messages.get(outcome.status, outcome.detail), err=outcome.status in ("failed", "not_configured")
    )
    if outcome.status in ("failed", "not_configured"):
        raise typer.Exit(code=1)
