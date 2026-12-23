"""`employmentmaxxing restore`, and the offer to restore when the app can't start because its
database is damaged (P-083). Neither needs a database that opens."""

from __future__ import annotations

import sys
from datetime import tzinfo
from pathlib import Path
from typing import Annotated

import typer

from employmentmaxxing.backups import BackupInfo, list_backups
from employmentmaxxing.cli import DataDirOption, app
from employmentmaxxing.clock import Clock, SystemClock, local_timezone
from employmentmaxxing.config import (
    Paths,
    Settings,
    database_url,
    load_settings,
    resolve_data_dir,
    sqlite_file_from_url,
)
from employmentmaxxing.errors import ConfigError, EmploymentMaxxingError
from employmentmaxxing.logging import configure_logging
from employmentmaxxing.recovery import RESTORE_COMMAND, Kept, newest_good_backup, restore_files
from employmentmaxxing.web.timefmt import absolute


class _Folder:
    """A data folder looked at from outside: its settings may be broken and its database damaged."""

    def __init__(self, data_dir: Path | None, clock: Clock | None = None) -> None:
        self.clock = clock or SystemClock()
        self.paths = Paths(resolve_data_dir(data_dir))
        try:
            self.settings = load_settings(self.paths)
        except ConfigError:
            self.settings = Settings()  # a restore puts the backup's settings back
        self.db_file = sqlite_file_from_url(database_url(self.paths))
        if self.paths.data_dir.is_dir():
            configure_logging(self.paths.logs_dir)  # a record in the log file, not in the window

    @property
    def zone(self) -> tzinfo:
        return self.settings.tzinfo() or local_timezone(self.clock)

    def describe(self, backup: BackupInfo) -> str:
        return f"{absolute(backup.created, self.zone)} ({backup.kind_label.lower()})"

    def newest_good(self) -> BackupInfo | None:
        if self.db_file is None:
            return None
        return newest_good_backup(self.paths, self.db_file, self.settings.backup_copy_dir)

    def restore(self, backup: BackupInfo) -> Kept | None:
        if self.db_file is None:
            raise ConfigError("backups need the database to be a file")
        copy_dir = self.settings.backup_copy_dir
        return restore_files(self.paths, self.db_file, backup.path, self.clock.now(), copy_dir=copy_dir)


def _fail(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code=1)


def _put_back(folder: _Folder, backup: BackupInfo) -> None:
    try:
        kept = folder.restore(backup)
    except EmploymentMaxxingError as exc:
        raise _fail(f"Not restored: {exc}. Your data is as it was before.") from exc
    typer.echo(f"Restored the backup from {folder.describe(backup)}.")
    if kept is not None:
        typer.echo(f"What it replaced is kept: {kept.path}")


def can_ask() -> bool:
    """True when somebody can answer in this window (not in a scheduled task)."""
    return sys.stdin is not None and sys.stdin.isatty()


def offer(data_dir: Path | None) -> bool:
    """After "the database is damaged": offer to put the newest good backup back. True if it was."""
    folder = _Folder(data_dir)
    backup = folder.newest_good()
    if backup is None:
        typer.echo("There's no backup that can be put back.", err=True)
        return False
    typer.echo(f"The newest good backup is from {folder.describe(backup)}.", err=True)
    if not can_ask():
        return False
    typer.echo("What you added after that isn't in it. The damaged database is kept in a folder of its own.")
    if not typer.confirm("Put this backup back now?", default=False):
        return False
    _put_back(folder, backup)
    return True


@app.command()
def restore(
    name: Annotated[
        str | None, typer.Argument(help="The backup's file name. Without one: the newest good backup.")
    ] = None,
    show: Annotated[bool, typer.Option("--list", help="Only list the backups there are.")] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask first.")] = False,
    data_dir: DataDirOption = None,
) -> None:
    """Put a backup back, also when the app can't start. Close EmploymentMaxxing first."""
    folder = _Folder(data_dir)
    backups = list_backups(folder.paths.backups_dir)
    if show:
        for backup in backups:
            typer.echo(f"{backup.name}  {folder.describe(backup)}")
        if not backups:
            typer.echo(f"No backups in {folder.paths.backups_dir}.")
        return
    if name is None:
        chosen = folder.newest_good()
        if chosen is None:
            raise _fail(f"There's no backup that can be put back in {folder.paths.backups_dir}.")
    else:
        chosen = next((b for b in backups if b.name == name), None)
        if chosen is None:
            raise _fail(f"There's no backup named {name}. See them with: {RESTORE_COMMAND} --list")
    typer.echo(f"This puts back the backup from {folder.describe(chosen)}: jobs, tracker and settings.")
    typer.echo("Your current data is kept first.")
    if not yes and not typer.confirm("Go on?", default=False):
        raise typer.Exit(code=1)
    _put_back(folder, chosen)
