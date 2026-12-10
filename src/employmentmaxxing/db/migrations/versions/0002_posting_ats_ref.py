"""Add posting.ats_ref: the ATS job a posting is, or links to (FR-407 rule 1, FR-303 discovery).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("posting", schema=None) as batch_op:
        batch_op.add_column(sa.Column("ats_ref", sa.String(length=300), nullable=True))
        batch_op.create_index(batch_op.f("ix_posting_ats_ref"), ["ats_ref"], unique=False)
    # Postings from the M1 ATS connectors already have globally unique ids.
    op.execute(
        "UPDATE posting SET ats_ref = source || ':' || source_job_id "
        "WHERE source IN ('greenhouse', 'lever', 'ashby') AND ats_ref IS NULL"
    )


def downgrade() -> None:
    with op.batch_alter_table("posting", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_posting_ats_ref"))
        batch_op.drop_column("ats_ref")
