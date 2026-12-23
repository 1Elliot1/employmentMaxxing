"""CSV export and import of applications (FR-908, AT-TRACK-06).

- **Export** writes every field, the snapshot and the status history (as JSON), so export and
  then import into an empty database gives back identical applications.
- **Import** takes any spreadsheet saved as CSV. The user maps its columns to fields (we suggest
  a mapping from the headers). Rows that can't be read are listed with the reason; nothing is
  dropped silently. A row that matches an application already in the tracker is skipped.
- Cells a spreadsheet would run as a formula (starting `=`, `+`, `-`, `@`) are written with a
  leading apostrophe and read back without it, so opening an export in Excel is safe.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, ApplicationEvent, Job
from employmentmaxxing.errors import InvalidInput
from employmentmaxxing.scoring.disclosure import parse_date
from employmentmaxxing.sources_meta import source_id_for
from employmentmaxxing.tracker.service import (
    TrackerConfig,
    blank,
    check_text,
    clean_tags,
    find_job_by_url,
)
from employmentmaxxing.tracker.snapshots import SNAPSHOT_KEYS, empty_snapshot, snapshot_job
from employmentmaxxing.tracker.statuses import METHODS, STATUSES

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_FORMULA = re.compile(r"^'*[=+\-@\t\r]")
_ESCAPED = re.compile(r"^'+[=+\-@\t\r]")


@dataclass(frozen=True)
class FieldSpec:
    """One importable/exportable field: its column name, a label, and header synonyms."""

    key: str
    label: str
    synonyms: tuple[str, ...] = ()


FIELDS = (
    FieldSpec("status", "Status", ("stage", "state", "application status")),
    FieldSpec("title", "Job title", ("job title", "position", "role", "job", "job name")),
    FieldSpec("company", "Company", ("company name", "employer", "organization", "organisation")),
    FieldSpec("location", "Location", ("city", "where")),
    FieldSpec("url", "Link", ("link", "job link", "job url", "posting", "posting url", "listing")),
    FieldSpec("salary", "Posted pay", ("pay", "salary", "salary range", "compensation")),
    FieldSpec("applied_at", "Applied", ("date applied", "applied on", "application date", "applied date")),
    FieldSpec("method", "How you applied", ("applied via", "channel", "how applied", "apply method")),
    FieldSpec("resume_version", "Resume version", ("resume", "cv", "cv version")),
    FieldSpec("cover_letter", "Cover letter", ("cover letter sent",)),
    FieldSpec("cover_letter_version", "Cover letter version", ("cover letter name",)),
    FieldSpec("referral_contact", "Referral", ("referral", "referred by", "referrer")),
    FieldSpec("contact_name", "Contact", ("contact", "recruiter", "hiring manager", "contact person")),
    FieldSpec("contact_email", "Contact email", ("email", "recruiter email")),
    FieldSpec("salary_expectation", "Salary expectation", ("expected salary", "desired salary")),
    FieldSpec("next_action", "Next action", ("next step", "to do", "todo")),
    FieldSpec("next_action_due", "Next action due", ("follow up", "follow-up", "follow up date", "due date")),
    FieldSpec("notes", "Notes", ("note", "comments", "comment")),
    FieldSpec("tags", "Tags", ("labels", "tag")),
    FieldSpec("score_at_apply", "Score when applied", ("score",)),
    FieldSpec(
        "best_posted_at_at_apply", "Posted date when applied", ("posted", "posted date", "date posted")
    ),
    FieldSpec("discovery_source", "Found on", ("source", "found via", "where found")),
    FieldSpec("description_text", "Description", ("job description",)),
    FieldSpec("description_html", "Description (HTML)", ()),
    FieldSpec("created_at", "Added", ("created", "date added")),
    FieldSpec("updated_at", "Last change", ("updated", "modified")),
    FieldSpec("events", "Status history (JSON)", ("history",)),
)
FIELD_KEYS = tuple(f.key for f in FIELDS)
_STATUS_WORDS = {
    "wishlist": "saved",
    "bookmarked": "saved",
    "interested": "saved",
    "to apply": "saved",
    "submitted": "applied",
    "applied": "applied",
    "phone screen": "screening",
    "screen": "screening",
    "interview": "interviewing",
    "interviews": "interviewing",
    "offered": "offer",
    "offer received": "offer",
    "hired": "accepted",
    "declined": "rejected",
    "rejection": "rejected",
    "no response": "ghosted",
    "no reply": "ghosted",
    "withdrew": "withdrawn",
}
_METHOD_HINTS = (
    ("linkedin", "linkedin"),
    ("indeed", "indeed"),
    ("referr", "referral"),
    ("recruit", "recruiter"),
    ("e-mail", "email"),
    ("email", "email"),
    ("company", "company_site"),
    ("website", "company_site"),
    ("career", "company_site"),
    ("other", "other"),
)


def _escape(value: str) -> str:
    return "'" + value if _FORMULA.match(value) else value


def _unescape(value: str) -> str:
    return value[1:] if _ESCAPED.match(value) else value


def _iso(value: datetime | None) -> str:
    return value.astimezone(UTC).isoformat() if value is not None else ""


def _row_for(app: Application, events: list[ApplicationEvent]) -> list[str]:
    snap = {**empty_snapshot(), **(app.snapshot or {})}
    values: dict[str, Any] = {key: snap.get(key) for key in SNAPSHOT_KEYS}
    values.update(
        status=app.status,
        applied_at=_iso(app.applied_at),
        method=app.method,
        resume_version=app.resume_version,
        cover_letter="yes" if app.cover_letter else "no",
        cover_letter_version=app.cover_letter_version,
        referral_contact=app.referral_contact,
        contact_name=app.contact_name,
        contact_email=app.contact_email,
        salary_expectation=app.salary_expectation,
        next_action=app.next_action,
        next_action_due=app.next_action_due.isoformat() if app.next_action_due else "",
        notes=app.notes,
        tags=", ".join(app.tags or []),
        created_at=_iso(app.created_at),
        updated_at=_iso(app.updated_at),
        events=json.dumps(
            [{"from": e.from_status, "to": e.to_status, "at": _iso(e.at), "note": e.note} for e in events],
            ensure_ascii=False,
        ),
    )
    return [_escape("" if values.get(key) is None else str(values[key])) for key in FIELD_KEYS]


def export_csv(session: Session) -> str:
    """Every application as CSV text (UTF-8; the caller adds a byte-order mark for Excel)."""
    events: dict[int, list[ApplicationEvent]] = {}
    for event in session.scalars(select(ApplicationEvent).order_by(ApplicationEvent.at, ApplicationEvent.id)):
        events.setdefault(event.application_id, []).append(event)
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(FIELD_KEYS)
    for app in session.scalars(select(Application).order_by(Application.id)):
        writer.writerow(_row_for(app, events.get(app.id, [])))
    return out.getvalue()


@dataclass
class ParsedCsv:
    """An uploaded spreadsheet: header names and data rows (all text)."""

    headers: list[str]
    rows: list[list[str]]

    def preview(self, limit: int = 3) -> list[list[str]]:
        """The first few rows, for the mapping step."""
        return self.rows[:limit]


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise InvalidInput("That file isn't a text CSV file.", "file")


def read_csv(data: bytes) -> ParsedCsv:
    """Parse an uploaded CSV (comma, semicolon or tab separated). Raises InvalidInput."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise InvalidInput("That file is too big (the limit is 10 MB).", "file")
    text = _decode(data)
    first_line = text.split("\n", 1)[0]
    delimiter = max((",", ";", "\t"), key=first_line.count)
    csv.field_size_limit(MAX_UPLOAD_BYTES)
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    except csv.Error as exc:
        raise InvalidInput(f"That file couldn't be read as CSV ({exc}).", "file") from None
    if not rows or not any(cell.strip() for cell in rows[0]):
        raise InvalidInput("That file is empty, or its first row has no column names.", "file")
    headers = [h.strip() for h in rows[0]]
    return ParsedCsv(headers=headers, rows=rows[1:])


