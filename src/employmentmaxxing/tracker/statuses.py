"""Tracker vocabulary: statuses, kanban columns and apply methods (FR-901, FR-903, FR-907)."""

from __future__ import annotations

from dataclasses import dataclass

STATUSES = (
    "saved",
    "applied",
    "screening",
    "interviewing",
    "offer",
    "accepted",
    "rejected",
    "ghosted",
    "withdrawn",
)
STATUS_LABELS = {status: status.title() for status in STATUSES}
CLOSED_STATUSES = ("accepted", "rejected", "ghosted", "withdrawn")
# Being in one of these means the application was sent, so `applied_at` gets set on the way in.
SENT_STATUSES = ("applied", "screening", "interviewing", "offer", "accepted", "rejected", "ghosted")
# A "response" (FR-1002): the employer moved the application on, either way.
RESPONSE_STATUSES = ("screening", "interviewing", "offer", "accepted", "rejected")

METHODS = {
    "company_site": "Company site",
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
    "email": "Email",
    "referral": "Referral",
    "recruiter": "Recruiter",
    "other": "Other",
}


@dataclass(frozen=True)
class Column:
    """One kanban column. Closed groups four statuses, each shown as its own sub-list."""

    key: str
    label: str
    statuses: tuple[str, ...]


KANBAN_COLUMNS = (
    Column("saved", "Saved", ("saved",)),
    Column("applied", "Applied", ("applied",)),
    Column("screening", "Screening", ("screening",)),
    Column("interviewing", "Interviewing", ("interviewing",)),
    Column("offer", "Offer", ("offer",)),
    Column("closed", "Closed", CLOSED_STATUSES),
)


def status_label(status: str) -> str:
    """'Interviewing' for 'interviewing'."""
    return STATUS_LABELS.get(status, status.title())


def method_label(method: str | None) -> str:
    """'Company site' for 'company_site'; '' when not recorded."""
    return METHODS.get(method or "", "")
