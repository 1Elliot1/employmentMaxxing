"""CSV export and import of applications (FR-908): AT-TRACK-06."""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Application, ApplicationEvent
from employmentmaxxing.errors import InvalidInput
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.tracker.csv_io import (
    FIELD_KEYS,
    ParsedCsv,
    export_csv,
    import_rows,
    parse_method,
    parse_status,
    read_csv,
    suggest_mapping,
)
from employmentmaxxing.tracker.service import TrackerConfig
from employmentmaxxing.web.app import create_app

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
TRICKY_NOTES = (
    'Called Dana, "the hiring lead", twice,\nthen emailed.\r\nCafé ☕ résumé — 履歴書 🚀\n\n- next: portfolio'
)


def _seed(ctx: AppContext) -> None:
    """Applications that exercise every field, odd characters and spreadsheet formulas."""
    rows: list[dict[str, Any]] = [
        {
            "status": "interviewing",
            "applied_at": NOW - timedelta(days=12, microseconds=123456),
            "method": "company_site",
            "resume_version": "v3 (brand-heavy)",
            "cover_letter": True,
            "referral_contact": "Lee, from the meetup",
            "contact_name": "Dana O'Neil",
            "contact_email": "dana@acme.example",
            "salary_expectation": "-5% of the posted max",
            "next_action": "Send thank-you note",
            "next_action_due": date(2026, 12, 11),
            "notes": TRICKY_NOTES,
            "tags": ["dream job", "remote", "ünïcode"],
            "snapshot": {
                "title": "Senior Copywriter, Brand",
                "company": "Acme, Inc.",
                "location": "Remote (US); Brooklyn, NY",
                "url": "https://boards.greenhouse.io/acme/jobs/4012345?gh_src=x&a=1",
                "salary": "$90k\u2013$110k a year",
                "description_text": 'Line one,\nline "two"\n\nThird paragraph.',
                "description_html": '<p>Line one,</p><p>line "two"</p><ul><li>a, b</li></ul>',
                "score_at_apply": 82,
                "best_posted_at_at_apply": (NOW - timedelta(days=14)).isoformat(),
                "discovery_source": "greenhouse",
            },
            "created_at": NOW - timedelta(days=13),
            "updated_at": NOW - timedelta(days=2),
            "events": [
                (None, "saved", NOW - timedelta(days=13), None),
                ("saved", "applied", NOW - timedelta(days=12, microseconds=123456), None),
                ("applied", "screening", NOW - timedelta(days=6), 'Recruiter said: "soon", maybe'),
                ("screening", "interviewing", NOW - timedelta(days=2), '=HYPERLINK("x")'),
            ],
        },
        {
            "status": "saved",
            "applied_at": None,
            "method": None,
            "resume_version": None,
            "cover_letter": False,
            "referral_contact": None,
            "contact_name": None,
            "contact_email": None,
            "salary_expectation": None,
            "next_action": None,
            "next_action_due": None,
            "notes": "",
            "tags": [],
            "snapshot": {
                "title": "=1+2 Writer",
                "company": "@Globex",
                "location": None,
                "url": None,
                "salary": None,
                "description_text": None,
                "description_html": None,
                "score_at_apply": None,
                "best_posted_at_at_apply": None,
                "discovery_source": None,
            },
            "created_at": NOW - timedelta(days=1),
            "updated_at": NOW - timedelta(days=1),
            "events": [(None, "saved", NOW - timedelta(days=1), None)],
        },
        {
            "status": "ghosted",
            "applied_at": NOW - timedelta(days=40),
            "method": "linkedin",
            "resume_version": "+plus version",
            "cover_letter": False,
            "referral_contact": None,
            "contact_name": "Zoë Ångström",
            "contact_email": None,
            "salary_expectation": "65000",
            "next_action": None,
            "next_action_due": None,
            "notes": "'=already quoted",
            "tags": ["linkedin"],
            "snapshot": {
                "title": "Content Writer",
                "company": "Initech",
                "location": "Austin, TX",
                "url": "https://example.com/jobs/1",
                "salary": None,
                "description_text": "Plain text only",
                "description_html": None,
                "score_at_apply": 0,
                "best_posted_at_at_apply": (NOW - timedelta(days=80)).isoformat(),
                "discovery_source": "wwr",
            },
            "created_at": NOW - timedelta(days=40),
            "updated_at": NOW - timedelta(days=10),
            "events": [
                (None, "applied", NOW - timedelta(days=40), None),
                ("applied", "ghosted", NOW - timedelta(days=10), "No reply for 21+ days"),
            ],
        },
    ]
    with ctx.session_factory() as session, session.begin():
        for row in rows:
            events = row.pop("events")
            app = Application(**row)
            session.add(app)
            session.flush()
            for old, new, at, note in events:
                session.add(
                    ApplicationEvent(application_id=app.id, from_status=old, to_status=new, at=at, note=note)
                )


