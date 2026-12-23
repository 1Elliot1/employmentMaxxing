"""Resume and cover-letter versions (ROADMAP item 8, D-116): the library, the tracker, Insights,
CSV, backups and the migration."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from employmentmaxxing.data_admin import CONFIRM_WORDS, create_backup, delete_all_data, restore_backup
from employmentmaxxing.db.migrate import downgrade_to, upgrade_to_head
from employmentmaxxing.db.models import Application, ApplicationEvent, Document
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.insights import compute_insights
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.tracker.csv_io import export_csv, import_rows, read_csv, suggest_mapping
from employmentmaxxing.tracker.documents import (
    MAX_FILE_BYTES,
    add_document,
    clean_filename,
    delete_document,
    library,
    rename_document,
    sent_with,
    shelf,
)
from employmentmaxxing.tracker.service import (
    ApplicationInput,
    TrackerConfig,
    create_application,
    has_details,
    input_from_form,
    update_application,
)

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
HTMX = {"HX-Request": "true", "Origin": "http://127.0.0.1:8765"}
PDF = b"%PDF-1.7 sample \x00\xff"


def _app(session: Session, **fields: object) -> Application:
    data = ApplicationInput(**{"title": "Writer", "company": "Acme"} | fields)  # type: ignore[arg-type]
    return create_application(session, data, NOW, TrackerConfig())


def _file(session: Session, name: str, kind: str = "resume", days: int = 0) -> Document:
    return add_document(session, kind, name, "resume.pdf", PDF, NOW + timedelta(days=days))


@pytest.fixture
def session(ctx: AppContext) -> Iterator[Session]:
    with ctx.session_factory() as opened:
        yield opened


# ---------------------------------------------------------------- the library


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        ("Jo Park resume.pdf", "Jo Park resume.pdf"),
        ("C:\\Users\\jo\\CV.DOCX", "CV.DOCX"),
        ("../../etc/letter.txt", "letter.txt"),
        ('a"b\r\nc:d.pdf', "abcd.pdf"),
        ("cv\u202efdp.docx", "cvfdp.docx"),  # a character that would show the name backwards
        ("Résumé 2026.v2.pdf", "Résumé 2026.v2.pdf"),
        ("x" * 300 + ".pdf", "x" * 196 + ".pdf"),
    ],
)
def test_file_names_are_cleaned(raw: str, kept: str) -> None:
    assert clean_filename(raw) == kept
    assert len(kept) <= 200


@pytest.mark.parametrize(
    "raw", ["resume", "resume.exe", "resume.pdf.exe", ".pdf", " .pdf", "page.html", "x."]
)
def test_other_kinds_of_files_are_refused(raw: str) -> None:
    with pytest.raises(InvalidInput, match="That kind of file can't be added"):
        clean_filename(raw)


def test_versions_newest_first_with_how_often_they_were_used(session: Session) -> None:
    _file(session, "General")
    _file(session, "  Tech   focus ", days=1)
    _file(session, "Tech focus", kind="cover_letter")  # the two kinds don't mix
    for name in ("tech  FOCUS", "Tech focus", "General", "v3", "V3", "older"):
        _app(session, resume_version=name)
    found = shelf(session, "resume")
    assert [(v.name, v.used) for v in found.versions] == [("Tech focus", 2), ("General", 1)]
    assert [(u.name, u.used) for u in found.unfiled] == [("V3", 2), ("older", 1)]
    assert found.names == ["Tech focus", "General", "V3", "older"]
    [letter] = shelf(session, "cover_letter").versions
    assert (letter.name, letter.used) == ("Tech focus", 0)


@pytest.mark.parametrize(
    ("size", "shown"),
    [(1, "1 KB"), (84_000, "82 KB"), (1_023_000, "999 KB"), (1_024_000, "1.0 MB"), (1_300_000, "1.2 MB")],
)
def test_sizes_read_well(session: Session, size: int, shown: str) -> None:
    add_document(session, "resume", "A", "a.pdf", b"x" * size, NOW)
    assert shelf(session, "resume").versions[0].size_text == shown


def test_a_file_without_a_name_is_called_after_the_file(session: Session) -> None:
    assert add_document(session, "resume", "  ", "Jo Park CV.pdf", PDF, NOW).name == "Jo Park CV"


@pytest.mark.parametrize(
    ("kind", "name", "content", "message"),
    [
        ("resume", "tech  FOCUS", PDF, "You already have a resume called “Tech focus”"),
        ("resume", "x" * 201, PDF, "The name is too long"),
        ("resume", "Empty", b"", "That file is empty"),
        ("resume", "Big", b"x" * (MAX_FILE_BYTES + 1), r"too big \(at most 5 MB\)"),
        ("photo", "Me", PDF, "Choose whether it's a resume or a cover letter"),
    ],
)
def test_what_cant_be_added(session: Session, kind: str, name: str, content: bytes, message: str) -> None:
    _file(session, "Tech focus")
    with pytest.raises(InvalidInput, match=message):
        add_document(session, kind, name, "cv.pdf", content, NOW)
    assert len(session.scalars(select(Document)).all()) == 1


def test_the_biggest_file_that_fits(session: Session) -> None:
    assert add_document(session, "resume", "Big", "cv.pdf", b"x" * MAX_FILE_BYTES, NOW).size == MAX_FILE_BYTES


def test_renaming_reaches_the_applications_that_used_it(session: Session) -> None:
    version = _file(session, "Tech focus")
    _file(session, "General")
    used, other = _app(session, resume_version="tech focus"), _app(session, resume_version="General")
    letter = _app(session, cover_letter_version="Tech focus")
    rename_document(session, version.id, " Security  focus ")
    session.flush()
    assert (version.name, used.resume_version) == ("Security focus", "Security focus")
    assert (other.resume_version, letter.cover_letter_version) == ("General", "Tech focus")
    assert shelf(session, "resume").versions[1].used == 1
    rename_document(session, version.id, "SECURITY focus")  # its own name in other capitals is free
    assert used.resume_version == "SECURITY focus"
    with pytest.raises(InvalidInput, match="You already have a resume called “General”"):
        rename_document(session, version.id, "general")
    with pytest.raises(InvalidInput, match="Give this version a name"):
        rename_document(session, version.id, " ")
    with pytest.raises(NotFound):
        rename_document(session, 999, "x")


def test_renaming_a_cover_letter_leaves_resumes_alone(session: Session) -> None:
    letter = _file(session, "Tech focus", kind="cover_letter")
    app = _app(session, resume_version="Tech focus", cover_letter_version="Tech focus")
    rename_document(session, letter.id, "Warm intro")
    assert (app.resume_version, app.cover_letter_version) == ("Tech focus", "Warm intro")


def test_removing_a_file_keeps_its_name_in_the_tracker(session: Session) -> None:
    version, app = _file(session, "Tech focus"), _app(session, resume_version="Tech focus")
    [before] = sent_with(session, app)
    assert (before.label, before.document_id, before.filename) == ("Resume", version.id, "resume.pdf")
    assert delete_document(session, version.id) == "Tech focus"
    session.flush()
    [after] = sent_with(session, app)
    assert (after.name, after.document_id, after.filename) == ("Tech focus", None, None)
    assert [u.name for u in shelf(session, "resume").unfiled] == ["Tech focus"]


# ---------------------------------------------------------------- the tracker


def test_naming_a_cover_letter_means_one_was_sent(session: Session) -> None:
    app = _app(session, cover_letter_version="Warm intro")
    assert app.cover_letter is True
    plain = _app(session, cover_letter=True)
    assert (plain.cover_letter, plain.cover_letter_version) == (True, None)
    sent = {"status": "applied", "applied_on": "2026-12-09"}
    form = input_from_form({**sent, "cover_letter_version": "", "cover_letter": ""})
    update_application(session, app, form, NOW, TrackerConfig())
    assert (app.cover_letter, app.cover_letter_version) == (False, None)
    with pytest.raises(InvalidInput, match="Cover letter version is too long"):
        _app(session, cover_letter_version="x" * 201)


def test_a_saved_job_with_a_cover_letter_name_isnt_thrown_away(session: Session) -> None:
    """P-100: what the user typed is only removed with Delete."""
    app = _app(session, status="saved")
    assert not has_details(session, app)
    app.cover_letter_version = "Warm intro"
    assert has_details(session, app)


def test_csv_keeps_the_versions(session: Session) -> None:
    _app(session, title="A", resume_version="Tech focus", cover_letter_version="Warm intro")
    _app(session, title="B", cover_letter=True)
    exported = read_csv(export_csv(session).encode("utf-8"))
    mapping = suggest_mapping(exported.headers)
    session.query(ApplicationEvent).delete()
    session.query(Application).delete()
    assert import_rows(session, exported, mapping, NOW, TrackerConfig()).imported == 2
    a, b = session.scalars(select(Application).order_by(Application.id))
    assert (a.resume_version, a.cover_letter, a.cover_letter_version) == ("Tech focus", True, "Warm intro")
    assert (b.cover_letter, b.cover_letter_version) == (True, None)


def test_a_spreadsheet_that_only_names_the_cover_letter(session: Session) -> None:
    parsed = read_csv(b"Job title,Cover letter version\nWriter,Warm intro\nEditor,\n")
    import_rows(session, parsed, suggest_mapping(parsed.headers), NOW, TrackerConfig())
    rows = [(a.cover_letter, a.cover_letter_version) for a in session.scalars(select(Application))]
    assert rows == [(True, "Warm intro"), (False, None)]


def test_api_reads_and_changes_the_versions(client: TestClient) -> None:
    body = {"title": "Writer", "resume_version": "Tech focus", "cover_letter_version": "Warm intro"}
    made = client.post("/api/applications", json=body, headers=HTMX).json()
    assert (made["cover_letter"], made["cover_letter_version"]) == (True, "Warm intro")
    url = f"/api/applications/{made['id']}"
    same = client.patch(url, json={"notes": "x"}, headers=HTMX).json()
    assert (same["cover_letter"], same["cover_letter_version"]) == (True, "Warm intro")
    none = client.patch(url, json={"cover_letter": False}, headers=HTMX).json()
    assert (none["cover_letter"], none["cover_letter_version"]) == (False, None)
    both = {"cover_letter": False, "cover_letter_version": "Short"}
    named = client.patch(url, json=both, headers=HTMX).json()
    assert (named["cover_letter"], named["cover_letter_version"]) == (True, "Short")


# ---------------------------------------------------------------- Insights


def test_reply_rates_by_version(session: Session) -> None:
    _file(session, "Tech focus")
    for status, resume in (
        ("screening", "tech focus"),
        ("applied", "TECH focus"),
        ("rejected", "v3"),
        ("applied", "V3"),
        ("applied", "V3"),
        ("applied", None),
        ("saved", "Tech focus"),  # not sent: doesn't count
    ):
        _app(session, status=status, resume_version=resume)
    found = compute_insights(session, NOW, UTC)
    assert [(r.label, r.n, r.responses) for r in found.by_resume] == [
        ("V3", 3, 1),
        ("Tech focus", 2, 1),
        ("Not recorded", 1, 0),
    ]
    assert (found.sent, found.responses, found.total) == (6, 2, 7)


def test_reply_rates_by_cover_letter(session: Session) -> None:
    for status, letter in (("screening", "Warm intro"), ("applied", "warm INTRO"), ("applied", None)):
        _app(session, status=status, cover_letter_version=letter)
    _app(session, status="offer", cover_letter=True)
    assert {r.label: (r.n, r.responses) for r in compute_insights(session, NOW, UTC).by_cover} == {
        "warm INTRO": (2, 1),
        "No cover letter": (1, 0),
        "Sent, version not recorded": (1, 1),
    }


# ---------------------------------------------------------------- backups and updates


def test_backups_hold_the_files_and_bring_them_back(ctx: AppContext) -> None:
    with ctx.session_factory() as session, session.begin():
        _file(session, "Tech focus")
        _app(session, resume_version="Tech focus")
    backup = create_backup(ctx).path
    with ctx.session_factory() as session, session.begin():
        delete_document(session, library(session)["resume"].versions[0].id)
    restore_backup(ctx, backup.name)
    with ctx.session_factory() as session:
        [version] = session.scalars(select(Document)).all()
        assert (version.name, version.content) == ("Tech focus", PDF)
        assert sent_with(session, session.scalars(select(Application)).one())[0].document_id == version.id
    with zipfile.ZipFile(io.BytesIO(backup.read_bytes())) as archive:
        assert not [n for n in archive.namelist() if n.endswith((".pdf", ".env"))]


def test_delete_all_data_removes_the_files(ctx: AppContext) -> None:
    with ctx.session_factory() as session, session.begin():
        _file(session, "Tech focus")
    delete_all_data(ctx, CONFIRM_WORDS)
    with ctx.session_factory() as session:
        assert session.scalars(select(Document)).all() == []


def test_the_migration_keeps_applications_and_their_history(ctx: AppContext) -> None:
    """Up from 0005 and back down: the applications and what happened to them stay."""
    with ctx.session_factory() as session, session.begin():
        _app(session, resume_version="v3", cover_letter=True)

    def held() -> list[tuple[object, ...]]:
        with ctx.engine.connect() as con:
            rows = con.execute(
                text(
                    "SELECT a.resume_version, a.cover_letter, e.to_status FROM application a "
                    "JOIN application_event e ON e.application_id = a.id"
                )
            )
            return [tuple(row) for row in rows]

    before = held()
    assert before == [("v3", 1, "applied")]
    ctx.engine.dispose()
    downgrade_to(ctx.db_url, "0005")
    assert held() == before
    ctx.engine.dispose()
    upgrade_to_head(ctx.db_url)
    assert held() == before


# ---------------------------------------------------------------- pages


def _upload(client: TestClient, name: str, filename: str = "cv.pdf", kind: str = "resume", body: bytes = PDF):  # type: ignore[no-untyped-def]
    return client.post(
        "/tracker/files",
        data={"kind": kind, "name": name},
        files={"file": (filename, body, "application/pdf")},
        headers=HTMX,
    )


def test_add_open_rename_and_remove_a_file(client: TestClient, ctx: AppContext) -> None:
    empty = client.get("/tracker/files").text
    assert '<a href="#add-file">Add a version</a>' in empty
    assert empty.count("No files yet.") == 2 and '<a class="button-link" href="/tracker/files">' in (
        client.get("/tracker").text
    )
    added = _upload(client, "Tech <b>focus</b>", "Résumé final.pdf")
    assert (added.status_code, added.headers["HX-Redirect"]) == (204, "/tracker/files?added=1#files-notice")
    page = client.get("/tracker/files?added=1").text
    assert "Added “Tech &lt;b&gt;focus&lt;/b&gt;”." in page and "<b>focus</b>" not in page
    assert "Not used yet" in page and "(1 KB, added Dec 9, 2026)" in page

    got = client.get("/tracker/files/1/download")
    assert got.content == PDF
    assert got.headers["content-type"] == "application/octet-stream"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["content-disposition"] == (
        "attachment; filename=\"R_sum_ final.pdf\"; filename*=UTF-8''R%C3%A9sum%C3%A9%20final.pdf"
    )

    renamed = client.post("/tracker/files/1", data={"name": "Tech"}, headers=HTMX)
    assert renamed.headers["HX-Redirect"] == "/tracker/files?saved=1#files-notice"
    assert "Renamed to “Tech”." in client.get("/tracker/files?saved=1").text
    refused = client.post("/tracker/files/1", data={"name": " "}, headers=HTMX)
    assert refused.status_code == 200 and "Give this version a name." in refused.text
    assert '<details id="rename-file-1" class="edit-contact" open>' in refused.text

    removed = client.post("/tracker/files/1/delete", headers=HTMX)
    assert removed.headers["HX-Redirect"] == "/tracker/files?removed=1#files-notice"
    assert "Removed." in client.get("/tracker/files?removed=1").text
    for gone in (
        client.get("/tracker/files/1/download"),
        client.post("/tracker/files/1", data={"name": "x"}, headers=HTMX),
        client.post("/tracker/files/1/delete", headers=HTMX),
    ):
        assert (gone.status_code, gone.text) == (404, "That file is no longer here.")
    assert "files-notice" not in client.get("/tracker/files?added=1").text


def test_a_refused_file_keeps_what_was_typed(client: TestClient) -> None:
    refused = _upload(client, "Portfolio", "site.html", kind="cover_letter")
    assert refused.status_code == 200
    assert "That kind of file can&#39;t be added." in refused.text
    assert "Then choose the file again." in refused.text
    assert 'value="Portfolio"' in refused.text and '<option value="cover_letter" selected>' in refused.text
    missing = client.post("/tracker/files", data={"kind": "resume", "name": "x"}, headers=HTMX)
    assert "Choose a file first." in missing.text
    big = _upload(client, "Big", body=b"x" * (MAX_FILE_BYTES + 1))
    assert "That file is too big (at most 5 MB)." in big.text
    assert client.get("/tracker/files").text.count("No files yet.") == 2


def test_another_site_cant_add_or_remove_files(client: TestClient) -> None:
    _upload(client, "Tech focus")
    assert client.post("/tracker/files", data={"name": "x"}).status_code == 403
    assert client.post("/tracker/files/1/delete").status_code == 403
    assert "Tech focus" in client.get("/tracker/files").text


def test_the_tracker_suggests_and_links_the_versions(client: TestClient, ctx: AppContext) -> None:
    _upload(client, "Tech focus")
    _upload(client, "Warm intro", "letter.docx", kind="cover_letter")
    new = client.get("/tracker/new").text
    assert '<datalist id="resume-versions"><option value="Tech focus"></option></datalist>' in new
    assert '<datalist id="cover-versions"><option value="Warm intro"></option></datalist>' in new
    form = {"status": "applied", "title": "Writer", "resume_version": "tech focus"}
    made = client.post("/tracker/new", data=form | {"cover_letter_version": "R&D letter"}, headers=HTMX)
    page = client.get(made.headers["HX-Redirect"]).text
    assert '<li>Resume: <a href="/tracker/files/1/download" download>tech focus</a>' in page
    assert (
        '(no file kept)</span> <a href="/tracker/files?kind=cover_letter&amp;name=R%26D%20letter#add-file">'
        in page
    )
    assert 'name="cover_letter" value="1" checked' in page
    library_page = client.get("/tracker/files?kind=cover_letter&name=R%26D%20letter").text
    assert "Used for 1 application<" in library_page
    assert (
        'value="R&amp;D letter"' in library_page and '<option value="cover_letter" selected>' in library_page
    )
    assert "<li>R&amp;D letter " in library_page
    problem = client.post("/tracker/new", data={"status": "applied"}, headers=HTMX).text
    assert "That wasn't added" in problem and '<option value="Tech focus">' in problem
    insights = client.get("/insights").text
    assert 'id="by-resume-table"' in insights and 'id="by-cover-table"' in insights
    assert 'data-key="name:tech focus"' in insights


def test_an_application_without_versions_says_nothing(client: TestClient, ctx: AppContext) -> None:
    with ctx.session_factory() as session, session.begin():
        app_id = _app(session).id
    assert 'class="sent-files"' not in client.get(f"/tracker/{app_id}").text
