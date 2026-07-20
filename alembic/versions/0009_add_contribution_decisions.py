"""add contribution path decisions to pipeline runs

Revision ID: 0009_add_contribution_decisions
Revises: 0008_add_evidence_action_ledger
Create Date: 2026-07-20
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009_add_contribution_decisions"
down_revision: str | None = "0008_add_evidence_action_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("pipeline_runs") as batch:
        batch.add_column(sa.Column("decision_path", sa.String(24), nullable=True))
        batch.add_column(sa.Column("decision_reason", sa.Text(), nullable=True))
        batch.add_column(sa.Column("decision_context", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("pipeline_runs") as batch:
        batch.drop_column("decision_context")
        batch.drop_column("decision_reason")
        batch.drop_column("decision_path")
