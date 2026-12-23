"""Resume and cover-letter versions: the files you send, by name (ROADMAP item 8, D-116).

- A version is a file with a name, such as "Tech focus". The files are kept in the database, so
  backups, restoring and "Delete all data" cover them. They never leave this computer.
- An application stores the version's **name**, so a name typed without a file works too, and stays
  when the file is removed. Names match whatever their capitals and spacing.
- A version's file can't be replaced: a changed resume is a new version. That way an application
  always opens the file it was sent with.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, Document
from employmentmaxxing.errors import InvalidInput, NotFound

RESUME, COVER_LETTER = "resume", "cover_letter"
KINDS = {RESUME: "Resume", COVER_LETTER: "Cover letter"}
_COLUMNS = {RESUME: Application.resume_version, COVER_LETTER: Application.cover_letter_version}
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_NAME = 200
EXTENSIONS = ("pdf", "docx", "doc", "odt", "rtf", "txt", "md", "pages", "tex")
_UNSAFE = re.compile(r'[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069<>:"|?*]')


@dataclass(frozen=True)
class Version:
    """One version in the library, and how many applications name it."""

    id: int
    name: str
    filename: str
    size: int
    created_at: datetime
    used: int

    @property
    def size_text(self) -> str:
        """'84 KB' or '1.2 MB'."""
        kb = max(1, round(self.size / 1024))
        return f"{kb} KB" if kb < 1000 else f"{self.size / 1024 / 1024:.1f} MB"


@dataclass(frozen=True)
class Unfiled:
    """A name used in the tracker that has no file here."""

    name: str
    used: int


@dataclass
class Shelf:
    """Everything of one kind: versions with a file (newest first), and names without one."""

    kind: str
    label: str
    versions: list[Version] = field(default_factory=list)
    unfiled: list[Unfiled] = field(default_factory=list)

    @property
    def names(self) -> list[str]:
        """Names to suggest while typing."""
        return [v.name for v in self.versions] + [u.name for u in self.unfiled]


@dataclass(frozen=True)
class Sent:
    """The resume or cover letter of one application; no `document_id` when there's no file."""

    kind: str
    label: str
    name: str
    document_id: int | None
    filename: str | None


def name_key(name: str) -> str:
    """What makes two names the same: 'Tech  Focus' and 'tech focus' are one version."""
    return " ".join(name.split()).casefold()


def version_name(app: Application, kind: str) -> str | None:
    """The version an application says it used."""
    return app.resume_version if kind == RESUME else app.cover_letter_version


def _check_kind(kind: str) -> str:
    if kind not in KINDS:
        raise InvalidInput("Choose whether it's a resume or a cover letter.", "kind")
    return kind


def _check_name(session: Session, kind: str, name: str, own_id: int | None = None) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise InvalidInput("Give this version a name.", "name")
    if len(cleaned) > MAX_NAME:
        raise InvalidInput(f"The name is too long (at most {MAX_NAME} characters).", "name")
    taken = find_version(session, kind, cleaned)
    if taken is not None and taken.id != own_id:
        raise InvalidInput(
            f"You already have a {KINDS[kind].lower()} called “{taken.name}”. "
            "Give this one another name, so each application shows the file you sent.",
            "name",
        )
    return cleaned


def clean_filename(raw: str) -> str:
    """The file's own name without folders or characters that file names can't hold."""
    name = _UNSAFE.sub("", raw.replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")
    stem, dot, extension = name.rpartition(".")
    if not dot or extension.lower() not in EXTENSIONS:
        raise InvalidInput(
            "That kind of file can't be added. Use a PDF, Word, OpenDocument, Pages, RTF or text file.",
            "file",
        )
    return f"{stem.strip()[: MAX_NAME - len(extension) - 1]}.{extension}"


def find_version(session: Session, kind: str, name: str) -> Document | None:
    """The version with this name, whatever its capitals and spacing."""
    return session.scalar(select(Document).where(Document.kind == kind, Document.name_key == name_key(name)))


def get_document(session: Session, document_id: int) -> Document:
    """One version, or NotFound."""
    document = session.get(Document, document_id)
    if document is None:
        raise NotFound(f"no document {document_id}")
    return document


def add_document(
    session: Session, kind: str, name: str, filename: str, content: bytes, now: datetime
) -> Document:
    """Keep a file as a new version (caller commits). Without a name it's called after the file.
    Raises InvalidInput."""
    _check_kind(kind)
    filename = clean_filename(filename)
    if not content:
        raise InvalidInput("That file is empty.", "file")
    if len(content) > MAX_FILE_BYTES:
        raise InvalidInput(f"That file is too big (at most {MAX_FILE_BYTES // 1024 // 1024} MB).", "file")
    name = _check_name(session, kind, name if name.strip() else filename.rpartition(".")[0])
    document = Document(
        kind=kind,
        name=name,
        name_key=name_key(name),
        filename=filename,
        size=len(content),
        content=content,
        created_at=now,
    )
    session.add(document)
    session.flush()
    return document


def rename_document(session: Session, document_id: int, name: str) -> Document:
    """Rename a version, here and in the applications that name it (caller commits)."""
    document = get_document(session, document_id)
    cleaned = _check_name(session, document.kind, name, document.id)
    used = [app_id for app_id, _name in _in_tracker(session, document.kind).get(document.name_key, [])]
    column = _COLUMNS[document.kind]
    for app in session.scalars(select(Application).where(Application.id.in_(used))):
        setattr(app, column.key, cleaned)
    document.name, document.name_key = cleaned, name_key(cleaned)
    return document


def delete_document(session: Session, document_id: int) -> str:
    """Remove a version's file; returns its name (caller commits). Applications keep the name."""
    document = get_document(session, document_id)
    session.delete(document)
    return document.name


def _in_tracker(session: Session, kind: str) -> dict[str, list[tuple[int, str]]]:
    """Application ids and the name each one gives, by name key (newest application last)."""
    column = _COLUMNS[kind]
    found: dict[str, list[tuple[int, str]]] = {}
    for app_id, name in session.execute(
        select(Application.id, column).where(column.is_not(None)).order_by(Application.id)
    ):
        found.setdefault(name_key(name or ""), []).append((app_id, name or ""))
    return found


def shelf(session: Session, kind: str) -> Shelf:
    """The versions of one kind, and the names in the tracker that have no file."""
    users = _in_tracker(session, kind)
    result = Shelf(kind, KINDS[kind])
    rows = (
        select(Document).where(Document.kind == kind).order_by(Document.created_at.desc(), Document.id.desc())
    )
    for d in session.scalars(rows):
        used = len(users.pop(d.name_key, []))
        result.versions.append(Version(d.id, d.name, d.filename, d.size, d.created_at, used))
    result.unfiled = sorted(
        (Unfiled(apps[-1][1], len(apps)) for apps in users.values()),
        key=lambda u: (-u.used, u.name.casefold()),
    )
    return result


def library(session: Session) -> dict[str, Shelf]:
    """Both kinds, resumes first."""
    return {kind: shelf(session, kind) for kind in KINDS}


def sent_with(session: Session, app: Application) -> list[Sent]:
    """What an application was sent with, and the files when they're here."""
    result = []
    for kind, label in KINDS.items():
        name = version_name(app, kind)
        if name:
            d = find_version(session, kind, name)
            result.append(Sent(kind, label, name, d.id if d else None, d.filename if d else None))
    return result
