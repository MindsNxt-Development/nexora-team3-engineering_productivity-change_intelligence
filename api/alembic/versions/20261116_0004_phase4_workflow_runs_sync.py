"""Phase 4 workflow runs synchronisation and sync metadata.

Revision ID: 20261116_0004
Revises: 20261116_0003
Create Date: 2026-11-16
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261116_0004"
down_revision: Union[str, Sequence[str], None] = "20261116_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sync_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_key", sa.String(length=512), nullable=True),
        sa.Column("connection_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("records_fetched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_inserted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completeness", sa.String(length=32), nullable=False, server_default="unknown"),
        sa.Column("rate_limit_reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("details_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sync_jobs_entity_type", "sync_jobs", ["entity_type"])
    op.create_index("ix_sync_jobs_status", "sync_jobs", ["status"])
    op.create_index("ix_sync_jobs_started_at", "sync_jobs", ["started_at"])

    op.create_table(
        "sync_checkpoints",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_key", sa.String(length=512), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("cursor_json", sa.JSON(), nullable=True),
        sa.Column("watermark_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "scope_type",
            "scope_key",
            "entity_type",
            name="uq_sync_checkpoints_scope_entity",
        ),
    )

    op.create_table(
        "sync_entity_status",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("connection_id", sa.String(length=64), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completeness", sa.String(length=32), nullable=False, server_default="unknown"),
        sa.Column("rows_upserted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("warning_codes_json", sa.JSON(), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repository_id",
            "entity_type",
            name="uq_sync_entity_status_repo_entity",
        ),
    )
    op.create_index(
        "ix_sync_entity_status_completeness",
        "sync_entity_status",
        ["completeness"],
    )

    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("github_run_id", sa.Integer(), nullable=False),
        sa.Column("repository_id", sa.Integer(), nullable=False),
        sa.Column("github_workflow_id", sa.Integer(), nullable=True),
        sa.Column("run_number", sa.Integer(), nullable=True),
        sa.Column("run_attempt", sa.Integer(), nullable=True),
        sa.Column("head_sha", sa.String(length=64), nullable=True),
        sa.Column("head_branch", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=True),
        sa.Column("conclusion", sa.String(length=64), nullable=True),
        sa.Column("name", sa.String(length=512), nullable=True),
        sa.Column("path", sa.String(length=1024), nullable=True),
        sa.Column("html_url", sa.String(length=1024), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("run_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_connection_id", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("github_run_id", name="uq_workflow_runs_github_run_id"),
    )
    op.create_index(
        "ix_workflow_runs_repository_id_created_at",
        "workflow_runs",
        ["repository_id", "created_at"],
    )
    op.create_index(
        "ix_workflow_runs_github_workflow_id_created_at",
        "workflow_runs",
        ["github_workflow_id", "created_at"],
    )
    op.create_index("ix_workflow_runs_head_sha", "workflow_runs", ["head_sha"])
    op.create_index("ix_workflow_runs_path", "workflow_runs", ["path"])
    op.create_index("ix_workflow_runs_status", "workflow_runs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_workflow_runs_status", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_path", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_head_sha", table_name="workflow_runs")
    op.drop_index(
        "ix_workflow_runs_github_workflow_id_created_at",
        table_name="workflow_runs",
    )
    op.drop_index(
        "ix_workflow_runs_repository_id_created_at",
        table_name="workflow_runs",
    )
    op.drop_table("workflow_runs")
    op.drop_index("ix_sync_entity_status_completeness", table_name="sync_entity_status")
    op.drop_table("sync_entity_status")
    op.drop_table("sync_checkpoints")
    op.drop_index("ix_sync_jobs_started_at", table_name="sync_jobs")
    op.drop_index("ix_sync_jobs_status", table_name="sync_jobs")
    op.drop_index("ix_sync_jobs_entity_type", table_name="sync_jobs")
    op.drop_table("sync_jobs")
