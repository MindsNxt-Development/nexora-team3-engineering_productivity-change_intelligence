"""Module 12 — immutable analysis-report snapshots.

Revision ID: 20260305_0002
Revises: 20260304_0001
Create Date: 2026-03-05

Downgrade drops only ``ci_analysis_report_snapshots`` and the immutability
trigger/function. Mapping-review tables are not referenced.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260305_0002"
down_revision: Union[str, Sequence[str], None] = "20260304_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IMMUTABILITY_FUNCTION = """
CREATE OR REPLACE FUNCTION ci_m12_reject_snapshot_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'ci_analysis_report_snapshots is immutable: % is forbidden', TG_OP
        USING ERRCODE = '55000';
END;
$$;
"""

_IMMUTABILITY_TRIGGER = """
CREATE TRIGGER ci_m12_snapshots_immutable
BEFORE UPDATE OR DELETE ON ci_analysis_report_snapshots
FOR EACH ROW
EXECUTE FUNCTION ci_m12_reject_snapshot_mutation();
"""


def upgrade() -> None:
    op.create_table(
        "ci_analysis_report_snapshots",
        sa.Column("snapshot_id", sa.String(length=128), primary_key=True),
        sa.Column("analysis_id", sa.String(length=128), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("repository_id", sa.String(length=512), nullable=False),
        sa.Column("pull_request_id", sa.String(length=512), nullable=True),
        sa.Column("pull_request_number", sa.Integer(), nullable=True),
        sa.Column("base_revision", sa.String(length=128), nullable=False),
        sa.Column("head_revision", sa.String(length=128), nullable=False),
        sa.Column("task_id", sa.String(length=512), nullable=True),
        sa.Column("readiness_status", sa.String(length=64), nullable=True),
        sa.Column("report_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "analysis_id",
            "content_hash",
            name="uq_ci_m12_snapshots_analysis_content",
        ),
    )
    op.create_index(
        "ix_ci_m12_snapshots_analysis_id",
        "ci_analysis_report_snapshots",
        ["analysis_id"],
    )
    op.create_index(
        "ix_ci_m12_snapshots_repo_pr_time",
        "ci_analysis_report_snapshots",
        ["repository_id", "pull_request_number", "generated_at", "snapshot_id"],
    )
    op.execute(_IMMUTABILITY_FUNCTION)
    op.execute(_IMMUTABILITY_TRIGGER)


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS ci_m12_snapshots_immutable "
        "ON ci_analysis_report_snapshots"
    )
    op.execute("DROP FUNCTION IF EXISTS ci_m12_reject_snapshot_mutation()")
    op.drop_index(
        "ix_ci_m12_snapshots_repo_pr_time",
        table_name="ci_analysis_report_snapshots",
    )
    op.drop_index(
        "ix_ci_m12_snapshots_analysis_id",
        table_name="ci_analysis_report_snapshots",
    )
    op.drop_table("ci_analysis_report_snapshots")