def _norm(header: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_\-/]+", " ", header.lower())).strip()


def suggest_mapping(headers: list[str]) -> dict[str, int | None]:
    """Field → column index, guessed from the headers (exact names, labels, common synonyms)."""
    names = [_norm(h) for h in headers]
    used: set[int] = set()
    mapping: dict[str, int | None] = {}
    for spec in FIELDS:
        wanted = [_norm(spec.key), _norm(spec.label), *(_norm(s) for s in spec.synonyms)]
        mapping[spec.key] = None
        for candidate in wanted:
            index = next((i for i, n in enumerate(names) if n == candidate and i not in used), None)
            if index is not None:
                mapping[spec.key] = index
                used.add(index)
                break
    return mapping


def parse_status(text: str | None) -> str | None:
    """A status from a spreadsheet cell ("Interview" → interviewing). Raises InvalidInput."""
    value = blank(text)
    if value is None:
        return None
    word = _norm(value)
    if word in STATUSES:
        return word
    if word in _STATUS_WORDS:
        return _STATUS_WORDS[word]
    raise InvalidInput(f"unknown status {value!r}", "status")


def parse_method(text: str | None) -> str | None:
    """An apply method from a cell ("LinkedIn Easy Apply" → linkedin). Raises InvalidInput."""
    value = blank(text)
    if value is None:
        return None
    word = _norm(value).replace(" ", "_")
    if word in METHODS:
        return word
    lowered = value.lower()
    for hint, method in _METHOD_HINTS:
        if hint in lowered:
            return method
    raise InvalidInput(f"unknown way of applying {value!r}", "method")


