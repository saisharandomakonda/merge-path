"""add independent review policy binding and operator audit records

Revision ID: 0010_add_self_review_controls
Revises: 0009_add_contribution_decisions
Create Date: 2026-07-20
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010_add_self_review_controls"
down_revision: str | None = "0009_add_contribution_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("review_decisions") as batch:
        batch.add_column(sa.Column("policy_content_hash", sa.String(64), nullable=True))

    op.create_table(
        "operator_control_audits",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=False),
        sa.Column("proposal_id", sa.Integer(), nullable=True),
        sa.Column("repo_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("previous_state", sa.String(24), nullable=True),
        sa.Column("resulting_state", sa.String(24), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "action in ('approve','reject','pause','resume')",
            name="ck_operator_audit_action",
        ),
        sa.CheckConstraint(
            "(proposal_id is not null and repo_id is null) "
            "or (proposal_id is null and repo_id is not null)",
            name="ck_operator_audit_target",
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["proposal_id"], ["action_proposals.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["repo_id"], ["repositories.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_operator_audit_created", "operator_control_audits", ["created_at"])
    op.create_index(
        "ix_operator_audit_proposal", "operator_control_audits", ["proposal_id", "created_at"]
    )
    op.create_index("ix_operator_audit_repo", "operator_control_audits", ["repo_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_operator_audit_repo", table_name="operator_control_audits")
    op.drop_index("ix_operator_audit_proposal", table_name="operator_control_audits")
    op.drop_index("ix_operator_audit_created", table_name="operator_control_audits")
    op.drop_table("operator_control_audits")
    with op.batch_alter_table("review_decisions") as batch:
        batch.drop_column("policy_content_hash")
