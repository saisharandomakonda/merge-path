"""add discovered_repositories table

Revision ID: 0002_add_discovered_repositories
Revises: 0001_initial
Create Date: 2026-05-10
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_add_discovered_repositories"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "discovered_repositories",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("upstream_owner", sa.String(120), nullable=False),
        sa.Column("upstream_name", sa.String(120), nullable=False),
        sa.Column("upstream_url", sa.Text, nullable=False),
        sa.Column("language", sa.String(40)),
        sa.Column("stars", sa.Integer),
        sa.Column("description", sa.Text),
        sa.Column("open_issues_count", sa.Integer),
        sa.Column("pushed_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(16), nullable=False, server_default="pool"),
        sa.Column(
            "promoted_repo_id",
            sa.Integer,
            sa.ForeignKey("repositories.id", ondelete="SET NULL"),
        ),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "upstream_owner", "upstream_name", name="uq_discovered_user_upstream"),
    )
    op.create_index("ix_discovered_user_status", "discovered_repositories", ["user_id", "status"])
    op.create_index("ix_discovered_score", "discovered_repositories", ["stars"])


def downgrade() -> None:
    op.drop_index("ix_discovered_score", table_name="discovered_repositories")
    op.drop_index("ix_discovered_user_status", table_name="discovered_repositories")
    op.drop_table("discovered_repositories")