def _dump(ctx: AppContext) -> list[dict[str, Any]]:
    """Every field of every application (ids left out), with its events."""
    columns = [c.key for c in Application.__table__.columns if c.key not in ("id", "job_id")]
    out = []
    with ctx.session_factory() as session:
        for app in session.scalars(select(Application).order_by(Application.id)):
            record = {key: getattr(app, key) for key in columns}
            record["events"] = [
                (e.from_status, e.to_status, e.at, e.note)
                for e in session.scalars(
                    select(ApplicationEvent)
                    .where(ApplicationEvent.application_id == app.id)
                    .order_by(ApplicationEvent.at, ApplicationEvent.id)
                )
            ]
            out.append(record)
    return out


@pytest.fixture
def second_ctx(tmp_path: Path) -> Any:
    other = open_context(tmp_path / "other-data", clock=FrozenClock(NOW + timedelta(days=30)))
    yield other
    other.close()


def test_AT_TRACK_06_round_trip_is_lossless(ctx: AppContext, second_ctx: AppContext) -> None:
    """AT-TRACK-06: export -> import into an empty database gives identical applications, for every
    field, including notes with commas, quotes, newlines and unicode."""
    _seed(ctx)
    with ctx.session_factory() as session:
        text = export_csv(session)
    parsed = read_csv(("\ufeff" + text).encode("utf-8"))
    assert parsed.headers == list(FIELD_KEYS)
    mapping = suggest_mapping(parsed.headers)
    assert mapping == {key: index for index, key in enumerate(FIELD_KEYS)}
    with second_ctx.session_factory() as session, session.begin():
        report = import_rows(
            session, parsed, mapping, second_ctx.clock.now(), TrackerConfig.from_context(second_ctx)
        )
    assert (report.imported, report.duplicates, report.blank, report.problems) == (3, 0, 0, [])
    assert _dump(second_ctx) == _dump(ctx)
    with second_ctx.session_factory() as session:  # and exporting again gives the same file
        assert export_csv(session) == text


def test_AT_TRACK_06_formula_cells_are_neutralised(ctx: AppContext) -> None:
    """Cells a spreadsheet would run as formulas get a leading apostrophe in the file."""
    _seed(ctx)
    with ctx.session_factory() as session:
        rows = list(csv.DictReader(io.StringIO(export_csv(session), newline="")))
    assert rows[1]["title"] == "'=1+2 Writer"
    assert rows[1]["company"] == "'@Globex"
    assert rows[2]["resume_version"] == "'+plus version"
    assert rows[2]["notes"] == "''=already quoted"
    assert rows[0]["salary_expectation"] == "'-5% of the posted max"
    assert rows[0]["notes"] == TRICKY_NOTES  # quoted, not escaped
    assert all(not value.startswith(("=", "+", "-", "@")) for row in rows for value in row.values())


CUSTOM_CSV = (
    "Position;Employer;Date Applied;Stage;Link;Comments;Labels;Applied via;Col X\n"
    "Copywriter;Acme;3/14/2026;Interview;acme.example/jobs/1;"
    '"Nice team; fast";a, b;LinkedIn Easy Apply;Dana\n'
    "Writer;Globex;2026-03-20;phone screen;https://globex.example/j/2;;;Company website;\n"
    ";;;;;;;;\n"
    "Editor;Initech;someday;applied;;;;;\n"
    "Strategist;Umbrella;2026-04-01;hired?;;;;;\n"
    ";;2026-04-02;applied;;;;;Lee\n"
    "Producer;Hooli;2026-04-03;applied;;;;;\n"
)


