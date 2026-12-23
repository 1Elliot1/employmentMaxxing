"""Add the document table (resume and cover-letter files) and application.cover_letter_version
(ROADMAP item 8, D-116).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("name_key", sa.String(length=300), nullable=False),
        sa.Column("filename", sa.String(length=200), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document")),
        sa.UniqueConstraint("kind", "name_key", name=op.f("uq_document_kind_name_key")),
    )
    op.add_column("application", sa.Column("cover_letter_version", sa.String(length=200), nullable=True))


def downgrade() -> None:
    # Not in a batch: that would copy the table and drop the old one, and its history with it.
    op.drop_column("application", "cover_letter_version")
    op.drop_table("document")