def parse_moment(text: str | None, config: TrackerConfig, name: str) -> datetime | None:
    """A date or date-time cell as UTC. A bare date means noon that day in the user's zone."""
    value = blank(text)
    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        day = parse_date(value)
        if day is None:
            raise InvalidInput(f"{name.replace('_', ' ')} {value!r} isn't a date", name) from None
        return config.local_noon(day)
    if moment.tzinfo is None:
        if len(value) <= 10:  # a plain yyyy-mm-dd
            return config.local_noon(moment.date())
        moment = moment.replace(tzinfo=config.tz)
    return moment.astimezone(UTC)


def parse_day_cell(text: str | None, name: str) -> date | None:
    """A date cell (several formats). Raises InvalidInput."""
    value = blank(text)
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        day = parse_date(value)
        if day is None:
            raise InvalidInput(f"{name.replace('_', ' ')} {value!r} isn't a date", name) from None
        return day


def parse_bool(text: str | None) -> bool:
    """yes/no, true/false, 1/0, y/n, x; blank is no. Raises InvalidInput."""
    value = (blank(text) or "").lower()
    if value in ("", "no", "n", "false", "0"):
        return False
    if value in ("yes", "y", "true", "1", "x"):
        return True
    raise InvalidInput(f"cover letter {text!r} should be yes or no", "cover_letter")


def parse_score(text: str | None) -> int | None:
    """A 0-100 score. Raises InvalidInput."""
    value = blank(text)
    if value is None:
        return None
    if not re.fullmatch(r"\d{1,3}", value) or int(value) > 100:
        raise InvalidInput(f"score {value!r} should be a whole number from 0 to 100", "score_at_apply")
    return int(value)


def parse_events(
    text: str | None, config: TrackerConfig
) -> list[tuple[str | None, str, datetime, str | None]]:
    """The status history column written by export. Raises InvalidInput."""
    value = blank(text)
    if value is None:
        return []
    try:
        items = json.loads(value)
    except (json.JSONDecodeError, RecursionError):
        raise InvalidInput("status history isn't valid JSON", "events") from None
    if not isinstance(items, list):
        raise InvalidInput("status history should be a list", "events")
    events = []
    for item in items:
        if not isinstance(item, dict) or item.get("to") not in STATUSES:
            raise InvalidInput("status history has an entry without a known status", "events")
        old = item.get("from")
        if old is not None and old not in STATUSES:
            raise InvalidInput(f"status history has an unknown status {old!r}", "events")
        at = parse_moment(str(item.get("at") or ""), config, "events")
        if at is None:
            raise InvalidInput("status history has an entry without a time", "events")
        note = item.get("note")
        events.append((old, str(item["to"]), at, str(note) if note is not None else None))
    return events


@dataclass
class RowProblem:
    """A row that wasn't imported, and why. `row` is the spreadsheet row number (header = 1)."""

    row: int
    message: str


@dataclass
class ImportReport:
    """What an import did."""

    imported: int = 0
    linked: int = 0
    duplicates: int = 0
    blank: int = 0
    problems: list[RowProblem] = field(default_factory=list)


def _cells(row: list[str], mapping: dict[str, int | None]) -> dict[str, str | None]:
    values: dict[str, str | None] = {}
    for key, index in mapping.items():
        if index is None or index >= len(row):
            values[key] = None
        else:
            values[key] = _unescape(row[index])
    return values


def _fix_url(value: str | None) -> str | None:
    value = blank(value)
    if (
        value
        and not re.match(r"(?i)https?://", value)
        and re.match(r"(?i)[a-z0-9-]+(\.[a-z0-9-]+)+(/|$)", value)
    ):
        return "https://" + value
    return value


