"""`employmentmaxxing export applications` / `import applications` (SPEC §6.12, FR-908)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from typer.testing import CliRunner

from employmentmaxxing import cli
from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Application
from employmentmaxxing.runtime import open_context
from employmentmaxxing.tracker.service import ApplicationInput, TrackerConfig, create_application

runner = CliRunner()
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


def _titles(data_dir: Path) -> list[str]:
    ctx = open_context(data_dir, clock=FrozenClock(NOW))
    try:
        with ctx.session_factory() as session:
            return [
                a.snapshot["title"] for a in session.scalars(select(Application).order_by(Application.id))
            ]
    finally:
        ctx.close()


def test_export_then_import_on_the_command_line(tmp_path: Path) -> None:
    source = tmp_path / "source"
    ctx = open_context(source, clock=FrozenClock(NOW))
    with ctx.session_factory() as session, session.begin():
        for title in ("Copywriter", "Content Strategist, Brand"):
            create_application(session, ApplicationInput(title=title, notes='a,\n"b"'), NOW, TrackerConfig())
    ctx.close()
    out = tmp_path / "apps.csv"
    exported = runner.invoke(cli.app, ["export", "applications", str(out), "--data-dir", str(source)])
    assert exported.exit_code == 0, exported.output
    assert "Wrote 2 applications" in exported.output
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    target = tmp_path / "target"
    imported = runner.invoke(cli.app, ["import", "applications", str(out), "--data-dir", str(target)])
    assert imported.exit_code == 0, imported.output
    assert "Imported 2 applications" in imported.output
    assert _titles(target) == ["Copywriter", "Content Strategist, Brand"]
    again = runner.invoke(cli.app, ["import", "applications", str(out), "--data-dir", str(target)])
    assert again.exit_code == 0 and "Skipped 2 already in the tracker" in again.output


def test_import_reports_bad_rows_and_bad_files(tmp_path: Path) -> None:
    data = tmp_path / "data"
    sheet = tmp_path / "sheet.csv"
    sheet.write_text("Company,Position,Stage\nAcme,Writer,Interview\nGlobex,Editor,maybe\n", encoding="utf-8")
    result = runner.invoke(cli.app, ["import", "applications", str(sheet), "--data-dir", str(data)])
    assert result.exit_code == 2
    assert "Imported 1 applications" in result.output
    assert "Row 3: unknown status 'maybe'" in result.output
    assert _titles(data) == ["Writer"]
    missing = runner.invoke(
        cli.app, ["import", "applications", str(tmp_path / "nope.csv"), "--data-dir", str(data)]
    )
    assert missing.exit_code == 1 and "Could not read" in missing.output
    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    blank = runner.invoke(cli.app, ["import", "applications", str(empty), "--data-dir", str(data)])
    assert blank.exit_code == 1 and "empty" in blank.output
    odd = tmp_path / "odd.csv"
    odd.write_text("Foo,Bar\n1,2\n", encoding="utf-8")
    unmatched = runner.invoke(cli.app, ["import", "applications", str(odd), "--data-dir", str(data)])
    assert unmatched.exit_code == 1 and "Use the Import page" in unmatched.output
    folder = tmp_path / "is-a-folder"
    folder.mkdir()
    cannot_write = runner.invoke(
        cli.app, ["export", "applications", str(folder / "x" / "y.csv"), "--data-dir", str(data)]
    )
    assert cannot_write.exit_code == 1 and "Could not write" in cannot_write.output


def test_backup_and_setup_commands(tmp_path: Path) -> None:
    """`backup`, `export jobs`, `export setup` and `import setup` (SPEC section 6.12)."""
    import json

    source = tmp_path / "source"
    ctx = open_context(source, clock=FrozenClock(NOW))
    ctx.paths.role_profiles_path.write_text("version: 1\nprofiles: []\n", encoding="utf-8")
    ctx.close()
    made = runner.invoke(cli.app, ["backup", "--data-dir", str(source)])
    assert made.exit_code == 0 and "Backup saved:" in made.output
    assert len(list((source / "backups").glob("employmentmaxxing-*.zip"))) == 1
    jobs = tmp_path / "jobs.csv"
    assert runner.invoke(cli.app, ["export", "jobs", str(jobs), "--data-dir", str(source)]).exit_code == 0
    assert jobs.read_bytes().startswith(b"\xef\xbb\xbfid,title,company")
    setup = tmp_path / "setup.json"
    assert runner.invoke(cli.app, ["export", "setup", str(setup), "--data-dir", str(source)]).exit_code == 0
    assert json.loads(setup.read_text(encoding="utf-8"))["format"] == "employmentmaxxing-setup"
    target = tmp_path / "target"
    imported = runner.invoke(
        cli.app, ["import", "setup", str(setup), "--replace-profiles", "--data-dir", str(target)]
    )
    assert imported.exit_code == 0 and "role profiles replaced" in imported.output
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    refused = runner.invoke(cli.app, ["import", "setup", str(bad), "--data-dir", str(target)])
    assert refused.exit_code == 1 and "Not imported" in refused.output
    bad.write_text("not json", encoding="utf-8")
    assert runner.invoke(cli.app, ["import", "setup", str(bad), "--data-dir", str(target)]).exit_code == 1
    missing = runner.invoke(
        cli.app, ["import", "setup", str(tmp_path / "none.json"), "--data-dir", str(target)]
    )
    assert missing.exit_code == 1 and "Could not read" in missing.output
    folder = tmp_path / "a-folder"
    folder.mkdir()
    blocked = runner.invoke(
        cli.app, ["export", "jobs", str(folder / "x" / "y.csv"), "--data-dir", str(source)]
    )
    assert blocked.exit_code == 1 and "Could not write" in blocked.output
