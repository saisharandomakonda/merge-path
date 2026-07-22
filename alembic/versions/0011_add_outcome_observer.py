"""add immutable observed outcomes and follow-through queue

Revision ID: 0011_add_outcome_observer
Revises: 0010_add_self_review_controls
Create Date: 2026-07-20
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011_add_outcome_observer"
down_revision: str | None = "0010_add_self_review_controls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "observed_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("external_id", sa.String(200), nullable=False),
        sa.Column("subject_external_id", sa.String(160), nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=True),
        sa.Column("issue_id", sa.Integer(), nullable=True),
        sa.Column("pr_id", sa.Integer(), nullable=True),
        sa.Column("public_action_id", sa.Integer(), nullable=True),
        sa.Column("raw_payload_redacted", sa.JSON(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.CheckConstraint("source in ('github', 'pipeline')", name="ck_observed_event_source"),
        sa.ForeignKeyConstraint(["repo_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["pr_id"], ["pull_requests.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["public_action_id"], ["public_actions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "event_type", "external_id", name="uq_observed_event_identity"),
    )
    op.create_index("ix_observed_event_repo_time", "observed_events", ["repo_id", "occurred_at"])
    op.create_index(
        "ix_observed_event_subject_current", "observed_events", ["subject_external_id", "is_current"]
    )
    op.create_index("ix_observed_event_type_current", "observed_events", ["event_type", "is_current"])

    op.create_table(
        "outcome_labels",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("observed_event_id", sa.Integer(), nullable=False),
        sa.Column("taxonomy_version", sa.String(40), nullable=False),
        sa.Column("classifier_version", sa.String(40), nullable=False),
        sa.Column("label", sa.String(48), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("action_required", sa.String(24), server_default="none", nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), server_default="1.0", nullable=False),
        sa.Column("human_override", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("overridden_by", sa.String(120), nullable=True),
        sa.Column("overridden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["observed_event_id"], ["observed_events.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "observed_event_id", "taxonomy_version", "classifier_version",
            name="uq_outcome_label_revision",
        ),
    )
    op.create_index("ix_outcome_label_kind_created", "outcome_labels", ["label", "created_at"])
    op.create_index("ix_outcome_label_action", "outcome_labels", ["action_required", "created_at"])

    op.create_table(
        "follow_through_tasks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_event_id", sa.Integer(), nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=True),
        sa.Column("pr_id", sa.Integer(), nullable=True),
        sa.Column("action_type", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fulfilled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "action_type in ('open_pr', 'reply_to_review', 'pause_repo')",
            name="ck_follow_through_action",
        ),
        sa.CheckConstraint(
            "status in ('pending', 'fulfilled', 'escalated')",
            name="ck_follow_through_status",
        ),
        sa.ForeignKeyConstraint(["source_event_id"], ["observed_events.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["repo_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["pr_id"], ["pull_requests.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_event_id", "action_type", name="uq_follow_through_source_action"),
    )
    op.create_index("ix_follow_through_status_due", "follow_through_tasks", ["status", "due_at"])
    op.create_index("ix_follow_through_repo_status", "follow_through_tasks", ["repo_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_follow_through_repo_status", table_name="follow_through_tasks")
    op.drop_index("ix_follow_through_status_due", table_name="follow_through_tasks")
    op.drop_table("follow_through_tasks")
    op.drop_index("ix_outcome_label_action", table_name="outcome_labels")
    op.drop_index("ix_outcome_label_kind_created", table_name="outcome_labels")
    op.drop_table("outcome_labels")
    op.drop_index("ix_observed_event_type_current", table_name="observed_events")
    op.drop_index("ix_observed_event_subject_current", table_name="observed_events")
    op.drop_index("ix_observed_event_repo_time", table_name="observed_events")
    op.drop_table("observed_events")