def _dedupe_key(snapshot: dict[str, Any], applied_at: datetime | None) -> tuple[str, str, str, str]:
    return (
        (snapshot.get("title") or "").strip().lower(),
        (snapshot.get("company") or "").strip().lower(),
        (snapshot.get("url") or "").strip(),
        applied_at.date().isoformat() if applied_at else "",
    )


def _build(
    session: Session, cells: dict[str, str | None], now: datetime, config: TrackerConfig
) -> tuple[Application, list[tuple[str | None, str, datetime, str | None]], bool]:
    """One row → an unsaved Application and its history. Raises InvalidInput."""
    snapshot = empty_snapshot()
    for key in ("title", "company", "location", "salary"):
        snapshot[key] = check_text(key, cells.get(key))
    snapshot["url"] = check_text("url", _fix_url(cells.get("url")))
    if not any(snapshot[k] for k in ("title", "company", "url")):
        raise InvalidInput("needs a job title, a company or a link", "title")
    snapshot["description_text"] = blank(cells.get("description_text"))
    snapshot["description_html"] = blank(cells.get("description_html"))
    snapshot["score_at_apply"] = parse_score(cells.get("score_at_apply"))
    posted = parse_moment(cells.get("best_posted_at_at_apply"), config, "best_posted_at_at_apply")
    snapshot["best_posted_at_at_apply"] = posted.isoformat() if posted else None
    found_on = blank(cells.get("discovery_source"))
    snapshot["discovery_source"] = source_id_for(found_on) if found_on else None
    applied_at = parse_moment(cells.get("applied_at"), config, "applied_at")
    status = parse_status(cells.get("status")) or ("applied" if applied_at else "saved")
    created_at = parse_moment(cells.get("created_at"), config, "created_at") or now
    job_id = find_job_by_url(session, snapshot["url"])
    if job_id is not None and not any(snapshot[k] for k in ("description_text", "description_html")):
        job = session.get(Job, job_id)
        if job is not None:  # fill what the spreadsheet didn't have from the matching job
            fresh = snapshot_job(session, job)
            snapshot = {k: snapshot[k] if snapshot[k] is not None else fresh[k] for k in SNAPSHOT_KEYS}
    cover_version = check_text("cover_letter_version", cells.get("cover_letter_version"))
    app = Application(
        job_id=job_id,
        status=status,
        applied_at=applied_at,
        method=parse_method(cells.get("method")),
        resume_version=check_text("resume_version", cells.get("resume_version")),
        cover_letter=parse_bool(cells.get("cover_letter")) or cover_version is not None,
        cover_letter_version=cover_version,
        referral_contact=check_text("referral_contact", cells.get("referral_contact")),
        contact_name=check_text("contact_name", cells.get("contact_name")),
        contact_email=check_text("contact_email", cells.get("contact_email")),
        salary_expectation=check_text("salary_expectation", cells.get("salary_expectation")),
        next_action=check_text("next_action", cells.get("next_action")),
        next_action_due=parse_day_cell(cells.get("next_action_due"), "next_action_due"),
        notes=cells.get("notes") or "",
        tags=clean_tags(cells.get("tags")),
        snapshot=snapshot,
        created_at=created_at,
        updated_at=parse_moment(cells.get("updated_at"), config, "updated_at") or created_at,
    )
    events = parse_events(cells.get("events"), config)
    if not events:  # a spreadsheet without history: one entry for where it stands now
        events = [(None, status, applied_at or created_at, None)]
    return app, events, job_id is not None


def import_rows(
    session: Session,
    parsed: ParsedCsv,
    mapping: dict[str, int | None],
    now: datetime,
    config: TrackerConfig,
) -> ImportReport:
    """Import the mapped rows (caller commits). Bad rows are reported, good ones are kept."""
    report = ImportReport()
    seen = {_dedupe_key(a.snapshot or {}, a.applied_at) for a in session.scalars(select(Application))}
    for number, row in enumerate(parsed.rows, start=2):
        if not any(cell.strip() for cell in row):
            report.blank += 1
            continue
        try:
            app, events, linked = _build(session, _cells(row, mapping), now, config)
        except InvalidInput as exc:
            report.problems.append(RowProblem(number, str(exc)))
            continue
        key = _dedupe_key(app.snapshot, app.applied_at)
        if key in seen:
            report.duplicates += 1
            continue
        seen.add(key)
        session.add(app)
        session.flush()
        for old, new, at, note in events:
            session.add(
                ApplicationEvent(application_id=app.id, from_status=old, to_status=new, at=at, note=note)
            )
        report.imported += 1
        report.linked += int(linked)
    return report
