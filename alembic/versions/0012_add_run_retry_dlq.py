"""add retry bookkeeping and dead-letter flag to pipeline runs

Revision ID: 0012_add_run_retry_dlq
Revises: 0011_add_outcome_observer
Create Date: 2026-07-26
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012_add_run_retry_dlq"
down_revision: str | None = "0011_add_outcome_observer"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("pipeline_runs") as batch:
        batch.add_column(
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column("dead_lettered", sa.Boolean(), nullable=False, server_default="0")
        )
    op.create_index(
        "ix_run_retry_due", "pipeline_runs", ["status", "dead_lettered", "next_retry_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_run_retry_due", table_name="pipeline_runs")
    with op.batch_alter_table("pipeline_runs") as batch:
        batch.drop_column("dead_lettered")
        batch.drop_column("next_retry_at")
        batch.drop_column("attempt_count")
