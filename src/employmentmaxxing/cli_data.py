"""Data commands (SPEC section 6.12): `backup`, `export jobs`, `export setup`, `import setup`."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Annotated

import typer

from employmentmaxxing.cli import DataDirOption, app
from employmentmaxxing.cli_tracker import export_app, import_app
from employmentmaxxing.data_admin import create_backup, export_jobs_csv, export_setup, import_setup
from employmentmaxxing.errors import EmploymentMaxxingError, InvalidInput
from employmentmaxxing.runtime import AppContext, open_context

FileArgument = Annotated[Path, typer.Argument(help="The file to write or read.", dir_okay=False)]


def _open(data_dir: Path | None) -> AppContext:
    try:
        return open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _write(path: Path, data: bytes) -> None:
    try:
        path.write_bytes(data)
    except OSError as exc:
        typer.echo(f"Could not write {path}: {exc.strerror or exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def backup(data_dir: DataDirOption = None) -> None:
    """Back up the database and settings (not keys or passwords) into the backups folder."""
    ctx = _open(data_dir)
    try:
        info = create_backup(ctx)
    except (EmploymentMaxxingError, OSError, sqlite3.Error) as exc:
        typer.echo(f"No backup was made: {exc}. The backups you already have are kept.", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        ctx.close()
    typer.echo(f"Backup saved: {info.path}")


@export_app.command("jobs")
def export_jobs(path: FileArgument, data_dir: DataDirOption = None) -> None:
    """Write every job (with links back to each source) to a CSV file."""
    ctx = _open(data_dir)
    try:
        with ctx.session_factory() as session:
            text = export_jobs_csv(session)
    finally:
        ctx.close()
    _write(path, ("\ufeff" + text).encode("utf-8"))
    typer.echo(f"Wrote {path}.")


@export_app.command("setup")
def export_setup_command(path: FileArgument, data_dir: DataDirOption = None) -> None:
    """Write your role profiles, watched companies and saved searches (never keys) to a JSON file."""
    ctx = _open(data_dir)
    try:
        with ctx.session_factory() as session:
            data = export_setup(session, ctx)
    finally:
        ctx.close()
    _write(path, json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))
    typer.echo(f"Wrote {path}.")


@import_app.command("setup")
def import_setup_command(
    path: FileArgument,
    replace_profiles: Annotated[
        bool, typer.Option("--replace-profiles", help="Also replace your role profiles with the file's.")
    ] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Add the companies and saved searches from a setup file (and, if asked, its profiles)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        typer.echo(f"Could not read {path}: {exc.strerror or exc}", err=True)
        raise typer.Exit(code=1) from exc
    except (json.JSONDecodeError, RecursionError) as exc:
        typer.echo(f"{path} isn't a setup export (not JSON).", err=True)
        raise typer.Exit(code=1) from exc
    ctx = _open(data_dir)
    try:
        with ctx.session_factory() as session, session.begin():
            result = import_setup(session, ctx, data, replace_profiles=replace_profiles)
    except (InvalidInput, EmploymentMaxxingError) as exc:
        typer.echo(f"Not imported: {exc}.", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        ctx.close()
    typer.echo(
        f"Imported: {result.companies_added} companies added, {result.companies_updated} now watched, "
        f"{result.searches_added} saved searches added"
        + (", role profiles replaced." if result.profiles_replaced else ".")
    )
