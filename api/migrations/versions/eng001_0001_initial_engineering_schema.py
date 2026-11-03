"""ENG-001 initial engineering schema.

Excludes deployment_metrics and incident_pr_link.

Revision ID: eng001_0001
Revises:
Create Date: 2026-10-29

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "eng001_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "repository",
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("full_name", sa.String(length=255), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=True),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("default_branch", sa.String(length=100), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
        sa.PrimaryKeyConstraint("repository_id", name="pk_repository"),
        sa.UniqueConstraint("full_name", name="uq_repository_full_name"),
    )
    op.create_table(
        "branch",
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=True),
        sa.Column("last_commit_sha", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repository.repository_id"],
            name="fk_branch_repository_id",
        ),
        sa.PrimaryKeyConstraint("branch_id", name="pk_branch"),
    )
    op.create_table(
        "code_component",
        sa.Column("component_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("path", sa.String(length=500), nullable=True),
        sa.Column("type", sa.String(length=50), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repository.repository_id"],
            name="fk_code_component_repository_id",
        ),
        sa.PrimaryKeyConstraint("component_id", name="pk_code_component"),
    )
    op.create_table(
        "commit",
        sa.Column("commit_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("sha", sa.String(length=100), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("author_name", sa.String(length=255), nullable=True),
        sa.Column("author_email", sa.String(length=255), nullable=True),
        sa.Column("committed_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["branch.branch_id"],
            name="fk_commit_branch_id",
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repository.repository_id"],
            name="fk_commit_repository_id",
        ),
        sa.PrimaryKeyConstraint("commit_id", name="pk_commit"),
        sa.UniqueConstraint("sha", name="uq_commit_sha"),
    )
    op.create_table(
        "component_dependency",
        sa.Column("dependency_id", sa.Uuid(), nullable=False),
        sa.Column("component_id", sa.Uuid(), nullable=False),
        sa.Column("depends_on_component_id", sa.Uuid(), nullable=False),
        sa.Column("dependency_type", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["component_id"],
            ["code_component.component_id"],
            name="fk_component_dependency_component_id",
        ),
        sa.ForeignKeyConstraint(
            ["depends_on_component_id"],
            ["code_component.component_id"],
            name="fk_component_dependency_depends_on_component_id",
        ),
        sa.PrimaryKeyConstraint("dependency_id", name="pk_component_dependency"),
    )
    op.create_table(
        "pull_request",
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("source_branch", sa.String(length=255), nullable=True),
        sa.Column("target_branch", sa.String(length=255), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("state", sa.String(length=50), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("merged_by", sa.Uuid(), nullable=True),
        sa.Column("merged_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["repository_id"],
            ["repository.repository_id"],
            name="fk_pull_request_repository_id",
        ),
        sa.PrimaryKeyConstraint("pr_id", name="pk_pull_request"),
    )
    op.create_table(
        "actual_change_scope",
        sa.Column("actual_scope_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("components", sa.Text(), nullable=True),
        sa.Column("files", sa.Text(), nullable=True),
        sa.Column("expansion_percentage", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_actual_change_scope_pr_id",
        ),
        sa.PrimaryKeyConstraint("actual_scope_id", name="pk_actual_change_scope"),
    )
    op.create_table(
        "change_analysis",
        sa.Column("analysis_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("analyzed_by", sa.String(length=50), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("risk_level", sa.String(length=50), nullable=True),
        sa.Column("changed_components", sa.Text(), nullable=True),
        sa.Column("impact_scope", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_change_analysis_pr_id",
        ),
        sa.PrimaryKeyConstraint("analysis_id", name="pk_change_analysis"),
    )
    op.create_table(
        "commit_pr_link",
        sa.Column("link_id", sa.Uuid(), nullable=False),
        sa.Column("commit_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["commit_id"],
            ["commit.commit_id"],
            name="fk_commit_pr_link_commit_id",
        ),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_commit_pr_link_pr_id",
        ),
        sa.PrimaryKeyConstraint("link_id", name="pk_commit_pr_link"),
    )
    op.create_table(
        "expected_change_scope",
        sa.Column("scope_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("components", sa.Text(), nullable=True),
        sa.Column("files", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_expected_change_scope_pr_id",
        ),
        sa.PrimaryKeyConstraint("scope_id", name="pk_expected_change_scope"),
    )
    op.create_table(
        "pr_changed_file",
        sa.Column("pr_file_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("file_path", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.Column("additions", sa.Integer(), nullable=True),
        sa.Column("deletions", sa.Integer(), nullable=True),
        sa.Column("changes", sa.Integer(), nullable=True),
        sa.Column("is_important", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_pr_changed_file_pr_id",
        ),
        sa.PrimaryKeyConstraint("pr_file_id", name="pk_pr_changed_file"),
    )
    op.create_table(
        "pr_metrics",
        sa.Column("pr_metric_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("time_to_first_review", sa.Integer(), nullable=True),
        sa.Column("time_to_merge", sa.Integer(), nullable=True),
        sa.Column("review_count", sa.Integer(), nullable=True),
        sa.Column("change_size", sa.Integer(), nullable=True),
        sa.Column("files_changed", sa.Integer(), nullable=True),
        sa.Column("additions", sa.Integer(), nullable=True),
        sa.Column("deletions", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_pr_metrics_pr_id",
        ),
        sa.PrimaryKeyConstraint("pr_metric_id", name="pk_pr_metrics"),
    )
    op.create_table(
        "pr_review",
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(length=50), nullable=True),
        sa.Column("comments", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_pr_review_pr_id",
        ),
        sa.PrimaryKeyConstraint("review_id", name="pk_pr_review"),
    )
    op.create_table(
        "review_metrics",
        sa.Column("review_metric_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("review_time_minutes", sa.Integer(), nullable=True),
        sa.Column("comments_count", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_review_metrics_pr_id",
        ),
        sa.PrimaryKeyConstraint("review_metric_id", name="pk_review_metrics"),
    )
    op.create_table(
        "task_pr_link",
        sa.Column("link_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("pr_id", sa.Uuid(), nullable=False),
        sa.Column("link_type", sa.String(length=50), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["pr_id"],
            ["pull_request.pr_id"],
            name="fk_task_pr_link_pr_id",
        ),
        sa.PrimaryKeyConstraint("link_id", name="pk_task_pr_link"),
    )
    op.create_table(
        "change_finding",
        sa.Column("finding_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=50), nullable=True),
        sa.Column("severity", sa.String(length=50), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("file_path", sa.String(length=500), nullable=True),
        sa.Column("line_number", sa.Integer(), nullable=True),
        sa.Column("component_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["change_analysis.analysis_id"],
            name="fk_change_finding_analysis_id",
        ),
        sa.ForeignKeyConstraint(
            ["component_id"],
            ["code_component.component_id"],
            name="fk_change_finding_component_id",
        ),
        sa.PrimaryKeyConstraint("finding_id", name="pk_change_finding"),
    )
    op.create_table(
        "scope_finding",
        sa.Column("scope_finding_id", sa.Uuid(), nullable=False),
        sa.Column("actual_scope_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=50), nullable=True),
        sa.Column("severity", sa.String(length=50), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("file_path", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["actual_scope_id"],
            ["actual_change_scope.actual_scope_id"],
            name="fk_scope_finding_actual_scope_id",
        ),
        sa.PrimaryKeyConstraint("scope_finding_id", name="pk_scope_finding"),
    )


def downgrade() -> None:
    op.drop_table("scope_finding")
    op.drop_table("change_finding")
    op.drop_table("task_pr_link")
    op.drop_table("review_metrics")
    op.drop_table("pr_review")
    op.drop_table("pr_metrics")
    op.drop_table("pr_changed_file")
    op.drop_table("expected_change_scope")
    op.drop_table("commit_pr_link")
    op.drop_table("change_analysis")
    op.drop_table("actual_change_scope")
    op.drop_table("pull_request")
    op.drop_table("component_dependency")
    op.drop_table("commit")
    op.drop_table("code_component")
    op.drop_table("branch")
    op.drop_table("repository")