def test_AT_TRACK_06_custom_mapping_and_invalid_rows_reported(ctx: AppContext) -> None:
    """AT-TRACK-06: a spreadsheet with its own column names imports through a mapping; rows that
    can't be read are reported with the reason, never silently dropped."""
    parsed = read_csv(CUSTOM_CSV.encode("cp1252"))
    mapping = suggest_mapping(parsed.headers)
    assert mapping["title"] == 0 and mapping["company"] == 1 and mapping["applied_at"] == 2
    assert mapping["status"] == 3 and mapping["url"] == 4 and mapping["notes"] == 5
    assert mapping["tags"] == 6 and mapping["method"] == 7 and mapping["contact_name"] is None
    mapping["contact_name"] = 8  # a column only the user knows about
    config = TrackerConfig(tz=UTC)
    with ctx.session_factory() as session, session.begin():
        report = import_rows(session, parsed, mapping, NOW, config)
    assert report.imported == 3
    assert report.blank == 1
    assert [(p.row, p.message) for p in report.problems] == [
        (5, "applied at 'someday' isn't a date"),
        (6, "unknown status 'hired?'"),
        (7, "needs a job title, a company or a link"),
    ]
    with ctx.session_factory() as session:
        apps = list(session.scalars(select(Application).order_by(Application.id)))
        first, second, third = apps
        assert first.snapshot["title"] == "Copywriter"
        assert first.snapshot["url"] == "https://acme.example/jobs/1"
        assert first.status == "interviewing"
        assert first.applied_at == datetime(2026, 3, 14, 12, tzinfo=UTC)
        assert first.notes == "Nice team; fast"
        assert first.tags == ["a", "b"]
        assert first.method == "linkedin"
        assert first.contact_name == "Dana"
        assert second.status == "screening" and second.method == "company_site"
        assert third.snapshot["company"] == "Hooli" and third.status == "applied"
        history = session.scalars(select(ApplicationEvent).where(ApplicationEvent.application_id == first.id))
        assert [(e.from_status, e.to_status, e.at) for e in history] == [
            (None, "interviewing", first.applied_at)
        ]
    with ctx.session_factory() as session, session.begin():  # importing the same file again
        again = import_rows(session, parsed, mapping, NOW, config)
    assert (again.imported, again.duplicates, len(again.problems)) == (0, 3, 3)


def test_read_csv_rejects_bad_files() -> None:
    with pytest.raises(InvalidInput, match="empty"):
        read_csv(b"")
    with pytest.raises(InvalidInput, match="empty"):
        read_csv(b",,\n1,2,3\n")
    with pytest.raises(InvalidInput, match="too big"):
        read_csv(b"x" * (10 * 1024 * 1024 + 1))
    tabbed = read_csv(b"Title\tCompany\nWriter\tAcme\n")
    assert isinstance(tabbed, ParsedCsv)
    assert (tabbed.headers, tabbed.rows) == (["Title", "Company"], [["Writer", "Acme"]])
    excel = read_csv("Job,Note\nCaf\u00e9,\u201cquoted\u201d\n".encode("cp1252"))  # Excel's "CSV" on Windows
    assert excel.rows == [["Caf\u00e9", "\u201cquoted\u201d"]]


def test_status_and_method_words() -> None:
    assert parse_status("Interviewing") == "interviewing"
    assert parse_status("  phone   screen ") == "screening"
    assert parse_status("") is None
    assert parse_method("Company_Site") == "company_site"
    assert parse_method("Referred by a friend") == "referral"
    assert parse_method("E-mail") == "email"
    with pytest.raises(InvalidInput):
        parse_method("fax")


def test_import_web_flow(ctx: AppContext) -> None:
    """Upload -> mapping step (guessed columns) -> report, through the real routes."""
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        assert "Choose a CSV file first" in client.post("/tracker/import", headers=HTMX).text
        bad = client.post("/tracker/import", files={"file": ("x.csv", b"", "text/csv")}, headers=HTMX)
        assert "empty" in bad.text
        step2 = client.post(
            "/tracker/import", files={"file": ("mine.csv", CUSTOM_CSV.encode(), "text/csv")}, headers=HTMX
        )
        assert step2.status_code == 200
        assert "Match the columns in mine.csv" in step2.text
        token = re.search(r'name="token" value="([^"]+)"', step2.text)
        assert token is not None
        assert '<option value="0" selected>Position</option>' in step2.text
        assert list((ctx.paths.data_dir / "imports").glob("*.csv"))
        none_mapped = client.post("/tracker/import/confirm", data={"token": token.group(1)}, headers=HTMX)
        assert "at least one of" in none_mapped.text
        mapping = {"map_title": "0", "map_company": "1", "map_applied_at": "2", "map_status": "3"}
        done = client.post("/tracker/import/confirm", data={"token": token.group(1), **mapping}, headers=HTMX)
        assert "Import finished" in done.text
        assert "<strong>3</strong> applications imported" in done.text
        assert "3 rows couldn't be imported" in done.text
        assert "Applied at &#39;someday&#39; isn&#39;t a date." in done.text
        assert not list((ctx.paths.data_dir / "imports").glob("*.csv"))  # the upload is removed
        expired = client.post("/tracker/import/confirm", data={"token": token.group(1)}, headers=HTMX)
        assert "expired" in expired.text
        bad_token = client.post("/tracker/import/confirm", data={"token": "../../etc"}, headers=HTMX)
        assert "expired" in bad_token.text
        export = client.get("/tracker/export.csv")
        assert export.status_code == 200
        assert export.headers["content-type"].startswith("text/csv")
        assert 'filename="employmentmaxxing-applications-' in export.headers["content-disposition"]
        assert export.content.startswith("\ufeff".encode())
        assert export.content.decode("utf-8-sig").count("\r\n") == 4  # header + 3 rows
