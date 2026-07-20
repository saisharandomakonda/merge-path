"""add evidence and public-action ledger

Revision ID: 0008_add_evidence_action_ledger
Revises: 0007_add_reply_feedback_metrics
Create Date: 2026-07-20
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0008_add_evidence_action_ledger"
down_revision: str | None = "0007_add_reply_feedback_metrics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repo_playbook_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source_commit_sha", sa.String(40), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("hard_rules", sa.JSON(), nullable=False),
        sa.Column("commands", sa.JSON(), nullable=False),
        sa.Column("pr_conventions", sa.JSON(), nullable=False),
        sa.Column("voice_profile", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), server_default="candidate", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status in ('candidate','active','retired')",
            name="ck_repo_playbook_status",
        ),
        sa.ForeignKeyConstraint(["repo_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("repo_id", "version", name="uq_repo_playbook_version"),
    )
    op.create_index(
        "ix_repo_playbook_status",
        "repo_playbook_versions",
        ["repo_id", "status"],
    )

    op.create_table(
        "policy_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("policy_type", sa.String(24), nullable=False),
        sa.Column("version", sa.String(40), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), server_default="candidate", nullable=False),
        sa.Column("created_by", sa.String(16), nullable=False),
        sa.Column("approved_by", sa.String(120), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "policy_type in ('selection','action','style','follow_through')",
            name="ck_policy_type",
        ),
        sa.CheckConstraint(
            "status in ('candidate','shadow','canary','active','rolled_back','retired')",
            name="ck_policy_status",
        ),
        sa.CheckConstraint("created_by in ('human','learner')", name="ck_policy_created_by"),
        sa.ForeignKeyConstraint(["parent_id"], ["policy_versions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("content_hash", name="uq_policy_content_hash"),
        sa.UniqueConstraint("policy_type", "version", name="uq_policy_type_version"),
    )
    op.create_index("ix_policy_type_status", "policy_versions", ["policy_type", "status"])
    op.create_index(
        "uq_policy_active_type",
        "policy_versions",
        ["policy_type"],
        unique=True,
        sqlite_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "evidence_bundles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=True),
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("upstream_commit_sha", sa.String(40), nullable=False),
        sa.Column("issue_snapshot_hash", sa.String(64), nullable=True),
        sa.Column("thread_snapshot_hash", sa.String(64), nullable=True),
        sa.Column("repo_playbook_version_id", sa.Integer(), nullable=False),
        sa.Column("reproduction", sa.JSON(), nullable=False),
        sa.Column("diagnosis", sa.JSON(), nullable=False),
        sa.Column("validation_summary", sa.JSON(), nullable=False),
        sa.Column("diff_hash", sa.String(64), nullable=True),
        sa.Column("files_changed", sa.JSON(), nullable=False),
        sa.Column("loc_added", sa.Integer(), server_default="0", nullable=False),
        sa.Column("loc_removed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("source_manifest", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repo_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["repo_playbook_version_id"],
            ["repo_playbook_versions.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["pipeline_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("content_hash", name="uq_evidence_content_hash"),
    )
    op.create_index("ix_evidence_repo_created", "evidence_bundles", ["repo_id", "created_at"])
    op.create_index("ix_evidence_issue_created", "evidence_bundles", ["issue_id", "created_at"])

    op.create_table(
        "action_proposals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=True),
        sa.Column("pr_id", sa.Integer(), nullable=True),
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("action_type", sa.String(24), nullable=False),
        sa.Column("evidence_bundle_id", sa.Integer(), nullable=True),
        sa.Column("policy_version_id", sa.Integer(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("risk_tier", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), server_default="draft", nullable=False),
        sa.Column("invalidated_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "action_type in ('open_pr','ask_one_question','reply_to_review','silent_skip')",
            name="ck_proposal_action_type",
        ),
        sa.CheckConstraint(
            "risk_tier in ('low','medium','high','prohibited')",
            name="ck_proposal_risk_tier",
        ),
        sa.CheckConstraint(
            "status in ('draft','reviewing','allowed','human_review','blocked','queued','executed','invalidated')",
            name="ck_proposal_status",
        ),
        sa.CheckConstraint(
            "(action_type = 'silent_skip' and evidence_bundle_id is null and policy_version_id is null) "
            "or (action_type != 'silent_skip' and evidence_bundle_id is not null "
            "and policy_version_id is not null)",
            name="ck_proposal_external_context",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_bundle_id"], ["evidence_bundles.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["issue_id"], ["issues.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["policy_version_id"], ["policy_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["pr_id"], ["pull_requests.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repo_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["pipeline_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_proposal_status_risk_created",
        "action_proposals",
        ["status", "risk_tier", "created_at"],
    )
    op.create_index("ix_proposal_repo_status", "action_proposals", ["repo_id", "status"])

    op.create_table(
        "review_decisions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("proposal_id", sa.Integer(), nullable=False),
        sa.Column("reviewer_type", sa.String(40), nullable=False),
        sa.Column("reviewer_version", sa.String(40), nullable=False),
        sa.Column("proposal_payload_hash", sa.String(64), nullable=False),
        sa.Column("evidence_content_hash", sa.String(64), nullable=False),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("findings", sa.JSON(), nullable=False),
        sa.Column("is_hard_gate", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "verdict in ('allow','human_review','block')",
            name="ck_review_verdict",
        ),
        sa.ForeignKeyConstraint(["proposal_id"], ["action_proposals.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_review_proposal_type_created",
        "review_decisions",
        ["proposal_id", "reviewer_type", "created_at"],
    )

    op.create_table(
        "public_actions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("proposal_id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("action_type", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), server_default="requested", nullable=False),
        sa.Column("github_resource_id", sa.String(120), nullable=True),
        sa.Column("github_url", sa.Text(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error_code", sa.String(80), nullable=True),
        sa.Column("policy_version_id", sa.Integer(), nullable=False),
        sa.Column("evidence_content_hash", sa.String(64), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "action_type in ('open_pr','ask_one_question','reply_to_review')",
            name="ck_public_action_type",
        ),
        sa.CheckConstraint(
            "status in ('requested','executing','succeeded','uncertain','failed','cancelled')",
            name="ck_public_action_status",
        ),
        sa.ForeignKeyConstraint(
            ["policy_version_id"], ["policy_versions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["proposal_id"], ["action_proposals.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_public_action_idempotency"),
        sa.UniqueConstraint("proposal_id", name="uq_public_action_proposal"),
    )
    op.create_index(
        "ix_public_action_status_requested",
        "public_actions",
        ["status", "requested_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_public_action_status_requested", table_name="public_actions")
    op.drop_table("public_actions")
    op.drop_index("ix_review_proposal_type_created", table_name="review_decisions")
    op.drop_table("review_decisions")
    op.drop_index("ix_proposal_repo_status", table_name="action_proposals")
    op.drop_index("ix_proposal_status_risk_created", table_name="action_proposals")
    op.drop_table("action_proposals")
    op.drop_index("ix_evidence_issue_created", table_name="evidence_bundles")
    op.drop_index("ix_evidence_repo_created", table_name="evidence_bundles")
    op.drop_table("evidence_bundles")
    op.drop_index("uq_policy_active_type", table_name="policy_versions")
    op.drop_index("ix_policy_type_status", table_name="policy_versions")
    op.drop_table("policy_versions")
    op.drop_index("ix_repo_playbook_status", table_name="repo_playbook_versions")
    op.drop_table("repo_playbook_versions")
