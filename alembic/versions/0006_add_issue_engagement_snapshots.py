"""add issue engagement snapshots

Revision ID: 0006_add_issue_engagement_snapshots
Revises: 0005_add_issue_investigations
Create Date: 2026-07-13
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_add_issue_engagement_snapshots"
down_revision: str | None = "0005_add_issue_investigations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "issue_engagement_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=False),
        sa.Column("first_contact_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("external_reply_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("human_reply_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("maintainer_reply_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("contributor_reply_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("bot_reply_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("maintainer_logins", sa.JSON(), nullable=True),
        sa.Column("contributor_logins", sa.JSON(), nullable=True),
        sa.Column("bot_logins", sa.JSON(), nullable=True),
        sa.Column("latest_reply_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latest_reply_url", sa.Text(), nullable=True),
        sa.Column("latest_reply_author", sa.String(120), nullable=True),
        sa.Column("latest_reply_association", sa.String(32), nullable=True),
        sa.Column("latest_reply_kind", sa.String(16), nullable=True),
        sa.Column("latest_reply_excerpt", sa.Text(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("issue_id"),
    )
    op.create_index(
        "ix_issue_engagement_snapshots_synced",
        "issue_engagement_snapshots",
        ["synced_at"],
    )
    op.create_index(
        "ix_issue_engagement_snapshots_latest_reply",
        "issue_engagement_snapshots",
        ["latest_reply_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_issue_engagement_snapshots_latest_reply",
        table_name="issue_engagement_snapshots",
    )
    op.drop_index(
        "ix_issue_engagement_snapshots_synced",
        table_name="issue_engagement_snapshots",
    )
    op.drop_table("issue_engagement_snapshots")
