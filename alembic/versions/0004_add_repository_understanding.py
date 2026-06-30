"""add repository understanding

Revision ID: 0004_add_repository_understanding
Revises: 0003_add_issue_comment_kind
Create Date: 2026-06-28
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_add_repository_understanding"
down_revision: str | None = "0003_add_issue_comment_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repository_understanding",
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column("structured", sa.JSON(), nullable=True),
        sa.Column("markdown_summary", sa.Text(), nullable=True),
        sa.Column("source_manifest", sa.JSON(), nullable=True),
        sa.Column("confidence", sa.Numeric(3, 2), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["repo_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("repo_id"),
    )


def downgrade() -> None:
    op.drop_table("repository_understanding")
