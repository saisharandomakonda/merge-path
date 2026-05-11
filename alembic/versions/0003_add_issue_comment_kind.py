"""add kind column to issue_comments

Revision ID: 0003_add_issue_comment_kind
Revises: 0002_add_discovered_repositories
Create Date: 2026-05-11
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_add_issue_comment_kind"
down_revision: Union[str, None] = "0002_add_discovered_repositories"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "issue_comments",
        sa.Column("kind", sa.String(20), nullable=False, server_default="pr_precursor"),
    )


def downgrade() -> None:
    op.drop_column("issue_comments", "kind")
