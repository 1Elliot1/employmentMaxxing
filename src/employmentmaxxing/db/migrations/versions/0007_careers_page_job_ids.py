"""Put the careers page's host in front of the ids of jobs read from company careers pages (P-063).

Two companies' own pages can both have a job 1001. The id was the bare number, so one overwrote the
other. The ids already stored get the host the connector now uses, so no job looks new after updating.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-22
"""

import json
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROWS = sa.text(
    "SELECT p.id, p.source_job_id, p.url, c.ats_type, c.ats_meta, c.ats_slug FROM posting p "
    "LEFT JOIN company c ON c.id = p.company_id WHERE p.source = 'jsonld' ORDER BY p.id"
)
_SET = sa.text("UPDATE posting SET source_job_id = :key WHERE id = :id")


def _site(address: object) -> str:
    try:
        return (urlsplit(str(address or "")).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def _site_of(row: Any) -> str:
    """The host of the company's careers page; of the job itself if the company has another board now."""
    if row.ats_type != "jsonld":
        return _site(row.url)
    meta = json.loads(row.ats_meta) if isinstance(row.ats_meta, str) else row.ats_meta
    return _site((meta or {}).get("careers_url") or row.ats_slug)


def upgrade() -> None:
    connection = op.get_bind()
    for row in connection.execute(_ROWS).all():
        connection.execute(_SET, {"key": f"{_site_of(row)}:{row.source_job_id}", "id": row.id})


def downgrade() -> None:
    connection = op.get_bind()
    taken: set[str] = set()
    for row in connection.execute(_ROWS).all():
        bare = row.source_job_id.split(":", 1)[-1]
        if bare not in taken:  # a second company's job with that number has to keep its host
            taken.add(bare)
            connection.execute(_SET, {"key": bare, "id": row.id})
