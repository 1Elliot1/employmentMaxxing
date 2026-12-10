"""CLI commands for the tracker: `export applications` and `import applications` (SPEC §6.12, FR-908)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import func, select

from employmentmaxxing.cli import DataDirOption, app
from employmentmaxxing.db.models import Application
from employmentmaxxing.errors import EmploymentMaxxingError, InvalidInput
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.tracker.csv_io import export_csv, import_rows, read_csv, suggest_mapping
from employmentmaxxing.tracker.service import TrackerConfig

export_app = typer.Typer(help="Save your data to a file.", no_args_is_help=True)
import_app = typer.Typer(help="Bring data in from a file.", no_args_is_help=True)
app.add_typer(export_app, name="export")
app.add_typer(import_app, name="import")

PathArgument = Annotated[Path, typer.Argument(help="The CSV file.", dir_okay=False)]


def _open(data_dir: Path | None) -> AppContext:
    try:
        return open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@export_app.command("applications")
def export_applications(path: PathArgument, data_dir: DataDirOption = None) -> None:
    """Write every tracked application (with its history) to a CSV file."""
    ctx = _open(data_dir)
    try:
        with ctx.session_factory() as session:
            text = export_csv(session)
            count = session.scalar(select(func.count()).select_from(Application)) or 0
    finally:
        ctx.close()
    try:
        path.write_bytes(("\ufeff" + text).encode("utf-8"))
    except OSError as exc:
        typer.echo(f"Could not write {path}: {exc.strerror or exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Wrote {count} applications to {path}.")


@import_app.command("applications")
def import_applications(path: PathArgument, data_dir: DataDirOption = None) -> None:
    """Import applications from a CSV file, matching columns by their names.

    Files written by `export applications` import exactly. For other spreadsheets, columns are
    matched by name ("Company", "Position", "Date applied", ...); use the web page's import for
    full control over which column means what."""
    try:
        parsed = read_csv(path.read_bytes())
    except OSError as exc:
        typer.echo(f"Could not read {path}: {exc.strerror or exc}", err=True)
        raise typer.Exit(code=1) from exc
    except InvalidInput as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    mapping = suggest_mapping(parsed.headers)
    if not any(mapping.get(key) is not None for key in ("title", "company", "url")):
        typer.echo(
            "No column looks like a job title, company or link. Use the Import page instead.", err=True
        )
        raise typer.Exit(code=1)
    ctx = _open(data_dir)
    try:
        with ctx.session_factory() as session, session.begin():
            report = import_rows(session, parsed, mapping, ctx.clock.now(), TrackerConfig.from_context(ctx))
    finally:
        ctx.close()
    typer.echo(f"Imported {report.imported} applications ({report.linked} linked to known jobs).")
    if report.duplicates:
        typer.echo(f"Skipped {report.duplicates} already in the tracker.")
    for problem in report.problems:
        typer.echo(f"  Row {problem.row}: {problem.message}", err=True)
    if report.problems:
        typer.echo(
            f"{len(report.problems)} rows were not imported; fix them and import the file again.", err=True
        )
        raise typer.Exit(code=2)
