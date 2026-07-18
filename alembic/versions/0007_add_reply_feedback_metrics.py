"""add auditable reply feedback metrics

Revision ID: 0007_add_reply_feedback_metrics
Revises: 0006_add_issue_engagement_snapshots
Create Date: 2026-07-19
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007_add_reply_feedback_metrics"
down_revision: str | None = "0006_add_issue_engagement_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("issue_engagement_snapshots") as batch:
        batch.add_column(sa.Column("mention_count", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("mentioner_logins", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("good_signal_count", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("negative_signal_count", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("action_required_count", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("first_human_reply_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("first_maintainer_reply_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("latest_signal", sa.String(32), nullable=True))
        batch.add_column(sa.Column("latest_signal_reason", sa.String(120), nullable=True))
        batch.add_column(sa.Column("latest_action_required", sa.String(24), nullable=True))

    op.create_table(
        "issue_engagement_replies",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=False),
        sa.Column("github_comment_id", sa.Integer(), nullable=False),
        sa.Column("github_url", sa.Text(), nullable=True),
        sa.Column("author_login", sa.String(120), nullable=True),
        sa.Column("author_association", sa.String(32), nullable=True),
        sa.Column("responder_kind", sa.String(16), nullable=False),
        sa.Column("body_excerpt", sa.Text(), nullable=True),
        sa.Column("github_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mentions_us", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("signal", sa.String(32), nullable=False),
        sa.Column("signal_reason", sa.String(120), nullable=True),
        sa.Column("action_required", sa.String(24), server_default="none", nullable=False),
        sa.Column("classifier_version", sa.String(24), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("issue_id", "github_comment_id", name="uq_engagement_reply_issue_comment"),
    )
    op.create_index(
        "ix_engagement_reply_issue_time",
        "issue_engagement_replies",
        ["issue_id", "github_created_at"],
    )
    op.create_index(
        "ix_engagement_reply_signal_current",
        "issue_engagement_replies",
        ["signal", "is_current"],
    )


def downgrade() -> None:
    op.drop_index("ix_engagement_reply_signal_current", table_name="issue_engagement_replies")
    op.drop_index("ix_engagement_reply_issue_time", table_name="issue_engagement_replies")
    op.drop_table("issue_engagement_replies")
    with op.batch_alter_table("issue_engagement_snapshots") as batch:
        batch.drop_column("latest_action_required")
        batch.drop_column("latest_signal_reason")
        batch.drop_column("latest_signal")
        batch.drop_column("first_maintainer_reply_at")
        batch.drop_column("first_human_reply_at")
        batch.drop_column("action_required_count")
        batch.drop_column("negative_signal_count")
        batch.drop_column("good_signal_count")
        batch.drop_column("mentioner_logins")
        batch.drop_column("mention_count")
